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
        manifest = json.loads((REPO_ROOT / "version.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(
            manifest["sha256"],
            hashlib.sha256((REPO_ROOT / "lmn").read_bytes()).hexdigest(),
        )
        for pkg_file in (REPO_ROOT / "packages").glob("*.json"):
            rel = f"packages/{pkg_file.name}"
            self.assertIn(rel, manifest["files"])
            self.assertEqual(
                manifest["files"][rel],
                hashlib.sha256(pkg_file.read_bytes()).hexdigest(),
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
        self.assertEqual(version_tuple("2.1.0"), (2, 1, 0))
        self.assertEqual(read_embedded_version('VERSION = "2.1.0"\n'), "2.1.0")
        with self.assertRaises(ValueError):
            read_embedded_version("print('no version')")

    def test_v1_updater_compatibility(self) -> None:
        source = (REPO_ROOT / "lmn").read_text(encoding="utf-8")
        compile(source, "lmn", "exec")
        self.assertEqual(read_embedded_version(source), VERSION)
        self.assertIn('APP_NAME = "Lmn Tool"', source)
        self.assertIn("def main(", source)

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

    def test_self_test_passes(self) -> None:
        code, out = self._run("self-test")
        self.assertEqual(code, 0)
        self.assertIn("0 failed", out)


if __name__ == "__main__":
    unittest.main()
