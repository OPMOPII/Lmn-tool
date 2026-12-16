"""Action history tracking and safe undo support."""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Optional

from lmn_tool.utils import DATA_DIR, error, ok, paint, prompt_yes_no, title, warn

HISTORY_FILE = DATA_DIR / "history.json"
MAX_HISTORY_ENTRIES = 200


def _load_history() -> list[dict[str, Any]]:
    if not HISTORY_FILE.is_file():
        return []
    try:
        raw = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_history(entries: list[dict[str, Any]]) -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(
        json.dumps(entries[-MAX_HISTORY_ENTRIES:], indent=2) + "\n",
        encoding="utf-8",
    )


def record_event(
    kind: str,
    summary: str,
    *,
    undo_data: Optional[dict[str, Any]] = None,
) -> None:
    entries = _load_history()
    entries.append(
        {
            "timestamp": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "summary": summary,
            "undo": undo_data or {},
            "undone": False,
        }
    )
    _save_history(entries)


def cmd_history(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "list"
    if action == "undo":
        return cmd_history_undo(args)

    entries = _load_history()
    title("Lmn Activity History")
    if not entries:
        print("No recorded actions yet. Create a project, install a tool, or run a backup.")
        return 0

    limit = max(1, int(getattr(args, "limit", 25) or 25))
    shown = list(reversed(entries[-limit:]))
    for idx, item in enumerate(shown, 1):
        ts = item.get("timestamp", "")
        kind = str(item.get("kind", "action"))
        summary = str(item.get("summary", ""))
        undone_tag = paint(" [undone]", "33") if item.get("undone") else ""
        print(f"  {idx:>2}. [{ts}] {paint(kind, '36;1')} — {summary}{undone_tag}")
    print("\nTip: Run 'lmn history undo' to undo the most recent reversible change.")
    return 0


def cmd_history_undo(args: argparse.Namespace) -> int:
    entries = _load_history()
    target_idx: Optional[int] = None
    for idx in range(len(entries) - 1, -1, -1):
        item = entries[idx]
        if not item.get("undone") and isinstance(item.get("undo"), dict) and item["undo"].get("type"):
            target_idx = idx
            break

    if target_idx is None:
        warn("No reversible actions found in history.")
        return 0

    item = entries[target_idx]
    undo = item["undo"]
    utype = undo.get("type")
    auto_yes = bool(getattr(args, "yes", False))

    title("Undo Last Action")
    print(f"Action : {item.get('kind')} — {item.get('summary')}")
    print(f"Time   : {item.get('timestamp')}")

    if utype == "remove_dir":
        target = Path(str(undo.get("path", "")))
        if not target.exists():
            warn(f"Directory already absent: {target}")
            entries[target_idx]["undone"] = True
            _save_history(entries)
            return 0
        if not auto_yes and not prompt_yes_no(f"Delete created directory '{target}'?", default=False):
            print("Undo cancelled.")
            return 0
        shutil.rmtree(target)
        entries[target_idx]["undone"] = True
        _save_history(entries)
        ok(f"Undone: removed {target}")
        return 0

    if utype == "remove_file":
        target = Path(str(undo.get("path", "")))
        if not target.exists():
            warn(f"File already absent: {target}")
            entries[target_idx]["undone"] = True
            _save_history(entries)
            return 0
        if not auto_yes and not prompt_yes_no(f"Remove file '{target}'?", default=False):
            print("Undo cancelled.")
            return 0
        target.unlink()
        entries[target_idx]["undone"] = True
        _save_history(entries)
        ok(f"Undone: removed {target}")
        return 0

    if utype == "restore_update_backup":
        backup_zip = Path(str(undo.get("backup_zip", "")))
        install_dir = Path(str(undo.get("install_dir", "")))
        if not backup_zip.is_file():
            error(f"Backup archive not found: {backup_zip}")
            return 1
        if not auto_yes and not prompt_yes_no(
            f"Restore files from '{backup_zip.name}' into '{install_dir}'?",
            default=False,
        ):
            print("Undo cancelled.")
            return 0
        with zipfile.ZipFile(backup_zip, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                rel = Path(member.filename)
                if rel.is_absolute() or ".." in rel.parts:
                    continue
                dest = (install_dir / rel).resolve()
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(member.filename))
        entries[target_idx]["undone"] = True
        _save_history(entries)
        ok(f"Restored files from {backup_zip.name}")
        return 0

    if utype == "remove_tool":
        pkg_name = str(undo.get("package", ""))
        if not pkg_name:
            return 1
        from argparse import Namespace
        from lmn_tool.installer import cmd_remove

        rc = cmd_remove(Namespace(packages=[pkg_name], yes=auto_yes, pm=None))
        if rc == 0:
            entries[target_idx]["undone"] = True
            _save_history(entries)
        return rc

    if utype == "reinstall_tool":
        pkg_name = str(undo.get("package", ""))
        if not pkg_name:
            return 1
        from lmn_tool.installer import install_package_by_name

        rc = install_package_by_name(pkg_name, auto_yes=auto_yes)
        if rc == 0:
            entries[target_idx]["undone"] = True
            _save_history(entries)
        return rc

    warn(f"Action type '{utype}' cannot be automatically undone.")
    return 0
