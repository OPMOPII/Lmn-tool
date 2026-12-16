"""Isolated execution sandbox for Python and Node.js snippets and scripts."""

from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from lmn_tool.core.config import ConfigManager
from lmn_tool.core.logger import audit_log, get_logger, redact_secrets
from lmn_tool.core.security import SecurityPolicy
from lmn_tool.utils import LOGS_DIR

try:
    import resource
except ImportError:  # pragma: no cover - non-POSIX
    resource = None  # type: ignore[assignment]

logger = get_logger("lmn_tool.sandbox")


@dataclass(frozen=True)
class SandboxConfig:
    timeout_seconds: int = 10
    max_output_bytes: int = 65_536
    max_file_bytes: int = 5 * 1024 * 1024
    max_cpu_seconds: int = 15
    allow_network: bool = False


@dataclass
class SandboxResult:
    execution_id: str
    runtime: str
    success: bool
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: int
    logs: list[str] = field(default_factory=list)
    blocked_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _decode_stream(raw: bytes | str | None, max_bytes: int) -> tuple[str, bool]:
    if raw is None:
        return "", False
    if isinstance(raw, str):
        encoded = raw.encode("utf-8", errors="replace")
    else:
        encoded = raw
    truncated = len(encoded) > max_bytes
    text = encoded[:max_bytes].decode("utf-8", errors="replace")
    return redact_secrets(text), truncated


class SandboxRunner:
    """Executes Python or Node code inside a temporary, secret-stripped sandbox."""

    def __init__(
        self,
        security_policy: Optional[SecurityPolicy] = None,
        config_manager: Optional[ConfigManager] = None,
        sandbox_log_dir: Optional[Path] = None,
    ) -> None:
        self.config_manager = config_manager or ConfigManager()
        self.security_policy = security_policy or SecurityPolicy(config_manager=self.config_manager)
        self.sandbox_log_dir = sandbox_log_dir or LOGS_DIR

    def _effective_config(self, timeout_override: Optional[int] = None) -> SandboxConfig:
        cfg = self.config_manager.load()
        timeout = timeout_override if timeout_override is not None else cfg.sandbox_timeout
        timeout = max(1, min(120, int(timeout)))
        return SandboxConfig(
            timeout_seconds=timeout,
            max_cpu_seconds=max(timeout + 2, 10),
            allow_network=cfg.sandbox_allow_network,
        )

    def _record_sandbox_log(self, result: SandboxResult) -> None:
        try:
            self.sandbox_log_dir.mkdir(parents=True, exist_ok=True)
            log_file = self.sandbox_log_dir / "sandbox.jsonl"
            entry = {
                "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "execution_id": result.execution_id,
                "runtime": result.runtime,
                "success": result.success,
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "duration_ms": result.duration_ms,
                "blocked_reason": result.blocked_reason,
                "logs": result.logs,
            }
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except OSError:
            pass
        audit_log(
            "sandbox_execute",
            actor=f"sandbox:{result.runtime}",
            status="ok" if result.success else ("timeout" if result.timed_out else "failed"),
            details={
                "execution_id": result.execution_id,
                "exit_code": result.exit_code,
                "duration_ms": result.duration_ms,
            },
        )

    def _make_preexec(self, cfg: SandboxConfig):
        if resource is None or os.name != "posix":
            return None

        def _limits() -> None:
            try:
                resource.setrlimit(resource.RLIMIT_CPU, (cfg.max_cpu_seconds, cfg.max_cpu_seconds))
            except (OSError, ValueError):
                pass
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (cfg.max_file_bytes, cfg.max_file_bytes))
            except (OSError, ValueError):
                pass

        return _limits

    def run_python(
        self,
        code: str,
        *,
        stdin_data: Optional[str] = None,
        timeout: Optional[int] = None,
        args: Optional[list[str]] = None,
    ) -> SandboxResult:
        return self._execute("python", code, stdin_data=stdin_data, timeout=timeout, args=args)

    def run_node(
        self,
        code: str,
        *,
        stdin_data: Optional[str] = None,
        timeout: Optional[int] = None,
        args: Optional[list[str]] = None,
    ) -> SandboxResult:
        return self._execute("node", code, stdin_data=stdin_data, timeout=timeout, args=args)

    def run_file(
        self,
        runtime: str,
        file_path: Path,
        *,
        base_dir: Optional[Path] = None,
        stdin_data: Optional[str] = None,
        timeout: Optional[int] = None,
        args: Optional[list[str]] = None,
    ) -> SandboxResult:
        exec_id = uuid.uuid4().hex[:12]
        resolved = file_path.expanduser().resolve()
        if base_dir is not None and not self.security_policy.is_path_within(resolved, base_dir):
            res = SandboxResult(
                execution_id=exec_id,
                runtime=runtime,
                success=False,
                exit_code=1,
                stdout="",
                stderr=f"Access denied: path '{file_path}' escapes workspace boundary '{base_dir}'.",
                timed_out=False,
                duration_ms=0,
                logs=["path_boundary_blocked"],
                blocked_reason="path_outside_workspace",
            )
            self._record_sandbox_log(res)
            return res
        if not resolved.is_file():
            res = SandboxResult(
                execution_id=exec_id,
                runtime=runtime,
                success=False,
                exit_code=2,
                stdout="",
                stderr=f"Script file not found: {file_path}",
                timed_out=False,
                duration_ms=0,
                logs=["file_not_found"],
            )
            self._record_sandbox_log(res)
            return res
        if resolved.stat().st_size > 512_000:
            res = SandboxResult(
                execution_id=exec_id,
                runtime=runtime,
                success=False,
                exit_code=1,
                stdout="",
                stderr="Script file exceeds 512 KB sandbox input limit.",
                timed_out=False,
                duration_ms=0,
                logs=["input_too_large"],
                blocked_reason="input_too_large",
            )
            self._record_sandbox_log(res)
            return res
        source = resolved.read_text(encoding="utf-8", errors="replace")
        return self._execute(runtime, source, stdin_data=stdin_data, timeout=timeout, args=args)

    def _execute(
        self,
        runtime: str,
        code: str,
        *,
        stdin_data: Optional[str] = None,
        timeout: Optional[int] = None,
        args: Optional[list[str]] = None,
    ) -> SandboxResult:
        exec_id = uuid.uuid4().hex[:12]
        cfg = self._effective_config(timeout)
        logs: list[str] = [f"runtime={runtime}", f"timeout={cfg.timeout_seconds}s"]

        if not code.strip():
            res = SandboxResult(
                execution_id=exec_id,
                runtime=runtime,
                success=False,
                exit_code=2,
                stdout="",
                stderr="No source code provided to sandbox.",
                timed_out=False,
                duration_ms=0,
                logs=[*logs, "empty_code"],
            )
            self._record_sandbox_log(res)
            return res

        if runtime == "python":
            binary = sys.executable or shutil.which("python3") or shutil.which("python")
            if not binary:
                res = SandboxResult(exec_id, runtime, False, 127, "", "Python interpreter not found.", False, 0, [*logs, "missing_runtime"])
                self._record_sandbox_log(res)
                return res
            script_name = "sandbox_main.py"
            cmd_prefix = [binary, "-I"]
        elif runtime == "node":
            binary = shutil.which("node")
            if not binary:
                res = SandboxResult(exec_id, runtime, False, 127, "", "Node.js binary not found. Install via: lmn install node", False, 0, [*logs, "missing_runtime"])
                self._record_sandbox_log(res)
                return res
            script_name = "sandbox_main.mjs"
            cmd_prefix = [binary, "--max-old-space-size=256"]
        else:
            res = SandboxResult(exec_id, runtime, False, 2, "", f"Unsupported sandbox runtime: {runtime}", False, 0, [*logs, "unsupported_runtime"])
            self._record_sandbox_log(res)
            return res

        with tempfile.TemporaryDirectory(prefix=f"lmn-sbx-{exec_id}-") as tmp_dir:
            tmp_path = Path(tmp_dir)
            script_path = tmp_path / script_name
            script_path.write_text(code, encoding="utf-8")

            env = self.security_policy.build_sandbox_env()
            env["HOME"] = str(tmp_path)
            env["TMPDIR"] = str(tmp_path)
            env["TEMP"] = str(tmp_path)
            env["TMP"] = str(tmp_path)
            env["LMN_SANDBOX"] = "1"
            env["LMN_SANDBOX_ID"] = exec_id
            env["LMN_SANDBOX_NETWORK"] = "1" if cfg.allow_network else "0"

            if not cfg.allow_network and runtime == "python":
                prelude_path = tmp_path / "_lmn_py_prelude.py"
                prelude_path.write_text(
                    "import runpy, socket, sys\n"
                    "def _blocked_net(*_args, **_kwargs):\n"
                    "    raise PermissionError('Network access is disabled in Lmn Sandbox.')\n"
                    "class _BlockedSocket:\n"
                    "    def __init__(self, *args, **kwargs):\n"
                    "        _blocked_net()\n"
                    "socket.socket = _BlockedSocket\n"
                    "socket.create_connection = _blocked_net\n"
                    "if hasattr(socket, 'socketpair'):\n"
                    "    socket.socketpair = _blocked_net\n"
                    "target = sys.argv[1]\n"
                    "sys.argv = [target, *sys.argv[2:]]\n"
                    "runpy.run_path(target, run_name='__main__')\n",
                    encoding="utf-8",
                )
                cmd = [*cmd_prefix, str(prelude_path), str(script_path), *(args or [])]
                logs.append("network=blocked")
            elif not cfg.allow_network and runtime == "node":
                prelude_cjs = tmp_path / "_lmn_node_prelude.cjs"
                prelude_cjs.write_text(
                    "'use strict';\n"
                    "const mod = require('module');\n"
                    "const net = require('net');\n"
                    "const tls = require('tls');\n"
                    "const http = require('http');\n"
                    "const https = require('https');\n"
                    "const dgram = require('dgram');\n"
                    "function blocked() {\n"
                    "  const err = new Error('Network access is disabled in Lmn Sandbox.');\n"
                    "  err.code = 'ERR_SANDBOX_NETWORK_BLOCKED';\n"
                    "  throw err;\n"
                    "}\n"
                    "net.Socket.prototype.connect = blocked;\n"
                    "net.connect = blocked;\n"
                    "net.createConnection = blocked;\n"
                    "tls.connect = blocked;\n"
                    "http.request = blocked;\n"
                    "http.get = blocked;\n"
                    "https.request = blocked;\n"
                    "https.get = blocked;\n"
                    "dgram.createSocket = blocked;\n"
                    "if (typeof mod.syncBuiltinESMExports === 'function') {\n"
                    "  mod.syncBuiltinESMExports();\n"
                    "}\n"
                    "if (typeof globalThis.fetch === 'function') {\n"
                    "  globalThis.fetch = async () => blocked();\n"
                    "}\n",
                    encoding="utf-8",
                )
                cmd = [*cmd_prefix, "-r", str(prelude_cjs), str(script_path), *(args or [])]
                logs.append("network=blocked")
            else:
                cmd = [*cmd_prefix, str(script_path), *(args or [])]
                logs.append("network=allowed" if cfg.allow_network else "network=blocked")

            logs.append(f"isolated_dir={tmp_path.name}")
            started = time.monotonic()

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(tmp_path),
                    env=env,
                    input=stdin_data,
                    capture_output=True,
                    text=True,
                    timeout=cfg.timeout_seconds,
                    preexec_fn=self._make_preexec(cfg),
                    check=False,
                )
                duration_ms = int((time.monotonic() - started) * 1000)
                out_text, out_trunc = _decode_stream(proc.stdout, cfg.max_output_bytes)
                err_text, err_trunc = _decode_stream(proc.stderr, cfg.max_output_bytes)
                if out_trunc:
                    logs.append("stdout_truncated")
                if err_trunc:
                    logs.append("stderr_truncated")
                logs.append(f"exit_code={proc.returncode}")
                res = SandboxResult(
                    execution_id=exec_id,
                    runtime=runtime,
                    success=(proc.returncode == 0),
                    exit_code=proc.returncode,
                    stdout=out_text,
                    stderr=err_text,
                    timed_out=False,
                    duration_ms=duration_ms,
                    logs=logs,
                )
            except subprocess.TimeoutExpired as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                out_text, _ = _decode_stream(exc.stdout, cfg.max_output_bytes)
                err_text, _ = _decode_stream(exc.stderr, cfg.max_output_bytes)
                timeout_msg = f"Execution timed out after {cfg.timeout_seconds}s."
                combined_err = f"{err_text.rstrip()}\n{timeout_msg}".strip() if err_text else timeout_msg
                logs.append("timed_out")
                res = SandboxResult(
                    execution_id=exec_id,
                    runtime=runtime,
                    success=False,
                    exit_code=124,
                    stdout=out_text,
                    stderr=combined_err,
                    timed_out=True,
                    duration_ms=duration_ms,
                    logs=logs,
                )
            except OSError as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                logs.append("os_error")
                res = SandboxResult(
                    execution_id=exec_id,
                    runtime=runtime,
                    success=False,
                    exit_code=1,
                    stdout="",
                    stderr=f"Sandbox execution error: {exc}",
                    timed_out=False,
                    duration_ms=duration_ms,
                    logs=logs,
                )

        logger.info(
            "Sandbox run %s runtime=%s exit=%s duration_ms=%s",
            exec_id,
            runtime,
            res.exit_code,
            res.duration_ms,
        )
        self._record_sandbox_log(res)
        return res
