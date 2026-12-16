# Lmn Tool Developer Guide

This guide explains how to develop, test, extend, and release changes to Lmn Tool.

## Running Locally

```bash
# Run CLI directly from repo root
./lmn help
python3 -m lmn_tool.main doctor

# Run built-in self-test
./lmn self-test

# Run full unit test suite
python3 -m unittest discover -s tests -v
```

## Configuration Keys

Configuration lives at `~/.config/lmn-tool/config.json` (managed by `lmn_tool.core.config.ConfigManager`):

| Key | Default | Description |
| --- | --- | --- |
| `projects_dir` | `~/Projects` | Default root directory for `lmn new` and project tools |
| `default_branch` | `main` | Default branch when initializing repositories |
| `ai_model` | `gemini-4-hydrogen` | Model used by `lmn ask/explain/review/fix` |
| `package_prefix` | `com.lmn` | Default Android/Kotlin package prefix |
| `color` | `true` | Enable ANSI terminal color |
| `mcp_enabled` | `true` | Enable/disable the MCP Server module |
| `mcp_host` | `127.0.0.1` | Bind address for HTTP MCP daemon |
| `mcp_port` | `8765` | Port for HTTP MCP daemon |
| `sandbox_timeout` | `10` | Default timeout (seconds) for `lmn sandbox` |
| `sandbox_allow_network` | `false` | Policy flag recorded for sandbox runs |
| `strict_plugin_permissions` | `true` | Enforce declared plugin permissions |
| `allowed_dangerous_commands` | `[]` | Explicit allowlist for restricted binaries |

Manage values from CLI:

```bash
lmn config show
lmn config set sandbox_timeout 15
lmn config set mcp_enabled false
```

## Adding a New Command Module

1. Create a subpackage under `lmn_tool/commands/<feature>/__init__.py`.
2. Define a typed handler `cmd_<feature>(args: argparse.Namespace) -> int`.
3. Register its subparser inside `lmn_tool/core/cli.py` and add a concise mobile-friendly entry (`<= 38` chars usage string) to `HELP_SECTIONS`.
4. Add unit tests in `tests/` and verify `COLUMNS=40 ./lmn help` renders within mobile screen widths without wrapping bugs.

## Logs & Audit Trail

- Application logs: `~/.local/share/lmn-tool/logs/lmn.log`
- Audit events (JSONL): `~/.local/share/lmn-tool/logs/audit.jsonl`
- Sandbox execution logs (JSONL): `~/.local/share/lmn-tool/logs/sandbox.jsonl`

Override log location for testing or CI via `LMN_LOG_DIR=/tmp/lmn-logs`.

## Updating Manifest (`version.json`)

Before pushing changes to GitHub (`OPMOPII/Lmn-tool`), refresh `version.json` hashes for `lmn`, `lmn_tool/**/*.py`, `packages/*.json`, `templates/*.json`, and `plugins/**/*`, then verify:

```bash
./lmn self-test
python3 -m unittest discover -s tests -v
```
