"""Sandbox CLI command handlers (`lmn sandbox python|node`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from lmn_tool.sandbox import SandboxResult, SandboxRunner
from lmn_tool.utils import error, ok, paint, title


def _render_result(result: SandboxResult, as_json: bool = False) -> int:
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
        return 0 if result.success else (result.exit_code or 1)

    title(f"Sandbox ({result.runtime}) [{result.execution_id}]")
    if result.stdout:
        print(paint("stdout:", "36;1"))
        print(result.stdout.rstrip("\n"))
    if result.stderr:
        print(paint("stderr:", "31;1"))
        print(result.stderr.rstrip("\n"))
    if result.timed_out:
        error(f"Timed out after {result.duration_ms} ms")
    elif result.success:
        ok(f"Exited 0 in {result.duration_ms} ms ({', '.join(result.logs)})")
    else:
        error(f"Exited {result.exit_code} in {result.duration_ms} ms")
    return 0 if result.success else (result.exit_code or 1)


def cmd_sandbox(args: argparse.Namespace, *, runner: Optional[SandboxRunner] = None) -> int:
    runtime = getattr(args, "runtime", None)
    if runtime not in {"python", "node"}:
        error("Usage: lmn sandbox <python|node> [-c CODE | FILE]")
        return 2

    code_opt = getattr(args, "code", None)
    target = getattr(args, "target", None)
    timeout = getattr(args, "timeout", None)
    stdin_data = getattr(args, "stdin_data", None)
    as_json = bool(getattr(args, "json", False))
    extra = list(getattr(args, "script_args", None) or [])

    active_runner = runner or SandboxRunner()

    if code_opt is not None:
        code = str(code_opt)
        res = (
            active_runner.run_python(code, stdin_data=stdin_data, timeout=timeout, args=extra)
            if runtime == "python"
            else active_runner.run_node(code, stdin_data=stdin_data, timeout=timeout, args=extra)
        )
        return _render_result(res, as_json=as_json)

    if target:
        candidate = Path(target).expanduser()
        if candidate.is_file():
            res = active_runner.run_file(
                runtime,
                candidate,
                stdin_data=stdin_data,
                timeout=timeout,
                args=extra,
            )
            return _render_result(res, as_json=as_json)
        # If target does not exist on disk and ends with .py/.js/.mjs, report missing file;
        # otherwise treat inline expression/statement conveniently as snippet.
        if candidate.suffix in {".py", ".js", ".mjs", ".cjs"}:
            error(f"Script file not found: {target}")
            return 2
        res = (
            active_runner.run_python(target, stdin_data=stdin_data, timeout=timeout, args=extra)
            if runtime == "python"
            else active_runner.run_node(target, stdin_data=stdin_data, timeout=timeout, args=extra)
        )
        return _render_result(res, as_json=as_json)

    if not sys.stdin.isatty():
        piped = sys.stdin.read()
        if piped.strip():
            res = (
                active_runner.run_python(piped, stdin_data=stdin_data, timeout=timeout, args=extra)
                if runtime == "python"
                else active_runner.run_node(piped, stdin_data=stdin_data, timeout=timeout, args=extra)
            )
            return _render_result(res, as_json=as_json)

    error(f"Usage: lmn sandbox {runtime} -c \"<code>\" | <script>")
    return 2
