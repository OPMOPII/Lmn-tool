"""Python developer workflow and sandbox shortcut (`lmn python`)."""

from __future__ import annotations

import argparse
import platform
import shutil
import sys

from lmn_tool.commands.sandbox import cmd_sandbox
from lmn_tool.sandbox import SandboxRunner
from lmn_tool.utils import ok, title


def cmd_python(args: argparse.Namespace) -> int:
    code = getattr(args, "code", None)
    target = getattr(args, "target", None)
    if code is not None or target is not None:
        ns = argparse.Namespace(
            runtime="python",
            code=code,
            target=target,
            timeout=getattr(args, "timeout", None),
            stdin_data=None,
            json=bool(getattr(args, "json", False)),
            script_args=list(getattr(args, "script_args", None) or []),
        )
        return cmd_sandbox(ns, runner=SandboxRunner())

    title("Python Environment")
    print(f"Executable : {sys.executable}")
    print(f"Version    : {platform.python_version()}")
    print(f"pip        : {shutil.which('pip3') or shutil.which('pip') or 'not installed'}")
    print(f"virtualenv : {shutil.which('virtualenv') or 'built-in venv'}")
    ok("Run isolated code anytime with: lmn sandbox python -c \"print('hello')\"")
    return 0
