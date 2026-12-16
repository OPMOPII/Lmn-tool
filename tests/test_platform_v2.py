"""Comprehensive unit & integration tests for Lmn Tool v2 extensible AI platform."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lmn_tool.core.command_loader import CommandRegistry  # noqa: E402
from lmn_tool.core.config import ConfigManager  # noqa: E402
from lmn_tool.core.logger import audit_log, read_audit_logs, redact_secrets  # noqa: E402
from lmn_tool.core.plugin_loader import PluginLoader  # noqa: E402
from lmn_tool.core.security import SecurityPolicy  # noqa: E402
from lmn_tool.main import main as di_main  # noqa: E402
from lmn_tool.mcp import MCPServer, MCPToolRegistry  # noqa: E402
from lmn_tool.sandbox import SandboxRunner  # noqa: E402


class PlatformV2Tests(unittest.TestCase):
    def _run(self, *argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = di_main(list(argv))
        return code, buf.getvalue()

    def test_folder_plugin_auto_discovery_and_cli_registration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plug_root = Path(tmp) / "plugins"
            sample = plug_root / "custom_ping"
            sample.mkdir(parents=True)
            (sample / "plugin.json").write_text(
                json.dumps(
                    {
                        "metadata": {"name": "custom-ping", "author": "Tester", "entrypoint": "main.py"},
                        "version": "1.2.0",
                        "description": "Auto-discovered test plugin",
                        "commands": [{"name": "ping-dev", "description": "Ping developer", "handler": "run"}],
                        "permissions": ["system_info"],
                    }
                ),
                encoding="utf-8",
            )
            (sample / "main.py").write_text(
                "def run(args, ctx):\n"
                "    print(f'PONG:{ctx.plugin_name}:{\",\".join(args)}')\n"
                "    return 0\n",
                encoding="utf-8",
            )

            loader = PluginLoader(plugin_dirs=[plug_root])
            discovered = loader.discover(force_refresh=True)
            self.assertIn("custom-ping", discovered)
            manifest = discovered["custom-ping"]
            self.assertTrue(manifest.valid)
            self.assertEqual(manifest.version, "1.2.0")
            self.assertEqual(manifest.permissions, ["system_info"])
            self.assertEqual([c.name for c in manifest.commands], ["ping-dev"])

            registry = CommandRegistry(plugin_loader=loader)
            cmd_map = registry.discover_plugins(force_refresh=True)
            self.assertIn("ping-dev", cmd_map)

            from lmn_tool.core.cli import main as cli_main

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["ping-dev", "alice"], plugin_loader=loader, command_registry=registry)
            self.assertEqual(rc, 0)
            self.assertIn("PONG:custom-ping:alice", buf.getvalue())

    def test_plugin_security_validation_blocks_undeclared_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plug_root = Path(tmp) / "plugins"
            unsafe = plug_root / "unsafe_exec"
            unsafe.mkdir(parents=True)
            (unsafe / "plugin.json").write_text(
                json.dumps(
                    {
                        "metadata": {"name": "unsafe-exec"},
                        "version": "0.1.0",
                        "description": "Should fail AST check",
                        "commands": ["unsafe-exec"],
                        "permissions": ["read_files"],
                    }
                ),
                encoding="utf-8",
            )
            (unsafe / "main.py").write_text(
                "import subprocess\n"
                "def run(args):\n"
                "    subprocess.run(['echo', 'hi'])\n"
                "    return 0\n",
                encoding="utf-8",
            )
            loader = PluginLoader(plugin_dirs=[plug_root])
            manifests = loader.discover(force_refresh=True)
            self.assertFalse(manifests["unsafe-exec"].valid)
            with self.assertRaises(PermissionError):
                loader.execute_plugin("unsafe-exec", [])

    def test_security_policy_command_allowlist_and_secret_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            policy = SecurityPolicy(config_manager=cfg_mgr)

            self.assertTrue(policy.validate_command(["python3", "--version"]).allowed)
            self.assertFalse(policy.validate_command("ls && rm -rf /").allowed)
            self.assertFalse(policy.validate_command(["rm", "-rf", "/tmp/x"]).allowed)

            cfg_mgr.set("allowed_dangerous_commands", "chmod")
            self.assertTrue(policy.validate_command(["chmod", "+x", "lmn"]).allowed)

            sample_secret = "AIzaSyD" + "123456789012345678901234567890"
            self.assertNotIn(sample_secret, redact_secrets(f"token={sample_secret}"))

    def test_sandbox_python_and_node_isolation_timeout_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            runner = SandboxRunner(sandbox_log_dir=log_dir)

            with patch.dict(os.environ, {"GEMINI_API_KEY": "secret-should-not-leak"}):
                res = runner.run_python(
                    "import os, sys\n"
                    "print('KEY=' + os.environ.get('GEMINI_API_KEY', 'MISSING'))\n"
                    "print('WARN', file=sys.stderr)\n"
                )
            self.assertTrue(res.success)
            self.assertEqual(res.exit_code, 0)
            self.assertIn("KEY=MISSING", res.stdout)
            self.assertIn("WARN", res.stderr)
            self.assertTrue((log_dir / "sandbox.jsonl").is_file())

            # Timeout test
            res_timeout = runner.run_python("import time\ntime.sleep(5)\n", timeout=1)
            self.assertFalse(res_timeout.success)
            self.assertTrue(res_timeout.timed_out)
            self.assertEqual(res_timeout.exit_code, 124)

            # CLI integration
            rc, out = self._run("sandbox", "python", "-c", "print(6 * 7)", "--json")
            self.assertEqual(rc, 0)
            parsed = json.loads(out)
            self.assertTrue(parsed["success"])
            self.assertEqual(parsed["stdout"].strip(), "42")

            if shutil.which("node"):
                rc_node, out_node = self._run("sandbox", "node", "-c", "console.log(21 * 2)", "--json")
                self.assertEqual(rc_node, 0)
                self.assertEqual(json.loads(out_node)["stdout"].strip(), "42")

    def test_mcp_server_protocol_tools_and_disable_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_mgr = ConfigManager(Path(tmp) / "config.json")
            registry = MCPToolRegistry(config_manager=cfg_mgr)
            server = MCPServer(
                registry=registry,
                config_manager=cfg_mgr,
                state_file=Path(tmp) / "mcp_server.json",
            )

            init_resp = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            self.assertIsNotNone(init_resp)
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "lmn-tool-mcp")

            tools_resp = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            names = [t["name"] for t in tools_resp["result"]["tools"]]
            self.assertIn("lmn_sandbox_python", names)
            self.assertIn("lmn_doctor", names)
            self.assertIn("lmn_analyze_project", names)

            call_resp = server.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "lmn_sandbox_python", "arguments": {"code": "print('mcp-ok')"}},
                }
            )
            self.assertFalse(call_resp["result"]["isError"])
            self.assertEqual(call_resp["result"]["structuredContent"]["stdout"].strip(), "mcp-ok")

            # Live HTTP server check
            httpd = server.create_http_server(host="127.0.0.1", port=0)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as resp:
                    health = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(health["status"], "ok")
            finally:
                httpd.shutdown()
                httpd.server_close()

            # Disabling MCP cleanly blocks `lmn mcp start`
            with patch.dict(os.environ, {"LMN_MCP_ENABLED": "0"}):
                rc_dis, _ = self._run("mcp", "start")
                self.assertEqual(rc_dis, 1)

            rc_tools, out_tools = self._run("mcp", "tools", "--json")
            self.assertEqual(rc_tools, 0)
            self.assertIn("lmn_sandbox_python", out_tools)

    def test_doctor_detailed_json_and_plugin_update(self) -> None:
        rc, out = self._run("doctor", "--json", "--offline")
        self.assertEqual(rc, 0)
        report = json.loads(out)
        categories = {c["category"] for c in report["checks"]}
        self.assertTrue({"tools", "android", "env", "storage", "permissions", "internet", "platform"}.issubset(categories))

        # Built-in folder plugin execution via CLI
        rc_plug, out_plug = self._run("env-report", "--json")
        self.assertEqual(rc_plug, 0)
        self.assertEqual(json.loads(out_plug)["plugin"], "env-report")

        # Update plugins dry check against mocked manifest
        fake_manifest = json.dumps(
            {
                "version": "9.9.9",
                "script": "lmn",
                "sha256": "0" * 64,
                "files": {"plugins/hello.py": "f" * 64},
            }
        ).encode("utf-8")
        with patch("lmn_tool.core.fetch_update_bytes", return_value=fake_manifest):
            rc_up, out_up = self._run("update", "plugins", "--check")
        self.assertEqual(rc_up, 0)
        self.assertIn("Plugin files with updates", out_up)

    def test_audit_logger_writes_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            with patch.dict(os.environ, {"LMN_LOG_DIR": str(log_dir)}):
                audit_log("test_event", actor="unit_test", status="ok", details={"secret": "AIzaSyD" + "1" * 35})
                entries = read_audit_logs(limit=10)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["event"], "test_event")
            self.assertNotIn("AIzaSyD", entries[0]["details"]["secret"])

    def test_core_update_replaces_files_cleans_stale_modules_and_updates_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "share"
            bin_copy = Path(tmp) / "bin" / "lmn"
            backups_dir = Path(tmp) / "backups"
            (root / "lmn_tool").mkdir(parents=True)
            bin_copy.parent.mkdir(parents=True)

            old_lmn = b'#!/usr/bin/env python3\nAPP_NAME = "Lmn Tool"\nVERSION = "2.2.0"\n'
            (root / "lmn").write_bytes(old_lmn)
            bin_copy.write_bytes(old_lmn)
            # Legacy files that must be pruned on update
            (root / "lmn_tool" / "core.py").write_text("# stale\n", encoding="utf-8")
            (root / "lmn_tool" / "utils.py").write_text("# stale\n", encoding="utf-8")
            (root / "lmn_tool" / "__init__.py").write_text('VERSION = "2.2.0"\n', encoding="utf-8")

            new_lmn = b'#!/usr/bin/env python3\nAPP_NAME = "Lmn Tool"\nVERSION = "2.5.0"\ndef main():\n    return 0\n'
            new_init = b'VERSION = "2.5.0"\n'
            new_cli = b"def ok():\n    return 0\n"
            new_upd = b"def cmd_update(args):\n    return 0\n"
            remote_files = {
                "lmn": new_lmn,
                "lmn_tool/__init__.py": new_init,
                "lmn_tool/core/cli.py": new_cli,
                "lmn_tool/commands/update/__init__.py": new_upd,
            }
            manifest = {
                "version": "2.5.0",
                "script": "lmn",
                "sha256": hashlib.sha256(new_lmn).hexdigest(),
                "files": {k: hashlib.sha256(v).hexdigest() for k, v in remote_files.items()},
            }
            remote_files["version.json"] = json.dumps(manifest).encode("utf-8")

            with (
                patch("lmn_tool.core.fetch_update_bytes", side_effect=lambda rel, **_kw: remote_files[rel]),
                patch("lmn_tool.commands.update._resolve_install_locations", return_value=(root, bin_copy)),
                patch("lmn_tool.commands.update.BACKUPS_DIR", backups_dir),
                patch("lmn_tool.commands.update.record_event"),
            ):
                rc, out = self._run("update")

            self.assertEqual(rc, 0, out)
            self.assertIn("Updated successfully", out)
            self.assertEqual((root / "lmn").read_bytes(), new_lmn)
            self.assertEqual(bin_copy.read_bytes(), new_lmn)
            self.assertEqual((root / "lmn_tool" / "core" / "cli.py").read_bytes(), new_cli)
            self.assertFalse((root / "lmn_tool" / "core.py").exists())
            self.assertFalse((root / "lmn_tool" / "utils.py").exists())
            self.assertTrue(any(backups_dir.glob("lmn_v*.zip")))

    def test_incomplete_manifest_does_not_wipe_submodules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "share"
            bin_copy = Path(tmp) / "bin" / "lmn"
            backups_dir = Path(tmp) / "backups"
            (root / "lmn_tool" / "core").mkdir(parents=True)
            bin_copy.parent.mkdir(parents=True)

            old_lmn = b'#!/usr/bin/env python3\nAPP_NAME = "Lmn Tool"\nVERSION = "2.2.0"\n'
            (root / "lmn").write_bytes(old_lmn)
            bin_copy.write_bytes(old_lmn)
            (root / "lmn_tool" / "__init__.py").write_text('VERSION = "2.2.0"\n', encoding="utf-8")
            (root / "lmn_tool" / "core" / "cli.py").write_text("# keep me\n", encoding="utf-8")

            new_lmn = b'#!/usr/bin/env python3\nAPP_NAME = "Lmn Tool"\nVERSION = "2.5.0"\ndef main():\n    return 0\n'
            new_init = b'VERSION = "2.5.0"\n'
            remote_files = {
                "lmn": new_lmn,
                "lmn_tool/__init__.py": new_init,
            }
            manifest = {
                "version": "2.5.0",
                "script": "lmn",
                "sha256": hashlib.sha256(new_lmn).hexdigest(),
                "files": {k: hashlib.sha256(v).hexdigest() for k, v in remote_files.items()},
            }
            remote_files["version.json"] = json.dumps(manifest).encode("utf-8")

            with (
                patch("lmn_tool.core.fetch_update_bytes", side_effect=lambda rel, **_kw: remote_files[rel]),
                patch("lmn_tool.commands.update._resolve_install_locations", return_value=(root, bin_copy)),
                patch("lmn_tool.commands.update.BACKUPS_DIR", backups_dir),
                patch("lmn_tool.commands.update.record_event"),
            ):
                rc, out = self._run("update")

            self.assertEqual(rc, 0, out)
            self.assertTrue((root / "lmn_tool" / "core" / "cli.py").is_file())


if __name__ == "__main__":
    unittest.main()
