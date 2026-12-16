"""MCP Tool definitions, permission enforcement, schema validation, and plugin adaptation."""

from __future__ import annotations

import contextlib
import io
import json
import os
import platform
import shutil
from pathlib import Path
from typing import Any, Iterable, Optional

from lmn_tool import VERSION
from lmn_tool.core.config import ConfigManager
from lmn_tool.core.logger import audit_log
from lmn_tool.core.plugin_loader import PluginLoader
from lmn_tool.core.security import SecurityPolicy, VALID_PERMISSIONS
from lmn_tool.mcp.plugin_adapter import PluginMCPAdapter
from lmn_tool.mcp.schema import MCPTool, validate_against_schema
from lmn_tool.sandbox import SandboxRunner
from lmn_tool.utils import is_termux

SENSITIVE_PERMISSIONS: frozenset[str] = frozenset({"execute_commands", "write_files", "network"})


class MCPToolRegistry:
    """Registry of MCP-compatible tools with strict validation, permissions, and plugin adaptation."""

    def __init__(
        self,
        *,
        config_manager: Optional[ConfigManager] = None,
        security_policy: Optional[SecurityPolicy] = None,
        sandbox_runner: Optional[SandboxRunner] = None,
        plugin_loader: Optional[PluginLoader] = None,
    ) -> None:
        self.config_manager = config_manager or ConfigManager()
        self.security_policy = security_policy or SecurityPolicy(config_manager=self.config_manager)
        self.sandbox_runner = sandbox_runner or SandboxRunner(
            security_policy=self.security_policy,
            config_manager=self.config_manager,
        )
        self.plugin_loader = plugin_loader or PluginLoader(security_policy=self.security_policy)
        self.plugin_adapter = PluginMCPAdapter(self.plugin_loader)
        self._builtin_tools: dict[str, MCPTool] = {}
        self._tools: dict[str, MCPTool] = {}
        self._register_builtin_tools()
        self.sync_plugins()

    def register(self, tool: MCPTool) -> None:
        self._builtin_tools[tool.name] = tool
        self._tools[tool.name] = tool

    def sync_plugins(self, *, force_refresh: bool = False) -> None:
        merged = dict(self._builtin_tools)
        for plugin_tool in self.plugin_adapter.build_tools(force_refresh=force_refresh):
            if plugin_tool.name not in merged:
                merged[plugin_tool.name] = plugin_tool
        self._tools = merged

    def list_tools(self, *, refresh_plugins: bool = False) -> list[dict[str, Any]]:
        if refresh_plugins:
            self.sync_plugins(force_refresh=True)
        return [self._tools[k].to_mcp_schema() for k in sorted(self._tools)]

    def get_tool(self, name: str) -> Optional[MCPTool]:
        return self._tools.get(name)

    def _error_result(self, message: str, *, code: str = "tool_error") -> dict[str, Any]:
        return {
            "isError": True,
            "content": [{"type": "text", "text": message}],
            "structuredContent": {"error": message, "code": code},
        }

    def _check_permissions(
        self,
        tool: MCPTool,
        granted_scopes: Optional[Iterable[str]],
        *,
        actor: str,
        remote: bool,
    ) -> Optional[str]:
        if not tool.required_permissions:
            return None

        if granted_scopes is None:
            if remote:
                audit_log(
                    "mcp_permission_denied",
                    actor=actor,
                    status="denied",
                    details={"tool": tool.name, "reason": "missing_auth_scopes_remote"},
                )
                return "Authentication scopes required in remote mode."
            # Local untokenized call still validates permission metadata
            perm_check = self.security_policy.validate_permissions(tool.required_permissions)
            if not perm_check.allowed:
                return perm_check.reason
            return None

        granted_set = {str(s).strip() for s in granted_scopes if str(s).strip()}
        if "admin" in granted_set or "*" in granted_set:
            granted_set |= set(VALID_PERMISSIONS)

        for req_perm in tool.required_permissions:
            if req_perm not in VALID_PERMISSIONS:
                return f"Tool '{tool.name}' declares invalid permission '{req_perm}'."
            if req_perm not in granted_set:
                audit_log(
                    "mcp_permission_denied",
                    actor=actor,
                    status="denied",
                    details={
                        "tool": tool.name,
                        "required": req_perm,
                        "granted": sorted(granted_set),
                    },
                )
                return f"Permission denied: token lacks required scope '{req_perm}' for '{tool.name}'."
        return None

    def _requires_approval(
        self,
        tool: MCPTool,
        *,
        approved: bool,
        granted_scopes: Optional[Iterable[str]],
        remote: bool,
    ) -> bool:
        if not tool.sensitive:
            return False
        if approved:
            return False
        if granted_scopes is not None:
            scope_set = {str(s).strip() for s in granted_scopes}
            if "approve_sensitive" in scope_set or "admin" in scope_set or "*" in scope_set:
                return False
        cfg = self.config_manager.load()
        policy = cfg.mcp_sensitive_approval
        if policy == "always":
            return True
        if policy == "remote" and remote:
            return True
        return False

    def call_tool(
        self,
        name: str,
        arguments: Optional[dict[str, Any]] = None,
        *,
        granted_scopes: Optional[Iterable[str]] = None,
        approved: bool = False,
        actor: str = "mcp",
        remote: bool = False,
    ) -> dict[str, Any]:
        tool = self._tools.get(name)
        if not tool:
            self.sync_plugins(force_refresh=True)
            tool = self._tools.get(name)
        if not tool:
            return self._error_result(f"Unknown MCP tool: {name}", code="unknown_tool")

        if arguments is not None and not isinstance(arguments, dict):
            return self._error_result("Invalid arguments: expected JSON object.", code="invalid_arguments")

        args = dict(arguments) if isinstance(arguments, dict) else {}
        explicit_approved = bool(approved or args.pop("_approved", False))

        # 1. Input schema validation
        validation_err = validate_against_schema(tool.input_schema, args, path=f"{name}.arguments")
        if validation_err:
            audit_log(
                "mcp_tool_validation_failed",
                actor=actor,
                status="denied",
                details={"tool": name, "reason": validation_err},
            )
            return self._error_result(validation_err, code="validation_error")

        # 2. Permission enforcement
        perm_err = self._check_permissions(tool, granted_scopes, actor=actor, remote=remote)
        if perm_err:
            return self._error_result(perm_err, code="permission_denied")

        # 3. Extra per-plugin permission/approval checks when invoking `lmn_run_plugin`
        if tool.name == "lmn_run_plugin":
            target_plugin = str(args.get("name") or "").strip()
            manifest = self.plugin_loader.discover().get(target_plugin)
            if manifest and granted_scopes is not None:
                granted_set = {str(s).strip() for s in granted_scopes}
                if "admin" in granted_set or "*" in granted_set:
                    granted_set |= set(VALID_PERMISSIONS)
                for p in manifest.permissions:
                    if p not in granted_set:
                        audit_log(
                            "mcp_permission_denied",
                            actor=actor,
                            status="denied",
                            details={"tool": name, "plugin": target_plugin, "required": p},
                        )
                        return self._error_result(
                            f"Permission denied: token lacks plugin scope '{p}' for '{target_plugin}'.",
                            code="permission_denied",
                        )

        # 4. Sensitive tool approval gate
        if self._requires_approval(tool, approved=explicit_approved, granted_scopes=granted_scopes, remote=remote):
            audit_log(
                "mcp_tool_approval_required",
                actor=actor,
                status="denied",
                details={"tool": name, "remote": remote},
            )
            return self._error_result(
                f"Explicit approval required for sensitive tool '{name}'. "
                "Provide header 'X-Lmn-Approved: true', params._meta.approved=true, or scope 'approve_sensitive'.",
                code="approval_required",
            )

        audit_log(
            "mcp_tool_call",
            actor=actor,
            status="started",
            details={"tool": name, "source": tool.source, "remote": remote},
        )
        try:
            payload = tool.handler(args)
            if tool.output_schema and isinstance(payload, dict) and not payload.get("error"):
                out_err = validate_against_schema(tool.output_schema, payload, path=f"{name}.output")
                if out_err:
                    audit_log(
                        "mcp_tool_output_warning",
                        actor=actor,
                        status="warn",
                        details={"tool": name, "reason": out_err},
                    )
            audit_log(
                "mcp_tool_call",
                actor=actor,
                status="error" if payload.get("error") else "ok",
                details={"tool": name, "source": tool.source},
            )
            return {
                "isError": bool(payload.get("error")),
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
            }
        except Exception as exc:  # noqa: BLE001
            audit_log("mcp_tool_call", actor=actor, status="error", details={"tool": name, "error": str(exc)})
            return self._error_result(f"Tool execution error: {exc}", code="execution_error")

    def _register_builtin_tools(self) -> None:
        self.register(
            MCPTool(
                name="lmn_system_info",
                description="Inspect OS, CPU architecture, Termux detection, Python version, and disk usage.",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                required_permissions=("system_info",),
                handler=self._tool_system_info,
            )
        )
        self.register(
            MCPTool(
                name="lmn_doctor",
                description="Run Lmn Tool environment diagnostics (Python, Git, Node, Java, Android SDK, storage, packages).",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                required_permissions=("system_info",),
                handler=self._tool_doctor,
            )
        )
        self.register(
            MCPTool(
                name="lmn_list_packages",
                description="List development tools managed by Lmn Install Manager and their installation status.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "only_installed": {"type": "boolean", "description": "Return only installed tools."},
                    },
                    "additionalProperties": False,
                },
                required_permissions=("system_info",),
                handler=self._tool_list_packages,
            )
        )
        self.register(
            MCPTool(
                name="lmn_analyze_project",
                description="Analyze a project folder to detect stack, language, build files, and missing setup.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 1024,
                            "description": "Project path (defaults to current working directory).",
                        },
                    },
                    "additionalProperties": False,
                },
                required_permissions=("read_files",),
                handler=self._tool_analyze_project,
            )
        )
        self.register(
            MCPTool(
                name="lmn_security_scan",
                description="Scan a project directory for exposed API keys, .env secrets, and unsafe configuration.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 1024,
                            "description": "Directory to scan (defaults to current directory).",
                        },
                    },
                    "additionalProperties": False,
                },
                required_permissions=("read_files",),
                handler=self._tool_security_scan,
            )
        )
        self.register(
            MCPTool(
                name="lmn_sandbox_python",
                description="Execute Python code inside an isolated, secret-stripped sandbox with timeout.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 256000,
                            "description": "Python source code to execute.",
                        },
                        "timeout": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 120,
                            "description": "Execution timeout in seconds (1-120).",
                        },
                        "stdin": {
                            "type": "string",
                            "maxLength": 65536,
                            "description": "Optional stdin string.",
                        },
                    },
                    "required": ["code"],
                    "additionalProperties": False,
                },
                required_permissions=("run_sandbox",),
                sensitive=True,
                handler=self._tool_sandbox_python,
            )
        )
        self.register(
            MCPTool(
                name="lmn_sandbox_node",
                description="Execute Node.js JavaScript code inside an isolated, secret-stripped sandbox with timeout.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 256000,
                            "description": "JavaScript code to execute with Node.js.",
                        },
                        "timeout": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 120,
                            "description": "Execution timeout in seconds (1-120).",
                        },
                        "stdin": {
                            "type": "string",
                            "maxLength": 65536,
                            "description": "Optional stdin string.",
                        },
                    },
                    "required": ["code"],
                    "additionalProperties": False,
                },
                required_permissions=("run_sandbox",),
                sensitive=True,
                handler=self._tool_sandbox_node,
            )
        )
        self.register(
            MCPTool(
                name="lmn_list_plugins",
                description="List discovered Lmn Tool plugins with versions, commands, permissions, and validation state.",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                required_permissions=("read_files",),
                handler=self._tool_list_plugins,
            )
        )
        self.register(
            MCPTool(
                name="lmn_run_plugin",
                description="Execute a validated Lmn Tool plugin by name with optional CLI arguments.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "name": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 128,
                            "description": "Plugin name.",
                        },
                        "args": {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 512},
                            "description": "Optional list of string arguments.",
                        },
                    },
                    "required": ["name"],
                    "additionalProperties": False,
                },
                required_permissions=("execute_commands",),
                sensitive=True,
                handler=self._tool_run_plugin,
            )
        )

    def _tool_system_info(self, _args: dict[str, Any]) -> dict[str, Any]:
        usage = shutil.disk_usage(Path.home())
        return {
            "app": "Lmn Tool",
            "version": VERSION,
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "termux": is_termux(),
            "cwd": os.getcwd(),
            "disk_free_bytes": usage.free,
            "disk_total_bytes": usage.total,
        }

    def _tool_doctor(self, _args: dict[str, Any]) -> dict[str, Any]:
        from lmn_tool.commands.doctor import run_doctor_checks

        report = run_doctor_checks(config_manager=self.config_manager, plugin_loader=self.plugin_loader)
        return report.to_dict()

    def _tool_list_packages(self, args: dict[str, Any]) -> dict[str, Any]:
        from lmn_tool.installer import inspect_package_status, load_packages

        only_installed = bool(args.get("only_installed", False))
        registry = load_packages()
        items: list[dict[str, Any]] = []
        for name in sorted(registry):
            spec = registry[name]
            installed, ver, _ = inspect_package_status(spec)
            if only_installed and not installed:
                continue
            items.append(
                {
                    "name": name,
                    "display_name": spec.get("display_name", name),
                    "category": spec.get("category", "General"),
                    "installed": installed,
                    "version": ver or None,
                }
            )
        return {"count": len(items), "packages": items}

    def _tool_analyze_project(self, args: dict[str, Any]) -> dict[str, Any]:
        from lmn_tool.analyzer import analyze_project

        target = Path(str(args.get("path") or ".")).expanduser().resolve()
        if not target.is_dir():
            return {"error": f"Directory not found: {target}"}
        return analyze_project(target)

    def _tool_security_scan(self, args: dict[str, Any]) -> dict[str, Any]:
        from lmn_tool.security import scan_directory

        target = Path(str(args.get("path") or ".")).expanduser().resolve()
        if not target.is_dir():
            return {"error": f"Directory not found: {target}"}
        findings = scan_directory(target)
        return {
            "path": str(target),
            "findings_count": len(findings),
            "findings": findings,
        }

    def _tool_sandbox_python(self, args: dict[str, Any]) -> dict[str, Any]:
        code = str(args.get("code") or "")
        timeout = args.get("timeout")
        stdin_data = args.get("stdin")
        res = self.sandbox_runner.run_python(
            code,
            stdin_data=str(stdin_data) if stdin_data is not None else None,
            timeout=int(timeout) if timeout is not None else None,
        )
        return res.to_dict()

    def _tool_sandbox_node(self, args: dict[str, Any]) -> dict[str, Any]:
        code = str(args.get("code") or "")
        timeout = args.get("timeout")
        stdin_data = args.get("stdin")
        res = self.sandbox_runner.run_node(
            code,
            stdin_data=str(stdin_data) if stdin_data is not None else None,
            timeout=int(timeout) if timeout is not None else None,
        )
        return res.to_dict()

    def _tool_list_plugins(self, _args: dict[str, Any]) -> dict[str, Any]:
        manifests = self.plugin_loader.discover(force_refresh=True)
        return {
            "count": len(manifests),
            "plugins": [m.to_dict() for m in manifests.values()],
        }

    def _tool_run_plugin(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            return {"error": "Missing required argument 'name'."}
        raw_args = args.get("args")
        extra = [str(a) for a in raw_args] if isinstance(raw_args, list) else []
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = self.plugin_loader.execute_plugin(name, extra)
        return {"plugin": name, "exit_code": code, "output": buf.getvalue()}
