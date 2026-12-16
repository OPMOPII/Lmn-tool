"""Platform security policy: permissions, command allowlist, plugin & sandbox validation."""

from __future__ import annotations

import ast
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Sequence

from lmn_tool.core.config import ConfigManager, LmnConfig
from lmn_tool.core.logger import audit_log

VALID_PERMISSIONS: frozenset[str] = frozenset(
    {
        "read_files",
        "write_files",
        "run_sandbox",
        "network",
        "git_read",
        "git_write",
        "system_info",
        "execute_commands",
    }
)

SAFE_COMMANDS: frozenset[str] = frozenset(
    {
        "python",
        "python3",
        "node",
        "npm",
        "git",
        "flutter",
        "gradle",
        "adb",
        "java",
        "javac",
        "kotlinc",
        "go",
        "cargo",
        "rustc",
        "ls",
        "pwd",
        "cat",
        "echo",
        "which",
    }
)

DANGEROUS_COMMANDS: frozenset[str] = frozenset(
    {
        "rm",
        "rmdir",
        "dd",
        "mkfs",
        "fdisk",
        "parted",
        "shutdown",
        "reboot",
        "poweroff",
        "sudo",
        "su",
        "chmod",
        "chown",
        "kill",
        "pkill",
        "killall",
        "sh",
        "bash",
        "zsh",
        "eval",
        "curl",
        "wget",
    }
)

SHELL_METACHARACTERS = ("&&", "||", ";", "|", "`", "$(", ">", "<")

SUSPICIOUS_PY_CALLS = {
    "os.system",
    "os.popen",
    "subprocess.Popen",
    "subprocess.run",
    "subprocess.call",
    "eval",
    "exec",
}


@dataclass(frozen=True)
class ValidationResult:
    allowed: bool
    reason: str
    risk_level: str = "low"
    matched_rule: str = ""


@dataclass
class SecurityPolicy:
    """Enforces permissions, command allowlists, plugin validation, and sandbox boundaries."""

    config_manager: ConfigManager = field(default_factory=ConfigManager)
    extra_allowlist: set[str] = field(default_factory=set)

    @property
    def config(self) -> LmnConfig:
        return self.config_manager.load()

    def validate_permissions(self, requested: Iterable[str]) -> ValidationResult:
        req_list = [str(p).strip() for p in requested if str(p).strip()]
        unknown = [p for p in req_list if p not in VALID_PERMISSIONS]
        if unknown:
            result = ValidationResult(
                allowed=False,
                reason=f"Unknown permission(s): {', '.join(unknown)}",
                risk_level="high",
                matched_rule="unknown_permission",
            )
            audit_log("security_permission_check", status="denied", details={"unknown": unknown})
            return result
        return ValidationResult(allowed=True, reason="All permissions valid", risk_level="low")

    def check_permission(self, granted: Iterable[str], required: str, *, actor: str = "plugin") -> ValidationResult:
        if required not in VALID_PERMISSIONS:
            return ValidationResult(False, f"Invalid permission '{required}'", "high", "invalid_permission")
        granted_set = set(granted)
        if required in granted_set:
            return ValidationResult(True, f"Permission '{required}' granted", "low", "explicit_grant")
        if self.config.strict_plugin_permissions:
            audit_log(
                "security_permission_denied",
                actor=actor,
                status="denied",
                details={"required": required, "granted": sorted(granted_set)},
            )
            return ValidationResult(
                allowed=False,
                reason=f"Missing required permission: '{required}'",
                risk_level="medium",
                matched_rule="missing_permission",
            )
        return ValidationResult(True, "Allowed (strict_plugin_permissions=false)", "medium", "permissive_mode")

    def validate_command(
        self,
        command: str | Sequence[str],
        *,
        allow_dangerous: bool = False,
        actor: str = "cli",
    ) -> ValidationResult:
        """Validate an external command against shell-injection checks and the dangerous-command allowlist."""
        if isinstance(command, str):
            raw_str = command.strip()
            if not raw_str:
                return ValidationResult(False, "Empty command.", "medium", "empty")
            for meta in SHELL_METACHARACTERS:
                if meta in raw_str:
                    res = ValidationResult(
                        False,
                        f"Blocked shell metacharacter '{meta}' in command.",
                        "high",
                        "shell_metachar",
                    )
                    audit_log("security_command_check", actor=actor, status="denied", details={"rule": res.matched_rule})
                    return res
            try:
                argv = shlex.split(raw_str)
            except ValueError as exc:
                return ValidationResult(False, f"Malformed command syntax: {exc}", "medium", "parse_error")
        else:
            argv = [str(part) for part in command if str(part)]

        if not argv:
            return ValidationResult(False, "Empty command arguments.", "medium", "empty")

        binary = Path(argv[0]).name.lower()
        cfg = self.config
        configured_allow = {cmd.lower() for cmd in cfg.allowed_dangerous_commands} | {
            cmd.lower() for cmd in self.extra_allowlist
        }

        if binary in DANGEROUS_COMMANDS:
            is_allowlisted = allow_dangerous or binary in configured_allow
            if not is_allowlisted:
                res = ValidationResult(
                    False,
                    f"Command '{binary}' is restricted unless explicitly approved or allowlisted.",
                    "high",
                    "dangerous_command_blocked",
                )
                audit_log(
                    "security_command_check",
                    actor=actor,
                    status="denied",
                    details={"binary": binary, "rule": res.matched_rule},
                )
                return res
            audit_log(
                "security_command_check",
                actor=actor,
                status="allowed_dangerous",
                details={"binary": binary},
            )
            return ValidationResult(True, f"Dangerous command '{binary}' allowlisted.", "medium", "allowlisted_dangerous")

        if binary in SAFE_COMMANDS:
            return ValidationResult(True, f"Safe command '{binary}'.", "low", "safe_command")

        # Non-dangerous tool explicitly installed/invoked
        audit_log("security_command_check", actor=actor, status="ok", details={"binary": binary})
        return ValidationResult(True, f"Command '{binary}' permitted.", "low", "standard_command")

    def validate_plugin_source(self, source: str, permissions: Iterable[str], filename: str = "plugin.py") -> ValidationResult:
        """Inspect plugin Python AST and verify dangerous APIs match declared permissions."""
        try:
            tree = ast.parse(source, filename=filename)
        except SyntaxError as exc:
            return ValidationResult(False, f"Python syntax error: {exc}", "high", "syntax_error")

        granted = set(permissions)
        if "execute_commands" in granted:
            return ValidationResult(True, "Plugin AST valid (execute_commands granted).", "medium")

        flagged: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                dotted = _dotted_name(node.func)
                if dotted in SUSPICIOUS_PY_CALLS:
                    flagged.append(dotted)

        if flagged:
            reason = (
                f"Plugin uses restricted execution call(s) ({', '.join(sorted(set(flagged)))}) "
                "without declaring 'execute_commands' permission."
            )
            audit_log("security_plugin_validation", status="denied", details={"file": filename, "calls": flagged})
            return ValidationResult(False, reason, "high", "undeclared_execution_permission")

        return ValidationResult(True, "Plugin source passed static security check.", "low")

    def build_sandbox_env(self, base_env: Optional[dict[str, str]] = None) -> dict[str, str]:
        """Create a sanitized child environment that excludes host API keys and secrets."""
        source = base_env if base_env is not None else dict(os.environ)
        clean: dict[str, str] = {}
        allowed_keys = {
            "PATH",
            "LANG",
            "LC_ALL",
            "TERM",
            "PREFIX",
            "TMPDIR",
        }
        for key in allowed_keys:
            if key in source:
                clean[key] = source[key]
        clean["PYTHONNOUSERSITE"] = "1"
        clean["PYTHONDONTWRITEBYTECODE"] = "1"
        clean["NODE_NO_WARNINGS"] = "1"
        return clean

    def is_path_within(self, target: Path, base_dir: Path) -> bool:
        try:
            resolved_target = target.expanduser().resolve()
            resolved_base = base_dir.expanduser().resolve()
            return resolved_target == resolved_base or str(resolved_target).startswith(str(resolved_base) + os.sep)
        except OSError:
            return False


def _dotted_name(node: ast.AST) -> str:
    parts: list[str] = []
    cur: Optional[ast.AST] = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    return ".".join(reversed(parts))
