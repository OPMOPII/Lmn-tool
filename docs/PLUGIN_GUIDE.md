# Lmn Tool Plugin Development Guide

Lmn Tool automatically discovers plugins at startup from:
1. Built-in repository plugins: `<repo>/plugins/`
2. User-installed plugins: `~/.local/share/lmn-tool/plugins/`

No manual registration is required—dropping a valid plugin folder or `.py` file into `plugins/` registers both the plugin and its declared CLI commands immediately.

## Plugin Formats

### 1. Folder Plugin (Recommended)

Create a folder inside `plugins/<your_plugin>/`:

```text
plugins/my_plugin/
├── plugin.json
└── main.py
```

#### `plugin.json`

```json
{
  "metadata": {
    "name": "my-plugin",
    "author": "Your Name",
    "category": "productivity",
    "entrypoint": "main.py"
  },
  "version": "1.0.0",
  "description": "Short summary of what this plugin does.",
  "commands": [
    {
      "name": "my-cmd",
      "description": "Run custom workflow",
      "usage": "my-cmd [args]",
      "handler": "run"
    }
  ],
  "permissions": [
    "read_files",
    "system_info"
  ]
}
```

#### `main.py`

Handlers may accept either `(args: list[str])` or `(args: list[str], ctx: PluginContext)`:

```python
from __future__ import annotations

def run(args: list[str], ctx=None) -> int:
    print(f"Running {ctx.plugin_name if ctx else 'my-plugin'} with args={args}")
    return 0
```

Because `"my-cmd"` is listed in `commands`, users can invoke it either directly via:

```bash
lmn my-cmd --flag
```

or explicitly via:

```bash
lmn plugin run my-plugin --flag
```

### 2. Single-File Plugin (`*.py`)

Single-file plugins define AST-readable constants at module top level:

```python
PLUGIN_NAME = "hello"
PLUGIN_VERSION = "1.0.0"
PLUGIN_DESCRIPTION = "Sample greeting plugin."
PLUGIN_PERMISSIONS = ["system_info"]
PLUGIN_COMMANDS = ["hello"]

def run(args: list[str]) -> int:
    print("Hello!")
    return 0
```

## Allowed Permissions

| Permission | Purpose |
| --- | --- |
| `read_files` | Read local workspace files |
| `write_files` | Modify or create project files |
| `run_sandbox` | Dispatch code to `SandboxRunner` |
| `network` | Perform outbound HTTPS requests |
| `git_read` | Read repository git status/log |
| `git_write` | Stage, commit, or push git changes |
| `system_info` | Read OS/runtime/environment metrics |
| `execute_commands` | Required if source calls `subprocess.*`, `os.system`, `eval`, or `exec` |

## Security Validation

During discovery and `lmn plugin install`:
- Unknown permissions fail validation.
- Entrypoints escaping the plugin directory are rejected.
- Python AST scanning blocks plugins invoking `subprocess.run`, `os.system`, `eval`, or `exec` unless `execute_commands` is explicitly declared.

## Hooks, Configuration & Optional MCP Exports

Plugins may optionally declare:
- **`hooks`**: Lifecycle callbacks (`on_startup`, `on_doctor`, `before_command`, `after_command`) inside `plugin.json` (`"hooks": {"on_doctor": "check_health"}`) or `PLUGIN_HOOKS = {"on_doctor": "check_health"}`. Hook exceptions are isolated and logged without crashing core commands.
- **`config`**: Default configuration dictionary (`"config": {"verbose": false}` or `PLUGIN_CONFIG`). Runtime overrides saved via `lmn plugin config <name> <key> <value>` are passed automatically via `ctx.config`.
- **`mcp_tools`**: Controls automatic MCP tool exposure (`true` by default, `false` to opt out of MCP export, or `["cmd_name"]` to export specific commands only).

## CLI Commands

```bash
lmn plugin list                      # List discovered plugins, versions & permissions
lmn plugin info env-report           # Inspect metadata, hooks, config & MCP export status
lmn plugin config my-plugin key val  # Read or override per-plugin configuration
lmn plugin run env-report --json     # Execute plugin entrypoint
lmn plugin install ./my_plugin       # Validate & install a local plugin folder or .py
lmn plugin remove my_plugin          # Remove a user-installed plugin safely
lmn update plugins                   # Check & update plugins from GitHub manifest
```

