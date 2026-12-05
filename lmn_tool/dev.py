"""Development workflow commands: Flutter and Web helpers."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from lmn_tool.installer import ensure_tool_installed
from lmn_tool.utils import error, info_line, passthrough, title


def cmd_flutter(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "doctor"
    extra = list(getattr(args, "flutter_args", None) or [])

    if not shutil.which("flutter"):
        if not ensure_tool_installed("flutter"):
            error("Flutter SDK is required. Install it with: lmn install flutter")
            return 127

    if action in {"doctor", "devices", "run", "clean"}:
        return passthrough(["flutter", action, *extra])
    if action == "build":
        target = extra if extra else ["apk"]
        return passthrough(["flutter", "build", *target])
    return passthrough(["flutter", action, *extra])


def cmd_web(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "serve"
    extra = list(getattr(args, "web_args", None) or [])
    cwd = Path.cwd()
    pkg_json = cwd / "package.json"

    if action == "serve":
        port = "8080"
        target_dir = "."
        for i, tok in enumerate(extra):
            if tok in {"-p", "--port"} and i + 1 < len(extra):
                port = extra[i + 1]
            elif not tok.startswith("-") and i == 0:
                target_dir = tok
        if (cwd / "dist").is_dir() and target_dir == ".":
            target_dir = "dist"
        title(f"Serving {target_dir} on http://127.0.0.1:{port}")
        return passthrough([sys.executable, "-m", "http.server", port, "--directory", target_dir])

    if pkg_json.is_file():
        npm_bin = shutil.which("npm")
        if not npm_bin:
            if not ensure_tool_installed("node"):
                error("Node.js/npm is required for package.json scripts. Run: lmn install node")
                return 127
        try:
            scripts = (json.loads(pkg_json.read_text(encoding="utf-8")) or {}).get("scripts", {})
        except (OSError, json.JSONDecodeError):
            scripts = {}
        if action in scripts:
            return passthrough(["npm", "run", action, *extra])
        info_line(f"Script '{action}' not found in package.json; available: {', '.join(scripts) or 'none'}")
        return 2

    error("No package.json found in current directory. Use 'lmn web serve' for static HTML/CSS/JS.")
    return 2
