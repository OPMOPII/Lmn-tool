"""MCP Tool definitions and registry exposing Lmn Tool functionality safely."""

from __future__ import annotations

import contextlib
import io
import json
import os
import platform
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from lmn_tool import VERSION
from lmn_tool.core.config import ConfigManager
from lmn_tool.core.logger import audit_log
from lmn_tool.core.plugin_loader import PluginLoader
from lmn_tool.core.security import SecurityPolicy
from lmn_tool.sandbox import SandboxRunner
from lmn_tool.utils import is_termux


@dataclass(frozen=True)
class MCPTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]
    required_permissions: tuple[str, ...] = field(default_factory=tuple)

    def to_mcp_schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class MCPToolRegistry:
    """Registry of MCP-compatible tools backed by Lmn Tool modules."""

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
        self._tools: dict[str, MCPTool] = {}
        self._register_builtin_tools()

    def register(self, tool: MCPTool) -> None:
        self._tools[tool.name] = tool

    def list_tools(self) -> list[dict[str, Any]]:
        return [self._tools[k].to_mcp_schema() for k in sorted(self._tools)]

    def get_tool(self, name: str) -> Optional[MCPTool]:
        return self._tools.get(name)

    def call_tool(self, name: str, arguments: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        tool = self._tools.get(name)
        if not tool:
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Unknown MCP tool: {name}"}],
            }
        args = arguments if isinstance(arguments, dict) else {}
        audit_log("mcp_tool_call", actor="mcp", status="started", details={"tool": name})
        try:
            payload = tool.handler(args)
            audit_log("mcp_tool_call", actor="mcp", status="ok", details={"tool": name})
            return {
                "isError": bool(payload.get("error")),
                "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                "structuredContent": payload,
            }
        except Exception as exc:  # noqa: BLE001
            audit_log("mcp_tool_call", actor="mcp", status="error", details={"tool": name, "error": str(exc)})
            return {
                "isError": True,
                "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
            }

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
                        "path": {"type": "string", "description": "Project path (defaults to current working directory)."},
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
                        "path": {"type": "string", "description": "Directory to scan (defaults to current directory)."},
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
                        "code": {"type": "string", "description": "Python source code to execute."},
                        "timeout": {"type": "integer", "description": "Execution timeout in seconds (1-120)."},
                        "stdin": {"type": "string", "description": "Optional stdin string."},
                    },
                    "required": ["code"],
                    "additionalProperties": False,
                },
                required_permissions=("run_sandbox",),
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
                        "code": {"type": "string", "description": "JavaScript code to execute with Node.js."},
                        "timeout": {"type": "integer", "description": "Execution timeout in seconds (1-120)."},
                        "stdin": {"type": "string", "description": "Optional stdin string."},
                    },
                    "required": ["code"],
                    "additionalProperties": False,
                },
                required_permissions=("run_sandbox",),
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
                        "name": {"type": "string", "description": "Plugin name."},
                        "args": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional list of string arguments.",
                        },
                    },
                    "required": ["name"],
                    "additionalProperties": False,
                },
                required_permissions=("execute_commands",),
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
