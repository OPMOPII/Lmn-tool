"""MCP CLI command handlers (`lmn mcp start|stop|restart|status|tools`)."""

from __future__ import annotations

import argparse
import json
from typing import Optional

from lmn_tool.mcp import MCPServer, is_mcp_enabled
from lmn_tool.utils import error, ok, paint, title, warn


def cmd_mcp(args: argparse.Namespace, *, server: Optional[MCPServer] = None) -> int:
    action = getattr(args, "action", None) or "status"
    as_json = bool(getattr(args, "json", False))
    stdio = bool(getattr(args, "stdio", False))
    foreground = bool(getattr(args, "foreground", False))
    host = getattr(args, "host", None)
    port = getattr(args, "port", None)

    active_server = server or MCPServer()

    if action == "tools":
        tools = active_server.registry.list_tools()
        if as_json:
            print(json.dumps({"enabled": is_mcp_enabled(active_server.config_manager), "tools": tools}, indent=2))
            return 0
        title(f"Lmn MCP Tools ({len(tools)})")
        if not is_mcp_enabled(active_server.config_manager):
            warn("MCP module is currently disabled (enable: lmn config set mcp_enabled true).")
        for t in tools:
            print(f"  {paint(t['name'], '32;1'):<22} {t['description']}")
        return 0

    if action == "status":
        status = active_server.get_status()
        if as_json:
            print(json.dumps(status.to_dict(), indent=2))
            return 0
        title("Lmn MCP Server Status")
        print(f"Module  : {'enabled' if status.enabled else 'disabled'}")
        state_lbl = paint("running", "32;1") if status.running else paint("stopped", "33")
        print(f"State   : {state_lbl}")
        if status.running:
            print(f"PID     : {status.pid}")
            print(f"Endpoint: http://{status.host}:{status.port}/mcp")
            print(f"Started : {status.started_at}")
        else:
            print(f"Address : http://{status.host}:{status.port}/mcp (when started)")
        print(f"Tools   : {status.tools_count} registered")
        return 0

    if action == "stop":
        stopped, message = active_server.stop_daemon()
        if stopped:
            ok(message)
        else:
            warn(message)
        return 0

    if not is_mcp_enabled(active_server.config_manager):
        error("MCP module is disabled. Run 'lmn config set mcp_enabled true' or unset LMN_MCP_ENABLED=0.")
        return 1

    if action == "start":
        if stdio:
            return active_server.serve_stdio()
        if foreground:
            return active_server.serve_http(host=host, port=port)
        try:
            st = active_server.start_daemon(host=host, port=port)
        except RuntimeError as exc:
            error(str(exc))
            return 1
        ok(f"MCP server running (PID {st.pid}) on http://{st.host}:{st.port}/mcp")
        print(f"Health  : http://{st.host}:{st.port}/health")
        print("Stdio   : lmn mcp start --stdio")
        return 0

    if action == "restart":
        stopped, msg = active_server.stop_daemon()
        if stopped:
            print(msg)
        try:
            st = active_server.start_daemon(host=host, port=port)
        except RuntimeError as exc:
            error(str(exc))
            return 1
        ok(f"MCP server restarted (PID {st.pid}) on http://{st.host}:{st.port}/mcp")
        return 0

    error("Unknown mcp action. Use start, stop, restart, status, or tools.")
    return 2
