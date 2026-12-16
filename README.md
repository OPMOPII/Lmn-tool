# Lmn Tool

**Lmn Tool Smart Developer Environment & Extensible AI Platform** — a modular command-line developer environment manager, plugin platform, isolated execution sandbox, and MCP server for **Termux** and **Linux**, built cleanly with Python's standard library (zero external runtime dependencies).

## Key Platform Capabilities

- **Modular Core & DI Entrypoint (`lmn_tool/core/`, `lmn_tool/main.py`)**: Typed configuration (`LmnConfig`), structured logging + JSONL audit trail (`logger.py`), and `SecurityPolicy` enforcing permission checks, command allowlists, and secret redaction.
- **Lmn Install Manager (`lmn install`)**: Check, inspect (`lmn install info <pkg>`), install, update, and remove 19+ developer tools (`flutter`, `python`, `node`, `java`, `kotlin`, `go`, `rust`, `android-tools`, `gradle`, etc.) from `packages/*.json`.
- **Plugin Architecture (`lmn plugin`)**: Automatic startup discovery of both folder-based (`plugins/<name>/plugin.json`) and single-file (`plugins/*.py`) plugins with declared `metadata`, `version`, `description`, `commands`, and AST-validated `permissions`.
- **Independent MCP Server (`lmn mcp`)**: JSON-RPC 2.0 Model Context Protocol server exposing Lmn diagnostics, project analysis, security scanning, plugin execution, and sandboxes over `--stdio` or local HTTP (`start|stop|restart|status|tools`). Easily disabled via `lmn config set mcp_enabled false`.
- **Secure Execution Sandbox (`lmn sandbox python|node`)**: Executes untrusted Python or Node.js code inside an isolated temporary directory with host secrets stripped, strict timeouts, CPU/file caps, and structured JSON/text results.
- **Enhanced Diagnostics (`lmn doctor`)**: Inspects Python, Git, Node, Java, Kotlin, Flutter, Android SDK (`ANDROID_HOME`, `adb`, `sdkmanager`), masked environment variables, storage, permissions, internet connectivity, packages, plugins, and MCP status (`--json` supported).
- **Extended Updates (`lmn update`)**: Supports `lmn update core`, `lmn update plugins`, `lmn update all`, and `lmn all update` with SHA-256 verification and automatic ZIP backups.
- **100% Backward Compatible**: Preserves every v1.x and v2.x command (`new`, `analyze`, `detect`, `fix`, `deploy`, `workspace`, `profile`, `export`, `import`, `security scan`, `history`, `backup`, `notes`, `tree`, `hash`, etc.).

## Quick Install (Termux & Linux)

```bash
pkg install python git   # On Termux (or apt install python3 git on Debian/Ubuntu)
curl -fsSL https://raw.githubusercontent.com/OPMOPII/Lmn-tool/main/install.sh | bash
```

## Quick Start Examples

```bash
lmn help                        # Mobile-friendly grouped command guide
lmn doctor                      # Full system, SDK, storage & network check
lmn doctor --json               # Machine-readable environment report
lmn install flutter             # Interactive install/update with version check
lmn sandbox python -c "print(6*7)" # Run isolated Python code
lmn sandbox node -c "console.log(process.version)"
lmn mcp tools                   # List MCP tools exposed by Lmn Tool
lmn mcp start --stdio           # Run MCP server over stdio JSON-RPC
lmn plugin list                 # List auto-discovered folder & file plugins
lmn env-report                  # Run command auto-registered by plugins/env_report
lmn update core                 # Verify & update Lmn Tool core from GitHub
lmn update plugins              # Verify & update plugins from GitHub
```

## Documentation

- [Architecture Overview](docs/ARCHITECTURE.md)
- [Developer Guide](docs/DEVELOPER_GUIDE.md)
- [Plugin Development Guide](docs/PLUGIN_GUIDE.md)
- [MCP Server Guide](docs/MCP_GUIDE.md)

## Web Terminal Workbench (AI Studio Preview)

This repository also includes an interactive Node.js + React web terminal (`server.ts`, `src/`) mirroring Lmn Tool's CLI, Install Manager, interactive `lmn new` wizard, Sandbox, MCP tools, and Gemini-powered engineering assistant (`npm run dev` on port `3000`).
