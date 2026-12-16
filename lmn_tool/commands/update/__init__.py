"""Core, plugin, and environment updaters (`lmn update [core|plugins|all]`, `lmn all update`)."""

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
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

from lmn_tool import (
    MAX_UPDATE_FILE_SIZE,
    UPDATE_BRANCH,
    UPDATE_REPO,
    UPDATE_TIMEOUT,
    VERSION,
)
from lmn_tool.core.logger import audit_log
from lmn_tool.core.plugin_loader import PluginLoader, USER_PLUGINS_DIR
from lmn_tool.core.security import SecurityPolicy
from lmn_tool.history import record_event
from lmn_tool.installer import (
    _execute_steps,
    _steps_for_action,
    compare_versions,
    fetch_latest_version,
    inspect_package_status,
    load_packages,
)
from lmn_tool.utils import BACKUPS_DIR, error, ok, prompt_yes_no, title, warn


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
    """Fetch a repository file safely from GitHub raw content with CDN cache-busting and retries."""
    if not _is_safe_relpath(rel_path):
        raise ValueError(f"Unsafe update file path: {rel_path}")
    last_exc: Optional[Exception] = None
    for attempt in range(3):
        cb = int(time.time())
        url = f"https://raw.githubusercontent.com/{UPDATE_REPO}/{UPDATE_BRANCH}/{rel_path}?cb={cb}"
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": f"lmn-tool/{VERSION}",
                "Accept": "text/plain, application/json",
                "Cache-Control": "no-cache, no-store, max-age=0",
                "Pragma": "no-cache",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=UPDATE_TIMEOUT) as response:
                final_url = urllib.parse.urlparse(response.geturl())
                if final_url.scheme != "https" or final_url.hostname != "raw.githubusercontent.com":
                    raise ValueError("Update server redirected to an untrusted host.")
                data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise ValueError(f"Remote {rel_path} exceeds maximum allowed size.")
            return data
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if isinstance(exc, urllib.error.HTTPError) and 400 <= exc.code < 500 and exc.code != 429:
                raise
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    assert last_exc is not None
    raise last_exc


def _resolve_fetch_update_bytes():
    core_mod = sys.modules.get("lmn_tool.core")
    if core_mod is not None and hasattr(core_mod, "fetch_update_bytes"):
        return getattr(core_mod, "fetch_update_bytes")
    return fetch_update_bytes


def _resolve_fetch_latest_version():
    core_mod = sys.modules.get("lmn_tool.core")
    if core_mod is not None and hasattr(core_mod, "fetch_latest_version"):
        return getattr(core_mod, "fetch_latest_version")
    return fetch_latest_version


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
        for folder_name, patterns in (
            ("lmn_tool", ("*.py",)),
            ("packages", ("*.json",)),
            ("templates", ("*.json",)),
            ("plugins", ("*.py", "*.json")),
        ):
            sub_dir = install_dir / folder_name
            if sub_dir.is_dir():
                for pat in patterns:
                    for file in sub_dir.rglob(pat):
                        if "__pycache__" in file.parts:
                            continue
                        zf.write(file, arcname=str(file.relative_to(install_dir)))
    return backup_zip


def _atomic_write_file(target: Path, payload: bytes, *, mode: Optional[int] = None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".lmn-upd-", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        if mode is not None:
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _detect_drifted_files(pkg_root: Path, entry_path: Path, files_to_verify: dict[str, str]) -> list[str]:
    drifted: list[str] = []
    for rel_path, expected_sha in files_to_verify.items():
        if rel_path == "lmn":
            candidates = [entry_path] if entry_path.is_file() else []
            pkg_entry = pkg_root / "lmn"
            if pkg_entry.is_file() and pkg_entry.resolve() != entry_path.resolve():
                candidates.append(pkg_entry)
            if not candidates:
                drifted.append(rel_path)
                continue
            if any(hashlib.sha256(c.read_bytes()).hexdigest() != expected_sha for c in candidates):
                drifted.append(rel_path)
        else:
            dest = pkg_root / rel_path
            if not dest.is_file() or hashlib.sha256(dest.read_bytes()).hexdigest() != expected_sha:
                drifted.append(rel_path)
    return drifted


def _extra_lmn_bin_copies(primary_targets: set[Path]) -> list[Path]:
    """Locate any standalone (non-symlink) copies of `lmn` on common Termux/Linux bin paths."""
    candidates = [
        Path.home() / "bin" / "lmn",
        Path.home() / ".local" / "bin" / "lmn",
    ]
    prefix_env = os.environ.get("PREFIX", "").strip()
    if prefix_env:
        candidates.append(Path(prefix_env) / "bin" / "lmn")

    extras: list[Path] = []
    for cand in candidates:
        try:
            if not cand.exists() or cand.is_symlink() or not cand.is_file():
                continue
            resolved = cand.resolve()
            if resolved in primary_targets:
                continue
            head = cand.read_text(encoding="utf-8", errors="ignore")[:1024]
            if 'APP_NAME = "Lmn Tool"' in head:
                extras.append(cand)
        except OSError:
            continue
    return extras


def _update_plugins(args: argparse.Namespace) -> int:
    """Sync/update remote plugin files from OPMOPII/Lmn-tool version.json manifest."""
    title("Lmn Plugin Updater")
    check_only = bool(getattr(args, "check", False))
    auto_yes = bool(getattr(args, "yes", False))
    fetcher = _resolve_fetch_update_bytes()
    sec = SecurityPolicy()
    loader = PluginLoader(security_policy=sec)
    installed = loader.discover(force_refresh=True)

    print("Checking GitHub plugin manifest...")
    try:
        manifest_bytes = fetcher("version.json", max_bytes=512_000)
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(files, dict):
            raise ValueError("Remote version.json does not expose plugin file entries.")
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        error(f"Could not check plugin updates: {exc}")
        return 1

    repo_root = Path(__file__).resolve().parents[3]
    remote_plugins = {
        str(k): str(v).lower()
        for k, v in files.items()
        if str(k).startswith("plugins/") and (str(k).endswith(".py") or str(k).endswith(".json"))
    }
    if not remote_plugins:
        warn("No remote plugin files listed in manifest.")
        return 0

    changed_files: list[tuple[str, str, Path]] = []
    for rel_path, expected_sha in sorted(remote_plugins.items()):
        if not _is_safe_relpath(rel_path) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            continue
        sub_rel = Path(rel_path).relative_to("plugins")
        user_target = USER_PLUGINS_DIR / sub_rel
        builtin_target = repo_root / rel_path
        target = user_target if user_target.exists() else builtin_target
        current_sha = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else ""
        if current_sha != expected_sha:
            changed_files.append((rel_path, expected_sha, target))

    print(f"Discovered plugins : {len(installed)}")
    print(f"Remote plugin files: {len(remote_plugins)}")
    if not changed_files:
        ok("All plugins are up to date.")
        return 0

    print(f"Plugin files with updates: {len(changed_files)}")
    for rel_path, _, target in changed_files:
        print(f"  ↑ {rel_path} -> {target}")

    if check_only:
        return 0
    if not auto_yes and not prompt_yes_no("Download, verify, and apply plugin updates?", default=True):
        print("Plugin update cancelled.")
        return 0

    staged: list[tuple[Path, bytes]] = []
    try:
        for rel_path, expected_sha, target in changed_files:
            payload = fetcher(rel_path)
            if hashlib.sha256(payload).hexdigest() != expected_sha:
                raise ValueError(f"SHA-256 mismatch on '{rel_path}'")
            if rel_path.endswith(".py"):
                src = payload.decode("utf-8")
                ast_res = sec.validate_plugin_source(src, ["execute_commands"], filename=rel_path)
                if not ast_res.allowed:
                    raise ValueError(ast_res.reason)
                compile(src, rel_path, "exec")
            else:
                parsed = json.loads(payload.decode("utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError(f"Plugin manifest '{rel_path}' must be a JSON object.")
            staged.append((target, payload))
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeError, SyntaxError, json.JSONDecodeError, ValueError) as exc:
        error(f"Plugin update verification failed: {exc}")
        return 1

    for target, payload in staged:
        _atomic_write_file(target, payload)

    audit_log("plugin_update", status="ok", details={"files_updated": len(staged)})
    ok(f"Updated {len(staged)} plugin file(s) successfully.")
    return 0


def _resolve_install_locations() -> tuple[Path, Path]:
    pkg_root = Path(__file__).resolve().parents[3]
    entry_path = Path(sys.argv[0]).resolve() if sys.argv else pkg_root / "lmn"
    if not entry_path.is_file() or entry_path.name != "lmn":
        entry_path = pkg_root / "lmn"
    return pkg_root, entry_path


def _update_core(args: argparse.Namespace) -> int:
    title("Lmn Tool updater")
    print(f"Installed version : {VERSION}")
    print(f"Update repository : {UPDATE_REPO} ({UPDATE_BRANCH})")
    print("Checking GitHub...")

    fetcher = _resolve_fetch_update_bytes()
    force = bool(getattr(args, "force", False))
    check_only = bool(getattr(args, "check", False))

    try:
        manifest_bytes = fetcher("version.json", max_bytes=512_000)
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
    pkg_root, entry_path = _resolve_install_locations()
    drifted_files = _detect_drifted_files(pkg_root, entry_path, files_to_verify)

    if latest_tuple < current_tuple and not force:
        warn("Remote version is older than the local version. Nothing was changed.")
        return 0

    if latest_tuple == current_tuple and not force:
        if not drifted_files:
            ok(f"Lmn Tool is already up to date (v{VERSION}).")
            return 0
        if check_only:
            ok(f"Remote v{latest_version} has {len(drifted_files)} updated/missing file(s).")
            print("Run 'lmn update' to download, verify, backup, and sync.")
            return 0
        print(f"Detected {len(drifted_files)} modified/missing file(s) in v{latest_version}; syncing...")
    elif check_only:
        ok(f"Update available: {VERSION} -> {latest_version} ({len(files_to_verify)} file(s))")
        print("Run 'lmn update' to download, verify, backup, and install.")
        return 0

    print(f"Downloading & verifying {len(files_to_verify)} file(s)...")
    staged: dict[str, bytes] = {}
    try:
        for rel_path, expected_sha in files_to_verify.items():
            payload = fetcher(rel_path)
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

    if not entry_path.is_file() and "lmn" not in staged:
        error(f"Cannot locate installed lmn executable: {entry_path}")
        return 1

    try:
        backup_zip = _create_update_backup(pkg_root, entry_path)
        original_mode = stat.S_IMODE(entry_path.stat().st_mode) if entry_path.is_file() else 0o755
        exec_mode = original_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH

        lmn_targets: list[Path] = []
        primary_set: set[Path] = set()
        for candidate in (entry_path, pkg_root / "lmn"):
            resolved_cand = candidate.resolve() if candidate.exists() else candidate
            if resolved_cand not in primary_set:
                primary_set.add(resolved_cand)
                lmn_targets.append(resolved_cand)
        for extra_bin in _extra_lmn_bin_copies(primary_set):
            lmn_targets.append(extra_bin)

        for rel_path, payload in staged.items():
            if rel_path == "lmn":
                for lmn_dest in lmn_targets:
                    _atomic_write_file(lmn_dest, payload, mode=exec_mode)
            else:
                _atomic_write_file(pkg_root / rel_path, payload)

        # Clean up obsolete legacy modules & bytecode only when manifest is confirmed complete
        has_complete_pkg_manifest = all(
            req in files_to_verify
            for req in ("lmn_tool/__init__.py", "lmn_tool/core/cli.py", "lmn_tool/commands/update/__init__.py")
        )
        if has_complete_pkg_manifest:
            pkg_dir = pkg_root / "lmn_tool"
            if pkg_dir.is_dir():
                for old_py in pkg_dir.rglob("*.py"):
                    rel_old = str(old_py.relative_to(pkg_root)).replace(os.sep, "/")
                    if rel_old not in files_to_verify:
                        old_py.unlink(missing_ok=True)
                for cache_dir in pkg_dir.rglob("__pycache__"):
                    if cache_dir.is_dir():
                        shutil.rmtree(cache_dir, ignore_errors=True)

        record_event(
            "lmn_update",
            f"{VERSION} -> {latest_version}",
            undo_data={
                "type": "restore_update_backup",
                "backup_zip": str(backup_zip),
                "install_dir": str(pkg_root),
            },
        )
        audit_log("lmn_update", status="ok", details={"from": VERSION, "to": latest_version, "files": len(staged)})
        ok(f"Updated successfully: {VERSION} -> {latest_version} ({len(staged)} file(s) synced)")
        print(f"Backup saved to: {backup_zip}")
        print("Run 'lmn version' to verify the new version.")
        return 0
    except OSError as exc:
        error(f"Could not install update: {exc}")
        return 1


def cmd_update(args: argparse.Namespace) -> int:
    scope = getattr(args, "scope", None) or "core"
    if scope == "core":
        return _update_core(args)
    if scope == "plugins":
        return _update_plugins(args)
    if scope == "all":
        rc_core = _update_core(args)
        rc_plug = _update_plugins(args)
        return 0 if (rc_core == 0 and rc_plug == 0) else (rc_core or rc_plug)
    error("Unknown update target. Use: lmn update [core|plugins|all]")
    return 2


def cmd_all_update(args: argparse.Namespace) -> int:
    """Check Lmn Tool and all installed managed tools, then update after user confirmation."""
    title("Lmn Full Update")
    auto_yes = bool(getattr(args, "yes", False))
    fetcher = _resolve_fetch_update_bytes()
    latest_fetcher = _resolve_fetch_latest_version()

    lmn_has_update = False
    print("Checking Lmn Tool release...")
    try:
        manifest_bytes = fetcher("version.json", max_bytes=512_000)
        manifest = json.loads(manifest_bytes.decode("utf-8"))
        remote_ver = str(manifest.get("version", "")).strip()
        if remote_ver:
            if version_tuple(remote_ver) > version_tuple(VERSION):
                lmn_has_update = True
                print(f"  ↑ Lmn Tool     : {VERSION} -> {remote_ver} (update available)")
            else:
                raw_files = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
                files_map = {"lmn": str(manifest.get("sha256", "")).lower(), **{str(k): str(v).lower() for k, v in raw_files.items()}}
                pkg_root, entry_path = _resolve_install_locations()
                drifted = _detect_drifted_files(pkg_root, entry_path, files_map) if raw_files else []
                if drifted:
                    lmn_has_update = True
                    print(f"  ↑ Lmn Tool     : {VERSION} ({len(drifted)} file(s) out of sync)")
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
                str(spec["name"]): pool.submit(latest_fetcher, spec, 3)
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
        rc = _update_core(argparse.Namespace(check=False, force=False))
        if rc != 0:
            exit_code = rc
        else:
            registry = load_packages()
    elif outdated:
        pkg_root, entry_path = _resolve_install_locations()
        try:
            backup_zip = _create_update_backup(pkg_root, entry_path)
            record_event(
                "all_update_backup",
                f"Pre-update snapshot before updating {len(outdated)} tool(s)",
                undo_data={
                    "type": "restore_update_backup",
                    "backup_zip": str(backup_zip),
                    "install_dir": str(pkg_root),
                },
            )
            print(f"Pre-update backup : {backup_zip}")
        except OSError as exc:
            warn(f"Could not create pre-update backup: {exc}")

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
