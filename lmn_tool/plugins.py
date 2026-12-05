"""Extensible Lmn Tool plugin loader and manager (`lmn plugin install|list|remove|run`)."""

from __future__ import annotations

import argparse
import ast
import importlib.util
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from lmn_tool import VERSION
from lmn_tool.history import record_event
from lmn_tool.utils import DATA_DIR, error, ok, paint, prompt_yes_no, safe_project_name, title, warn

USER_PLUGINS_DIR = DATA_DIR / "plugins"


def _repo_plugins_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "plugins"


def discover_plugins() -> dict[str, dict[str, Any]]:
    plugins: dict[str, dict[str, Any]] = {}
    for folder in (_repo_plugins_dir(), USER_PLUGINS_DIR):
        if not folder.is_dir():
            continue
        for py_file in sorted(folder.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            name = py_file.stem
            desc = "Custom Lmn plugin"
            ver = "1.0.0"
            try:
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
                for node in tree.body:
                    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        for t in node.targets:
                            if isinstance(t, ast.Name):
                                if t.id == "PLUGIN_NAME":
                                    name = node.value.value
                                elif t.id == "PLUGIN_DESCRIPTION":
                                    desc = node.value.value
                                elif t.id == "PLUGIN_VERSION":
                                    ver = node.value.value
            except (OSError, SyntaxError):
                continue
            plugins[name] = {
                "name": name,
                "version": ver,
                "description": desc,
                "path": py_file,
                "builtin": folder == _repo_plugins_dir(),
            }
    return plugins


def run_plugin(name: str, extra_args: list[str]) -> int:
    plugins = discover_plugins()
    spec_info = plugins.get(name)
    if not spec_info:
        error(f"Plugin not found: '{name}'. Run 'lmn plugin list'.")
        return 2
    path: Path = spec_info["path"]
    spec = importlib.util.spec_from_file_location(f"lmn_plugin_{name}", str(path))
    if not spec or not spec.loader:
        error(f"Could not load plugin: {path}")
        return 1
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fn = getattr(mod, "run", None)
    if not callable(fn):
        error(f"Plugin '{name}' must define a callable 'run(args)' function.")
        return 1
    return int(fn(extra_args) or 0)


def cmd_plugin(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "list"
    target = getattr(args, "target", None)
    auto_yes = bool(getattr(args, "yes", False))
    extra = list(getattr(args, "plugin_args", None) or [])

    if action == "list":
        plugins = discover_plugins()
        title("Lmn Plugins")
        if not plugins:
            print("No plugins installed.")
            return 0
        for name, info in sorted(plugins.items()):
            tag = "built-in" if info["builtin"] else "user"
            print(f"  {paint(name, '32;1'):<18} v{info['version']} ({tag}) — {info['description']}")
        print("\nRun a plugin with: lmn plugin run <name> [args...]")
        return 0

    if action == "run":
        if not target:
            error("Usage: lmn plugin run <name> [args...]")
            return 2
        return run_plugin(target, extra)

    if action == "install":
        if not target:
            error("Usage: lmn plugin install <name|path|https://...>")
            return 2
        USER_PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
        src_path = Path(target).expanduser()
        payload_bytes: bytes
        plugin_filename: str

        if src_path.is_file() and src_path.suffix == ".py":
            payload_bytes = src_path.read_bytes()
            plugin_filename = src_path.name
        elif target.startswith("https://"):
            if not auto_yes and not prompt_yes_no(f"Download and install plugin from '{target}'?", default=False):
                print("Cancelled.")
                return 0
            try:
                req = urllib.request.Request(target, headers={"User-Agent": f"lmn-tool/{VERSION}"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    payload_bytes = resp.read(250_000)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                error(f"Could not download plugin: {exc}")
                return 1
            parsed = urllib.parse.urlparse(target)
            plugin_filename = Path(parsed.path).name or "plugin.py"
            if not plugin_filename.endswith(".py"):
                plugin_filename += ".py"
        elif safe_project_name(target):
            # Look up built-in template or remote OPMOPII/Lmn-tool/plugins/<name>.py
            builtin = _repo_plugins_dir() / f"{target}.py"
            if builtin.is_file():
                payload_bytes = builtin.read_bytes()
                plugin_filename = builtin.name
            else:
                if not re.fullmatch(r"[A-Za-z0-9_-]+", target):
                    error("Invalid plugin name.")
                    return 2
                url = f"https://raw.githubusercontent.com/OPMOPII/Lmn-tool/main/plugins/{target}.py"
                if not auto_yes and not prompt_yes_no(f"Install plugin '{target}' from OPMOPII/Lmn-tool?", default=True):
                    print("Cancelled.")
                    return 0
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": f"lmn-tool/{VERSION}"})
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        payload_bytes = resp.read(250_000)
                    plugin_filename = f"{target}.py"
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    error(f"Plugin '{target}' not found locally or on GitHub: {exc}")
                    return 1
        else:
            error("Provide a valid plugin name, .py file path, or HTTPS URL.")
            return 2

        try:
            ast.parse(payload_bytes.decode("utf-8"), filename=plugin_filename)
        except (UnicodeDecodeError, SyntaxError) as exc:
            error(f"Plugin failed Python syntax validation: {exc}")
            return 1

        dest = USER_PLUGINS_DIR / plugin_filename
        dest.write_bytes(payload_bytes)
        record_event(
            "plugin_install",
            plugin_filename.removesuffix(".py"),
            undo_data={"type": "remove_file", "path": str(dest)},
        )
        ok(f"Installed plugin '{plugin_filename.removesuffix('.py')}' -> {dest}")
        return 0

    if action == "remove":
        if not target or not safe_project_name(target):
            error("Usage: lmn plugin remove <name>")
            return 2
        dest = USER_PLUGINS_DIR / f"{target.removesuffix('.py')}.py"
        if not dest.is_file():
            warn(f"User plugin '{target}' is not installed in {USER_PLUGINS_DIR}.")
            return 0
        if not auto_yes and not prompt_yes_no(f"Warning: Remove plugin '{dest.name}'?", default=False):
            print("Cancelled.")
            return 0
        dest.unlink()
        ok(f"Removed plugin: {dest.name}")
        return 0

    error("Unknown plugin action. Use list, install, remove, or run.")
    return 2
