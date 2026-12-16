"""Independent Model Context Protocol (MCP) server over stdio, local HTTP, and remote HTTPS."""

from __future__ import annotations

import datetime as _dt
import json
import os
import signal
import ssl
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable, Optional, TextIO

from lmn_tool import VERSION
from lmn_tool.core.config import ConfigManager
from lmn_tool.core.logger import audit_log, get_logger
from lmn_tool.mcp.auth import MCPAuthManager, MCPTokenRecord, SlidingWindowRateLimiter
from lmn_tool.mcp.tools import MCPToolRegistry
from lmn_tool.utils import DATA_DIR

MCP_STATE_DIR = DATA_DIR / "mcp"
MCP_PID_FILE = MCP_STATE_DIR / "server.json"
MCP_PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
logger = get_logger("lmn_tool.mcp")


class _ReusableMCPHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def is_mcp_enabled(config_manager: Optional[ConfigManager] = None) -> bool:
    env_override = os.environ.get("LMN_MCP_ENABLED")
    if env_override is not None and env_override.strip() != "":
        return env_override.strip().lower() not in {"0", "false", "no", "off"}
    mgr = config_manager or ConfigManager()
    return mgr.load().mcp_enabled


def is_loopback_host(host: str) -> bool:
    return host.strip().lower() in LOOPBACK_HOSTS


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
    mode: str = "local"
    tls: bool = False
    behind_proxy: bool = False
    auth_required: bool = False
    active_tokens: int = 0
    endpoint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MCPServer:
    """Modular JSON-RPC 2.0 & Streamable HTTP MCP Server supporting local and remote TLS modes."""

    def __init__(
        self,
        *,
        registry: Optional[MCPToolRegistry] = None,
        config_manager: Optional[ConfigManager] = None,
        auth_manager: Optional[MCPAuthManager] = None,
        rate_limiter: Optional[SlidingWindowRateLimiter] = None,
        state_file: Optional[Path] = None,
    ) -> None:
        self.config_manager = config_manager or ConfigManager()
        self.registry = registry or MCPToolRegistry(config_manager=self.config_manager)
        self.auth_manager = auth_manager or MCPAuthManager()
        cfg = self.config_manager.load()
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter(
            max_requests_per_minute=cfg.mcp_rate_limit_rpm
        )
        env_state = os.environ.get("LMN_MCP_STATE_FILE", "").strip()
        self.state_file = state_file if state_file is not None else (Path(env_state) if env_state else MCP_PID_FILE)
        self._sessions: dict[str, dict[str, Any]] = {}
        self._sessions_lock = threading.Lock()
        self._daemon_proc: Optional[subprocess.Popen[bytes]] = None

    def resolve_security_settings(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        mode: Optional[str] = None,
        require_auth: Optional[bool] = None,
        behind_proxy: Optional[bool] = None,
        tls_cert: Optional[str] = None,
        tls_key: Optional[str] = None,
    ) -> dict[str, Any]:
        cfg = self.config_manager.load()
        bind_host = (host or cfg.mcp_host).strip() or "127.0.0.1"
        bind_port = cfg.mcp_port if port is None else int(port)
        requested_mode = (mode or cfg.mcp_mode or "local").strip().lower()
        if requested_mode not in {"local", "remote"}:
            raise ValueError(f"Unsupported MCP mode '{requested_mode}'. Use 'local' or 'remote'.")

        non_loopback = not is_loopback_host(bind_host)
        effective_mode = "remote" if (requested_mode == "remote" or non_loopback) else "local"
        effective_proxy = cfg.mcp_behind_proxy if behind_proxy is None else bool(behind_proxy)
        cert_path = (tls_cert if tls_cert is not None else cfg.mcp_tls_cert).strip()
        key_path = (tls_key if tls_key is not None else cfg.mcp_tls_key).strip()
        has_tls = bool(cert_path or key_path)
        effective_auth = bool(
            effective_mode == "remote"
            or (cfg.mcp_require_auth if require_auth is None else require_auth)
        )
        return {
            "host": bind_host,
            "port": bind_port,
            "mode": effective_mode,
            "non_loopback": non_loopback,
            "auth_required": effective_auth,
            "behind_proxy": effective_proxy,
            "tls_cert": cert_path,
            "tls_key": key_path,
            "tls": bool(cert_path and key_path),
            "partial_tls": has_tls and not (cert_path and key_path),
            "cors_origins": list(cfg.mcp_cors_origins),
        }

    def validate_server_security(self, settings: dict[str, Any]) -> None:
        if settings["partial_tls"]:
            raise RuntimeError("Both --tls-cert and --tls-key are required when enabling TLS.")

        if settings["tls"]:
            if not Path(settings["tls_cert"]).expanduser().is_file():
                raise RuntimeError(f"TLS certificate file not found: {settings['tls_cert']}")
            if not Path(settings["tls_key"]).expanduser().is_file():
                raise RuntimeError(f"TLS private key file not found: {settings['tls_key']}")

        if settings["mode"] == "remote":
            if not settings["auth_required"]:
                raise RuntimeError("Remote MCP mode cannot disable Bearer token authentication.")
            if self.auth_manager.active_token_count() == 0:
                raise RuntimeError(
                    "Remote MCP mode requires at least one active token. "
                    "Create one via: lmn mcp token create chatgpt"
                )
            if not settings["tls"] and not settings["behind_proxy"]:
                raise RuntimeError(
                    "Remote MCP mode requires TLS (--tls-cert & --tls-key) "
                    "or an HTTPS reverse proxy (--behind-proxy)."
                )

    def _create_session(self, actor: str, remote: bool) -> str:
        session_id = uuid.uuid4().hex
        with self._sessions_lock:
            if len(self._sessions) > 512:
                # Bound in-memory session table
                oldest_key = next(iter(self._sessions))
                self._sessions.pop(oldest_key, None)
            self._sessions[session_id] = {
                "actor": actor,
                "remote": remote,
                "created_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            }
        return session_id

    def _terminate_session(self, session_id: str) -> bool:
        with self._sessions_lock:
            return self._sessions.pop(session_id, None) is not None

    def handle_jsonrpc(
        self,
        request: Any,
        *,
        granted_scopes: Optional[Iterable[str]] = None,
        approved: bool = False,
        actor: str = "mcp",
        remote: bool = False,
    ) -> Optional[dict[str, Any]]:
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

        # JSON-RPC notifications (no id) -> no response body
        if isinstance(method, str) and method.startswith("notifications/") and req_id is None:
            return None

        if not isinstance(method, str):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32600, "message": "Missing method name"},
            }

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or "").strip()
            negotiated = (
                client_proto
                if client_proto in SUPPORTED_PROTOCOL_VERSIONS
                else MCP_PROTOCOL_VERSION
            )
            audit_log("mcp_initialize", actor=actor, status="ok", details={"remote": remote, "protocol": negotiated})
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": True},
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
                "result": {"tools": self.registry.list_tools(refresh_plugins=True)},
            }

        if method == "tools/call":
            tool_name = str(params.get("name") or "").strip()
            tool_args = params.get("arguments")
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            meta_approved = bool(meta.get("approved", False))
            if not tool_name:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Missing required parameter 'name'."},
                }
            if self.registry.get_tool(tool_name) is None:
                self.registry.sync_plugins(force_refresh=True)
            if self.registry.get_tool(tool_name) is None:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": f"Unknown tool: '{tool_name}'"},
                }
            if tool_args is not None and not isinstance(tool_args, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32602, "message": "Parameter 'arguments' must be an object."},
                }
            result = self.registry.call_tool(
                tool_name,
                tool_args if isinstance(tool_args, dict) else {},
                granted_scopes=granted_scopes,
                approved=bool(approved or meta_approved),
                actor=actor,
                remote=remote,
            )
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None) -> int:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        audit_log("mcp_server_stdio", actor="mcp:stdio", status="started")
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
                resp = self.handle_jsonrpc(payload, actor="mcp:stdio", remote=False)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()
        return 0

    def create_http_server(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        *,
        mode: Optional[str] = None,
        require_auth: Optional[bool] = None,
        behind_proxy: Optional[bool] = None,
        tls_cert: Optional[str] = None,
        tls_key: Optional[str] = None,
    ) -> ThreadingHTTPServer:
        settings = self.resolve_security_settings(
            host=host,
            port=port,
            mode=mode,
            require_auth=require_auth,
            behind_proxy=behind_proxy,
            tls_cert=tls_cert,
            tls_key=tls_key,
        )
        self.validate_server_security(settings)
        bind_host = settings["host"]
        bind_port = settings["port"]
        is_remote = settings["mode"] == "remote"
        auth_required = bool(settings["auth_required"])
        trust_proxy = bool(settings["behind_proxy"])
        cors_allowlist = set(settings["cors_origins"])
        mcp_owner = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                logger.debug("MCP HTTP: " + format, *args)

            def _client_ip(self) -> str:
                if trust_proxy:
                    fwd = self.headers.get("X-Forwarded-For", "").strip()
                    if fwd:
                        return fwd.split(",")[0].strip() or self.client_address[0]
                return str(self.client_address[0])

            def _apply_security_headers(self) -> None:
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Cache-Control", "no-store")
                origin = self.headers.get("Origin", "").strip()
                if origin and origin in cors_allowlist:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Mcp-Session-Id, X-Lmn-Approved")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
                    self.send_header("Vary", "Origin")

            def _send_json(
                self,
                code: int,
                body: Any,
                extra_headers: Optional[dict[str, str]] = None,
            ) -> None:
                encoded = json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self._apply_security_headers()
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(encoded)

            def _authenticate(self) -> tuple[bool, Optional[MCPTokenRecord], str]:
                client_ip = self._client_ip()
                if not auth_required:
                    # Optional auth in local mode: if Bearer header was supplied, verify it; otherwise anonymous local
                    auth_header = self.headers.get("Authorization")
                    if auth_header:
                        rec = mcp_owner.auth_manager.verify_bearer(auth_header)
                        if rec is None:
                            audit_log("mcp_auth_failed", actor=client_ip, status="denied", details={"path": self.path})
                            self._send_json(
                                401,
                                {"error": "Invalid or expired Bearer token."},
                                {"WWW-Authenticate": 'Bearer realm="lmn-tool-mcp"'},
                            )
                            return False, None, client_ip
                        return True, rec, f"token:{rec.name}"
                    return True, None, f"local:{client_ip}"

                auth_header = self.headers.get("Authorization")
                rec = mcp_owner.auth_manager.verify_bearer(auth_header)
                if rec is None:
                    audit_log("mcp_auth_failed", actor=client_ip, status="denied", details={"path": self.path, "remote": is_remote})
                    self._send_json(
                        401,
                        {"error": "Authentication required. Provide Authorization: Bearer <token>."},
                        {"WWW-Authenticate": 'Bearer realm="lmn-tool-mcp"'},
                    )
                    return False, None, client_ip
                audit_log("mcp_auth_ok", actor=f"token:{rec.name}", status="ok", details={"ip": client_ip, "path": self.path})
                return True, rec, f"token:{rec.name}"

            def _check_rate_limit(self) -> bool:
                client_ip = self._client_ip()
                allowed, _remaining, retry_after = mcp_owner.rate_limiter.check(client_ip)
                if not allowed:
                    audit_log("mcp_rate_limited", actor=client_ip, status="denied", details={"path": self.path})
                    self._send_json(
                        429,
                        {"error": "Rate limit exceeded. Try again later."},
                        {"Retry-After": str(retry_after)},
                    )
                    return False
                return True

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self._apply_security_headers()
                self.end_headers()

            def do_DELETE(self) -> None:  # noqa: N802
                if self.path not in {"/", "/mcp"}:
                    self._send_json(404, {"error": "Not found"})
                    return
                if not self._check_rate_limit():
                    return
                ok_auth, _rec, actor = self._authenticate()
                if not ok_auth:
                    return
                session_id = self.headers.get("Mcp-Session-Id", "").strip()
                terminated = mcp_owner._terminate_session(session_id) if session_id else False
                audit_log("mcp_session_delete", actor=actor, status="ok", details={"terminated": terminated})
                self._send_json(200, {"terminated": terminated})

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/health":
                    self._send_json(
                        200,
                        {
                            "status": "ok",
                            "server": "lmn-tool-mcp",
                            "version": VERSION,
                            "mode": settings["mode"],
                            "tls": settings["tls"],
                            "auth_required": auth_required,
                            "tools": len(mcp_owner.registry.list_tools()),
                        },
                    )
                    return

                if not self._check_rate_limit():
                    return
                ok_auth, _rec, _actor = self._authenticate()
                if not ok_auth:
                    return

                if self.path == "/tools":
                    self._send_json(200, {"tools": mcp_owner.registry.list_tools(refresh_plugins=True)})
                    return

                if self.path in {"/", "/mcp"}:
                    accept = self.headers.get("Accept", "")
                    if "text/event-stream" in accept:
                        session_id = self.headers.get("Mcp-Session-Id", "").strip() or uuid.uuid4().hex
                        body = f"event: endpoint\ndata: /mcp?sessionId={session_id}\n\n".encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Mcp-Session-Id", session_id)
                        self._apply_security_headers()
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self._send_json(
                        200,
                        {
                            "server": "lmn-tool-mcp",
                            "version": VERSION,
                            "protocolVersion": MCP_PROTOCOL_VERSION,
                            "transport": "streamable-http",
                            "endpoint": "/mcp",
                            "tools": len(mcp_owner.registry.list_tools()),
                        },
                    )
                    return

                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                if self.path not in {"/", "/mcp"}:
                    self._send_json(404, {"error": "Not found"})
                    return
                if not self._check_rate_limit():
                    return
                ok_auth, token_rec, actor = self._authenticate()
                if not ok_auth:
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

                granted_scopes = token_rec.expanded_scopes() if token_rec else None
                header_approved = self.headers.get("X-Lmn-Approved", "").strip().lower() in {"1", "true", "yes"}
                extra_headers: dict[str, str] = {}
                existing_sid = self.headers.get("Mcp-Session-Id", "").strip()
                if existing_sid:
                    extra_headers["Mcp-Session-Id"] = existing_sid

                if isinstance(req_obj, list):
                    responses = []
                    for item in req_obj:
                        if isinstance(item, dict) and item.get("method") == "initialize" and "Mcp-Session-Id" not in extra_headers:
                            extra_headers["Mcp-Session-Id"] = mcp_owner._create_session(actor, is_remote)
                        r = mcp_owner.handle_jsonrpc(
                            item,
                            granted_scopes=granted_scopes,
                            approved=header_approved,
                            actor=actor,
                            remote=is_remote,
                        )
                        if r is not None:
                            responses.append(r)
                    if not responses:
                        self.send_response(202)
                        self._apply_security_headers()
                        for k, v in extra_headers.items():
                            self.send_header(k, v)
                        self.end_headers()
                        return
                    self._send_json(200, responses, extra_headers)
                    return

                if isinstance(req_obj, dict) and req_obj.get("method") == "initialize":
                    extra_headers["Mcp-Session-Id"] = mcp_owner._create_session(actor, is_remote)

                resp = mcp_owner.handle_jsonrpc(
                    req_obj,
                    granted_scopes=granted_scopes,
                    approved=header_approved,
                    actor=actor,
                    remote=is_remote,
                )
                if resp is None:
                    self.send_response(202)
                    self._apply_security_headers()
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    return
                self._send_json(200, resp, extra_headers)

        httpd = _ReusableMCPHTTPServer((bind_host, bind_port), _Handler)
        if settings["tls"]:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(
                certfile=str(Path(settings["tls_cert"]).expanduser()),
                keyfile=str(Path(settings["tls_key"]).expanduser()),
            )
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        return httpd

    def serve_http(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        *,
        mode: Optional[str] = None,
        require_auth: Optional[bool] = None,
        behind_proxy: Optional[bool] = None,
        tls_cert: Optional[str] = None,
        tls_key: Optional[str] = None,
    ) -> int:
        settings = self.resolve_security_settings(
            host=host,
            port=port,
            mode=mode,
            require_auth=require_auth,
            behind_proxy=behind_proxy,
            tls_cert=tls_cert,
            tls_key=tls_key,
        )
        httpd = self.create_http_server(
            host=settings["host"],
            port=settings["port"],
            mode=settings["mode"],
            require_auth=settings["auth_required"],
            behind_proxy=settings["behind_proxy"],
            tls_cert=settings["tls_cert"],
            tls_key=settings["tls_key"],
        )
        actual_host, actual_port = httpd.server_address[:2]
        transport = "https" if settings["tls"] else "http"
        self._write_state(
            pid=os.getpid(),
            host=str(actual_host),
            port=int(actual_port),
            transport=transport,
            mode=settings["mode"],
            tls=settings["tls"],
            behind_proxy=settings["behind_proxy"],
            auth_required=settings["auth_required"],
        )
        audit_log(
            "mcp_server_http",
            actor="mcp",
            status="started",
            details={
                "host": actual_host,
                "port": actual_port,
                "mode": settings["mode"],
                "tls": settings["tls"],
                "auth_required": settings["auth_required"],
                "behind_proxy": settings["behind_proxy"],
            },
        )
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
            self._clear_state_if_pid(os.getpid())
        return 0

    def _write_state(
        self,
        *,
        pid: int,
        host: str,
        port: int,
        transport: str,
        mode: str = "local",
        tls: bool = False,
        behind_proxy: bool = False,
        auth_required: bool = False,
        starting: bool = False,
    ) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        scheme = "https" if tls else "http"
        payload = {
            "pid": pid,
            "host": host,
            "port": port,
            "transport": transport,
            "mode": mode,
            "tls": tls,
            "behind_proxy": behind_proxy,
            "auth_required": auth_required,
            "starting": starting,
            "endpoint": f"{scheme}://{host}:{port}/mcp",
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
            state = {}
            pid = None
        host = str(state.get("host") or cfg.mcp_host)
        port = int(state.get("port") or cfg.mcp_port)
        tls = bool(state.get("tls", bool(cfg.mcp_tls_cert and cfg.mcp_tls_key)))
        mode = str(state.get("mode") or cfg.mcp_mode)
        behind_proxy = bool(state.get("behind_proxy", cfg.mcp_behind_proxy))
        auth_required = bool(state.get("auth_required", mode == "remote" or cfg.mcp_require_auth))
        scheme = "https" if tls else "http"
        endpoint = str(state.get("endpoint") or f"{scheme}://{host}:{port}/mcp")
        return MCPServerStatus(
            running=running,
            enabled=enabled,
            pid=pid,
            host=host,
            port=port,
            transport=str(state.get("transport") or scheme),
            started_at=str(state.get("started_at") or ""),
            tools_count=len(self.registry.list_tools()),
            pid_file=str(self.state_file),
            mode=mode,
            tls=tls,
            behind_proxy=behind_proxy,
            auth_required=auth_required,
            active_tokens=self.auth_manager.active_token_count(),
            endpoint=endpoint,
        )

    def start_daemon(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        mode: Optional[str] = None,
        require_auth: Optional[bool] = None,
        behind_proxy: Optional[bool] = None,
        tls_cert: Optional[str] = None,
        tls_key: Optional[str] = None,
    ) -> MCPServerStatus:
        status = self.get_status()
        if status.running:
            return status

        settings = self.resolve_security_settings(
            host=host,
            port=port,
            mode=mode,
            require_auth=require_auth,
            behind_proxy=behind_proxy,
            tls_cert=tls_cert,
            tls_key=tls_key,
        )
        self.validate_server_security(settings)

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
            settings["host"],
            "--port",
            str(settings["port"]),
            "--mode",
            settings["mode"],
        ]
        if settings["auth_required"]:
            cmd.append("--require-auth")
        if settings["behind_proxy"]:
            cmd.append("--behind-proxy")
        if settings["tls_cert"] and settings["tls_key"]:
            cmd.extend(["--tls-cert", settings["tls_cert"], "--tls-key", settings["tls_key"]])

        env = dict(os.environ)
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else str(repo_root)
        env["LMN_MCP_STATE_FILE"] = str(self.state_file)

        proc = subprocess.Popen(
            cmd,
            cwd=str(repo_root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=daemon_log,
            stderr=daemon_log,
            start_new_session=True,
        )
        self._daemon_proc = proc
        daemon_log.close()
        self._write_state(
            pid=proc.pid,
            host=settings["host"],
            port=settings["port"],
            transport="https" if settings["tls"] else "http",
            mode=settings["mode"],
            tls=settings["tls"],
            behind_proxy=settings["behind_proxy"],
            auth_required=settings["auth_required"],
            starting=True,
        )
        log_path = log_dir / "mcp-daemon.log"
        for _ in range(40):
            if proc.poll() is not None:
                self._clear_state_if_pid(proc.pid)
                tail = ""
                if log_path.is_file():
                    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    if lines:
                        tail = f" ({lines[-1]})"
                raise RuntimeError(f"MCP daemon exited unexpectedly (code={proc.returncode}){tail}")
            cur = self._read_state()
            if cur.get("pid") == proc.pid and not cur.get("starting", False):
                break
            time.sleep(0.1)
        audit_log(
            "mcp_daemon_start",
            actor="mcp",
            status="ok",
            details={
                "pid": proc.pid,
                "host": settings["host"],
                "port": settings["port"],
                "mode": settings["mode"],
                "tls": settings["tls"],
            },
        )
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
                if self._daemon_proc is not None and self._daemon_proc.pid == pid:
                    if self._daemon_proc.poll() is not None:
                        break
                elif not _pid_alive(pid):
                    break
                time.sleep(0.1)
            if _pid_alive(pid) and hasattr(signal, "SIGKILL"):
                os.kill(pid, signal.SIGKILL)
            if self._daemon_proc is not None and self._daemon_proc.pid == pid:
                try:
                    self._daemon_proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    self._daemon_proc.kill()
                    self._daemon_proc.wait(timeout=1.0)
                self._daemon_proc = None
        except OSError as exc:
            return False, f"Failed to stop MCP server (PID {pid}): {exc}"
        finally:
            self.state_file.unlink(missing_ok=True)
        audit_log("mcp_daemon_stop", actor="mcp", status="ok", details={"pid": pid})
        return True, f"Stopped MCP server (PID {pid})."
