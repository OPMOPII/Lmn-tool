"""Smart operational commands: status, find, backup auto/restore, clean smart."""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import zipfile
from pathlib import Path

from lmn_tool import VERSION
from lmn_tool.history import record_event
from lmn_tool.installer import inspect_package_status, load_packages
from lmn_tool.utils import (
    BACKUPS_DIR,
    CACHE_DIR,
    CONFIG_DIR,
    DATA_DIR,
    HOME,
    error,
    get_projects_root,
    human_bytes,
    is_relative_to,
    ok,
    paint,
    prompt_choice,
    prompt_yes_no,
    run_command,
    title,
    warn,
)

BUILD_ARTIFACT_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".dart_tool", "dist", "build", ".gradle"}


def cmd_status(args: argparse.Namespace) -> int:
    """Display concise developer environment status summary."""
    title("Lmn Status")
    registry = load_packages()
    installed_tools = 0
    for spec in registry.values():
        is_inst, _, _ = inspect_package_status(spec)
        if is_inst:
            installed_tools += 1

    projects_root = get_projects_root()
    project_count = 0
    if projects_root.is_dir():
        project_count = sum(1 for p in projects_root.iterdir() if p.is_dir() and not p.name.startswith("."))

    free_str = "Unknown"
    try:
        usage = shutil.disk_usage(projects_root if projects_root.exists() else HOME)
        free_str = human_bytes(usage.free)
    except OSError:
        pass

    print(f"Lmn      : {VERSION}")
    print(f"Tools    : {installed_tools}/{len(registry)} installed")
    print(f"Projects : {project_count}")
    print(f"Storage  : {free_str} free")

    if getattr(args, "check", False):
        from lmn_tool.installer import compare_versions, fetch_latest_version

        updates = 0
        for spec in registry.values():
            is_inst, ver, _ = inspect_package_status(spec)
            if not is_inst or not ver:
                continue
            latest = fetch_latest_version(spec, timeout=2)
            if latest and compare_versions(ver, latest) == -1:
                updates += 1
        print(f"Updates  : {updates} available")
    else:
        print("Updates  : Run 'lmn all update' to check for updates")

    issues = 0
    entry_script = Path(__file__).resolve().parent.parent / "lmn"
    if entry_script.is_file() and not os.access(entry_script, os.X_OK):
        issues += 1
    if installed_tools == 0:
        issues += 1
    issue_label = paint("0 detected ✓", "32;1") if issues == 0 else paint(f"{issues} detected (run: lmn fix)", "33;1")
    print(f"Issues   : {issue_label}")

    if (Path.cwd() / ".git").exists() and shutil.which("git"):
        res = run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], timeout=3)
        if res.returncode == 0 and res.stdout.strip():
            print(f"Git      : branch {res.stdout.strip()} (lmn github status for details)")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    query = (getattr(args, "query", None) or "").strip()
    if not query:
        error("Usage: lmn find <name>")
        return 2
    q = query.casefold()
    title(f"Find results for '{query}'")

    projects_root = get_projects_root()
    proj_matches: list[Path] = []
    apk_matches: list[Path] = []
    repo_matches: list[Path] = []
    file_matches: list[Path] = []

    if projects_root.is_dir():
        for item in sorted(projects_root.iterdir()):
            if q in item.name.casefold():
                proj_matches.append(item)

    search_roots = [Path.cwd()]
    if projects_root.is_dir() and projects_root != Path.cwd():
        search_roots.append(projects_root)

    seen_files: set[Path] = set()
    for root in search_roots:
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            cur = Path(dirpath)
            if ".git" in dirnames:
                if q in cur.name.casefold():
                    repo_matches.append(cur)
            dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", ".venv", "__pycache__"}]
            for fname in filenames:
                fpath = (cur / fname).resolve()
                if fpath in seen_files:
                    continue
                if fpath.suffix.lower() == ".apk" and (q in fname.casefold() or q == "apk"):
                    apk_matches.append(fpath)
                    seen_files.add(fpath)
                elif q in fname.casefold() and len(file_matches) < 25:
                    file_matches.append(fpath)
                    seen_files.add(fpath)

    pkg_matches = [
        name for name in sorted(load_packages()) if q in name.casefold()
    ]

    def _safe_sz(p: Path) -> str:
        try:
            if p.is_file():
                return human_bytes(p.stat().st_size)
        except OSError:
            pass
        return ""

    if proj_matches:
        print(f"\n{paint('Projects:', '36;1')}")
        for p in proj_matches[:15]:
            print(f"  [DIR]  {p.name} ({p})")
    if repo_matches:
        print(f"\n{paint('Git Repositories:', '36;1')}")
        for r in repo_matches[:15]:
            print(f"  [GIT]  {r}")
    if apk_matches:
        print(f"\n{paint('APK Files:', '36;1')}")
        for a in apk_matches[:15]:
            sz = _safe_sz(a)
            print(f"  [APK]  {a}{f' ({sz})' if sz else ''}")
    if file_matches:
        print(f"\n{paint('Files:', '36;1')}")
        for f in file_matches[:20]:
            sz = _safe_sz(f)
            print(f"  [FILE] {f}{f' ({sz})' if sz else ''}")
    if pkg_matches:
        print(f"\n{paint('Installable Packages:', '36;1')}")
        for pkg in pkg_matches:
            print(f"  [PKG]  {pkg}  (lmn install {pkg})")

    if not any((proj_matches, repo_matches, apk_matches, file_matches, pkg_matches)):
        print("No matches found.")
    return 0


def cmd_backup_auto(_args: argparse.Namespace) -> int:
    title("Lmn Auto Backup")
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = BACKUPS_DIR / f"lmn_auto_{stamp}.zip"

    projects_root = get_projects_root()
    sources: list[tuple[str, Path]] = []
    if projects_root.is_dir():
        sources.append(("Projects", projects_root))
    if CONFIG_DIR.is_dir():
        sources.append(("config", CONFIG_DIR))
    if DATA_DIR.is_dir():
        sources.append(("data", DATA_DIR))
    install_lmn = Path(__file__).resolve().parent.parent / "lmn"
    if install_lmn.is_file():
        sources.append(("lmn", install_lmn))

    if not sources:
        warn("Nothing to back up yet (no ~/Projects, config, or data folders found).")
        return 0

    file_count = 0
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for prefix, src in sources:
            if src.is_file():
                zf.write(src, arcname=prefix)
                file_count += 1
                continue
            for item in src.rglob("*"):
                if item.is_symlink() or not item.is_file():
                    continue
                if is_relative_to(item, BACKUPS_DIR):
                    continue
                if any(p in {".git", "__pycache__", ".venv", "node_modules"} for p in item.relative_to(src).parts):
                    continue
                zf.write(item, arcname=str(Path(prefix) / item.relative_to(src)))
                file_count += 1

    record_event(
        "backup_auto",
        f"{dest.name} ({file_count} files)",
        undo_data={"type": "remove_file", "path": str(dest)},
    )
    ok(f"Auto backup created: {dest}")
    print(f"Files: {file_count}  |  Size: {human_bytes(dest.stat().st_size)}")
    return 0


def cmd_backup_restore(args: argparse.Namespace) -> int:
    title("Lmn Backup Restore")
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
    target_arg = getattr(args, "archive", None)
    auto_yes = bool(getattr(args, "yes", False))

    if target_arg:
        archive = Path(target_arg).expanduser()
        if not archive.is_file():
            archive = BACKUPS_DIR / target_arg
    else:
        zips = sorted(BACKUPS_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not zips:
            warn(f"No backup archives found in {BACKUPS_DIR}.")
            return 0
        labels = [f"{p.name} ({human_bytes(p.stat().st_size)})" for p in zips[:10]]
        chosen = prompt_choice("Select backup archive to restore:", labels, 0)
        archive = zips[labels.index(chosen)]

    if not archive.is_file():
        error(f"Backup archive not found: {archive}")
        return 2

    if not auto_yes:
        if not prompt_yes_no(
            f"Restore files from '{archive.name}' (this may overwrite existing projects/config)?",
            default=False,
        ):
            print("Restore cancelled.")
            return 0

    projects_root = get_projects_root()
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
            if head == "Projects":
                dest = projects_root / rest
            elif head == "config":
                dest = CONFIG_DIR / rest
            elif head == "data":
                dest = DATA_DIR / rest
            else:
                dest = HOME / "LmnRestored" / archive.stem / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(member.filename))
            restored += 1

    ok(f"Restored {restored} file(s) from {archive.name}")
    return 0


def _dir_size(path: Path) -> int:
    total = 0
    if path.is_file():
        return path.stat().st_size
    for item in path.rglob("*"):
        try:
            if item.is_file() and not item.is_symlink():
                total += item.stat().st_size
        except OSError:
            pass
    return total


def cmd_clean_smart(args: argparse.Namespace) -> int:
    title("Lmn Smart Clean")
    auto_yes = bool(getattr(args, "yes", False))
    candidates: list[tuple[str, Path, int]] = []

    if CACHE_DIR.is_dir():
        candidates.append(("Lmn cache", CACHE_DIR, _dir_size(CACHE_DIR)))
    for label, cache_path in (
        ("Gradle cache", HOME / ".gradle" / "caches"),
        ("npm cache", HOME / ".npm" / "_cacache"),
        ("pip cache", HOME / ".cache" / "pip"),
    ):
        if cache_path.is_dir():
            candidates.append((label, cache_path, _dir_size(cache_path)))

    projects_root = get_projects_root()
    if projects_root.is_dir():
        for dirpath, dirnames, _files in os.walk(projects_root, followlinks=False):
            for d in list(dirnames):
                if d in BUILD_ARTIFACT_DIRS:
                    target = Path(dirpath) / d
                    candidates.append((f"Build artifact ({d})", target, _dir_size(target)))
                    dirnames.remove(d)

    if BACKUPS_DIR.is_dir():
        zips = sorted(BACKUPS_DIR.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old_zip in zips[5:]:
            candidates.append(("Old backup", old_zip, old_zip.stat().st_size))

    if not candidates:
        ok("Workspace and caches are already clean.")
        return 0

    total_bytes = sum(sz for _, _, sz in candidates)
    for label, path, sz in candidates:
        print(f"  - {label:<24} {human_bytes(sz):>9}  {path}")
    print(f"\nReclaimable space: {human_bytes(total_bytes)} across {len(candidates)} item(s).")

    if not auto_yes and not prompt_yes_no("Delete these temporary/cache files now?", default=False):
        print("Clean cancelled; nothing was deleted.")
        return 0

    removed = 0
    for _label, path, _sz in candidates:
        try:
            if path.is_dir():
                shutil.rmtree(path)
            elif path.is_file():
                path.unlink()
            removed += 1
        except OSError as exc:
            warn(f"Could not remove {path}: {exc}")

    ok(f"Smart clean removed {removed} item(s) ({human_bytes(total_bytes)} reclaimed).")
    return 0
