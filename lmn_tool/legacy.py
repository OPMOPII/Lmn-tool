"""Backwards-compatible utility commands preserved from Lmn Tool v1.x."""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import os
import random
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

from lmn_tool.utils import (
    BACKUPS_DIR,
    CACHE_DIR,
    DATA_DIR,
    NOTES_FILE,
    error,
    human_bytes,
    is_relative_to,
    ok,
    title,
    warn,
)


def cmd_clean(args: argparse.Namespace) -> int:
    if getattr(args, "action", None) == "smart":
        from lmn_tool.ops import cmd_clean_smart
        return cmd_clean_smart(args)

    title("Lmn Tool cache cleanup")
    if not CACHE_DIR.exists():
        print("Nothing to clean. Lmn Tool's own cache folder does not exist.")
        return 0
    try:
        files = list(CACHE_DIR.rglob("*"))
        total = 0
        for item in files:
            try:
                if item.is_file() and not item.is_symlink():
                    total += item.stat().st_size
            except OSError:
                pass
        print(f"Target: {CACHE_DIR}")
        print(f"Approximate files/folders: {len(files)}")
        print(f"Approximate file size: {human_bytes(total)}")
        if not getattr(args, "yes", False):
            answer = input("Delete only this Lmn Tool cache? [y/N]: ").strip().lower()
            if answer not in {"y", "yes"}:
                print("Cancelled; nothing was deleted.")
                return 0
        shutil.rmtree(CACHE_DIR)
        ok("Lmn Tool cache removed.")
        return 0
    except (OSError, EOFError, KeyboardInterrupt) as exc:
        error(f"Cleanup cancelled or failed: {exc}")
        return 1


def cmd_git(args: argparse.Namespace) -> int:
    if not shutil.which("git"):
        error("Git is not installed. In Termux, install it with: pkg install git")
        return 127
    git_args = getattr(args, "git_args", None) or ["status"]
    try:
        result = subprocess.run(["git", *git_args], check=False)
        return result.returncode
    except OSError as exc:
        error(f"Could not run Git: {exc}")
        return 1


def cmd_backup(args: argparse.Namespace) -> int:
    raw_arg = getattr(args, "path", None)
    if not raw_arg:
        error("Usage: lmn backup <path|auto|restore> [archive]")
        return 2
    if raw_arg == "auto":
        from lmn_tool.ops import cmd_backup_auto
        return cmd_backup_auto(args)
    if raw_arg == "restore":
        from lmn_tool.ops import cmd_backup_restore
        return cmd_backup_restore(args)

    raw_source = Path(raw_arg).expanduser()
    if raw_source.is_symlink():
        error("Backing up a symbolic link directly is not supported.")
        return 2
    source = raw_source.resolve()
    if not source.exists():
        error(f"Source does not exist: {source}")
        return 2
    try:
        BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = source.name or "root"
        destination = BACKUPS_DIR / f"{safe_name}_{stamp}.zip"
        if source.is_dir() and is_relative_to(destination, source):
            error("Backup destination is inside the source folder; choose another source or move LmnBackups.")
            return 2
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            if source.is_file():
                archive.write(source, arcname=source.name)
            else:
                for item in source.rglob("*"):
                    if item.is_symlink() or not item.is_file():
                        continue
                    if any(
                        part in {".git", "__pycache__", ".venv", "node_modules"}
                        for part in item.relative_to(source).parts
                    ):
                        continue
                    archive.write(item, arcname=str(Path(source.name) / item.relative_to(source)))
        ok(f"Backup created: {destination}")
        print(f"Size: {human_bytes(destination.stat().st_size)}")
        return 0
    except (OSError, zipfile.BadZipFile) as exc:
        error(f"Backup failed: {exc}")
        return 1


def cmd_notes(args: argparse.Namespace) -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    action = getattr(args, "action", None) or "add"
    text_parts = getattr(args, "text", None) or []
    if action == "add":
        content = " ".join(text_parts).strip()
        if not content:
            try:
                content = input("Note: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nCancelled.")
                return 130
        if not content:
            warn("Empty note was not saved.")
            return 0
        stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with NOTES_FILE.open("a", encoding="utf-8") as handle:
                handle.write(f"[{stamp}] {content}\n")
            ok("Note saved.")
            return 0
        except OSError as exc:
            error(f"Could not save note: {exc}")
            return 1
    if action == "list":
        if not NOTES_FILE.exists():
            print("No notes yet. Add one with: lmn notes add Your note")
            return 0
        try:
            lines = NOTES_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            if not lines:
                print("No notes yet.")
            else:
                for index, line in enumerate(lines, 1):
                    print(f"{index:>3}. {line}")
            return 0
        except OSError as exc:
            error(f"Could not read notes: {exc}")
            return 1
    if action == "search":
        keyword = " ".join(text_parts).strip()
        if not keyword:
            error("Usage: lmn notes search KEYWORD")
            return 2
        if not NOTES_FILE.exists():
            print("No notes found.")
            return 0
        matches = [
            line
            for line in NOTES_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
            if keyword.casefold() in line.casefold()
        ]
        print("\n".join(matches) if matches else "No matching notes.")
        return 0
    if action == "clear":
        if not NOTES_FILE.exists():
            print("No notes to clear.")
            return 0
        if not getattr(args, "yes", False):
            answer = input("Delete all Lmn notes? [y/N]: ").strip().lower()
            if answer not in {"y", "yes"}:
                print("Cancelled.")
                return 0
        NOTES_FILE.unlink(missing_ok=True)
        ok("Notes cleared.")
        return 0
    error("Unknown notes action. Use add, list, search, or clear.")
    return 2


def cmd_timer(args: argparse.Namespace) -> int:
    seconds = args.seconds
    if seconds < 0 or seconds > 86400:
        error("Timer duration must be between 0 and 86400 seconds (24 hours).")
        return 2
    try:
        while seconds > 0:
            mins, secs = divmod(seconds, 60)
            print(f"\rTime left: {mins:02d}:{secs:02d}", end="", flush=True)
            time.sleep(1)
            seconds -= 1
        print("\rTimer finished!       ")
        return 0
    except KeyboardInterrupt:
        print("\nTimer cancelled.")
        return 130


def cmd_random(args: argparse.Namespace) -> int:
    if args.minimum > args.maximum:
        error("MIN must be less than or equal to MAX.")
        return 2
    print(random.randint(args.minimum, args.maximum))
    return 0


def cmd_size(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser()
    if not path.exists():
        error(f"Path does not exist: {path}")
        return 2
    total = 0
    file_count = 0
    if path.is_file():
        total = path.stat().st_size
        file_count = 1
    else:
        for root, dirs, files in os.walk(path, followlinks=False):
            dirs[:] = [name for name in dirs if not (Path(root) / name).is_symlink()]
            for name in files:
                item = Path(root) / name
                try:
                    if not item.is_symlink():
                        total += item.stat().st_size
                        file_count += 1
                except OSError:
                    pass
    print(f"Path  : {path.resolve()}")
    print(f"Files : {file_count}")
    print(f"Size  : {human_bytes(total)}")
    return 0


def cmd_tree(args: argparse.Namespace) -> int:
    root = Path(args.path).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        error(f"Not a directory: {root}")
        return 2
    print(f"{root.name or root}")
    shown = 0
    truncated = False

    def walk(folder: Path, prefix: str, depth: int) -> None:
        nonlocal shown, truncated
        if depth >= args.depth or shown >= args.limit:
            return
        try:
            entries = sorted(folder.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
        except OSError:
            return
        for index, item in enumerate(entries):
            if shown >= args.limit:
                truncated = True
                return
            last = index == len(entries) - 1
            suffix = "/" if item.is_dir() and not item.is_symlink() else ""
            print(prefix + ("└── " if last else "├── ") + item.name + suffix)
            shown += 1
            if item.is_dir() and not item.is_symlink():
                walk(item, prefix + ("    " if last else "│   "), depth + 1)

    walk(root, "", 0)
    if truncated:
        warn(f"Output limited to {args.limit} entries.")
    return 0


def cmd_hash(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser()
    if not path.is_file():
        error(f"Not a file: {path}")
        return 2
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        print(f"SHA256  {digest.hexdigest()}  {path}")
        return 0
    except OSError as exc:
        error(f"Could not read file: {exc}")
        return 1


def cmd_date(args: argparse.Namespace) -> int:
    now = _dt.datetime.now(_dt.timezone.utc) if getattr(args, "utc", False) else _dt.datetime.now().astimezone()
    print(now.strftime("%Y-%m-%d %H:%M:%S %Z"))
    return 0
