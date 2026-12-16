import { spawn } from 'node:child_process';
import express, { Request, Response } from 'express';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  COMMAND_CATALOG,
  LMN_HOME,
  VERSION,
  WizardState,
  advanceWizardStep,
  getBackupFilePath,
  runLmnCommand,
} from './src/lmnEngine.ts';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

interface BridgeResponse {
  status: number;
  headers?: Record<string, string>;
  bodyBase64?: string;
  json?: unknown;
}

function resolvePublicBaseUrl(req: Request): string {
  const protoHeader = String(req.headers['x-forwarded-proto'] ?? '').split(',')[0].trim();
  const hostHeader = String(req.headers['x-forwarded-host'] ?? req.headers.host ?? '').split(',')[0].trim();
  const proto = protoHeader || req.protocol || 'https';
  if (hostHeader) {
    return `${proto}://${hostHeader}`;
  }
  return process.env.LMN_MCP_PUBLIC_URL?.trim() || 'http://127.0.0.1:3000';
}

function runPythonBridge(payload: Record<string, unknown>, timeoutMs = 25_000): Promise<BridgeResponse> {
  return new Promise((resolve, reject) => {
    const pyScript = `
import base64, json, os, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
from lmn_tool.mcp import (
    MCPAuthManager,
    MCPServer,
    SlidingWindowRateLimiter,
    build_ai_plugin_manifest,
    build_chatgpt_bundle_bytes,
    build_openapi_spec,
)
from lmn_tool.utils import DATA_DIR

req = json.loads(sys.stdin.read() or "{}")
action = req.get("action")
public_url = req.get("public_url") or ""

def get_auth_record(auth_header):
    # Check Web Workbench LMN_HOME tokens first, then process user home tokens, plus LMN_MCP_TOKEN env
    rec = MCPAuthManager().verify_bearer(auth_header)
    if rec is not None:
        return rec
    alt_home = req.get("user_home")
    if alt_home:
        alt_tokens = Path(alt_home) / ".local" / "share" / "lmn-tool" / "mcp" / "tokens.json"
        if alt_tokens.is_file():
            return MCPAuthManager(token_file=alt_tokens).verify_bearer(auth_header)
    return None

if action == "ai_plugin":
    print(json.dumps({"status": 200, "json": build_ai_plugin_manifest(public_url)}))
    sys.exit(0)

if action == "openapi":
    spec = build_openapi_spec(public_url)
    fmt = req.get("format", "json")
    if fmt == "yaml":
        from lmn_tool.mcp.bundle import _dict_to_yaml
        raw = (_dict_to_yaml(spec) + "\\n").encode("utf-8")
        print(json.dumps({"status": 200, "headers": {"Content-Type": "application/yaml; charset=utf-8"}, "bodyBase64": base64.b64encode(raw).decode("ascii")}))
    else:
        print(json.dumps({"status": 200, "json": spec}))
    sys.exit(0)

if action == "bundle_zip":
    raw = build_chatgpt_bundle_bytes(public_url=public_url)
    print(json.dumps({
        "status": 200,
        "headers": {
            "Content-Type": "application/zip",
            "Content-Disposition": 'attachment; filename="lmn-chatgpt-mcp-plugin.zip"',
        },
        "bodyBase64": base64.b64encode(raw).decode("ascii"),
    }))
    sys.exit(0)

auth_header = req.get("authorization") or ""
token_rec = get_auth_record(auth_header)
if token_rec is None:
    print(json.dumps({
        "status": 401,
        "headers": {"WWW-Authenticate": 'Bearer realm="lmn-tool-mcp"'},
        "json": {
            "error": "Authentication required. Generate a token via 'lmn mcp token create chatgpt' and send Authorization: Bearer <token>.",
        },
    }))
    sys.exit(0)

server = MCPServer()
scopes = token_rec.expanded_scopes()
actor = f"token:{token_rec.name}"
approved = bool(req.get("approved", False))

if action == "mcp_get":
    accept = str(req.get("accept") or "")
    if "text/event-stream" in accept:
        body = b"event: endpoint\\ndata: /mcp\\n\\n"
        print(json.dumps({
            "status": 200,
            "headers": {"Content-Type": "text/event-stream; charset=utf-8"},
            "bodyBase64": base64.b64encode(body).decode("ascii"),
        }))
    else:
        print(json.dumps({
            "status": 200,
            "json": {
                "server": "lmn-tool-mcp",
                "protocolVersion": "2025-03-26",
                "transport": "streamable-http",
                "endpoint": f"{public_url.rstrip('/')}/mcp",
                "tools": len(server.registry.list_tools()),
            },
        }))
    sys.exit(0)

if action == "mcp_post":
    body = req.get("body")
    if isinstance(body, list):
        resps = []
        for item in body:
            r = server.handle_jsonrpc(item, granted_scopes=scopes, approved=approved, actor=actor, remote=True)
            if r is not None:
                resps.append(r)
        print(json.dumps({"status": 202 if not resps else 200, "json": resps if resps else None}))
    else:
        resp = server.handle_jsonrpc(body, granted_scopes=scopes, approved=approved, actor=actor, remote=True)
        print(json.dumps({"status": 202 if resp is None else 200, "json": resp}))
    sys.exit(0)

if action == "list_tools":
    print(json.dumps({"status": 200, "json": {"tools": server.registry.list_tools(refresh_plugins=True)}}))
    sys.exit(0)

if action == "call_tool":
    tool_name = str(req.get("tool") or "").strip()
    tool_args = req.get("arguments")
    result = server.registry.call_tool(
        tool_name,
        tool_args if isinstance(tool_args, dict) else {},
        granted_scopes=scopes,
        approved=approved,
        actor=actor,
        remote=True,
    )
    status = 403 if result.get("structuredContent", {}).get("code") == "permission_denied" else 200
    print(json.dumps({"status": status, "json": result}))
    sys.exit(0)

print(json.dumps({"status": 400, "json": {"error": "Unsupported bridge action"}}))
`;
    const child = spawn('python3', ['-c', pyScript], {
      cwd: process.cwd(),
      env: { ...process.env, HOME: LMN_HOME },
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    let out = '';
    let err = '';
    const timer = setTimeout(() => {
      child.kill('SIGTERM');
      reject(new Error('MCP bridge timed out'));
    }, timeoutMs);
    child.stdout.on('data', (chunk: Buffer) => {
      out += chunk.toString('utf-8');
    });
    child.stderr.on('data', (chunk: Buffer) => {
      err += chunk.toString('utf-8');
    });
    child.on('error', (e) => {
      clearTimeout(timer);
      reject(e);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      if (code !== 0 && !out.trim()) {
        reject(new Error(err.trim() || `Python bridge exited with code ${code}`));
        return;
      }
      try {
        resolve(JSON.parse(out.trim()) as BridgeResponse);
      } catch {
        reject(new Error(err.trim() || `Invalid bridge response: ${out.slice(0, 200)}`));
      }
    });
    child.stdin.end(JSON.stringify({ ...payload, user_home: os.homedir() }));
  });
}

function sendBridgeResult(res: Response, result: BridgeResponse): void {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Cache-Control', 'no-store');
  if (result.headers) {
    for (const [k, v] of Object.entries(result.headers)) {
      res.setHeader(k, v);
    }
  }
  if (result.bodyBase64) {
    res.status(result.status).send(Buffer.from(result.bodyBase64, 'base64'));
    return;
  }
  if (result.status === 202 || result.status === 204 || result.json === null || result.json === undefined) {
    res.status(result.status).end();
    return;
  }
  res.status(result.status).json(result.json);
}

async function startServer() {
  const app = express();
  const port = Number(process.env.PORT) || 3000;

  app.set('trust proxy', true);
  app.use(express.json({ limit: '1mb' }));

  app.get('/api/health', (_req, res) => {
    res.json({ ok: true, app: 'Lmn Tool', version: VERSION });
  });

  app.get('/api/commands', (_req, res) => {
    res.json({ version: VERSION, commands: COMMAND_CATALOG });
  });

  app.post('/api/run', async (req, res) => {
    const command = typeof req.body?.command === 'string' ? req.body.command : '';
    const rawCols = Number(req.body?.columns);
    const columns = Number.isFinite(rawCols) && rawCols >= 32 ? Math.min(200, Math.floor(rawCols)) : 80;
    const result = await runLmnCommand(command, columns);
    res.json(result);
  });

  app.post('/api/wizard', async (req, res) => {
    const wizard = req.body?.wizard as WizardState | undefined;
    const answer = typeof req.body?.answer === 'string' ? req.body.answer : '';
    if (!wizard || !wizard.step) {
      res.status(400).json({ error: 'Invalid wizard state' });
      return;
    }
    const result = await advanceWizardStep(wizard, answer);
    res.json(result);
  });

  app.get('/api/backups/:filename', (req, res) => {
    const filePath = getBackupFilePath(req.params.filename);
    if (!filePath) {
      res.status(404).json({ error: 'Backup file not found' });
      return;
    }
    res.download(filePath, req.params.filename);
  });

  // Allow ChatGPT Actions / Plugins Creator / MCP Inspector to access MCP & discovery routes
  app.use((req, res, next) => {
    if (
      req.path === '/mcp' ||
      req.path === '/.well-known/ai-plugin.json' ||
      req.path === '/openapi.json' ||
      req.path === '/openapi.yaml' ||
      req.path.startsWith('/api/mcp/')
    ) {
      res.setHeader('Access-Control-Allow-Origin', '*');
      res.setHeader('Access-Control-Allow-Methods', 'GET, POST, DELETE, OPTIONS');
      res.setHeader(
        'Access-Control-Allow-Headers',
        'Content-Type, Authorization, Mcp-Session-Id, X-Lmn-Approved, MCP-Protocol-Version',
      );
      res.setHeader('Access-Control-Expose-Headers', 'Mcp-Session-Id');
      if (req.method === 'OPTIONS') {
        res.status(204).end();
        return;
      }
    }
    next();
  });

  // ChatGPT Plugin / Actions discovery & downloadable ZIP bundle
  app.get('/.well-known/ai-plugin.json', async (req, res) => {
    try {
      const result = await runPythonBridge({
        action: 'ai_plugin',
        public_url: resolvePublicBaseUrl(req),
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to build ai-plugin.json' });
    }
  });

  app.get('/openapi.json', async (req, res) => {
    try {
      const result = await runPythonBridge({
        action: 'openapi',
        format: 'json',
        public_url: resolvePublicBaseUrl(req),
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to build OpenAPI spec' });
    }
  });

  app.get('/openapi.yaml', async (req, res) => {
    try {
      const result = await runPythonBridge({
        action: 'openapi',
        format: 'yaml',
        public_url: resolvePublicBaseUrl(req),
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to build OpenAPI YAML' });
    }
  });

  app.get('/api/mcp/bundle.zip', async (req, res) => {
    try {
      const customUrl = typeof req.query.url === 'string' ? req.query.url : '';
      const result = await runPythonBridge({
        action: 'bundle_zip',
        public_url: customUrl || resolvePublicBaseUrl(req),
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to generate ZIP bundle' });
    }
  });

  app.all('/api/mcp/bundle-data', async (req, res) => {
    try {
      const bodyUrl = typeof req.body?.url === 'string' ? req.body.url.trim() : '';
      const queryUrl = typeof req.query.url === 'string' ? req.query.url.trim() : '';
      const result = await runPythonBridge({
        action: 'bundle_zip',
        public_url: bodyUrl || queryUrl || resolvePublicBaseUrl(req),
      });
      if (result.status !== 200 || !result.bodyBase64) {
        sendBridgeResult(res, result);
        return;
      }
      res.setHeader('Cache-Control', 'no-store');
      res.json({
        filename: 'lmn-chatgpt-mcp-plugin.zip',
        contentType: 'application/zip',
        base64: result.bodyBase64,
      });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to generate ZIP bundle' });
    }
  });

  // Live MCP Streamable HTTP & ChatGPT REST Actions endpoints (Bearer token enforced)
  app.get('/mcp', async (req, res) => {
    try {
      const result = await runPythonBridge({
        action: 'mcp_get',
        public_url: resolvePublicBaseUrl(req),
        authorization: req.headers.authorization ?? '',
        accept: req.headers.accept ?? '',
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'MCP GET failed' });
    }
  });

  app.post('/mcp', async (req, res) => {
    try {
      const approved = String(req.headers['x-lmn-approved'] ?? '').toLowerCase() === 'true';
      const result = await runPythonBridge({
        action: 'mcp_post',
        public_url: resolvePublicBaseUrl(req),
        authorization: req.headers.authorization ?? '',
        approved,
        body: req.body,
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({
        jsonrpc: '2.0',
        id: null,
        error: { code: -32603, message: err instanceof Error ? err.message : 'Internal MCP error' },
      });
    }
  });

  app.delete('/mcp', async (req, res) => {
    try {
      const result = await runPythonBridge({
        action: 'mcp_get',
        public_url: resolvePublicBaseUrl(req),
        authorization: req.headers.authorization ?? '',
      });
      if (result.status === 401) {
        sendBridgeResult(res, result);
        return;
      }
      res.json({ terminated: true });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to close MCP session' });
    }
  });

  app.get('/api/mcp/tools', async (req, res) => {
    try {
      const result = await runPythonBridge({
        action: 'list_tools',
        authorization: req.headers.authorization ?? '',
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Failed to list tools' });
    }
  });

  app.post('/api/mcp/call', async (req, res) => {
    try {
      const approved = Boolean(req.body?.approved) || String(req.headers['x-lmn-approved'] ?? '').toLowerCase() === 'true';
      const result = await runPythonBridge({
        action: 'call_tool',
        authorization: req.headers.authorization ?? '',
        tool: req.body?.name ?? '',
        arguments: req.body?.arguments ?? {},
        approved,
      });
      sendBridgeResult(res, result);
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : 'Tool call failed' });
    }
  });

  const restToolRoutes: Array<{ method: 'get' | 'post'; route: string; tool: string }> = [
    { method: 'get', route: '/api/mcp/system-info', tool: 'lmn_system_info' },
    { method: 'get', route: '/api/mcp/doctor', tool: 'lmn_doctor' },
    { method: 'get', route: '/api/mcp/plugins', tool: 'lmn_list_plugins' },
    { method: 'post', route: '/api/mcp/analyze-project', tool: 'lmn_analyze_project' },
    { method: 'post', route: '/api/mcp/security-scan', tool: 'lmn_security_scan' },
    { method: 'post', route: '/api/mcp/sandbox-python', tool: 'lmn_sandbox_python' },
    { method: 'post', route: '/api/mcp/sandbox-node', tool: 'lmn_sandbox_node' },
  ];

  for (const item of restToolRoutes) {
    app[item.method](item.route, async (req, res) => {
      try {
        const bodyArgs = req.method === 'GET' ? {} : (req.body && typeof req.body === 'object' ? { ...req.body } : {});
        const approved = Boolean(bodyArgs.approved) || String(req.headers['x-lmn-approved'] ?? '').toLowerCase() === 'true';
        delete bodyArgs.approved;
        const result = await runPythonBridge({
          action: 'call_tool',
          authorization: req.headers.authorization ?? '',
          tool: item.tool,
          arguments: bodyArgs,
          approved,
        });
        sendBridgeResult(res, result);
      } catch (err) {
        res.status(500).json({ error: err instanceof Error ? err.message : 'MCP action error' });
      }
    });
  }

  if (process.env.NODE_ENV !== 'production') {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.join(__dirname, 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  }

  app.listen(port, '0.0.0.0', () => {
    console.log(`Lmn Tool v${VERSION} server listening on http://0.0.0.0:${port}`);
  });
}

startServer().catch((err) => {
  console.error('Failed to start Lmn Tool server:', err);
  process.exit(1);
});
