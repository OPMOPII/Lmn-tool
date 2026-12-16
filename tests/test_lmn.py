"""Unit tests for Lmn Tool CLI."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lmn_tool import VERSION  # noqa: E402
from lmn_tool.cli import main  # noqa: E402
from lmn_tool.core import read_embedded_version, version_tuple  # noqa: E402
from lmn_tool.installer import load_packages, resolve_package  # noqa: E402
from lmn_tool.project import scaffold_project  # noqa: E402


class LmnCliTests(unittest.TestCase):
    def _run(self, *argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(list(argv))
        return code, buf.getvalue()

    def test_version_matches_manifest(self) -> None:
        code, out = self._run("version")
        self.assertEqual(code, 0)
        self.assertIn(VERSION, out)
        self.assertIn("Build", out)
        manifest = json.loads((REPO_ROOT / "version.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(
            manifest["sha256"],
            hashlib.sha256((REPO_ROOT / "lmn").read_bytes()).hexdigest(),
        )
        for sub_name, glob_pats in (
            ("lmn_tool", ("*.py",)),
            ("packages", ("*.json",)),
            ("templates", ("*.json",)),
            ("plugins", ("*.py", "*.json")),
        ):
            for glob_pat in glob_pats:
                for item in (REPO_ROOT / sub_name).rglob(glob_pat):
                    if "__pycache__" in item.parts:
                        continue
                    rel = str(item.relative_to(REPO_ROOT)).replace(os.sep, "/")
                    self.assertIn(rel, manifest["files"])
                    self.assertEqual(
                        manifest["files"][rel],
                        hashlib.sha256(item.read_bytes()).hexdigest(),
                    )

    def test_help_and_section_filtering(self) -> None:
        code_all, out_all = self._run("help")
        self.assertEqual(code_all, 0)
        for group in ("Core", "Project", "Install Manager", "GitHub", "Android", "Flutter", "AI", "Package", "System"):
            self.assertIn(group, out_all)

        code_and, out_and = self._run("help", "android")
        self.assertEqual(code_and, 0)
        self.assertIn("assembleDebug", out_and)
        self.assertNotIn("Lmn AI", out_and)

        code_inst, out_inst = self._run("help", "install")
        self.assertEqual(code_inst, 0)
        self.assertIn("Install Manager", out_inst)
        self.assertIn("lmn install --help", out_inst)

    def test_packages_registry_and_install_help(self) -> None:
        pkgs = load_packages()
        self.assertGreaterEqual(len(pkgs), 19)
        for required in ("flutter", "python", "node", "java", "kotlin", "go", "rust", "android-tools", "gradle"):
            self.assertIn(required, pkgs)
            self.assertIn("check", pkgs[required])
            self.assertIn("install", pkgs[required])
        self.assertIsNotNone(resolve_package("gh", pkgs))
        self.assertIsNotNone(resolve_package("adb", pkgs))

        code, out = self._run("install", "--help")
        self.assertEqual(code, 0)
        self.assertIn("Languages:", out)
        self.assertIn("Mobile Development:", out)
        self.assertIn("flutter", out)
        self.assertIn("android-tools", out)

    def test_installed_and_doctor_commands(self) -> None:
        code_inst, out_inst = self._run("installed")
        self.assertEqual(code_inst, 0)
        self.assertIn("Installed Development Environment", out_inst)
        self.assertIn("Python", out_inst)

        code_doc, out_doc = self._run("doctor")
        self.assertEqual(code_doc, 0)
        self.assertIn("Development Tools:", out_doc)
        self.assertIn("Storage:", out_doc)
        self.assertIn("Permissions & Paths:", out_doc)

    def test_install_prompt_flows_and_remove_confirmation(self) -> None:
        # Missing package flow: user selects [i] Information, then [n] No
        answers_missing = iter(["i", "n"])
        with (
            patch("lmn_tool.installer.inspect_package_status", return_value=(False, "", "")),
            patch("builtins.input", side_effect=lambda _p="": next(answers_missing)),
        ):
            code, out = self._run("install", "flutter")
        self.assertEqual(code, 0)
        self.assertIn("Flutter was not found.", out)
        self.assertIn("Required for:", out)
        self.assertIn("Installation cancelled.", out)

        # Installed package with newer update available -> user declines update [n]
        with (
            patch("lmn_tool.installer.inspect_package_status", return_value=(True, "3.20.0", "Flutter 3.20.0")),
            patch("lmn_tool.installer.fetch_latest_version", return_value="3.29.0"),
            patch("builtins.input", return_value="n"),
        ):
            code, out = self._run("install", "flutter")
        self.assertEqual(code, 0)
        self.assertIn("✓ Flutter installed", out)
        self.assertIn("A newer version is available.", out)
        self.assertIn("Keeping current version.", out)

        # Remove command must warn and NOT execute uninstall when user enters 'n'
        with (
            patch("lmn_tool.installer.inspect_package_status", return_value=(True, "3.20.0", "Flutter 3.20.0")),
            patch("builtins.input", return_value="n"),
            patch("lmn_tool.installer._execute_steps") as mock_exec,
        ):
            code, out = self._run("remove", "flutter")
        self.assertEqual(code, 0)
        self.assertIn("Removal cancelled.", out)
        mock_exec.assert_not_called()

    def test_interactive_new_wizard_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Type=2 (Website), Lang=2 (React), pkg, readme=y, git=n, src=y, runnable=y
            answers = iter(["2", "2", "my-web-app", "y", "n", "y", "y"])
            with patch("builtins.input", side_effect=lambda _p="": next(answers)):
                code, out = self._run("new", "my", "web", "app", "--path", tmp)
            self.assertEqual(code, 0)
            self.assertIn("Created Website (React) project", out)
            proj = Path(tmp) / "my-web-app"
            self.assertTrue((proj / "README.md").is_file())
            self.assertTrue((proj / "package.json").is_file())
            self.assertTrue((proj / "src" / "main.jsx").is_file())

    def test_new_flutter_checks_install_manager_and_scaffolds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Type=1 (Android), Lang=3 (Flutter), Install now?=n, pkg=demo_app, readme=y, git=n, src=n, runnable=y
            answers = iter(["1", "3", "n", "demo_app", "y", "n", "n", "y"])
            with (
                patch("lmn_tool.installer.inspect_package_status", return_value=(False, "", "")),
                patch("builtins.input", side_effect=lambda _p="": next(answers)),
            ):
                code, out = self._run("new", "DemoApp", "--path", tmp)
            self.assertEqual(code, 0)
            self.assertIn("Checking Flutter...", out)
            self.assertIn("Created Android (Flutter) project", out)
            proj = Path(tmp) / "DemoApp"
            self.assertTrue((proj / "pubspec.yaml").is_file())
            self.assertTrue((proj / "lib" / "main.dart").is_file())

    def test_android_scaffold_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = scaffold_project(
                name="DroidApp",
                root=Path(tmp),
                project_type="Android",
                language="Compose",
                package_name="com.lmn.droidapp",
                with_readme=True,
                with_git=False,
                with_src=True,
                runnable=True,
            )
            self.assertTrue((target / "app" / "build.gradle.kts").is_file())
            self.assertTrue(
                (target / "app" / "src" / "main" / "java" / "com" / "lmn" / "droidapp" / "MainActivity.kt").is_file()
            )

    def test_legacy_commands_work(self) -> None:
        code_rand, out_rand = self._run("random", "5", "5")
        self.assertEqual(code_rand, 0)
        self.assertEqual(out_rand.strip(), "5")

        code_date, out_date = self._run("date", "--utc")
        self.assertEqual(code_date, 0)
        self.assertIn("UTC", out_date)

        code_hash, out_hash = self._run("hash", str(REPO_ROOT / "version.json"))
        self.assertEqual(code_hash, 0)
        self.assertIn("SHA256", out_hash)

    def test_update_helpers(self) -> None:
        self.assertEqual(version_tuple("2.3.0"), (2, 3, 0))
        self.assertEqual(read_embedded_version('VERSION = "2.3.0"\n'), "2.3.0")
        with self.assertRaises(ValueError):
            read_embedded_version("print('no version')")

    def test_v1_updater_compatibility(self) -> None:
        source = (REPO_ROOT / "lmn").read_text(encoding="utf-8")
        compile(source, "lmn", "exec")
        self.assertEqual(read_embedded_version(source), VERSION)
        self.assertIn('APP_NAME = "Lmn Tool"', source)
        self.assertIn("def main(", source)

    def test_v22_install_info_status_and_all_update(self) -> None:
        code_info, out_info = self._run("install", "info", "flutter")
        self.assertEqual(code_info, 0)
        self.assertIn("Flutter (flutter)", out_info)
        self.assertIn("Size", out_info)
        self.assertIn("Requirements", out_info)

        code_status, out_status = self._run("status")
        self.assertEqual(code_status, 0)
        self.assertIn(VERSION, out_status)
        self.assertIn("Tools", out_status)
        self.assertIn("Storage", out_status)

        fake_manifest = json.dumps({"version": "9.9.9", "script": "lmn", "sha256": "0" * 64}).encode("utf-8")
        with (
            patch("lmn_tool.core.fetch_update_bytes", return_value=fake_manifest),
            patch("lmn_tool.core.fetch_latest_version", return_value=None),
            patch("builtins.input", return_value="n"),
        ):
            code_all, out_all = self._run("all", "update")
        self.assertEqual(code_all, 0)
        self.assertIn("Update cancelled", out_all)

    def test_v22_templates_project_doctor_and_workspaces(self) -> None:
        code_tpl, out_tpl = self._run("template", "list")
        self.assertEqual(code_tpl, 0)
        self.assertIn("android-compose", out_tpl)
        self.assertIn("flutter-app", out_tpl)
        self.assertIn("python-cli", out_tpl)
        self.assertIn("react-website", out_tpl)

        with tempfile.TemporaryDirectory() as tmp:
            code_new, out_new = self._run("new", "CliDemo", "--template", "python-cli", "--path", tmp)
            self.assertEqual(code_new, 0)
            self.assertIn("Created CLI Tool (Python) project", out_new)
            proj_dir = Path(tmp) / "CliDemo"
            self.assertTrue((proj_dir / "src" / "main.py").is_file())

            code_pdoc, out_pdoc = self._run("project", "doctor", str(proj_dir))
            self.assertEqual(code_pdoc, 0)
            self.assertIn("Project Doctor: CliDemo", out_pdoc)
            self.assertIn("Python", out_pdoc)

        code_ws, out_ws = self._run("workspace", "list")
        self.assertEqual(code_ws, 0)
        self.assertIn("mobile-dev", out_ws)
        self.assertIn("web-dev", out_ws)

        with tempfile.TemporaryDirectory() as tmp_ws:
            ws_dir = Path(tmp_ws) / "workspaces"
            hist_file = Path(tmp_ws) / "history.json"
            with (
                patch("lmn_tool.workspace.WORKSPACES_DIR", ws_dir),
                patch("lmn_tool.history.HISTORY_FILE", hist_file),
                patch("builtins.input", return_value="n"),
            ):
                code_cr, out_cr = self._run("workspace", "create", "python-dev")
                self.assertEqual(code_cr, 0)
                self.assertTrue((ws_dir / "python-dev.json").is_file())
                code_chk, out_chk = self._run("workspace", "check", "python-dev")
                self.assertIn(code_chk, (0, 1))
                self.assertIn("Workspace Check: python-dev", out_chk)

    def test_v22_find_security_plugins_history_and_maintenance(self) -> None:
        code_find, out_find = self._run("find", "flutter")
        self.assertEqual(code_find, 0)
        self.assertIn("Installable Packages:", out_find)
        self.assertIn("flutter", out_find)

        code_plg, out_plg = self._run("plugin", "list")
        self.assertEqual(code_plg, 0)
        self.assertIn("hello", out_plg)
        code_run, out_run = self._run("plugin", "run", "hello", "Termux")
        self.assertEqual(code_run, 0)
        self.assertIn("Hello, Termux!", out_run)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret_file = root / "config.py"
            fake_key = "AIzaSyD" + "123456789012345678901234567890"
            secret_file.write_text(f'API_KEY = "{fake_key}"\n', encoding="utf-8")
            (root / ".env").write_text("SECRET=demo\n", encoding="utf-8")
            code_sec, out_sec = self._run("security", "scan", str(root))
            self.assertEqual(code_sec, 1)
            self.assertIn("HIGH", out_sec)
            self.assertNotIn(fake_key, out_sec)  # masked
            self.assertIn(".env", out_sec)

            hist_file = root / "history.json"
            created_dir = root / "TempProj"
            created_dir.mkdir()
            with patch("lmn_tool.history.HISTORY_FILE", hist_file):
                from lmn_tool.history import record_event

                record_event(
                    "project_create",
                    "TempProj",
                    undo_data={"type": "remove_dir", "path": str(created_dir)},
                )
                code_hist, out_hist = self._run("history")
                self.assertEqual(code_hist, 0)
                self.assertIn("TempProj", out_hist)

                code_undo, out_undo = self._run("history", "undo", "-y")
                self.assertEqual(code_undo, 0)
                self.assertFalse(created_dir.exists())
                self.assertIn("Undone:", out_undo)

    def test_v22_backup_auto_restore_and_clean_smart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            projects_dir = root / "Projects"
            backups_dir = root / "LmnBackups"
            config_dir = root / "config"
            data_dir = root / "data"
            cache_dir = root / "cache"
            for d in (projects_dir, backups_dir, config_dir, data_dir, cache_dir):
                d.mkdir(parents=True)
            (projects_dir / "Demo").mkdir()
            (projects_dir / "Demo" / "app.py").write_text("print('hi')\n", encoding="utf-8")
            (cache_dir / "tmp.bin").write_bytes(b"12345")

            with (
                patch("lmn_tool.ops.get_projects_root", return_value=projects_dir),
                patch("lmn_tool.ops.BACKUPS_DIR", backups_dir),
                patch("lmn_tool.ops.CONFIG_DIR", config_dir),
                patch("lmn_tool.ops.DATA_DIR", data_dir),
                patch("lmn_tool.ops.CACHE_DIR", cache_dir),
                patch("lmn_tool.history.HISTORY_FILE", data_dir / "history.json"),
            ):
                code_ba, out_ba = self._run("backup", "auto")
                self.assertEqual(code_ba, 0)
                self.assertIn("Auto backup created:", out_ba)
                zips = list(backups_dir.glob("lmn_auto_*.zip"))
                self.assertEqual(len(zips), 1)

                (projects_dir / "Demo" / "app.py").unlink()
                code_rs, out_rs = self._run("backup", "restore", str(zips[0]), "-y")
                self.assertEqual(code_rs, 0)
                self.assertIn("Restored", out_rs)
                self.assertTrue((projects_dir / "Demo" / "app.py").is_file())

                code_cs, out_cs = self._run("clean", "smart", "-y")
                self.assertEqual(code_cs, 0)
                self.assertIn("Smart clean removed", out_cs)
                self.assertFalse(cache_dir.exists())

    def test_mobile_terminal_layout(self) -> None:
        with patch.dict(os.environ, {"COLUMNS": "40"}):
            code_h, out_h = self._run("help")
            code_i, out_i = self._run("install", "--help")
        self.assertEqual(code_h, 0)
        self.assertEqual(code_i, 0)
        # Ensure no mixed RTL Arabic text that breaks/reverses in Termux
        self.assertIsNone(re.search(r"[\u0600-\u06FF]", out_h + out_i))
        for line in out_h.splitlines() + out_i.splitlines():
            self.assertLessEqual(len(line), 44, f"Line too wide for Termux mobile: {line!r}")

    def test_v22_expansion_analyze_detect_fix_deploy_export_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "PySample"
            proj.mkdir()
            (proj / "requirements.txt").write_text("", encoding="utf-8")
            (proj / "main.py").write_text("print('hello lmn')\n", encoding="utf-8")

            # analyze & detect
            code_an, out_an = self._run("analyze", str(proj))
            self.assertEqual(code_an, 0)
            self.assertIn("Python Application", out_an)

            code_det, out_det = self._run("detect", str(proj))
            self.assertEqual(code_det, 0)
            self.assertIn("Python Application", out_det)

            # fix smart auto-fix with -y creates .gitignore and README.md
            code_fix, out_fix = self._run("fix", str(proj), "-y")
            self.assertEqual(code_fix, 0)
            self.assertIn("Auto-fix complete", out_fix)
            self.assertTrue((proj / ".gitignore").is_file())
            self.assertTrue((proj / "README.md").is_file())

            # deploy Python project produces release ZIP in dist/
            code_dep, out_dep = self._run("deploy", str(proj), "-y")
            self.assertEqual(code_dep, 0)
            self.assertIn("Release package ready:", out_dep)
            self.assertTrue((proj / "dist" / "PySample-release.zip").is_file())

            # lmn fix <error text> preserves AI fix fallback compatibility
            with patch("lmn_tool.ai._call_gemini", return_value="Mock AI fix suggestion") as mock_ai:
                code_ai_fix, out_ai_fix = self._run("fix", "ImportError: no module named xyz")
            self.assertEqual(code_ai_fix, 0)
            self.assertIn("Mock AI fix suggestion", out_ai_fix)
            mock_ai.assert_called_once()

            # upgrade check (read-only)
            fake_manifest = json.dumps({"version": VERSION, "script": "lmn", "sha256": "0" * 64}).encode("utf-8")
            with (
                patch("lmn_tool.env_transfer.fetch_update_bytes", return_value=fake_manifest),
                patch("lmn_tool.env_transfer.fetch_latest_version", return_value=None),
            ):
                code_upg, out_upg = self._run("upgrade", "check")
            self.assertEqual(code_upg, 0)
            self.assertIn("Lmn Upgrade Check", out_upg)
            self.assertIn("Updates Found:", out_upg)

            # profile list & mobile check
            code_pl, out_pl = self._run("profile", "list")
            self.assertEqual(code_pl, 0)
            self.assertIn("mobile", out_pl)
            with (
                patch("lmn_tool.env_transfer.inspect_package_status", return_value=(False, "", "")),
                patch("builtins.input", return_value="n"),
            ):
                code_pm, out_pm = self._run("profile", "mobile")
            self.assertEqual(code_pm, 0)
            self.assertIn("Mobile & Android Developer", out_pm)

            # export & import roundtrip
            config_dir = root / "config"
            data_dir = root / "data"
            backups_dir = root / "backups"
            config_dir.mkdir()
            (config_dir / "config.json").write_text('{"ai_model": "gemini-test"}\n', encoding="utf-8")
            export_zip = backups_dir / "env_snapshot.zip"
            with (
                patch("lmn_tool.env_transfer.BACKUPS_DIR", backups_dir),
                patch("lmn_tool.env_transfer.CONFIG_DIR", config_dir),
                patch("lmn_tool.env_transfer.CONFIG_FILE", config_dir / "config.json"),
                patch("lmn_tool.env_transfer.DATA_DIR", data_dir),
                patch("lmn_tool.history.HISTORY_FILE", data_dir / "history.json"),
            ):
                code_exp, out_exp = self._run("export", str(export_zip))
                self.assertEqual(code_exp, 0)
                self.assertTrue(export_zip.is_file())
                self.assertIn("Exported environment snapshot", out_exp)

                (config_dir / "config.json").unlink()
                code_imp, out_imp = self._run("import", str(export_zip), "-y")
                self.assertEqual(code_imp, 0)
                self.assertIn("Imported", out_imp)
                self.assertTrue((config_dir / "config.json").is_file())

            # find shows sizes & status shows Issues
            code_find, out_find = self._run("find", "version.json")
            self.assertEqual(code_find, 0)
            self.assertIn("version.json", out_find)
            self.assertRegex(out_find, r"\(\d+\.\d+ [KMGT]?B\)")

            code_st, out_st = self._run("status")
            self.assertEqual(code_st, 0)
            self.assertIn("Issues", out_st)

    def test_self_test_passes(self) -> None:
        code, out = self._run("self-test")
        self.assertEqual(code, 0)
        self.assertIn("0 failed", out)


if __name__ == "__main__":
    unittest.main()
