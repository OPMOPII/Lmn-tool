"""Core commands: help, version, update, doctor, config, self-test."""

from __future__ import annotations

import argparse
import ast
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import platform
from lmn_tool import (
    APP_NAME,
    MAX_UPDATE_FILE_SIZE,
    UPDATE_BRANCH,
    UPDATE_REPO,
    UPDATE_TIMEOUT,
    VERSION,
)
from lmn_tool.history import record_event
from lmn_tool.installer import (
    _execute_steps,
    _steps_for_action,
    compare_versions,
    fetch_latest_version,
    inspect_package_status,
    load_packages,
)
from lmn_tool.utils import (
    BACKUPS_DIR,
    CACHE_DIR,
    CONFIG_DIR,
    CONFIG_FILE,
    DEFAULT_CONFIG,
    NOTES_FILE,
    error,
    get_projects_root,
    get_terminal_width,
    human_bytes,
    is_termux,
    load_config,
    ok,
    paint,
    prompt_yes_no,
    save_config,
    show_banner,
    title,
    warn,
)

HELP_SECTIONS: dict[str, dict[str, object]] = {
    "core": {
        "label": "Core",
        "commands": [
            ("help [section]", "Show grouped commands or a specific section"),
            ("version", "Show Lmn Tool version and build info"),
            ("status [--check]", "Show environment status summary"),
            ("update [--check]", "Check and install full updates from GitHub"),
            ("all update [-y]", "Update Lmn Tool and all installed dev tools"),
            ("doctor", "Full check: tools, storage & permissions"),
            ("config [show|get|set|reset]", "Inspect or update Lmn Tool configuration"),
            ("history [undo]", "Show action history or undo the last change"),
            ("self-test", "Run built-in verification & smoke tests"),
        ],
    },
    "project": {
        "label": "Project",
        "commands": [
            ("new [name] [--template T]", "Smart interactive project & template wizard"),
            ("template list", "List reusable project templates"),
            ("project doctor [target]", "Inspect project dependencies, Git & files"),
            ("open <name>", "Show project path or open in $EDITOR"),
            ("list [path]", "List projects in ~/Projects (alias: projects)"),
            ("rename <old> <new>", "Rename a project folder"),
            ("delete <name> [-y]", "Delete a project folder safely"),
            ("search <query>", "Search projects by name"),
        ],
    },
    "workspace": {
        "label": "Workspace",
        "commands": [
            ("workspace list", "List workspace presets & saved stacks"),
            ("workspace create <name>", "Create a developer stack preset"),
            ("workspace check [name]", "Check readiness of workspace tools"),
        ],
    },
    "install": {
        "label": "Install Manager",
        "commands": [
            ("install <package>", "Check, install, or update a dev tool"),
            ("install info <package>", "Show size, requirements & version info"),
            ("install --help", "List all available languages, SDKs & tools"),
            ("installed", "Show installed vs missing dev tools"),
            ("remove <package>", "Remove a tool with confirmation prompt"),
        ],
    },
    "github": {
        "label": "GitHub",
        "commands": [
            ("clone <repo> [dest]", "Clone URL or owner/repo shorthand"),
            ("github status", "Show concise Git status & branch summary"),
            ("pull [remote] [branch]", "Pull latest commits"),
            ("push [remote] [branch]", "Push commits to remote"),
            ("sync", "Fetch --all --prune and pull --rebase"),
            ("release <tag>", "Create Git tag / GitHub release (via gh)"),
        ],
    },
    "android": {
        "label": "Android",
        "commands": [
            ("build [task]", "Build Android project (./gradlew assembleDebug)"),
            ("apk [path]", "Locate built APK files and show sizes"),
            ("sign <apk>", "Sign APK with apksigner or jarsigner"),
            ("gradle <args...>", "Run ./gradlew or system gradle"),
            ("adb <args...>", "Run adb (default: adb devices)"),
        ],
    },
    "flutter": {
        "label": "Flutter",
        "commands": [
            ("flutter doctor", "Check Flutter SDK and connected targets"),
            ("flutter devices", "List available devices and emulators"),
            ("flutter build [target]", "Build Flutter app (default: apk)"),
            ("flutter run", "Run Flutter app on connected target"),
            ("flutter clean", "Clean Flutter build artifacts"),
        ],
    },
    "web": {
        "label": "Web Development",
        "commands": [
            ("web serve [dir] [-p port]", "Serve static HTML/JS or dist/ locally"),
            ("web dev", "Run package.json dev script"),
            ("web build", "Run package.json production build"),
        ],
    },
    "ai": {
        "label": "AI Assistant",
        "commands": [
            ("ask <prompt...>", "Ask a coding or Termux question"),
            ("explain <file|text>", "Explain code or a command"),
            ("review <file>", "Review a file for bugs and improvements"),
            ("fix <file|error>", "Suggest fixes for code or an error"),
            ("commit [--apply]", "Generate commit message from staged git diff"),
        ],
    },
    "plugin": {
        "label": "Plugins",
        "commands": [
            ("plugin list", "List built-in and user plugins"),
            ("plugin install <src>", "Install plugin from name, .py, or HTTPS"),
            ("plugin run <name> [args]", "Execute an installed plugin"),
            ("plugin remove <name>", "Remove a user plugin with confirmation"),
        ],
    },
    "security": {
        "label": "Security",
        "commands": [
            ("security scan [path]", "Scan project for exposed secrets & risks"),
        ],
    },
    "package": {
        "label": "Package Manager",
        "commands": [
            ("pkg install <pkgs...>", "Install OS packages via pkg/apt/pip/npm"),
            ("pkg uninstall <pkgs...>", "Remove OS packages"),
            ("pkg update", "Update OS package manager indexes"),
            ("pkg search <query>", "Search OS packages"),
            ("pkg list", "List OS-installed packages"),
        ],
    },
    "system": {
        "label": "System",
        "commands": [
            ("info", "Show platform, Python, Termux, and home info"),
            ("cpu", "Show CPU architecture, cores, and model"),
            ("ram", "Show memory usage (alias: memory)"),
            ("storage [path]", "Show disk usage"),
            ("battery", "Show battery percentage & status"),
            ("network", "Show local IP, DNS, and GitHub HTTPS check"),
        ],
    },
    "utils": {
        "label": "Utilities (v1.x compatible)",
        "commands": [
            ("find <name>", "Search projects, repos, APKs, files & tools"),
            ("notes [add|list|search|clear]", "Manage local quick notes"),
            ("backup <path>", "Create timestamped ZIP backup in ~/LmnBackups"),
            ("backup auto | restore [zip]", "Auto backup environment or restore archive"),
            ("clean [-y]", "Clean Lmn Tool cache"),
            ("clean smart [-y]", "Scan & clean cache, build dirs & old zips"),
            ("tree [path] [--depth N]", "Display directory tree"),
            ("size <path>", "Measure file or folder size"),
            ("hash <path>", "Compute SHA-256 checksum"),
            ("timer <seconds>", "Terminal countdown timer"),
            ("random [min] [max]", "Generate random integer"),
            ("date [--utc]", "Show local or UTC date/time"),
        ],
    },
}

SECTION_ALIASES = {
    "core": "core",
    "basics": "core",
    "project": "project",
    "projects": "project",
    "template": "project",
    "templates": "project",
    "workspace": "workspace",
    "workspaces": "workspace",
    "install": "install",
    "installer": "install",
    "github": "github",
    "git": "github",
    "android": "android",
    "flutter": "flutter",
    "web": "web",
    "ai": "ai",
    "development": "development",
    "dev": "development",
    "plugin": "plugin",
    "plugins": "plugin",
    "security": "security",
    "sec": "security",
    "package": "package",
    "packages": "package",
    "pkg": "package",
    "system": "system",
    "sys": "system",
    "utils": "utils",
    "util": "utils",
}

DOCTOR_PRIMARY_PACKAGES = [
    "python",
    "git",
    "java",
    "kotlin",
    "flutter",
    "gradle",
    "node",
    "npm",
    "android-tools",
]


def _print_help_items(commands: list[tuple[str, str]], cols: int) -> None:
    if cols < 72:
        wrap_width = max(24, cols - 4)
        for usage, desc in commands:
            print(f"  {paint(usage, '32;1')}")
            print(
                textwrap.fill(
                    desc,
                    width=wrap_width,
                    initial_indent="    ",
                    subsequent_indent="    ",
                )
            )
    else:
        col_width = 28
        desc_width = max(28, cols - col_width - 4)
        for usage, desc in commands:
            wrapped = textwrap.wrap(desc, width=desc_width) or [""]
            print(f"  {paint(usage.ljust(col_width), '32;1')} {wrapped[0]}")
            for extra in wrapped[1:]:
                print(f"  {' ' * col_width} {extra}")


def print_help(section: Optional[str] = None) -> int:
    cols = get_terminal_width()
    if section:
        key = SECTION_ALIASES.get(section.lower())
        if key == "development":
            title("Development (android, flutter, web, ai)")
            for dev_key in ("android", "flutter", "web", "ai"):
                info = HELP_SECTIONS[dev_key]
                title(f"{info['label']}  [{dev_key}]")
                _print_help_items(info["commands"], cols)  # type: ignore[arg-type]
            print(f"\nTip: Run {paint('lmn help', '36')} to view all groups.")
            return 0
        if not key or key not in HELP_SECTIONS:
            error(f"Unknown help section: '{section}'.")
            print("Available sections: " + ", ".join([*HELP_SECTIONS.keys(), "development"]))
            return 2
        info = HELP_SECTIONS[key]
        title(str(info["label"]))
        _print_help_items(info["commands"], cols)  # type: ignore[arg-type]
        if key == "install":
            print(f"\nTip: Run {paint('lmn install --help', '36')} to see all 19 managed packages.")
        else:
            print(f"\nTip: Run {paint('lmn help', '36')} to view all groups.")
        return 0

    show_banner()
    if cols < 64:
        print("\nUsage: lmn <cmd>  |  lmn <group> <cmd>")
        print("Filter: lmn help <section>")
        print(
            textwrap.fill(
                "Sections: " + ", ".join([*HELP_SECTIONS.keys(), "development"]),
                width=max(24, cols - 1),
                subsequent_indent="  ",
            )
        )
    else:
        print("\nUsage: lmn <command> [options]  |  lmn <group> <command> [options]")
        print("Filter: lmn help <core|project|install|development|github|android|flutter|web|ai|system|utils>")

    for key, info in HELP_SECTIONS.items():
        title(f"{info['label']}  [{key}]")
        _print_help_items(info["commands"], cols)  # type: ignore[arg-type]

    print("\nExamples:")
    print("  lmn install flutter")
    print("  lmn installed")
    print("  lmn new my app")
    print("  lmn help install")
    print("  lmn doctor")
    return 0


def cmd_help(args: argparse.Namespace) -> int:
    section = getattr(args, "section", None)
    return print_help(section)


def cmd_version(_args: argparse.Namespace) -> int:
    root = Path(__file__).resolve().parent.parent
    mode = "Termux" if is_termux() else "Linux"
    pkg_count = len(load_packages())
    tpl_dir = root / "templates"
    tpl_count = len(list(tpl_dir.glob("*.json"))) if tpl_dir.is_dir() else 0
    print(f"{APP_NAME} {VERSION}")
    print(f"Build   : v{VERSION} ({UPDATE_REPO}@{UPDATE_BRANCH})")
    print(f"System  : {platform.system()} {platform.machine()} ({mode})")
    print(f"Python  : {platform.python_version()}")
    print(f"Updater : GitHub raw + SHA-256 verification")
    print(f"Root    : {root} ({pkg_count} packages, {tpl_count} templates)")
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    cols = get_terminal_width()
    registry = load_packages()

    title("Lmn Doctor — Environment Health")
    print(f"\n{paint('Development Tools:', '36;1')}")
    found = 0
    missing_hints: list[str] = []

    for pkg_name in DOCTOR_PRIMARY_PACKAGES:
        spec = registry.get(pkg_name)
        if not spec:
            continue
        installed, ver, raw = inspect_package_status(spec)
        display = spec["display_name"]
        if installed:
            found += 1
            ver_label = ver or raw
            if len(ver_label) > max(12, cols - 24):
                ver_label = ver_label[: max(12, cols - 25)] + "…"
            print(f"  {paint('✓', '32;1')} {display:<14} {ver_label}")
        else:
            missing_hints.append(pkg_name)
            if cols >= 56:
                print(f"  {paint('✗', '31')} {display:<14} Install: lmn install {pkg_name}")
            else:
                print(f"  {paint('✗', '31')} {display}")
                print(f"      -> lmn install {pkg_name}")

    print(f"\nDetected {found} of {len(DOCTOR_PRIMARY_PACKAGES)} core tools.")

    # Storage check
    print(f"\n{paint('Storage:', '36;1')}")
    projects_root = get_projects_root()
    storage_probe = projects_root if projects_root.exists() else Path.home()
    try:
        usage = shutil.disk_usage(storage_probe)
        free_mb = usage.free / (1024 * 1024)
        status_mark = paint("✓", "32;1") if free_mb >= 500 else paint("!", "33;1")
        print(
            f"  {status_mark} Disk ({storage_probe}): {human_bytes(usage.free)} free / {human_bytes(usage.total)} total"
        )
    except OSError as exc:
        print(f"  {paint('✗', '31')} Could not read disk usage: {exc}")

    # Permissions & paths check
    print(f"\n{paint('Permissions & Paths:', '36;1')}")
    entry_path = Path(__file__).resolve().parent.parent / "lmn"
    if entry_path.is_file():
        is_exec = os.access(entry_path, os.X_OK)
        mark = paint("✓", "32;1") if is_exec else paint("✗", "31")
        note = "executable" if is_exec else f"run: chmod +x {entry_path}"
        print(f"  {mark} CLI entrypoint : {note}")

    for label, path in (
        ("Projects dir", projects_root),
        ("Backups dir", BACKUPS_DIR),
        ("Config dir", CONFIG_DIR),
    ):
        probe = path
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        writable = probe.exists() and os.access(probe, os.W_OK | os.X_OK)
        mark = paint("✓", "32;1") if writable else paint("✗", "31")
        state = "writable" if writable else "not writable"
        print(f"  {mark} {label:<14}: {state}")

    if missing_hints:
        print("\nTip: Run 'lmn installed' for all 19 tools or 'lmn install <name>' to set up missing tools.")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "show"
    key = getattr(args, "key", None)
    value = getattr(args, "value", None)
    cfg = load_config()

    if action == "show":
        title(f"Configuration ({CONFIG_FILE})")
        for k, v in cfg.items():
            print(f"{k:<16}: {v}")
        return 0
    if action == "get":
        if not key:
            error("Usage: lmn config get KEY")
            return 2
        if key not in cfg:
            error(f"Unknown config key: {key}")
            return 2
        print(cfg[key])
        return 0
    if action == "set":
        if not key or value is None:
            error("Usage: lmn config set KEY VALUE")
            return 2
        if key == "color":
            cfg[key] = value.lower() in {"1", "true", "yes", "on"}
        else:
            cfg[key] = value
        save_config(cfg)
        ok(f"Updated config: {key} = {cfg[key]}")
        return 0
    if action == "reset":
        save_config(dict(DEFAULT_CONFIG))
        ok("Configuration reset to defaults.")
        return 0

    error("Unknown config action. Use show, get, set, or reset.")
    return 2


def version_tuple(value: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", value):
        raise ValueError("Version must contain two to four numeric components.")
    return tuple(int(part) for part in value.split("."))


def _is_safe_relpath(rel_path: str) -> bool:
    if not rel_path or rel_path.startswith("/") or "\\" in rel_path:
        return False
    parts = Path(rel_path).parts
    return bool(parts) and all(p not in {"", ".", ".."} for p in parts)


def fetch_update_bytes(rel_path: str, max_bytes: int = MAX_UPDATE_FILE_SIZE) -> bytes:
    """Fetch a repository file safely from GitHub raw content."""
    if not _is_safe_relpath(rel_path):
        raise ValueError(f"Unsafe update file path: {rel_path}")
    url = f"https://raw.githubusercontent.com/{UPDATE_REPO}/{UPDATE_BRANCH}/{rel_path}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"lmn-tool/{VERSION}",
            "Accept": "text/plain, application/json",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(request, timeout=UPDATE_TIMEOUT) as response:
        final_url = urllib.parse.urlparse(response.geturl())
        if final_url.scheme != "https" or final_url.hostname != "raw.githubusercontent.com":
            raise ValueError("Update server redirected to an untrusted host.")
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"Remote {rel_path} exceeds maximum allowed size.")
    return data


def read_embedded_version(source: str) -> str:
    """Parse VERSION without executing the downloaded program."""
    tree = ast.parse(source, filename="downloaded-lmn")
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == "VERSION" for t in node.targets):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    return node.value.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "VERSION":
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                return node.value.value
    raise ValueError("Downloaded file does not declare a valid VERSION.")


def _create_update_backup(install_dir: Path, entry_path: Path) -> Path:
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_zip = BACKUPS_DIR / f"lmn_v{VERSION}_{stamp}.zip"
    with zipfile.ZipFile(backup_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        if entry_path.is_file():
            zf.write(entry_path, arcname=entry_path.name)
        for folder_name, pattern in (
            ("lmn_tool", "*.py"),
            ("packages", "*.json"),
            ("templates", "*.json"),
            ("plugins", "*.py"),
        ):
            sub_dir = install_dir / folder_name
            if sub_dir.is_dir():
                for file in sub_dir.rglob(pattern):
                    zf.write(file, arcname=str(file.relative_to(install_dir)))
    return backup_zip


def cmd_update(args: argparse.Namespace) -> int:
    title("Lmn Tool updater")
    print(f"Installed version : {VERSION}")
    print(f"Update repository : {UPDATE_REPO} ({UPDATE_BRANCH})")
    print("Checking GitHub...")

    try:
        manifest_bytes = fetch_update_bytes("version.json", max_bytes=64_000)
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("The update manifest must be a JSON object.")
        latest_version = str(manifest.get("version", "")).strip()
        latest_tuple = version_tuple(latest_version)
        if manifest.get("script") != "lmn":
            raise ValueError("The update manifest points to an unexpected entrypoint.")
        expected_hash = str(manifest.get("sha256", "")).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
            raise ValueError("The update manifest has an invalid SHA-256 hash.")

        raw_files = manifest.get("files")
        files_to_verify: dict[str, str] = {"lmn": expected_hash}
        if isinstance(raw_files, dict):
            for rel, sha in raw_files.items():
                rel_str = str(rel)
                sha_str = str(sha).lower()
                if not _is_safe_relpath(rel_str) or not re.fullmatch(r"[0-9a-f]{64}", sha_str):
                    raise ValueError(f"Invalid manifest entry for '{rel_str}'.")
                files_to_verify[rel_str] = sha_str
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            error("Update manifest not found on GitHub main branch.")
        else:
            error(f"GitHub returned HTTP {exc.code} while checking updates.")
        return 1
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        error(f"Could not check for updates: {exc}")
        return 1

    print(f"Latest version    : {latest_version}")
    current_tuple = version_tuple(VERSION)

    if latest_tuple == current_tuple:
        ok("Lmn Tool is already up to date.")
        return 0
    if latest_tuple < current_tuple:
        warn("Remote version is older than the local version. Nothing was changed.")
        return 0
    if getattr(args, "check", False):
        ok(f"Update available: {VERSION} -> {latest_version} ({len(files_to_verify)} file(s))")
        print("Run 'lmn update' to download, verify, backup, and install.")
        return 0

    print(f"Downloading & verifying {len(files_to_verify)} file(s)...")
    staged: dict[str, bytes] = {}
    try:
        for rel_path, expected_sha in files_to_verify.items():
            payload = fetch_update_bytes(rel_path)
            actual_sha = hashlib.sha256(payload).hexdigest()
            if actual_sha != expected_sha:
                raise ValueError(f"SHA-256 mismatch on '{rel_path}'; update aborted.")
            if rel_path == "lmn" or rel_path.endswith(".py"):
                source = payload.decode("utf-8")
                compile(source, rel_path, "exec")
                if rel_path in {"lmn", "lmn_tool/__init__.py"}:
                    embedded = read_embedded_version(source)
                    if embedded != latest_version:
                        raise ValueError(f"Version mismatch in '{rel_path}' ({embedded} != {latest_version}).")
            elif rel_path.endswith(".json"):
                parsed_json = json.loads(payload.decode("utf-8"))
                if not isinstance(parsed_json, dict):
                    raise ValueError(f"Package definition '{rel_path}' must be a JSON object.")
            staged[rel_path] = payload
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, UnicodeError, SyntaxError, json.JSONDecodeError, ValueError) as exc:
        error(f"Update verification failed (existing installation untouched): {exc}")
        return 1

    entry_path = Path(sys.argv[0]).resolve()
    if not entry_path.is_file() or entry_path.name != "lmn":
        entry_path = Path(__file__).resolve().parent.parent / "lmn"

    # Determine where the lmn_tool package lives (sibling of lmn or ~/.local/share/lmn-tool)
    pkg_root = Path(__file__).resolve().parent.parent
    if not entry_path.is_file():
        error(f"Cannot locate installed lmn executable: {entry_path}")
        return 1

    try:
        backup_zip = _create_update_backup(pkg_root, entry_path)
        original_mode = stat.S_IMODE(entry_path.stat().st_mode)

        with tempfile.TemporaryDirectory(prefix="lmn-stage-") as stage_dir:
            stage_root = Path(stage_dir)
            for rel_path, payload in staged.items():
                dest_dir = entry_path.parent if rel_path == "lmn" else pkg_root
                target = dest_dir / rel_path if rel_path != "lmn" else entry_path
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp_name = tempfile.mkstemp(prefix=".lmn-upd-", dir=str(target.parent))
                tmp_path = Path(tmp_name)
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(payload)
                        fh.flush()
                        os.fsync(fh.fileno())
                    if rel_path == "lmn":
                        os.chmod(tmp_path, original_mode | stat.S_IXUSR)
                    os.replace(tmp_path, target)
                except Exception:
                    tmp_path.unlink(missing_ok=True)
                    raise
            _ = stage_root

        record_event(
            "lmn_update",
            f"{VERSION} -> {latest_version}",
            undo_data={
                "type": "restore_update_backup",
                "backup_zip": str(backup_zip),
                "install_dir": str(pkg_root),
            },
        )
        ok(f"Updated successfully: {VERSION} -> {latest_version}")
        print(f"Backup saved to: {backup_zip}")
        print("Run 'lmn version' to verify the new version.")
        return 0
    except OSError as exc:
        error(f"Could not install update: {exc}")
        return 1


def cmd_all_update(args: argparse.Namespace) -> int:
    """Check Lmn Tool and all installed managed tools, then update after user confirmation."""
    title("Lmn Full Update")
    auto_yes = bool(getattr(args, "yes", False))

    lmn_has_update = False
    lmn_latest = VERSION
    print("Checking Lmn Tool release...")
    try:
        manifest_bytes = fetch_update_bytes("version.json", max_bytes=64_000)
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        remote_ver = str(manifest.get("version", "")).strip()
        if remote_ver:
            lmn_latest = remote_ver
            if version_tuple(remote_ver) > version_tuple(VERSION):
                lmn_has_update = True
                print(f"  ↑ Lmn Tool     : {VERSION} -> {remote_ver} (update available)")
            else:
                print(f"  ✓ Lmn Tool     : {VERSION} (up to date)")
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
        warn(f"  Could not reach GitHub for Lmn Tool update ({exc}).")

    print("\nChecking installed developer tools...")
    registry = load_packages()
    installed_specs: list[tuple[dict[str, object], str]] = []
    for spec in registry.values():
        installed, current_ver, _ = inspect_package_status(spec)
        if installed:
            installed_specs.append((spec, current_ver))

    checked_count = len(installed_specs)
    latest_results: dict[str, Optional[str]] = {}
    if installed_specs:
        with ThreadPoolExecutor(max_workers=min(8, checked_count)) as pool:
            futures = {
                str(spec["name"]): pool.submit(fetch_latest_version, spec, 3)  # type: ignore[arg-type]
                for spec, _ in installed_specs
            }
            for pkg_name, fut in futures.items():
                try:
                    latest_results[pkg_name] = fut.result()
                except Exception:
                    latest_results[pkg_name] = None

    outdated: list[tuple[dict[str, object], str, str]] = []
    for spec, current_ver in installed_specs:
        pkg_name = str(spec["name"])
        latest = latest_results.get(pkg_name)
        if latest and current_ver and compare_versions(current_ver, latest) == -1:
            outdated.append((spec, current_ver, latest))
            print(f"  ↑ {spec['display_name']:<14}: {current_ver} -> {latest} (update available)")
        else:
            ver_disp = current_ver or "installed"
            print(f"  ✓ {spec['display_name']:<14}: {ver_disp} (up to date)")

    print(f"\nChecked Lmn Tool and {checked_count} installed tool(s).")
    if not lmn_has_update and not outdated:
        ok("Everything is up to date.")
        return 0

    pending_items = (1 if lmn_has_update else 0) + len(outdated)
    print(f"Updates pending: {pending_items}")
    if not auto_yes and not prompt_yes_no("Continue?", default=False):
        print("Update cancelled; nothing was changed.")
        return 0

    exit_code = 0
    if lmn_has_update:
        rc = cmd_update(argparse.Namespace(check=False))
        if rc != 0:
            exit_code = rc
        else:
            registry = load_packages()

    for spec, old_ver, new_ver in outdated:
        pkg_key = str(spec["name"])
        active_spec = registry.get(pkg_key, spec)
        display = str(active_spec["display_name"])
        print(f"\nUpdating {display} ({old_ver} -> {new_ver})...")
        if _execute_steps(_steps_for_action(active_spec, "update"), display):  # type: ignore[arg-type]
            _, actual_ver, _ = inspect_package_status(active_spec)  # type: ignore[arg-type]
            if actual_ver and actual_ver == old_ver and compare_versions(actual_ver, new_ver) == -1:
                warn(
                    f"{display} stayed at {actual_ver} (system repository may not include {new_ver} yet)."
                )
            else:
                ok(f"Updated {display} ({old_ver} -> {actual_ver or new_ver}).")
                record_event("tool_update", f"{display} {old_ver} -> {actual_ver or new_ver}")
        else:
            warn(f"Could not finish updating {display}.")
            exit_code = 1

    return exit_code


def cmd_self_test(_args: argparse.Namespace) -> int:
    title("Lmn Tool self-test")
    passed = 0
    failed = 0

    def check(label: str, fn) -> None:
        nonlocal passed, failed
        try:
            fn()
            ok(label)
            passed += 1
        except Exception as exc:  # noqa: BLE001
            error(f"{label}: {exc}")
            failed += 1

    check("Version format is semantic", lambda: version_tuple(VERSION))
    check("Human bytes formatting", lambda: (_ for _ in ()).throw(AssertionError("bad")) if human_bytes(1024) != "1.0 KB" else None)
    check("All help sections populated", lambda: (_ for _ in ()).throw(AssertionError("missing")) if len(HELP_SECTIONS) < 7 else None)

    def _test_config_roundtrip() -> None:
        cfg = load_config()
        assert "projects_dir" in cfg and "ai_model" in cfg

    check("Configuration loader", _test_config_roundtrip)

    def _test_temp_workspace() -> None:
        from lmn_tool.project import scaffold_project

        with tempfile.TemporaryDirectory(prefix="lmn-selftest-") as tmp:
            root = Path(tmp)
            target = scaffold_project(
                name="SampleApp",
                root=root,
                project_type="Script",
                language="Python",
                package_name="sample_app",
                with_readme=True,
                with_git=False,
                with_src=True,
                runnable=True,
            )
            assert (target / "README.md").is_file()
            assert (target / "src" / "main.py").is_file()
            compile((target / "src" / "main.py").read_text(encoding="utf-8"), "main.py", "exec")

    check("Project scaffolding generator", _test_temp_workspace)

    def _test_packages_registry() -> None:
        pkgs = load_packages()
        assert len(pkgs) >= 15, f"Expected >= 15 packages, got {len(pkgs)}"
        for required_pkg in ("flutter", "python", "node", "java", "kotlin", "git"):
            assert required_pkg in pkgs, f"Missing packages/{required_pkg}.json"

    check("Packages JSON registry", _test_packages_registry)

    def _test_manifest_sync() -> None:
        repo_root = Path(__file__).resolve().parent.parent
        manifest_path = repo_root / "version.json"
        if manifest_path.is_file():
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert data.get("version") == VERSION, f"{data.get('version')} != {VERSION}"
            entry = repo_root / "lmn"
            if entry.is_file():
                raw_bytes = entry.read_bytes()
                src = raw_bytes.decode("utf-8")
                digest = hashlib.sha256(raw_bytes).hexdigest()
                assert data.get("sha256") == digest, "lmn sha256 mismatch in version.json"
                assert 'APP_NAME = "Lmn Tool"' in src and "def main(" in src, (
                    "lmn missing v1.x updater compatibility markers"
                )
            files_map = data.get("files") or {}
            for sub_name, glob_pat in (
                ("packages", "*.json"),
                ("templates", "*.json"),
                ("plugins", "*.py"),
            ):
                sub_dir = repo_root / sub_name
                if sub_dir.is_dir():
                    for f in sub_dir.glob(glob_pat):
                        rel = f"{sub_name}/{f.name}"
                        assert rel in files_map, f"Missing {rel} in version.json"
                        assert files_map[rel] == hashlib.sha256(f.read_bytes()).hexdigest(), (
                            f"SHA-256 mismatch for {rel} in version.json"
                        )

    check("Local version.json & v1.x updater compatibility", _test_manifest_sync)

    _ = CACHE_DIR, NOTES_FILE
    print(f"\nSelf-test summary: {passed} passed, {failed} failed.")
    return 0 if failed == 0 else 1
