# Lmn Tool MCP Server & Remote HTTPS Guide

Lmn Tool includes an independent **Model Context Protocol (MCP)** server (`lmn_tool/mcp/`) speaking JSON-RPC 2.0 and Streamable HTTP (`2025-03-26` and `2024-11-05`). It exposes system diagnostics, project analysis, secret scanning, isolated Python/Node sandboxes, and auto-adapted plugins as MCP tools for ChatGPT Apps, IDE agents, and remote hosts.

## CLI Controls

```bash
lmn mcp tools [--json]                         # List built-in & plugin-adapted MCP tools
lmn mcp status [--json]                        # Show mode, TLS, proxy, token & endpoint status
lmn mcp start                                  # Local HTTP on 127.0.0.1:8765
lmn mcp start --stdio                          # Stdio JSON-RPC 2.0 transport
lmn mcp start --remote --behind-proxy          # Remote-ready loopback behind Nginx/Cloudflare
lmn mcp start --remote --host 0.0.0.0 \
  --port 8443 --tls-cert cert.pem --tls-key key.pem
lmn mcp stop                                   # Stop background MCP daemon
lmn mcp restart                                # Restart background MCP daemon
```

## Token Management & Scopes

Remote mode **always requires** a valid `Authorization: Bearer <token>` header. Tokens are prefixed with `lmn_mcp_`, displayed once at creation, and stored exclusively as SHA-256 hashes in `~/.local/share/lmn-tool/mcp/tokens.json` (`0600`).

```bash
# Issue a scoped token
lmn mcp token create chatgpt --scopes system_info,read_files,run_sandbox --days 30

# List tokens (never exposes secrets)
lmn mcp token list

# Rotate or revoke a token
lmn mcp token rotate chatgpt --days 30
lmn mcp token revoke chatgpt
```

Available scopes:
- `system_info` — `lmn_system_info`, `lmn_doctor`, `lmn_list_packages`
- `read_files` — `lmn_analyze_project`, `lmn_security_scan`, `lmn_list_plugins`
- `run_sandbox` — `lmn_sandbox_python`, `lmn_sandbox_node`
- `execute_commands` — `lmn_run_plugin`
- `approve_sensitive` — Pre-approves sensitive tools remotely (or send `X-Lmn-Approved: true` / `params._meta.approved: true`)
- `admin` — Full administrative access

## Built-in & Plugin-Adapted MCP Tools

| Tool | Description | Permissions |
| --- | --- | --- |
| `lmn_system_info` | OS, architecture, Termux detection, Python version, storage | `system_info` |
| `lmn_doctor` | Full environment health report (tools, Android SDK, env, net) | `system_info` |
| `lmn_list_packages` | List Install Manager packages and live install status | `system_info` |
| `lmn_analyze_project` | Detect language, framework, build files & gaps | `read_files` |
| `lmn_security_scan` | Scan a directory for exposed API keys & `.env` risks | `read_files` |
| `lmn_sandbox_python` | Run Python code inside a network-isolated, secret-stripped sandbox | `run_sandbox` |
| `lmn_sandbox_node` | Run Node.js code inside a network-isolated, secret-stripped sandbox | `run_sandbox` |
| `lmn_list_plugins` | List discovered plugins, commands & validation status | `read_files` |
| `lmn_run_plugin` | Execute a validated plugin and capture stdout/exit code | `execute_commands` |
| `lmn_plugin_<cmd>` | Auto-registered first-class tools from `/plugins` (`inputSchema`, `outputSchema`, `permissions`) | Plugin-declared |

## Security Architecture

- **Strict Input & Output Validation**: Every `tools/call` checks `arguments` against `inputSchema` before running.
- **Permission & Approval Enforcement**: `call_tool` enforces token scopes against `required_permissions` and gates sensitive tools (`lmn_sandbox_*`, `lmn_run_plugin`) behind approval policy (`mcp_sensitive_approval`: `remote` | `always` | `never`).
- **Fail-Closed Remote Startup**: `--remote` refuses to start unless at least one active Bearer token exists AND either `--tls-cert`/`--tls-key` or `--behind-proxy` is configured.
- **Sliding-Window Rate Limiting**: Returns HTTP `429` + `Retry-After` above `mcp_rate_limit_rpm` (default `60`).
- **Network-Isolated Sandbox**: When `sandbox_allow_network=false` (default), Python sockets and Node `net`/`http`/`https`/`fetch` calls are blocked at runtime (pair with OS sandboxing such as `bwrap`/`firejail` or containers for kernel-level namespace isolation).

## Remote HTTPS Setup (ChatGPT Apps / Remote Clients)

1. **Create a token**:
   ```bash
   lmn mcp token create chatgpt --scopes system_info,read_files,run_sandbox,approve_sensitive
   ```
2. **Start behind Cloudflare Tunnel or Nginx**:
   - Cloudflare Tunnel (`deploy/cloudflared.yml`):
     ```bash
     lmn mcp start --remote --behind-proxy
     cloudflared tunnel --config deploy/cloudflared.yml run
     ```
   - Nginx (`deploy/nginx-mcp.conf`): copy to `/etc/nginx/sites-available/`, configure domain + TLS certificates, then run `lmn mcp start --remote --behind-proxy`.
3. **Register App**: Use `chatgpt_app/manifest.json` metadata and point your client to `https://<your-domain>/mcp` with Bearer auth.

## Testing the Connection

### Health Check
```bash
curl -s http://127.0.0.1:8765/health
```

### Initialize + List Tools (Authenticated Remote / Local Auth)
```bash
curl -i -s -X POST https://<your-domain>/mcp \
  -H "Authorization: Bearer <YOUR_LMN_MCP_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}'

curl -s -X POST https://<your-domain>/mcp \
  -H "Authorization: Bearer <YOUR_LMN_MCP_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
```

### Call Tool (`lmn_plugin_env_report`)
```bash
curl -s -X POST https://<your-domain>/mcp \
  -H "Authorization: Bearer <YOUR_LMN_MCP_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"lmn_plugin_env_report","arguments":{"json":true}}}'
```

### Stdio Test
```bash
printf '{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n' | lmn mcp start --stdio
```

### ChatGPT Plugins / Actions ZIP Bundle
```bash
lmn mcp bundle --url https://<your-domain>
```
Exports a secret-free ZIP containing `.well-known/ai-plugin.json`, `openapi.json`, `openapi.yaml`, `manifest.json`, `mcp-config.json`, and reverse-proxy templates (`deploy/nginx-mcp.conf`, `deploy/cloudflared.yml`). When running the web workbench on port `3000`, `GET /api/mcp/bundle.zip`, `/.well-known/ai-plugin.json`, `/openapi.json`, and `POST /mcp` are served directly.

## Troubleshooting

- **`401 Unauthorized`**: Create a token (`lmn mcp token create chatgpt --scopes all`) and pass `Authorization: Bearer <token>`.
- **`approval_required` (`isError: true`)**: Remote sensitive tools (`lmn_sandbox_*`, `lmn_run_plugin`) require `approve_sensitive` scope or header `X-Lmn-Approved: true`.
- **Port conflict / restart errors**: Run `lmn mcp restart` or `lmn mcp stop` and check `lmn mcp status`.
- **External ChatGPT connection blocked by dev preview login**: Expose port `8765` or `3000` over public HTTPS (e.g., `cloudflared tunnel --config deploy/cloudflared.yml run` or Nginx TLS) rather than an auth-gated preview URL.

