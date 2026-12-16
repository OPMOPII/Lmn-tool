"""Tests for remote HTTPS MCP server, Bearer token auth, rate limiting, plugin adapter, and sandbox network isolation."""

from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lmn_tool.core.config import ConfigManager  # noqa: E402
from lmn_tool.core.plugin_loader import PluginLoader  # noqa: E402
from lmn_tool.main import main as lmn_main  # noqa: E402
from lmn_tool.mcp import (  # noqa: E402
    MCPAuthManager,
    MCPServer,
    MCPToolRegistry,
    SlidingWindowRateLimiter,
)
from lmn_tool.sandbox import SandboxRunner  # noqa: E402


class MCPRemoteAndSecurityTests(unittest.TestCase):
    def test_token_lifecycle_hash_storage_rotation_and_revocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            token_file = Path(tmp) / "tokens.json"
            auth = MCPAuthManager(token_file=token_file)

            rec, secret = auth.create_token("chatgpt-app", scopes=["system_info", "read_files"], ttl_days=15)
            self.assertTrue(secret.startswith("lmn_mcp_"))
            self.assertEqual(rec.scopes, ("system_info", "read_files"))

            # Plaintext token must never be stored on disk
            raw_disk = token_file.read_text(encoding="utf-8")
            self.assertNotIn(secret, raw_disk)
            self.assertIn(rec.token_hash, raw_disk)

            verified = auth.verify_bearer(f"Bearer {secret}")
            self.assertIsNotNone(verified)
            self.assertEqual(verified.token_id, rec.token_id)

            # Rotate revokes old token and issues new secret with same scopes
            new_rec, new_secret = auth.rotate_token("chatgpt-app")
            self.assertNotEqual(new_secret, secret)
            self.assertIsNone(auth.verify_bearer(f"Bearer {secret}"))
            self.assertIsNotNone(auth.verify_bearer(f"Bearer {new_secret}"))

            # Revoke new token
            self.assertTrue(auth.revoke_token(new_rec.token_id))
            self.assertIsNone(auth.verify_bearer(f"Bearer {new_secret}"))

    def test_input_validation_permission_enforcement_and_sensitive_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            registry = MCPToolRegistry(config_manager=cfg_mgr)

            # Invalid schema argument rejected
            bad_timeout = registry.call_tool(
                "lmn_sandbox_python",
                {"code": "print(1)", "timeout": 9999},
                granted_scopes=["run_sandbox"],
            )
            self.assertTrue(bad_timeout["isError"])
            self.assertEqual(bad_timeout["structuredContent"]["code"], "validation_error")

            # Missing required scope rejected
            denied = registry.call_tool(
                "lmn_sandbox_python",
                {"code": "print(1)"},
                granted_scopes=["system_info"],
            )
            self.assertTrue(denied["isError"])
            self.assertEqual(denied["structuredContent"]["code"], "permission_denied")

            # Remote sensitive tool requires explicit approval or approve_sensitive scope
            need_approval = registry.call_tool(
                "lmn_sandbox_python",
                {"code": "print('blocked')"},
                granted_scopes=["run_sandbox"],
                remote=True,
                approved=False,
            )
            self.assertTrue(need_approval["isError"])
            self.assertEqual(need_approval["structuredContent"]["code"], "approval_required")

            # Explicit approval succeeds
            approved_res = registry.call_tool(
                "lmn_sandbox_python",
                {"code": "print('approved-ok')"},
                granted_scopes=["run_sandbox"],
                remote=True,
                approved=True,
            )
            self.assertFalse(approved_res["isError"])
            self.assertEqual(approved_res["structuredContent"]["stdout"].strip(), "approved-ok")

    def test_plugin_adapter_exposes_env_report_with_permissions_and_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            registry = MCPToolRegistry(config_manager=cfg_mgr)

            tools = {t["name"]: t for t in registry.list_tools(refresh_plugins=True)}
            self.assertIn("lmn_plugin_env_report", tools)
            self.assertIn("lmn_plugin_hello", tools)
            self.assertIn("outputSchema", tools["lmn_plugin_env_report"])

            # Denied when caller lacks plugin's required `system_info` scope
            denied = registry.call_tool(
                "lmn_plugin_env_report",
                {"json": True},
                granted_scopes=["read_files"],
            )
            self.assertTrue(denied["isError"])
            self.assertEqual(denied["structuredContent"]["code"], "permission_denied")

            # Succeeds with declared scopes (`read_files`, `system_info`)
            ok_res = registry.call_tool(
                "lmn_plugin_env_report",
                {"json": True},
                granted_scopes=["read_files", "system_info"],
            )
            self.assertFalse(ok_res["isError"])
            self.assertEqual(ok_res["structuredContent"]["data"]["plugin"], "env-report")

    def test_sandbox_blocks_network_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            runner = SandboxRunner(config_manager=cfg_mgr, sandbox_log_dir=Path(tmp) / "logs")

            res = runner.run_python(
                "import socket\n"
                "s = socket.socket()\n"
                "print('UNEXPECTED')\n"
            )
            self.assertFalse(res.success)
            self.assertIn("Network access is disabled in Lmn Sandbox", res.stderr)
            self.assertIn("network=blocked", res.logs)

            if shutil.which("node"):
                node_res = runner.run_node("import net from 'node:net'; net.connect(80, 'example.com');")
                self.assertFalse(node_res.success)
                self.assertIn("Network access is disabled in Lmn Sandbox", node_res.stderr)

    def test_remote_mode_security_gates_auth_rate_limit_and_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            auth = MCPAuthManager(token_file=Path(tmp) / "tokens.json")
            limiter = SlidingWindowRateLimiter(max_requests_per_minute=4)
            server = MCPServer(
                config_manager=cfg_mgr,
                auth_manager=auth,
                rate_limiter=limiter,
                state_file=Path(tmp) / "server.json",
            )

            # 1. Refuses remote start with zero tokens
            with self.assertRaises(RuntimeError):
                server.create_http_server(host="127.0.0.1", port=0, mode="remote", behind_proxy=True)

            # 2. Refuses remote start without TLS or --behind-proxy even with token
            _rec, secret = auth.create_token("remote-client", scopes=["system_info", "run_sandbox"])
            with self.assertRaises(RuntimeError):
                server.create_http_server(host="127.0.0.1", port=0, mode="remote", behind_proxy=False)

            # 3. Succeeds in remote --behind-proxy mode with token
            httpd = server.create_http_server(host="127.0.0.1", port=0, mode="remote", behind_proxy=True)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                # Unauthenticated /mcp -> 401
                req_no_auth = urllib.request.Request(
                    f"http://127.0.0.1:{port}/mcp",
                    data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_401:
                    urllib.request.urlopen(req_no_auth, timeout=3)
                self.assertEqual(ctx_401.exception.code, 401)

                # Authenticated initialize -> returns Mcp-Session-Id & negotiated 2025-03-26
                req_init = urllib.request.Request(
                    f"http://127.0.0.1:{port}/mcp",
                    data=json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 2,
                            "method": "initialize",
                            "params": {"protocolVersion": "2025-03-26"},
                        }
                    ).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {secret}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req_init, timeout=3) as resp:
                    session_id = resp.headers.get("Mcp-Session-Id")
                    body = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(session_id)
                    self.assertEqual(body["result"]["protocolVersion"], "2025-03-26")

                # Sensitive remote tool without approval -> tool isError=True (approval_required)
                req_call_blocked = urllib.request.Request(
                    f"http://127.0.0.1:{port}/mcp",
                    data=json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {"name": "lmn_sandbox_python", "arguments": {"code": "print(1)"}},
                        }
                    ).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {secret}",
                        "Mcp-Session-Id": str(session_id),
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req_call_blocked, timeout=3) as resp_blk:
                    blk_json = json.loads(resp_blk.read().decode("utf-8"))
                    self.assertTrue(blk_json["result"]["isError"])
                    self.assertEqual(blk_json["result"]["structuredContent"]["code"], "approval_required")

                # Sensitive remote tool WITH X-Lmn-Approved header -> succeeds
                req_call_ok = urllib.request.Request(
                    f"http://127.0.0.1:{port}/mcp",
                    data=json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 4,
                            "method": "tools/call",
                            "params": {"name": "lmn_sandbox_python", "arguments": {"code": "print('tls-ok')"}},
                        }
                    ).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {secret}",
                        "X-Lmn-Approved": "true",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req_call_ok, timeout=5) as resp_ok:
                    ok_json = json.loads(resp_ok.read().decode("utf-8"))
                    self.assertFalse(ok_json["result"]["isError"])
                    self.assertEqual(ok_json["result"]["structuredContent"]["stdout"].strip(), "tls-ok")

                # 5th request in 1-minute window (limit=4) triggers HTTP 429
                req_429 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/mcp",
                    data=json.dumps({"jsonrpc": "2.0", "id": 5, "method": "ping"}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {secret}",
                    },
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_429:
                    urllib.request.urlopen(req_429, timeout=3)
                self.assertEqual(ctx_429.exception.code, 429)
                self.assertIsNotNone(ctx_429.exception.headers.get("Retry-After"))
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_native_tls_https_mcp_endpoint_when_openssl_available(self) -> None:
        openssl_bin = shutil.which("openssl")
        if not openssl_bin:
            self.skipTest("openssl not installed")

        with tempfile.TemporaryDirectory() as tmp:
            cert_path = Path(tmp) / "cert.pem"
            key_path = Path(tmp) / "key.pem"
            proc = subprocess.run(
                [
                    openssl_bin,
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-keyout",
                    str(key_path),
                    "-out",
                    str(cert_path),
                    "-days",
                    "1",
                    "-nodes",
                    "-subj",
                    "/CN=127.0.0.1",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                self.skipTest(f"openssl cert gen failed: {proc.stderr}")

            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            auth = MCPAuthManager(token_file=Path(tmp) / "tokens.json")
            _rec, secret = auth.create_token("tls-client", scopes=["system_info"])
            server = MCPServer(
                config_manager=cfg_mgr,
                auth_manager=auth,
                state_file=Path(tmp) / "server.json",
            )
            httpd = server.create_http_server(
                host="127.0.0.1",
                port=0,
                mode="remote",
                tls_cert=str(cert_path),
                tls_key=str(key_path),
            )
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                ssl_ctx = ssl.create_default_context(cafile=str(cert_path))
                ssl_ctx.check_hostname = False
                req = urllib.request.Request(
                    f"https://127.0.0.1:{port}/mcp",
                    data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {secret}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, context=ssl_ctx, timeout=3) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    names = [tool["name"] for tool in payload["result"]["tools"]]
                    self.assertIn("lmn_system_info", names)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_cli_mcp_token_subcommand_and_chatgpt_manifest(self) -> None:
        manifest_path = REPO_ROOT / "chatgpt_app" / "manifest.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["mcp"]["transport"], "streamable-http")
        self.assertTrue((REPO_ROOT / "deploy" / "nginx-mcp.conf").is_file())
        self.assertTrue((REPO_ROOT / "deploy" / "cloudflared.yml").is_file())

        with tempfile.TemporaryDirectory() as tmp:
            token_file = Path(tmp) / "tokens.json"
            with patch("lmn_tool.mcp.auth.DEFAULT_TOKEN_FILE", token_file):
                # Also patch instance default inside MCPServer
                with patch("lmn_tool.mcp.server.MCPAuthManager", lambda: MCPAuthManager(token_file=token_file)):
                    import io
                    from contextlib import redirect_stdout

                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = lmn_main(["mcp", "token", "create", "cli-test", "--scopes", "all", "--json"])
                    self.assertEqual(rc, 0)
                    created = json.loads(buf.getvalue())
                    self.assertTrue(created["secret"].startswith("lmn_mcp_"))
                    self.assertIn("system_info", created["token"]["scopes"])
                    self.assertIn("approve_sensitive", created["token"]["scopes"])
                    self.assertGreaterEqual(len(created["token"]["scopes"]), 10)

                    buf_help = io.StringIO()
                    with redirect_stdout(buf_help):
                        rc_help = lmn_main(["mcp", "help"])
                    self.assertEqual(rc_help, 0)
                    self.assertIn("mcp bundle", buf_help.getvalue())

                    bundle_zip = Path(tmp) / "chatgpt-mcp.zip"
                    buf_bundle = io.StringIO()
                    with redirect_stdout(buf_bundle):
                        rc_bundle = lmn_main(
                            ["mcp", "bundle", str(bundle_zip), "--url", "https://mcp.example.com", "--json"]
                        )
                    self.assertEqual(rc_bundle, 0)
                    self.assertTrue(bundle_zip.is_file())

                    import zipfile

                    with zipfile.ZipFile(bundle_zip, "r") as zf:
                        names = set(zf.namelist())
                        self.assertTrue(
                            {
                                ".well-known/ai-plugin.json",
                                "openapi.json",
                                "openapi.yaml",
                                "manifest.json",
                                "mcp-config.json",
                                "README.md",
                            }.issubset(names)
                        )
                        plugin_json = json.loads(zf.read(".well-known/ai-plugin.json").decode("utf-8"))
                        self.assertEqual(plugin_json["api"]["url"], "https://mcp.example.com/openapi.json")
                        self.assertEqual(plugin_json["auth"]["authorization_type"], "bearer")
                        openapi_json = json.loads(zf.read("openapi.json").decode("utf-8"))
                        self.assertEqual(openapi_json["servers"][0]["url"], "https://mcp.example.com")
                        self.assertIn("/mcp", openapi_json["paths"])
                        for entry_name in names:
                            content = zf.read(entry_name).decode("utf-8", errors="ignore")
                            self.assertNotIn(created["secret"], content)

    def test_mcp_daemon_start_and_stop_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            auth = MCPAuthManager(token_file=Path(tmp) / "tokens.json")
            server = MCPServer(
                config_manager=cfg_mgr,
                auth_manager=auth,
                state_file=Path(tmp) / "server.json",
            )
            st = server.start_daemon(host="127.0.0.1", port=18771)
            try:
                self.assertTrue(st.running)
                self.assertEqual(st.port, 18771)
                self.assertTrue(server.get_status().running)
            finally:
                stopped, _msg = server.stop_daemon()
                self.assertTrue(stopped)
                self.assertFalse(server.get_status().running)

    def test_mcp_package_direct_import_no_circular_error(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "from lmn_tool.mcp import MCPServer, MCPAuthManager, build_chatgpt_bundle_bytes; print('OK')",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "OK")


if __name__ == "__main__":
    unittest.main()
