"""Independent Model Context Protocol (MCP) server over stdio and HTTP JSON-RPC."""

from __future__ import annotations

import datetime as _dt
import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional, TextIO

from lmn_tool import VERSION
from lmn_tool.core.config import ConfigManager
from lmn_tool.core.logger import audit_log, get_logger
from lmn_tool.mcp.tools import MCPToolRegistry
from lmn_tool.utils import DATA_DIR

MCP_STATE_DIR = DATA_DIR / "mcp"
MCP_PID_FILE = MCP_STATE_DIR / "server.json"
MCP_PROTOCOL_VERSION = "2024-11-05"
logger = get_logger("lmn_tool.mcp")


def is_mcp_enabled(config_manager: Optional[ConfigManager] = None) -> bool:
    env_override = os.environ.get("LMN_MCP_ENABLED")
    if env_override is not None and env_override.strip() != "":
        return env_override.strip().lower() not in {"0", "false", "no", "off"}
    mgr = config_manager or ConfigManager()
    return mgr.load().mcp_enabled


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@dataclass
class MCPServerStatus:
    running: bool
    enabled: bool
    pid: Optional[int]
    host: str
    port: int
    transport: str
    started_at: str
    tools_count: int
    pid_file: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MCPServer:
    """Modular JSON-RPC 2.0 MCP Server supporting stdio and local HTTP transports."""

    def __init__(
        self,
        *,
        registry: Optional[MCPToolRegistry] = None,
        config_manager: Optional[ConfigManager] = None,
        state_file: Path = MCP_PID_FILE,
    ) -> None:
        self.config_manager = config_manager or ConfigManager()
        self.registry = registry or MCPToolRegistry(config_manager=self.config_manager)
        self.state_file = state_file

    def handle_jsonrpc(self, request: Any) -> Optional[dict[str, Any]]:
        """Process a single JSON-RPC 2.0 MCP message."""
        if not isinstance(request, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request"},
            }

        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") if isinstance(request.get("params"), dict) else {}

        # JSON-RPC notification (no id) -> no response body
        if method == "notifications/initialized" and req_id is None:
            return None

        if not isinstance(method, str):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32600, "message": "Missing method name"},
            }

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {
                        "tools": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": "lmn-tool-mcp",
                        "version": VERSION,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": self.registry.list_tools()},
            }

        if method == "tools/call":
            tool_name = str(params.get("name") or "").strip()
            tool_args = params.get("arguments")
            if not tool_name:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Missing required parameter 'name'."},
                }
            if self.registry.get_tool(tool_name) is None:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: '{tool_name}'"},
                }
            result = self.registry.call_tool(tool_name, tool_args if isinstance(tool_args, dict) else {})
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        audit_log("mcp_server_stdio", actor="mcp", status="started")
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
            else:
                resp = self.handle_jsonrpc(payload)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()
        return 0

    def create_http_server(self, host: Optional[str] = None, port: Optional[int] = None) -> ThreadingHTTPServer:
        cfg = self.config_manager.load()
        bind_host = host or cfg.mcp_host
        bind_port = cfg.mcp_port if port is None else port
        mcp_owner = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                logger.debug("MCP HTTP: " + format, *args)

            def _send_json(self, code: int, body: dict[str, Any]) -> None:
                encoded = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/health":
                    self._send_json(
                        200,
                        {
                            "status": "ok",
                            "server": "lmn-tool-mcp",
                            "version": VERSION,
                            "tools": len(mcp_owner.registry.list_tools()),
                        },
                    )
                elif self.path == "/tools":
                    self._send_json(200, {"tools": mcp_owner.registry.list_tools()})
                else:
                    self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path not in {"/", "/mcp"}:
                    self._send_json(404, {"error": "Not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send_json(400, {"error": "Invalid Content-Length"})
                    return
                if length <= 0 or length > 1_048_576:
                    self._send_json(413, {"error": "Payload size out of allowed bounds"})
                    return
                raw = self.rfile.read(length)
                try:
                    req_obj = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._send_json(
                        400,
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32700, "message": f"Parse error: {exc}"},
                        },
                    )
                    return
                resp = mcp_owner.handle_jsonrpc(req_obj)
                if resp is None:
                    self.send_response(204)
                    self.end_headers()
                    return
                self._send_json(200, resp)

        return ThreadingHTTPServer((bind_host, bind_port), _Handler)

    def serve_http(self, host: Optional[str] = None, port: Optional[int] = None) -> int:
        httpd = self.create_http_server(host=host, port=port)
        actual_host, actual_port = httpd.server_address[:2]
        self._write_state(
            pid=os.getpid(),
            host=str(actual_host),
            port=int(actual_port),
            transport="http",
        )
        audit_log("mcp_server_http", actor="mcp", status="started", details={"host": actual_host, "port": actual_port})
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
            self._clear_state_if_pid(os.getpid())
        return 0

    def _write_state(self, *, pid: int, host: str, port: int, transport: str) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": pid,
            "host": host,
            "port": port,
            "transport": transport,
            "started_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "version": VERSION,
        }
        self.state_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def _read_state(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _clear_state_if_pid(self, pid: int) -> None:
        state = self._read_state()
        if state.get("pid") == pid:
            self.state_file.unlink(missing_ok=True)

    def get_status(self) -> MCPServerStatus:
        cfg = self.config_manager.load()
        enabled = is_mcp_enabled(self.config_manager)
        state = self._read_state()
        pid = state.get("pid") if isinstance(state.get("pid"), int) else None
        running = bool(pid and _pid_alive(pid))
        if state and not running:
            self.state_file.unlink(missing_ok=True)
            pid = None
        return MCPServerStatus(
            running=running,
            enabled=enabled,
            pid=pid,
            host=str(state.get("host") or cfg.mcp_host),
            port=int(state.get("port") or cfg.mcp_port),
            transport=str(state.get("transport") or "http"),
            started_at=str(state.get("started_at") or ""),
            tools_count=len(self.registry.list_tools()),
            pid_file=str(self.state_file),
        )

    def start_daemon(self, *, host: Optional[str] = None, port: Optional[int] = None) -> MCPServerStatus:
        status = self.get_status()
        if status.running:
            return status
        cfg = self.config_manager.load()
        bind_host = host or cfg.mcp_host
        bind_port = cfg.mcp_port if port is None else port
        repo_root = Path(__file__).resolve().parent.parent.parent
        log_dir = DATA_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        daemon_log = (log_dir / "mcp-daemon.log").open("a", encoding="utf-8")

        cmd = [
            sys.executable,
            "-m",
            "lmn_tool.main",
            "mcp",
            "start",
            "--foreground",
            "--host",
            bind_host,
            "--port",
            str(bind_port),
        ]
        env = dict(os.environ)
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else str(repo_root)

        proc = subprocess.Popen(
            cmd,
            cwd=str(repo_root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=daemon_log,
            stderr=daemon_log,
            start_new_session=True,
        )
        daemon_log.close()
        self._write_state(pid=proc.pid, host=bind_host, port=bind_port, transport="http")
        # Wait briefly to verify child stays alive and state file updates if port=0 was passed
        for _ in range(15):
            if proc.poll() is not None:
                self._clear_state_if_pid(proc.pid)
                raise RuntimeError(f"MCP daemon exited unexpectedly (code={proc.returncode}).")
            cur = self._read_state()
            if cur.get("pid") == proc.pid and (bind_port != 0 or cur.get("port", 0) != 0):
                break
            time.sleep(0.1)
        audit_log("mcp_daemon_start", actor="mcp", status="ok", details={"pid": proc.pid, "host": bind_host, "port": bind_port})
        return self.get_status()

    def stop_daemon(self) -> tuple[bool, str]:
        status = self.get_status()
        if not status.running or not status.pid:
            self.state_file.unlink(missing_ok=True)
            return False, "MCP server is not running."
        pid = status.pid
        try:
            os.kill(pid, signal.SIGTERM)
            for _ in range(25):
                if not _pid_alive(pid):
                    break
                time.sleep(0.1)
            if _pid_alive(pid) and hasattr(signal, "SIGKILL"):
                os.kill(pid, signal.SIGKILL)
        except OSError as exc:
            return False, f"Failed to stop MCP server (PID {pid}): {exc}"
        finally:
            self.state_file.unlink(missing_ok=True)
        audit_log("mcp_daemon_stop", actor="mcp", status="ok", details={"pid": pid})
        return True, f"Stopped MCP server (PID {pid})."
