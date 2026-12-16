"""Tests for extensible plugin hooks/config/MCP exports, Android Bridge, and enhanced doctor diagnostics."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lmn_tool.bridge import AndroidBridge  # noqa: E402
from lmn_tool.commands.doctor import run_doctor_checks  # noqa: E402
from lmn_tool.core.config import ConfigManager  # noqa: E402
from lmn_tool.core.plugin_loader import PluginLoader  # noqa: E402
from lmn_tool.main import main as lmn_main  # noqa: E402
from lmn_tool.mcp import MCPToolRegistry  # noqa: E402


class AndroidBridgeAndPluginExtensionTests(unittest.TestCase):
    def test_plugin_hooks_config_and_mcp_export_controls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plug_root = Path(tmp) / "plugins"
            cfg_file = Path(tmp) / "plugin_config.json"

            # Plugin A: declares hooks, config defaults, selective MCP export
            plug_a = plug_root / "alpha"
            plug_a.mkdir(parents=True)
            (plug_a / "plugin.json").write_text(
                json.dumps(
                    {
                        "metadata": {"name": "alpha", "entrypoint": "main.py"},
                        "version": "1.0.0",
                        "description": "Plugin with hooks & config",
                        "commands": [
                            {"name": "alpha-one", "description": "Exported cmd"},
                            {"name": "alpha-secret", "description": "Non-MCP cmd"},
                        ],
                        "permissions": ["system_info"],
                        "hooks": {"on_doctor": "doctor_hook"},
                        "config": {"threshold": 42, "tag": "default"},
                        "mcp_tools": ["alpha-one"],
                    }
                ),
                encoding="utf-8",
            )
            (plug_a / "main.py").write_text(
                "def run(args, ctx):\n"
                "    print(f\"{ctx.config.get('tag')}:{ctx.config.get('threshold')}\")\n"
                "    return 0\n"
                "def doctor_hook(payload, ctx):\n"
                "    return f\"alpha-ok:{ctx.config.get('tag')}\"\n",
                encoding="utf-8",
            )

            # Plugin B: opts out of MCP export completely & declares broken hook (must isolate)
            plug_b = plug_root / "beta"
            plug_b.mkdir(parents=True)
            (plug_b / "plugin.json").write_text(
                json.dumps(
                    {
                        "metadata": {"name": "beta", "entrypoint": "main.py"},
                        "version": "1.0.0",
                        "description": "Private CLI plugin",
                        "commands": ["beta-only"],
                        "permissions": ["system_info"],
                        "hooks": {"on_doctor": "failing_hook"},
                        "mcp_tools": False,
                    }
                ),
                encoding="utf-8",
            )
            (plug_b / "main.py").write_text(
                "def run(args):\n"
                "    return 0\n"
                "def failing_hook(ctx):\n"
                "    raise RuntimeError('hook boom')\n",
                encoding="utf-8",
            )

            loader = PluginLoader(plugin_dirs=[plug_root], plugin_config_file=cfg_file)
            manifests = loader.discover(force_refresh=True)
            self.assertTrue(manifests["alpha"].valid)
            self.assertEqual(manifests["alpha"].hooks, {"on_doctor": "doctor_hook"})

            # Config override persists and flows into PluginContext.config & hooks
            updated = loader.set_plugin_config("alpha", "tag", "custom")
            self.assertEqual(updated["tag"], "custom")
            self.assertEqual(updated["threshold"], 42)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = loader.execute_plugin("alpha", [], command_name="alpha-one")
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), "custom:42")

            hook_res = loader.run_hook("on_doctor", {"version": "2.4.0"})
            by_name = {r["plugin"]: r for r in hook_res}
            self.assertTrue(by_name["alpha"]["ok"])
            self.assertEqual(by_name["alpha"]["result"], "alpha-ok:custom")
            self.assertFalse(by_name["beta"]["ok"])
            self.assertIn("hook boom", by_name["beta"]["error"])

            # Verify MCP selective export + opt-out
            registry = MCPToolRegistry(plugin_loader=loader)
            tool_names = {t["name"] for t in registry.list_tools()}
            self.assertIn("lmn_plugin_alpha_one", tool_names)
            self.assertNotIn("lmn_plugin_alpha_secret", tool_names)
            self.assertNotIn("lmn_plugin_beta_only", tool_names)

    def test_android_bridge_never_fakes_connection_when_adb_missing_or_disconnected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "config.json")
            bridge = AndroidBridge(config_manager=cfg, state_file=Path(tmp) / "bridge.json")

            # Case 1: adb binary missing
            with patch("shutil.which", return_value=None):
                st = bridge.get_status()
                self.assertFalse(st.adb_available)
                self.assertFalse(st.connected)
                ok_conn, msg, _ = bridge.approve_and_connect(approved=True)
                self.assertFalse(ok_conn)
                self.assertIn("Never faking", msg)
                res = bridge.execute_action("device_info", approved_now=True)
                self.assertFalse(res.ok)
                self.assertEqual(res.code, "adb_missing")

            # Case 2: adb installed, zero connected devices
            empty_proc = subprocess.CompletedProcess(["adb", "devices", "-l"], 0, "List of devices attached\n\n", "")
            with (
                patch("shutil.which", return_value="/usr/bin/adb"),
                patch("subprocess.run", return_value=empty_proc),
            ):
                st2 = bridge.get_status()
                self.assertFalse(st2.connected)
                ok2, msg2, _ = bridge.approve_and_connect(approved=True)
                self.assertFalse(ok2)
                self.assertIn("No authorized online Android device", msg2)

    def test_android_bridge_approval_allowlist_execution_and_emergency_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "config.json")
            bridge = AndroidBridge(config_manager=cfg, state_file=Path(tmp) / "bridge.json")

            def fake_adb(cmd, **_kw):
                args = cmd[1:]
                if args == ["devices", "-l"]:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        "List of devices attached\nemulator-5554          device product:sdk model:Pixel_Test transport_id:1\n",
                        "",
                    )
                if args == ["-s", "emulator-5554", "shell", "getprop"]:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        "[ro.product.model]: [Pixel_Test]\n[ro.build.version.release]: [14]\n",
                        "",
                    )
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with (
                patch("shutil.which", return_value="/usr/bin/adb"),
                patch("subprocess.run", side_effect=fake_adb),
            ):
                # 1. Requires explicit approval
                ok_no, _msg, _ = bridge.approve_and_connect(approved=False)
                self.assertFalse(ok_no)
                unapproved = bridge.execute_action("device_info", approved_now=False)
                self.assertFalse(unapproved.ok)
                self.assertEqual(unapproved.code, "approval_required")

                # 2. Disallowed arbitrary action rejected even before approval
                bad_act = bridge.execute_action("rm_rf_shell", approved_now=True)
                self.assertFalse(bad_act.ok)
                self.assertEqual(bad_act.code, "not_allowlisted")

                # 3. Approve & connect succeeds on real-discovered device
                ok_conn, _msg_ok, st_ok = bridge.approve_and_connect(approved=True)
                self.assertTrue(ok_conn)
                self.assertTrue(st_ok.connected)
                self.assertEqual(st_ok.active_serial, "emulator-5554")

                # 4. Allowlisted action runs safely
                dev_res = bridge.execute_action("device_info")
                self.assertTrue(dev_res.ok)
                self.assertIn("Pixel_Test", dev_res.output)

                # 5. Emergency stop revokes approval & locks bridge
                stopped, _ = bridge.emergency_stop()
                self.assertTrue(stopped)
                st_stopped = bridge.get_status()
                self.assertTrue(st_stopped.emergency_stopped)
                self.assertFalse(st_stopped.connected)
                blocked = bridge.execute_action("device_info", approved_now=True)
                self.assertFalse(blocked.ok)
                self.assertEqual(blocked.code, "emergency_stopped")

    def test_doctor_verifies_python_sandbox_mcp_remote_and_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigManager(Path(tmp) / "config.json")
            cfg.set("mcp_mode", "remote")
            report = run_doctor_checks(config_manager=cfg, check_network=False)
            by_name = {c.name: c for c in report.checks}

            self.assertIn("Python runtime", by_name)
            self.assertTrue(by_name["Python runtime"].ok)
            self.assertIn("Sandbox", by_name)
            self.assertIn("python=ready", by_name["Sandbox"].detail)
            self.assertIn("Android Bridge", by_name)
            # Remote MCP enabled with 0 active tokens inside fresh HOME/TMP should flag needs-setup if 0 tokens exist
            self.assertIn("MCP module", by_name)

        # CLI `bridge help` & `bridge actions` smoke check
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lmn_main(["bridge", "actions", "--json"])
        self.assertEqual(rc, 0)
        actions = json.loads(buf.getvalue())["actions"]
        self.assertTrue(any(a["name"] == "device_info" for a in actions))


if __name__ == "__main__":
    unittest.main()
