# Lmn Tool ChatGPT / Remote MCP App Integration

Use this manifest and deployment bundle to connect **Lmn Tool** as a secure MCP App in ChatGPT, Claude, Gemini CLI, or custom MCP hosts.

## 1. Issue a Scoped Bearer Token

Create a least-privilege token (starts with `lmn_mcp_`, stored only as a SHA-256 hash on disk):

```bash
lmn mcp token create chatgpt --scopes system_info,read_files,run_sandbox --days 30
```

To also allow sensitive tool execution (`lmn_sandbox_python`, `lmn_sandbox_node`, `lmn_run_plugin`) from remote clients without an extra per-call `X-Lmn-Approved: true` header, include `approve_sensitive`:

```bash
lmn mcp token create chatgpt-full --scopes system_info,read_files,run_sandbox,approve_sensitive --days 30
```

## 2. Start Lmn MCP Server Behind HTTPS

### Option A: Cloudflare Tunnel (Quickest for Termux / Home Linux)

1. Point `/deploy/cloudflared.yml` to your tunnel ID and domain (for example `https://mcp.example.com/mcp`).
2. Start Lmn MCP in remote proxy mode (stays bound to `127.0.0.1:8765`, requires Bearer auth):

```bash
lmn mcp start --remote --behind-proxy
cloudflared tunnel --config deploy/cloudflared.yml run
```

### Option B: Nginx Reverse Proxy + Let's Encrypt

```bash
sudo cp deploy/nginx-mcp.conf /etc/nginx/sites-available/lmn-mcp.conf
# Edit server_name and SSL cert paths, then reload Nginx
lmn mcp start --remote --behind-proxy
```

### Option C: Direct TLS Mode

```bash
lmn mcp start --remote --host 0.0.0.0 --port 8443 \
  --tls-cert /path/to/fullchain.pem \
  --tls-key /path/to/privkey.pem
```

## 3. Configure Your App / Client

In ChatGPT App / MCP client settings:
- **MCP Server URL**: `https://<your-domain>/mcp`
- **Transport**: Streamable HTTP (`POST /mcp`, `GET /mcp`, `DELETE /mcp`)
- **Authentication**: Bearer Token (`Authorization: Bearer lmn_mcp_...`)
