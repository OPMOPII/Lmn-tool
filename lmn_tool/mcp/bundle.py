"""ChatGPT Plugin / Custom GPT Actions + MCP App ZIP bundle generator."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any, Optional

from lmn_tool import VERSION
from lmn_tool.mcp.tools import MCPToolRegistry


def normalize_public_url(raw_url: Optional[str]) -> str:
    url = (raw_url or "").strip().rstrip("/")
    if not url:
        return "https://your-domain.example.com"
    if not (url.startswith("https://") or url.startswith("http://")):
        return f"https://{url}"
    return url


def build_ai_plugin_manifest(public_url: str) -> dict[str, Any]:
    base = normalize_public_url(public_url)
    return {
        "schema_version": "v1",
        "name_for_human": "Lmn Tool MCP",
        "name_for_model": "lmn_tool_mcp",
        "description_for_human": "Developer environment diagnostics, project analyzer, secret scanner, plugin runner, and Python/Node sandbox.",
        "description_for_model": (
            "Use Lmn Tool to inspect developer environments (lmn_doctor, lmn_system_info), "
            "analyze projects, scan for exposed secrets, run validated plugins, and execute code "
            "safely in an isolated Python/Node.js sandbox. Supports both MCP JSON-RPC (/mcp) and REST Actions (/api/mcp/*)."
        ),
        "auth": {
            "type": "user_http",
            "authorization_type": "bearer",
        },
        "api": {
            "type": "openapi",
            "url": f"{base}/openapi.json",
            "is_user_authenticated": False,
        },
        "logo_url": f"{base}/favicon.ico",
        "contact_email": "support@lmn-tool.local",
        "legal_info_url": f"{base}/docs/MCP_GUIDE.md",
    }


def build_openapi_spec(public_url: str, registry: Optional[MCPToolRegistry] = None) -> dict[str, Any]:
    base = normalize_public_url(public_url)
    reg = registry or MCPToolRegistry()
    tools = reg.list_tools(refresh_plugins=True)
    tool_names = [str(t["name"]) for t in tools]

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Lmn Tool MCP & Developer Actions API",
            "version": VERSION,
            "description": (
                "Remote HTTPS MCP Server + ChatGPT Actions / Plugins Creator API for Lmn Tool. "
                f"Registered tools ({len(tool_names)}): {', '.join(tool_names)}."
            ),
        },
        "servers": [
            {"url": base, "description": "Live Lmn Tool HTTPS MCP Server"},
        ],
        "security": [{"BearerAuth": []}],
        "paths": {
            "/mcp": {
                "post": {
                    "operationId": "mcpJsonRpc",
                    "summary": "MCP Streamable HTTP JSON-RPC 2.0 endpoint",
                    "description": "Supports initialize, ping, tools/list, and tools/call.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["jsonrpc", "method"],
                                    "properties": {
                                        "jsonrpc": {"type": "string", "default": "2.0"},
                                        "id": {"type": "integer", "default": 1},
                                        "method": {
                                            "type": "string",
                                            "enum": ["initialize", "ping", "tools/list", "tools/call"],
                                        },
                                        "params": {"type": "object", "additionalProperties": True},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "JSON-RPC 2.0 response"},
                        "401": {"description": "Missing or invalid Bearer token"},
                    },
                }
            },
            "/api/mcp/tools": {
                "get": {
                    "operationId": "listMcpTools",
                    "summary": "List all available Lmn Tool MCP tools and schemas",
                    "responses": {"200": {"description": "List of registered MCP tools"}},
                }
            },
            "/api/mcp/call": {
                "post": {
                    "operationId": "callMcpTool",
                    "summary": "Execute any Lmn Tool MCP tool by name",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name"],
                                    "properties": {
                                        "name": {"type": "string", "enum": tool_names},
                                        "arguments": {"type": "object", "additionalProperties": True},
                                        "approved": {"type": "boolean", "default": False},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "MCP tool execution result"},
                        "401": {"description": "Authentication required"},
                    },
                }
            },
            "/api/mcp/system-info": {
                "get": {
                    "operationId": "getSystemInfo",
                    "summary": "Inspect OS, CPU architecture, Termux detection, Python version, and storage",
                    "responses": {"200": {"description": "System info payload"}},
                }
            },
            "/api/mcp/doctor": {
                "get": {
                    "operationId": "runDoctor",
                    "summary": "Run Lmn Tool environment diagnostics",
                    "responses": {"200": {"description": "Doctor diagnostics report"}},
                }
            },
            "/api/mcp/analyze-project": {
                "post": {
                    "operationId": "analyzeProject",
                    "summary": "Analyze a project directory to detect stack and missing dependencies",
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"path": {"type": "string", "default": "."}},
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Project analysis report"}},
                }
            },
            "/api/mcp/security-scan": {
                "post": {
                    "operationId": "securityScan",
                    "summary": "Scan a directory for exposed API keys and unsafe configuration",
                    "requestBody": {
                        "required": False,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"path": {"type": "string", "default": "."}},
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Security scan findings"}},
                }
            },
            "/api/mcp/sandbox-python": {
                "post": {
                    "operationId": "runPythonSandbox",
                    "summary": "Execute Python code inside an isolated, network-blocked sandbox",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["code"],
                                    "properties": {
                                        "code": {"type": "string"},
                                        "timeout": {"type": "integer", "minimum": 1, "maximum": 120},
                                        "stdin": {"type": "string"},
                                        "approved": {"type": "boolean", "default": True},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Sandbox stdout, stderr, and exit code"}},
                }
            },
            "/api/mcp/sandbox-node": {
                "post": {
                    "operationId": "runNodeSandbox",
                    "summary": "Execute Node.js JavaScript inside an isolated, network-blocked sandbox",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["code"],
                                    "properties": {
                                        "code": {"type": "string"},
                                        "timeout": {"type": "integer", "minimum": 1, "maximum": 120},
                                        "stdin": {"type": "string"},
                                        "approved": {"type": "boolean", "default": True},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "Sandbox stdout, stderr, and exit code"}},
                }
            },
            "/api/mcp/plugins": {
                "get": {
                    "operationId": "listPlugins",
                    "summary": "List discovered Lmn Tool plugins and their MCP tool schemas",
                    "responses": {"200": {"description": "Plugins list"}},
                }
            },
        },
        "components": {
            "securitySchemes": {
                "BearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "lmn_mcp_token",
                }
            }
        },
    }


def _dict_to_yaml(obj: Any, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(obj, dict):
        if not obj:
            return "{}"
        lines: list[str] = []
        for k, v in obj.items():
            key_str = str(k)
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{key_str}:")
                lines.append(_dict_to_yaml(v, indent + 1))
            else:
                lines.append(f"{pad}{key_str}: {_dict_to_yaml(v, 0)}")
        return "\n".join(lines)
    if isinstance(obj, list):
        if not obj:
            return "[]"
        lines = []
        for item in obj:
            if isinstance(item, (dict, list)) and item:
                rendered = _dict_to_yaml(item, indent + 1).splitlines()
                first = rendered[0].lstrip() if rendered else "{}"
                lines.append(f"{pad}- {first}")
                for extra in rendered[1:]:
                    lines.append(extra)
            else:
                lines.append(f"{pad}- {_dict_to_yaml(item, 0)}")
        return "\n".join(lines)
    if isinstance(obj, bool):
        return "true" if obj else "false"
    if obj is None:
        return "null"
    if isinstance(obj, (int, float)):
        return str(obj)
    return json.dumps(str(obj), ensure_ascii=False)


def build_chatgpt_bundle_bytes(
    *,
    public_url: Optional[str] = None,
    registry: Optional[MCPToolRegistry] = None,
) -> bytes:
    """Create a complete ZIP package for ChatGPT Plugins Creator, GPT Actions, and MCP clients."""
    base = normalize_public_url(public_url)
    reg = registry or MCPToolRegistry()
    repo_root = Path(__file__).resolve().parent.parent.parent

    ai_plugin = build_ai_plugin_manifest(base)
    openapi_obj = build_openapi_spec(base, registry=reg)
    openapi_yaml = _dict_to_yaml(openapi_obj) + "\n"

    manifest_path = repo_root / "chatgpt_app" / "manifest.json"
    if manifest_path.is_file():
        app_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        app_manifest = {"name": "Lmn Tool Developer Platform", "version": VERSION}
    app_manifest.setdefault("mcp", {})
    app_manifest["mcp"]["remoteEndpoint"] = f"{base}/mcp"
    app_manifest["mcp"]["openApiUrl"] = f"{base}/openapi.json"
    app_manifest["mcp"]["pluginManifestUrl"] = f"{base}/.well-known/ai-plugin.json"

    mcp_client_config = {
        "mcpServers": {
            "lmn-tool-remote": {
                "transport": "streamable-http",
                "url": f"{base}/mcp",
                "headers": {
                    "Authorization": "Bearer <PASTE_YOUR_LMN_MCP_TOKEN_HERE>",
                },
            },
            "lmn-tool-local": {
                "command": "lmn",
                "args": ["mcp", "start", "--stdio"],
            },
        }
    }

    guide_md = f"""# Lmn Tool — ChatGPT Plugin & Remote MCP Bundle (v{VERSION})

This ZIP package connects **Lmn Tool** directly to ChatGPT (Plugins Creator / Custom GPT Actions / MCP Connectors) and compatible MCP hosts.

## Included Files
- `.well-known/ai-plugin.json` — ChatGPT Plugin manifest (`bearer` auth)
- `openapi.json` & `openapi.yaml` — OpenAPI 3.1 schema for ChatGPT Actions / Plugins Creator
- `manifest.json` — ChatGPT MCP App manifest
- `mcp-config.json` — Remote Streamable HTTP & Local stdio MCP client configuration
- `deploy/nginx-mcp.conf` & `deploy/cloudflared.yml` — HTTPS reverse proxy & Cloudflare Tunnel configs

## Quick Connection Steps
1. Generate a scoped Bearer token (saved hashed locally, never stored in this ZIP):
   ```bash
   lmn mcp token create chatgpt --scopes system_info,read_files,run_sandbox,approve_sensitive --days 30
   ```
2. Endpoint URLs:
   - **MCP Streamable HTTP**: `{base}/mcp`
   - **OpenAPI Schema**: `{base}/openapi.json`
   - **Plugin Manifest**: `{base}/.well-known/ai-plugin.json`
3. In ChatGPT Authentication settings, choose **API Key -> Bearer** and paste your `lmn_mcp_...` token.
"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr(".well-known/ai-plugin.json", json.dumps(ai_plugin, indent=2) + "\n")
        zf.writestr("openapi.json", json.dumps(openapi_obj, indent=2) + "\n")
        zf.writestr("openapi.yaml", openapi_yaml)
        zf.writestr("manifest.json", json.dumps(app_manifest, indent=2) + "\n")
        zf.writestr("mcp-config.json", json.dumps(mcp_client_config, indent=2) + "\n")
        zf.writestr("README.md", guide_md)

        for rel in ("deploy/nginx-mcp.conf", "deploy/cloudflared.yml"):
            src = repo_root / rel
            if src.is_file():
                zf.writestr(rel, src.read_text(encoding="utf-8"))

    return buf.getvalue()
