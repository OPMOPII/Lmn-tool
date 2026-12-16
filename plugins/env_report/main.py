"""Built-in folder plugin: env-report."""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
from typing import Any


def run(args: list[str], ctx: Any = None) -> int:
    cwd = Path.cwd()
    files = list(cwd.iterdir()) if cwd.is_dir() else []
    report = {
        "plugin": ctx.plugin_name if ctx else "env-report",
        "system": platform.system(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cwd": str(cwd),
        "entries_in_cwd": len(files),
        "termux": bool(os.environ.get("TERMUX_VERSION") or "/com.termux" in os.environ.get("PREFIX", "")),
    }
    if "--json" in args:
        print(json.dumps(report, indent=2))
        return 0
    print(f"Environment Report ({report['plugin']})")
    print(f"  OS      : {report['system']} ({report['machine']})")
    print(f"  Python  : {report['python']}")
    print(f"  Termux  : {'yes' if report['termux'] else 'no'}")
    print(f"  CWD     : {report['cwd']} ({report['entries_in_cwd']} entries)")
    return 0
