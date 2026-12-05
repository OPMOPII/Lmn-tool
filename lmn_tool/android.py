"""Android development helpers (build, apk, sign, gradle, adb)."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from lmn_tool.utils import error, human_bytes, ok, passthrough, title, warn


def _gradle_executable() -> list[str] | None:
    gradlew = Path.cwd() / "gradlew"
    if gradlew.is_file():
        return [str(gradlew)]
    if shutil.which("gradle"):
        return ["gradle"]
    return None


def cmd_gradle(args: argparse.Namespace) -> int:
    exe = _gradle_executable()
    if not exe:
        error("Neither ./gradlew nor system gradle was found.")
        return 127
    gradle_args = getattr(args, "gradle_args", None) or ["tasks"]
    return passthrough([*exe, *gradle_args])


def cmd_build(args: argparse.Namespace) -> int:
    exe = _gradle_executable()
    if not exe:
        error("Android Gradle build requires ./gradlew in the project root or gradle installed.")
        return 127
    task = getattr(args, "task", None) or "assembleDebug"
    title(f"Android build ({task})")
    return passthrough([*exe, task])


def cmd_apk(args: argparse.Namespace) -> int:
    root = Path(getattr(args, "path", None) or ".").expanduser().resolve()
    title(f"Scanning APKs in {root}")
    if not root.exists():
        error(f"Path does not exist: {root}")
        return 2
    apks = sorted(root.rglob("*.apk"))
    if not apks:
        warn("No .apk files found. Build one first with: lmn android build")
        return 0
    for apk in apks:
        print(f"  {human_bytes(apk.stat().st_size):>10}  {apk}")
    return 0


def cmd_sign(args: argparse.Namespace) -> int:
    apk_path = Path(args.apk).expanduser().resolve()
    if not apk_path.is_file():
        error(f"APK file not found: {apk_path}")
        return 2
    keystore = getattr(args, "keystore", None)
    if shutil.which("apksigner"):
        cmd = ["apksigner", "sign"]
        if keystore:
            cmd.extend(["--ks", keystore])
        cmd.append(str(apk_path))
        return passthrough(cmd)
    if shutil.which("jarsigner") and keystore:
        alias = getattr(args, "alias", None) or "androiddebugkey"
        return passthrough(["jarsigner", "-keystore", keystore, str(apk_path), alias])
    error("Signing tool missing. Install apksigner (Android build-tools) or provide --keystore for jarsigner.")
    return 127


def cmd_adb(args: argparse.Namespace) -> int:
    if not shutil.which("adb"):
        error("adb is not installed. In Termux, install android-tools: pkg install android-tools")
        return 127
    adb_args = getattr(args, "adb_args", None) or ["devices"]
    rc = passthrough(["adb", *adb_args])
    if rc == 0 and adb_args == ["devices"]:
        ok("ADB check complete.")
    return rc
