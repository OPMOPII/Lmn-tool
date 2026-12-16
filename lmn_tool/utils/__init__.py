"""Shared filesystem, formatting, configuration, and subprocess helpers."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any, Optional, Sequence

from lmn_tool import APP_NAME, VERSION

HOME = Path.home()
DATA_DIR = HOME / ".local" / "share" / "lmn-tool"
CONFIG_DIR = HOME / ".config" / "lmn-tool"
CONFIG_FILE = CONFIG_DIR / "config.json"
CACHE_DIR = HOME / ".cache" / "lmn-tool"
LOGS_DIR = DATA_DIR / "logs"
NOTES_FILE = DATA_DIR / "notes.txt"
PROJECTS_DIR = HOME / "Projects"
BACKUPS_DIR = HOME / "LmnBackups"

DEFAULT_CONFIG: dict[str, Any] = {
    "projects_dir": str(PROJECTS_DIR),
    "default_branch": "main",
    "ai_model": "gemini-4-hydrogen",
    "package_prefix": "com.lmn",
    "color": True,
    "mcp_enabled": True,
    "mcp_host": "127.0.0.1",
    "mcp_port": 8765,
    "mcp_mode": "local",
    "mcp_require_auth": False,
    "mcp_behind_proxy": False,
    "mcp_tls_cert": "",
    "mcp_tls_key": "",
    "mcp_rate_limit_rpm": 60,
    "mcp_sensitive_approval": "remote",
    "mcp_cors_origins": [],
    "sandbox_timeout": 10,
    "sandbox_allow_network": False,
    "strict_plugin_permissions": True,
    "bridge_enabled": True,
    "allowed_dangerous_commands": [],
}

_USE_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def get_terminal_width() -> int:
    """Return current terminal column width with a mobile-friendly fallback."""
    env_cols = os.environ.get("COLUMNS", "").strip()
    if env_cols.isdigit():
        return max(32, int(env_cols))
    cols = shutil.get_terminal_size(fallback=(48, 24)).columns
    return max(32, cols)


def paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _USE_COLOR else text


def ok(message: str) -> None:
    print(paint("[OK] ", "32;1") + message)


def warn(message: str) -> None:
    print(paint("[!]  ", "33;1") + message)


def error(message: str) -> None:
    print(paint("[ERR] ", "31;1") + message, file=sys.stderr)


def info_line(message: str) -> None:
    print(paint("[*]  ", "36;1") + message)


def title(message: str) -> None:
    cols = get_terminal_width()
    line_len = min(max(12, len(message)), max(16, cols - 2))
    print("\n" + paint(message, "36;1"))
    print(paint("─" * line_len, "36"))


def wrap_indented(text: str, indent: str = "  ", width: Optional[int] = None) -> str:
    cols = width if width is not None else get_terminal_width()
    target_width = max(24, cols - 1)
    return textwrap.fill(
        text,
        width=target_width,
        initial_indent=indent,
        subsequent_indent=indent,
    )


def show_banner() -> None:
    cols = get_terminal_width()
    if cols >= 44:
        print(
            paint(
                r""" _                _____           _
| |    _ __ ___  |_   _|__   ___ | |
| |   | '_ ` _ \   | |/ _ \ / _ \| |
| |___| | | | | |  | | (_) | (_) | |
|_____|_| |_| |_|  |_|\___/ \___/|_|""",
                "35;1",
            )
        )
        print(paint(f"{APP_NAME} v{VERSION}", "36;1"))
    else:
        print(paint(f"== {APP_NAME} v{VERSION} ==", "35;1"))
        print(paint("Termux & Linux Developer CLI", "36"))


def is_termux() -> bool:
    return os.environ.get("PREFIX", "").startswith("/data/data/com.termux")


def human_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def run_command(
    args: Sequence[str],
    timeout: int = 12,
    cwd: Optional[Path] = None,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a command safely without a shell."""
    if capture:
        return subprocess.run(
            list(args),
            cwd=str(cwd) if cwd else None,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
    return subprocess.run(list(args), cwd=str(cwd) if cwd else None, check=False)


def passthrough(args: Sequence[str], cwd: Optional[Path] = None) -> int:
    executable = shutil.which(args[0])
    if not executable:
        error(f"Command not found: {args[0]}")
        return 127
    try:
        result = subprocess.run([executable, *args[1:]], cwd=str(cwd) if cwd else None, check=False)
        return result.returncode
    except OSError as exc:
        error(f"Could not execute {args[0]}: {exc}")
        return 1


def safe_project_name(name: str) -> bool:
    return bool(
        name
        and name not in {".", ".."}
        and "/" not in name
        and "\\" not in name
        and "\x00" not in name
    )


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def load_config() -> dict[str, Any]:
    config = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.is_file():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                config.update(raw)
        except (OSError, json.JSONDecodeError):
            pass
    return config


def save_config(config: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def get_projects_root() -> Path:
    cfg = load_config()
    raw = str(cfg.get("projects_dir") or PROJECTS_DIR)
    return Path(raw).expanduser().resolve()


def prompt_choice(prompt_text: str, options: Sequence[str], default_index: int = 0) -> str:
    print(f"\n{paint(prompt_text, '36;1')}")
    for idx, opt in enumerate(options, 1):
        marker = " (default)" if idx - 1 == default_index else ""
        print(f"  {paint(str(idx), '33;1')}. {opt}{marker}")
    while True:
        try:
            raw = input(f"Choose [1-{len(options)}] (default {default_index + 1}): ").strip()
        except (EOFError, KeyboardInterrupt):
            raise KeyboardInterrupt
        if not raw:
            return options[default_index]
        if raw.isdigit():
            pos = int(raw) - 1
            if 0 <= pos < len(options):
                return options[pos]
        for opt in options:
            if opt.lower() == raw.lower():
                return opt
        warn(f"Please enter a number between 1 and {len(options)}.")


def prompt_yes_no(question: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    try:
        raw = input(f"{question} [{hint}]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        raise KeyboardInterrupt
    if not raw:
        return default
    return raw in {"y", "yes", "1", "true"}


def prompt_text(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        raw = input(f"{question}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        raise KeyboardInterrupt
    return raw or default
