"""Adapter that exposes validated Lmn Tool plugins as first-class MCP tools."""

from __future__ import annotations

import contextlib
import io
import json
import re
from typing import Any

from lmn_tool.core.plugin_loader import PluginCommandSpec, PluginLoader, PluginManifest
from lmn_tool.mcp.schema import MCPTool

DEFAULT_PLUGIN_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "args": {
            "type": "array",
            "items": {"type": "string", "maxLength": 512},
            "description": "Optional CLI argument strings passed to the plugin.",
        },
    },
    "additionalProperties": False,
}

DEFAULT_PLUGIN_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "plugin": {"type": "string"},
        "command": {"type": "string"},
        "exit_code": {"type": "integer"},
        "output": {"type": "string"},
    },
}


def sanitize_mcp_tool_name(raw_name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", raw_name.strip().lower()).strip("_")
    return cleaned or "plugin"


def _arguments_to_cli_args(args: dict[str, Any]) -> list[str]:
    if not args:
        return []
    raw_cli = args.get("args")
    if isinstance(raw_cli, list):
        return [str(item) for item in raw_cli]

    cli_args: list[str] = []
    for key, value in args.items():
        if key.startswith("_") or value is None:
            continue
        flag = f"--{key.replace('_', '-')}"
        if isinstance(value, bool):
            if value:
                cli_args.append(flag)
        elif isinstance(value, list):
            for item in value:
                cli_args.extend([flag, str(item)])
        else:
            cli_args.extend([flag, str(value)])
    return cli_args


class PluginMCPAdapter:
    """Converts validated Lmn Tool plugins and commands into MCPTool objects."""

    def __init__(self, plugin_loader: PluginLoader) -> None:
        self.plugin_loader = plugin_loader

    def build_tools(self, *, force_refresh: bool = False) -> list[MCPTool]:
        manifests = self.plugin_loader.discover(force_refresh=force_refresh)
        tools: list[MCPTool] = []
        seen_names: set[str] = set()

        for manifest in manifests.values():
            if not manifest.valid:
                continue
            mcp_opt = manifest.mcp_tools
            if mcp_opt is False:
                continue
            allowed_cmds = (
                {str(x).strip() for x in mcp_opt if str(x).strip()}
                if isinstance(mcp_opt, (list, tuple, set))
                else None
            )
            for cmd_spec in manifest.commands:
                if allowed_cmds is not None and cmd_spec.name not in allowed_cmds:
                    continue
                tool_name = f"lmn_plugin_{sanitize_mcp_tool_name(cmd_spec.name)}"
                if tool_name in seen_names:
                    tool_name = (
                        f"lmn_plugin_{sanitize_mcp_tool_name(manifest.name)}"
                        f"_{sanitize_mcp_tool_name(cmd_spec.name)}"
                    )
                if tool_name in seen_names:
                    continue
                seen_names.add(tool_name)
                tools.append(self._adapt_command(manifest, cmd_spec, tool_name))
        return tools

    def _adapt_command(
        self,
        manifest: PluginManifest,
        cmd_spec: PluginCommandSpec,
        tool_name: str,
    ) -> MCPTool:
        input_schema = (
            cmd_spec.input_schema
            or manifest.input_schema
            or dict(DEFAULT_PLUGIN_INPUT_SCHEMA)
        )
        output_schema = (
            cmd_spec.output_schema
            or manifest.output_schema
            or dict(DEFAULT_PLUGIN_OUTPUT_SCHEMA)
        )
        sensitive = cmd_spec.sensitive or any(
            perm in {"execute_commands", "write_files", "network"}
            for perm in manifest.permissions
        )
        desc_body = cmd_spec.description or manifest.description
        description = f"[Plugin: {manifest.name} v{manifest.version}] {desc_body}"

        def _handler(call_args: dict[str, Any]) -> dict[str, Any]:
            cli_args = _arguments_to_cli_args(call_args)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                exit_code = self.plugin_loader.execute_plugin(
                    manifest.name,
                    cli_args,
                    command_name=cmd_spec.name,
                )
            output_text = buf.getvalue()
            payload: dict[str, Any] = {
                "plugin": manifest.name,
                "command": cmd_spec.name,
                "exit_code": int(exit_code),
                "output": output_text,
            }
            stripped = output_text.strip()
            if stripped.startswith("{") or stripped.startswith("["):
                try:
                    parsed = json.loads(stripped)
                    payload["data"] = parsed
                except json.JSONDecodeError:
                    pass
            if exit_code != 0:
                payload["error"] = f"Plugin '{manifest.name}' exited with code {exit_code}."
            return payload

        return MCPTool(
            name=tool_name,
            description=description,
            input_schema=input_schema,
            output_schema=output_schema,
            required_permissions=tuple(manifest.permissions),
            sensitive=sensitive,
            source=f"plugin:{manifest.name}",
            handler=_handler,
        )
