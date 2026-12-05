"""Package manager wrapper commands (install, uninstall, update, search, list)."""

from __future__ import annotations

import argparse
import shutil

from lmn_tool.utils import error, is_termux, passthrough, title


def _detect_manager(preferred: str | None = None) -> str | None:
    if preferred and shutil.which(preferred):
        return preferred
    if is_termux() and shutil.which("pkg"):
        return "pkg"
    for candidate in ("pkg", "apt", "apt-get", "pip3", "pip", "npm"):
        if shutil.which(candidate):
            return candidate
    return None


def cmd_pkg_install(args: argparse.Namespace) -> int:
    pm = _detect_manager(getattr(args, "pm", None))
    if not pm:
        error("No supported package manager found (pkg, apt, pip, npm).")
        return 127
    pkgs = args.packages
    if pm in {"pkg", "apt", "apt-get"}:
        return passthrough([pm, "install", "-y", *pkgs])
    if pm in {"pip", "pip3"}:
        return passthrough([pm, "install", *pkgs])
    return passthrough([pm, "install", *pkgs])


def cmd_pkg_uninstall(args: argparse.Namespace) -> int:
    pm = _detect_manager(getattr(args, "pm", None))
    if not pm:
        error("No supported package manager found.")
        return 127
    pkgs = args.packages
    if pm in {"pkg", "apt", "apt-get"}:
        return passthrough([pm, "uninstall", "-y", *pkgs])
    if pm in {"pip", "pip3"}:
        return passthrough([pm, "uninstall", "-y", *pkgs])
    return passthrough([pm, "uninstall", *pkgs])


def cmd_pkg_update(args: argparse.Namespace) -> int:
    pm = _detect_manager(getattr(args, "pm", None))
    if not pm:
        error("No supported package manager found.")
        return 127
    title(f"Updating packages ({pm})")
    if pm == "pkg":
        return passthrough(["pkg", "upgrade", "-y"])
    if pm in {"apt", "apt-get"}:
        return passthrough([pm, "update"])
    if pm == "npm":
        return passthrough(["npm", "update"])
    return passthrough([pm, "list", "--outdated"])


def cmd_pkg_search(args: argparse.Namespace) -> int:
    pm = _detect_manager(getattr(args, "pm", None))
    if not pm:
        error("No supported package manager found.")
        return 127
    query = args.query
    if pm == "pkg":
        return passthrough(["pkg", "search", query])
    if pm in {"apt", "apt-get"}:
        return passthrough(["apt-cache", "search", query])
    return passthrough([pm, "search", query])


def cmd_pkg_list(args: argparse.Namespace) -> int:
    pm = _detect_manager(getattr(args, "pm", None))
    if not pm:
        error("No supported package manager found.")
        return 127
    title(f"Installed packages ({pm})")
    if pm == "pkg":
        return passthrough(["pkg", "list-installed"])
    if pm in {"apt", "apt-get"}:
        return passthrough(["apt", "list", "--installed"])
    return passthrough([pm, "list"])
