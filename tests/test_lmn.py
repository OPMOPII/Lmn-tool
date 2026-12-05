"""Unit tests for Lmn Tool CLI."""

from __future__ import annotations

import hashlib
import io
import json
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

    def test_help_and_section_filtering(self) -> None:
        code_all, out_all = self._run("help")
        self.assertEqual(code_all, 0)
        for group in ("Core", "Project", "GitHub", "Android", "AI", "Package", "System"):
            self.assertIn(group, out_all)

        code_and, out_and = self._run("help", "android")
        self.assertEqual(code_and, 0)
        self.assertIn("assembleDebug", out_and)
        self.assertNotIn("Lmn AI", out_and)

    def test_interactive_new_wizard_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Simulate answers: Type=2 (Website), Lang=2 (React), pkg, readme=y, git=n, src=y, runnable=y
            answers = iter(["2", "2", "my-web-app", "y", "n", "y", "y"])
            with patch("builtins.input", side_effect=lambda _p="": next(answers)):
                code, out = self._run("new", "my", "web", "app", "--path", tmp)
            self.assertEqual(code, 0)
            self.assertIn("Created Website (React) project", out)
            proj = Path(tmp) / "my-web-app"
            self.assertTrue((proj / "README.md").is_file())
            self.assertTrue((proj / "package.json").is_file())
            self.assertTrue((proj / "src" / "main.jsx").is_file())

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
        self.assertEqual(version_tuple("2.0.0"), (2, 0, 0))
        self.assertEqual(read_embedded_version('VERSION = "2.0.0"\n'), "2.0.0")
        with self.assertRaises(ValueError):
            read_embedded_version("print('no version')")

    def test_v1_updater_compatibility(self) -> None:
        source = (REPO_ROOT / "lmn").read_text(encoding="utf-8")
        compile(source, "lmn", "exec")
        self.assertEqual(read_embedded_version(source), VERSION)
        self.assertIn('APP_NAME = "Lmn Tool"', source)
        self.assertIn("def main(", source)

    def test_mobile_terminal_layout(self) -> None:
        import os
        import re

        with patch.dict(os.environ, {"COLUMNS": "40"}):
            code, out = self._run("help")
        self.assertEqual(code, 0)
        # Ensure no mixed RTL Arabic text that breaks/reverses in Termux
        self.assertIsNone(re.search(r"[\u0600-\u06FF]", out))
        for line in out.splitlines():
            self.assertLessEqual(len(line), 44, f"Line too wide for Termux mobile: {line!r}")

    def test_self_test_passes(self) -> None:
        code, out = self._run("self-test")
        self.assertEqual(code, 0)
        self.assertIn("0 failed", out)


if __name__ == "__main__":
    unittest.main()
