# Lmn Tool Architecture

Lmn Tool is structured as a modular, dependency-injected Python platform designed to scale cleanly across Termux and Linux environments without external runtime dependencies.

## Directory Layout

```text
lmn                         # Executable bootstrapper & CLI entrypoint
lmn_tool/
├── __init__.py             # Version, repository, and runtime constants
├── main.py                 # Dependency injection container (LmnPlatform) & entrypoint
├── cli.py                  # Backward-compatible facade for legacy imports
├── core/
│   ├── __init__.py         # Core exports and backward-compatible symbols
│   ├── cli.py              # Grouped & flat argparse dispatcher + mobile help renderer
│   ├── command_loader.py   # Unified built-in & plugin CommandRegistry
│   ├── config.py           # Typed dataclass LmnConfig & ConfigManager
│   ├── logger.py           # Structured file logger, secret redactor, and JSONL audit log
│   ├── plugin_loader.py    # Folder & single-file plugin auto-discovery + AST validation
│   └── security.py         # SecurityPolicy: permissions, allowlists, sandbox env builder
├── commands/
│   ├── bridge/             # Connected Android Bridge CLI (`lmn bridge ...`)
│   ├── doctor/             # Detailed diagnostics (SDKs, env, sandbox, MCP, bridge)
│   ├── git/                # Git/GitHub workflow adapters
│   ├── mcp/                # MCP daemon, tokens & bundle CLI (`lmn mcp ...`)
│   ├── plugins/            # Plugin management commands (`lmn plugin ...`)
│   ├── python/             # Python runtime & sandbox shortcut (`lmn python`)
│   ├── sandbox/            # Isolated runtime CLI (`lmn sandbox python|node`)
│   └── update/             # Core & plugin SHA-256 verified GitHub updaters
├── bridge/
│   └── android_bridge.py   # Explicit-approval, allowlisted ADB Android bridge
├── mcp/
│   ├── auth.py             # Hashed Bearer token manager & sliding-window rate limiter
│   ├── bundle.py           # OpenAPI 3.1 + ai-plugin.json + ZIP bundle exporter
│   ├── plugin_adapter.py   # Auto-adapts validated plugins into MCP tools
│   ├── server.py           # Independent JSON-RPC 2.0 MCP server (stdio + HTTP/HTTPS daemon)
│   └── tools.py            # MCPToolRegistry exposing Lmn capabilities as MCP Tools
├── sandbox/
│   └── runner.py           # Isolated SandboxRunner (temp dir, timeouts, network block)
└── utils/                  # Terminal helpers, path helpers, color/width utilities
packages/                   # Declarative JSON definitions for managed tools
templates/                  # Reusable project templates
plugins/                    # Built-in plugins (both folder and single-file formats)
docs/                       # Platform, Developer, Plugin, and MCP documentation
tests/                      # Unit & integration test suite
```

## Architectural Principles

1. **Zero-Breakage Backward Compatibility**:
   - Every v1.x command (`lmn notes`, `lmn backup`, `lmn hash`, `lmn tree`, `lmn git`, etc.) and v2.x import path (`lmn_tool.core`, `lmn_tool.cli`, `lmn_tool.plugins`, `lmn_tool.utils`) remains supported.
2. **Dependency Injection (`LmnPlatform`)**:
   - `lmn_tool/main.py` wires `ConfigManager`, `SecurityPolicy`, `PluginLoader`, `CommandRegistry`, `SandboxRunner`, and `MCPServer` explicitly so subsystems can be tested in isolation or swapped independently.
3. **Decoupled MCP Module**:
   - All MCP server logic lives strictly inside `lmn_tool/mcp/` and `lmn_tool/commands/mcp/`. Setting `mcp_enabled = false` or `LMN_MCP_ENABLED=0` cleanly disables MCP without affecting any other CLI capability.
4. **Security-First Execution**:
   - External commands pass through `SecurityPolicy.validate_command()`.
   - Plugins undergo AST inspection before loading or installation.
   - Sandbox runs strip host secrets (`GEMINI_API_KEY`, `OPENAI_API_KEY`, `GITHUB_TOKEN`, etc.) and execute inside short-lived temporary directories with explicit timeouts and output caps.
5. **Structured Audit Trail**:
   - Security checks, plugin runs, sandbox executions, configuration changes, and updates emit JSON-line audit entries to `~/.local/share/lmn-tool/logs/audit.jsonl` with automatic secret redaction.
