"""MCP CLI command handlers (`lmn mcp start|stop|restart|status|tools|token|bundle|help`)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from lmn_tool.utils import BACKUPS_DIR, error, ok, paint, title, warn

if TYPE_CHECKING:
    from lmn_tool.mcp import MCPServer


def _handle_token_action(args: argparse.Namespace, active_server: "MCPServer") -> int:
    subaction = (getattr(args, "subaction", None) or "list").strip().lower()
    target = (getattr(args, "target", None) or "").strip()
    as_json = bool(getattr(args, "json", False))
    scopes_raw = getattr(args, "scopes", None)
    ttl_days = getattr(args, "days", None)
    scopes = [s.strip() for s in str(scopes_raw).split(",") if s.strip()] if scopes_raw else None

    auth_mgr = active_server.auth_manager

    if subaction == "list":
        tokens = [rec.to_public_dict() for rec in auth_mgr.list_tokens()]
        if as_json:
            print(json.dumps({"tokens": tokens}, indent=2))
            return 0
        title(f"Lmn MCP Tokens ({len(tokens)})")
        if not tokens:
            print("  No stored tokens yet. Create one: lmn mcp token create chatgpt")
            return 0
        for tok in tokens:
            state = "revoked" if tok["revoked"] else ("expired" if tok["expired"] else "active")
            print(
                f"  {paint(str(tok['token_id']), '32;1')}  {tok['name']}  [{state}]  "
                f"scopes={','.join(tok['scopes'])}"  # type: ignore[arg-type]
            )
        return 0

    if subaction == "create":
        if not target:
            error("Usage: lmn mcp token create <name> [--scopes s1,s2] [--days N]")
            return 2
        try:
            rec, plaintext = auth_mgr.create_token(target, scopes=scopes, ttl_days=ttl_days)
        except ValueError as exc:
            error(str(exc))
            return 2
        if as_json:
            print(json.dumps({"token": rec.to_public_dict(), "secret": plaintext}, indent=2))
            return 0
        ok(f"Created MCP token '{rec.name}' (ID: {rec.token_id})")
        print(f"Scopes : {', '.join(rec.scopes)}")
        if rec.expires_at:
            print(f"Expires: {rec.expires_at}")
        print(f"Token  : {plaintext}")
        warn("Save this token now; only its SHA-256 digest is stored on disk.")
        return 0

    if subaction == "rotate":
        if not target:
            error("Usage: lmn mcp token rotate <id_or_name> [--days N]")
            return 2
        try:
            rec, plaintext = auth_mgr.rotate_token(target, ttl_days=ttl_days)
        except (LookupError, ValueError) as exc:
            error(str(exc))
            return 1
        if as_json:
            print(json.dumps({"token": rec.to_public_dict(), "secret": plaintext}, indent=2))
            return 0
        ok(f"Rotated token -> new ID {rec.token_id} ('{rec.name}')")
        print(f"Token  : {plaintext}")
        warn("Update remote clients with the new Bearer token.")
        return 0

    if subaction == "revoke":
        if not target:
            error("Usage: lmn mcp token revoke <id_or_name>")
            return 2
        if auth_mgr.revoke_token(target):
            ok(f"Revoked token '{target}'.")
            return 0
        warn(f"No active token matched '{target}'.")
        return 1

    error("Unknown token subcommand. Use create, list, rotate, or revoke.")
    return 2


def _handle_bundle_action(args: argparse.Namespace, active_server: "MCPServer") -> int:
    from lmn_tool.mcp.bundle import build_chatgpt_bundle_bytes

    raw_out = (getattr(args, "subaction", None) or "").strip()
    public_url = (getattr(args, "url", None) or os.environ.get("LMN_MCP_PUBLIC_URL") or "").strip() or None
    if raw_out:
        out_path = Path(raw_out).expanduser()
        if not out_path.is_absolute():
            out_path = (Path.cwd() / out_path).resolve()
    else:
        BACKUPS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = BACKUPS_DIR / "lmn-chatgpt-mcp-plugin.zip"

    payload = build_chatgpt_bundle_bytes(public_url=public_url, registry=active_server.registry)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(payload)

    if bool(getattr(args, "json", False)):
        print(json.dumps({"archive": str(out_path), "bytes": len(payload)}, indent=2))
        return 0

    ok(f"Created ChatGPT Plugin & MCP ZIP: {out_path} ({len(payload)} bytes)")
    print("Includes: .well-known/ai-plugin.json, openapi.json, openapi.yaml, manifest.json, mcp-config.json")
    return 0


def cmd_mcp(args: argparse.Namespace, *, server: Optional["MCPServer"] = None) -> int:
    from lmn_tool.mcp import MCPServer, is_mcp_enabled

    action = getattr(args, "action", None) or "status"
    as_json = bool(getattr(args, "json", False))
    stdio = bool(getattr(args, "stdio", False))
    foreground = bool(getattr(args, "foreground", False))
    host = getattr(args, "host", None)
    port = getattr(args, "port", None)

    mode = getattr(args, "mode", None)
    if getattr(args, "remote", False):
        mode = "remote"
    elif getattr(args, "local", False):
        mode = "local"

    behind_proxy = True if getattr(args, "behind_proxy", False) else None
    require_auth = True if getattr(args, "require_auth", False) else None
    tls_cert = getattr(args, "tls_cert", None)
    tls_key = getattr(args, "tls_key", None)

    active_server = server or MCPServer()

    if action == "help":
        from lmn_tool.core.cli import print_help

        return print_help("mcp")

    if action in {"bundle", "export-zip"}:
        return _handle_bundle_action(args, active_server)

    if action == "token":
        return _handle_token_action(args, active_server)

    if action == "tools":
        tools = active_server.registry.list_tools(refresh_plugins=True)
        if as_json:
            print(json.dumps({"enabled": is_mcp_enabled(active_server.config_manager), "tools": tools}, indent=2))
            return 0
        title(f"Lmn MCP Tools ({len(tools)})")
        if not is_mcp_enabled(active_server.config_manager):
            warn("MCP module is currently disabled (enable: lmn config set mcp_enabled true).")
        for t in tools:
            print(f"  {paint(t['name'], '32;1'):<26} {t['description']}")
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
        print(f"Mode    : {status.mode} (auth={'required' if status.auth_required else 'optional'}, tls={'on' if status.tls else 'off'})")
        if status.running:
            print(f"PID     : {status.pid}")
            print(f"Endpoint: {status.endpoint}")
            print(f"Started : {status.started_at}")
        else:
            print(f"Address : {status.endpoint} (when started)")
        if status.behind_proxy:
            print("Proxy   : behind HTTPS reverse proxy")
        print(f"Tokens  : {status.active_tokens} active")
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
            try:
                return active_server.serve_http(
                    host=host,
                    port=port,
                    mode=mode,
                    require_auth=require_auth,
                    behind_proxy=behind_proxy,
                    tls_cert=tls_cert,
                    tls_key=tls_key,
                )
            except (RuntimeError, ValueError) as exc:
                error(str(exc))
                return 1
        try:
            st = active_server.start_daemon(
                host=host,
                port=port,
                mode=mode,
                require_auth=require_auth,
                behind_proxy=behind_proxy,
                tls_cert=tls_cert,
                tls_key=tls_key,
            )
        except (RuntimeError, ValueError) as exc:
            error(str(exc))
            return 1
        ok(f"MCP server running (PID {st.pid}) on {st.endpoint} [{st.mode}]")
        scheme = "https" if st.tls else "http"
        print(f"Health  : {scheme}://{st.host}:{st.port}/health")
        print(f"Auth    : {'Bearer token required' if st.auth_required else 'Local open (enable --require-auth to lock)'}")
        print("Stdio   : lmn mcp start --stdio")
        return 0

    if action == "restart":
        stopped, msg = active_server.stop_daemon()
        if stopped:
            print(msg)
        try:
            st = active_server.start_daemon(
                host=host,
                port=port,
                mode=mode,
                require_auth=require_auth,
                behind_proxy=behind_proxy,
                tls_cert=tls_cert,
                tls_key=tls_key,
            )
        except (RuntimeError, ValueError) as exc:
            error(str(exc))
            return 1
        ok(f"MCP server restarted (PID {st.pid}) on {st.endpoint} [{st.mode}]")
        return 0

    error("Unknown mcp action. Use start, stop, restart, status, tools, token, bundle, or help.")
    return 2
