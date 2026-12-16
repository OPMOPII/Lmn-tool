"""Upgrade checking, developer profiles, and environment export/import."""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import platform
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional

from lmn_tool import UPDATE_BRANCH, UPDATE_REPO, VERSION
from lmn_tool.core import fetch_update_bytes, version_tuple
from lmn_tool.history import record_event
from lmn_tool.installer import (
    compare_versions,
    ensure_tool_installed,
    fetch_latest_version,
    inspect_package_status,
    load_packages,
    resolve_package,
)
from lmn_tool.utils import (
    BACKUPS_DIR,
    CONFIG_DIR,
    CONFIG_FILE,
    DATA_DIR,
    error,
    human_bytes,
    is_termux,
    load_config,
    ok,
    paint,
    prompt_yes_no,
    title,
    warn,
)

PROFILES: dict[str, dict[str, Any]] = {
    "mobile": {
        "title": "Mobile & Android Developer",
        "description": "Java, Kotlin, Gradle, Android Tools, Flutter & Git",
        "tools": ["java", "kotlin", "gradle", "android-tools", "flutter", "git"],
    },
    "android": {
        "title": "Android Developer",
        "description": "Java, Kotlin, Gradle, Android Tools & Git",
        "tools": ["java", "kotlin", "gradle", "android-tools", "git"],
    },
    "web": {
        "title": "Web Frontend & Node.js Developer",
        "description": "Node.js, npm, Vite & Git",
        "tools": ["node", "npm", "vite", "git"],
    },
    "python": {
        "title": "Python & CLI Developer",
        "description": "Python 3, Git & cURL",
        "tools": ["python", "git", "curl"],
    },
    "ai": {
        "title": "AI & Automation Developer",
        "description": "Python 3, Node.js, Git & cURL",
        "tools": ["python", "node", "git", "curl"],
    },
    "systems": {
        "title": "Systems & Native Developer",
        "description": "Go, Rust, CMake, Make & Git",
        "tools": ["go", "rust", "cmake", "make", "git"],
    },
}


def cmd_upgrade(args: argparse.Namespace) -> int:
    """Check for available Lmn & tool updates without modifying the system (`lmn upgrade check`)."""
    action = (getattr(args, "action", None) or "check").lower()
    if action == "all":
        from lmn_tool.core import cmd_all_update

        return cmd_all_update(args)
    if action != "check":
        error("Usage: lmn upgrade check")
        return 2

    title("Lmn Upgrade Check")
    updates_found = 0

    # Check Lmn Tool release first
    lmn_remote = ""
    try:
        manifest = json.loads(fetch_update_bytes("version.json", max_bytes=64_000).decode("utf-8"))
        remote_ver = str(manifest.get("version", "")).strip()
        if remote_ver and version_tuple(remote_ver) > version_tuple(VERSION):
            lmn_remote = remote_ver
            updates_found += 1
    except Exception:
        pass

    registry = load_packages()
    installed_specs: list[tuple[dict[str, Any], str]] = []
    for spec in registry.values():
        inst, cur_ver, _ = inspect_package_status(spec)
        if inst:
            installed_specs.append((spec, cur_ver))

    latest_map: dict[str, Optional[str]] = {}
    if installed_specs:
        with ThreadPoolExecutor(max_workers=min(8, len(installed_specs))) as pool:
            futs = {
                spec["name"]: pool.submit(fetch_latest_version, spec, 3)
                for spec, _ in installed_specs
            }
            for name, fut in futs.items():
                try:
                    latest_map[name] = fut.result()
                except Exception:
                    latest_map[name] = None

    print("Updates Found:")
    if lmn_remote:
        print(f"  {paint('↑', '33;1')} {'Lmn Tool':<14}: {VERSION} -> {lmn_remote}")
    else:
        print(f"  {paint('✓', '32;1')} {'Lmn Tool':<14}: No update ({VERSION})")

    for spec, cur_ver in installed_specs:
        latest = latest_map.get(spec["name"])
        if latest and cur_ver and compare_versions(cur_ver, latest) == -1:
            updates_found += 1
            print(f"  {paint('↑', '33;1')} {spec['display_name']:<14}: {cur_ver} -> {latest}")
        else:
            label = f"No update ({cur_ver})" if cur_ver else "No update"
            print(f"  {paint('✓', '32;1')} {spec['display_name']:<14}: {label}")

    print(f"\nChecked {len(installed_specs)} installed tool(s); {updates_found} update(s) available.")
    if updates_found > 0:
        print("Run 'lmn all update' to install updates with confirmation.")
    return 0


def cmd_profile(args: argparse.Namespace) -> int:
    """Inspect or apply a developer profile (`lmn profile <name>` / `lmn profile list`)."""
    name = (getattr(args, "name", None) or "list").strip().lower()
    auto_yes = bool(getattr(args, "yes", False))

    if name in {"list", "--list"}:
        title("Developer Profiles")
        for key, spec in PROFILES.items():
            print(f"  {paint(f'{key:<10}', '32;1')} {spec['description']}")
        print("\nUsage: lmn profile <name> [-y]")
        return 0

    profile = PROFILES.get(name)
    if not profile:
        error(f"Unknown profile: '{name}'. Available: {', '.join(PROFILES)}")
        return 2

    title(f"Profile: {profile['title']}")
    registry = load_packages()
    tools = [str(t) for t in profile["tools"]]
    missing: list[str] = []

    print("Required:")
    for pkg_key in tools:
        spec = resolve_package(pkg_key, registry)
        if not spec:
            continue
        inst, ver, _ = inspect_package_status(spec)
        if inst:
            print(f"  {paint('✓', '32;1')} {spec['display_name']:<16} {ver or 'Installed'}")
        else:
            print(f"  {paint('✗', '31')} {spec['display_name']:<16} (missing)")
            missing.append(spec["name"])

    if not missing:
        ok(f"All tools for profile '{name}' are installed.")
        return 0

    print(f"\nMissing ({len(missing)}): {', '.join(missing)}")
    if not auto_yes and not prompt_yes_no("Install missing profile tools now?", default=False):
        print("Install anytime with: lmn install <tool>")
        return 0

    installed_now = 0
    for pkg_name in missing:
        if ensure_tool_installed(pkg_name, auto_yes=True):
            installed_now += 1
    record_event("profile_apply", f"{name} (+{installed_now} tool(s))")
    ok(f"Profile '{name}' setup finished ({installed_now}/{len(missing)} installed).")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """Export developer environment manifest, config, templates, workspaces, and plugins to a ZIP archive."""
    title("Lmn Environment Export")
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    raw_out = getattr(args, "output", None)
    if raw_out:
        dest = Path(raw_out).expanduser().resolve()
        if dest.is_dir():
            stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            dest = dest / f"lmn_env_{stamp}.zip"
    else:
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = BACKUPS_DIR / f"lmn_env_{stamp}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)

    registry = load_packages()
    installed_tools: dict[str, str] = {}
    for spec in registry.values():
        inst, ver, _ = inspect_package_status(spec)
        if inst:
            installed_tools[spec["name"]] = ver or "installed"

    manifest = {
        "lmn_version": VERSION,
        "repo": f"{UPDATE_REPO}@{UPDATE_BRANCH}",
        "exported_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "platform": "termux" if is_termux() else platform.system().lower(),
        "installed_tools": installed_tools,
        "config": load_config(),
    }

    bundled_files = 0
    repo_root = Path(__file__).resolve().parent.parent
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("environment.json", json.dumps(manifest, indent=2) + "\n")
        bundled_files += 1

        if CONFIG_FILE.is_file():
            zf.write(CONFIG_FILE, arcname="config/config.json")
            bundled_files += 1

        for sub_name, src_dirs, glob_pat in (
            ("workspaces", (DATA_DIR / "workspaces",), "*.json"),
            ("templates", (repo_root / "templates", DATA_DIR / "templates"), "*.json"),
            ("plugins", (DATA_DIR / "plugins",), "*.py"),
        ):
            seen_names: set[str] = set()
            for folder in src_dirs:
                if not folder.is_dir():
                    continue
                for f in sorted(folder.glob(glob_pat)):
                    if f.name in seen_names:
                        continue
                    seen_names.add(f.name)
                    zf.write(f, arcname=f"{sub_name}/{f.name}")
                    bundled_files += 1

    record_event(
        "env_export",
        f"{dest.name} ({len(installed_tools)} tools)",
        undo_data={"type": "remove_file", "path": str(dest)},
    )
    ok(f"Exported environment snapshot: {dest}")
    print(f"Tools recorded : {len(installed_tools)}")
    print(f"Archive size   : {human_bytes(dest.stat().st_size)} ({bundled_files} entries)")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    """Import settings, templates, workspaces, plugins, and optionally missing tools from an exported ZIP."""
    raw_src = getattr(args, "archive", None)
    auto_yes = bool(getattr(args, "yes", False))
    if not raw_src:
        error("Usage: lmn import <archive.zip>")
        return 2

    archive = Path(raw_src).expanduser()
    if not archive.is_file() and (BACKUPS_DIR / raw_src).is_file():
        archive = BACKUPS_DIR / raw_src
    if not archive.is_file():
        error(f"Export archive not found: {raw_src}")
        return 2

    title("Lmn Environment Import")
    print(f"Archive : {archive}")

    env_data: dict[str, Any] = {}
    config_entries: list[str] = []
    ws_entries: list[str] = []
    tpl_entries: list[str] = []
    plugin_entries: list[str] = []

    try:
        with zipfile.ZipFile(archive, "r") as zf:
            names = zf.namelist()
            if "environment.json" in names:
                env_data = json.loads(zf.read("environment.json").decode("utf-8"))
            for member_name in names:
                if member_name.endswith("/"):
                    continue
                if member_name.startswith("config/"):
                    config_entries.append(member_name)
                elif member_name.startswith("workspaces/"):
                    ws_entries.append(member_name)
                elif member_name.startswith("templates/"):
                    tpl_entries.append(member_name)
                elif member_name.startswith("plugins/"):
                    plugin_entries.append(member_name)
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        error(f"Invalid export archive: {exc}")
        return 1

    exported_tools: dict[str, str] = dict(env_data.get("installed_tools") or {})
    registry = load_packages()
    missing_tools: list[str] = []
    for tool_name in exported_tools:
        spec = resolve_package(tool_name, registry)
        if spec:
            inst, _, _ = inspect_package_status(spec)
            if not inst:
                missing_tools.append(spec["name"])

    print(f"Snapshot Lmn   : {env_data.get('lmn_version', 'unknown')}")
    print(f"Config entries : {len(config_entries)}")
    print(f"Workspaces     : {len(ws_entries)}")
    print(f"Templates      : {len(tpl_entries)}")
    print(f"Plugins        : {len(plugin_entries)}")
    print(f"Missing tools  : {len(missing_tools)} ({', '.join(missing_tools) if missing_tools else 'none'})")

    if not auto_yes and not prompt_yes_no("\nRestore configuration, workspaces, templates, and plugins?", default=False):
        print("Import cancelled.")
        return 0

    restored = 0
    with zipfile.ZipFile(archive, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            rel = Path(member.filename)
            if rel.is_absolute() or ".." in rel.parts or not rel.parts:
                continue
            head = rel.parts[0]
            rest = Path(*rel.parts[1:]) if len(rel.parts) > 1 else Path(head)
            if head == "config" and rest.name == "config.json":
                dest = CONFIG_DIR / "config.json"
            elif head in {"workspaces", "templates", "plugins"}:
                dest = DATA_DIR / head / rest.name
            else:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(member.filename))
            restored += 1

    ok(f"Imported {restored} file(s) from {archive.name}.")

    if missing_tools:
        if auto_yes or prompt_yes_no(f"Install {len(missing_tools)} missing tool(s) from snapshot?", default=False):
            for pkg in missing_tools:
                ensure_tool_installed(pkg, auto_yes=True)

    record_event("env_import", f"{archive.name} ({restored} files)")
    return 0
