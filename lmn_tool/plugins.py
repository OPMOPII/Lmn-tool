"""Backward-compatible facade for legacy `lmn_tool.plugins` imports."""

from __future__ import annotations

from typing import Any

from lmn_tool.commands.plugins import cmd_plugin, run_plugin
from lmn_tool.core.plugin_loader import PluginLoader, USER_PLUGINS_DIR, repo_plugins_dir as _repo_plugins_dir


def discover_plugins() -> dict[str, dict[str, Any]]:
    loader = PluginLoader()
    manifests = loader.discover(force_refresh=True)
    return {
        name: {
            "name": m.name,
            "version": m.version,
            "description": m.description,
            "commands": [c.name for c in m.commands],
            "permissions": list(m.permissions),
            "metadata": dict(m.metadata),
            "path": m.entrypoint,
            "builtin": m.builtin,
            "valid": m.valid,
        }
        for name, m in manifests.items()
    }


__all__ = [
    "USER_PLUGINS_DIR",
    "_repo_plugins_dir",
    "cmd_plugin",
    "discover_plugins",
    "run_plugin",
]
