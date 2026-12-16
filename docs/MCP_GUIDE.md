# Lmn Tool MCP Server Documentation

Lmn Tool includes an independent **Model Context Protocol (MCP)** server (`lmn_tool/mcp/`) speaking JSON-RPC 2.0 (`protocolVersion: 2024-11-05`). It allows AI clients (such as IDEs, terminal agents, and MCP hosts) to inspect your environment, analyze repositories, scan for secrets, manage plugins, and execute isolated Python/Node snippets.

## CLI Controls

```bash
lmn mcp tools [--json]           # List all exposed MCP tools & schemas
lmn mcp status [--json]          # Show enablement, PID, endpoint, and tool count
lmn mcp start                    # Start detached HTTP MCP server on 127.0.0.1:8765
lmn mcp start --stdio            # Run MCP JSON-RPC 2.0 over stdin/stdout
lmn mcp stop                     # Stop background MCP server
lmn mcp restart                  # Restart background MCP server
```

## Disabling the MCP Module

MCP is completely decoupled from the core CLI. To disable it:

```bash
lmn config set mcp_enabled false
```

Or per-process via environment variable:

```bash
LMN_MCP_ENABLED=0 lmn mcp status
```

## Exposed MCP Tools

| Tool | Description | Permissions |
| --- | --- | --- |
| `lmn_system_info` | OS, architecture, Termux detection, Python version, storage | `system_info` |
| `lmn_doctor` | Full environment health report (tools, Android SDK, env, net) | `system_info` |
| `lmn_list_packages` | List Install Manager packages and live install status | `system_info` |
| `lmn_analyze_project` | Detect language, framework, build files & gaps | `read_files` |
| `lmn_security_scan` | Scan a directory for exposed API keys & `.env` risks | `read_files` |
| `lmn_sandbox_python` | Run Python code inside an isolated, secret-stripped sandbox | `run_sandbox` |
| `lmn_sandbox_node` | Run Node.js code inside an isolated, secret-stripped sandbox | `run_sandbox` |
| `lmn_list_plugins` | List discovered plugins, commands & validation status | `read_files` |
| `lmn_run_plugin` | Execute a validated plugin and capture stdout/exit code | `execute_commands` |

## Transports

### 1. Stdio Transport (Recommended for Desktop/IDE Clients)

Configure your MCP host command:

```json
{
  "mcpServers": {
    "lmn-tool": {
      "command": "lmn",
      "args": ["mcp", "start", "--stdio"]
    }
  }
}
```

### 2. Local HTTP JSON-RPC Transport

When started via `lmn mcp start`, the server binds to `127.0.0.1:8765` by default:
- `GET /health` — Server readiness & tool count
- `GET /tools` — JSON list of registered MCP tool schemas
- `POST /mcp` — Standard JSON-RPC 2.0 endpoint (`initialize`, `ping`, `tools/list`, `tools/call`)

Example request:

```bash
curl -s http://127.0.0.1:8765/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```
