"""Dynamic built-in and plugin command registry for Lmn Tool."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from lmn_tool.core.plugin_loader import PluginCommandSpec, PluginLoader, PluginManifest


@dataclass(frozen=True)
class CommandSpec:
    name: str
    group: str
    description: str
    usage: str
    handler: Callable[..., int]
    is_plugin: bool = False
    plugin_name: str = ""


class CommandRegistry:
    """Collects built-in command specs and automatically discovered plugin commands."""

    def __init__(self, plugin_loader: Optional[PluginLoader] = None) -> None:
        self.plugin_loader = plugin_loader or PluginLoader()
        self._commands: dict[str, CommandSpec] = {}
        self._plugin_commands: dict[str, tuple[PluginManifest, PluginCommandSpec]] = {}

    def register(self, spec: CommandSpec) -> None:
        self._commands[spec.name] = spec

    def discover_plugins(self, *, force_refresh: bool = False) -> dict[str, tuple[PluginManifest, PluginCommandSpec]]:
        self.plugin_loader.discover(force_refresh=force_refresh)
        self._plugin_commands = self.plugin_loader.get_command_map()
        for cmd_name, (manifest, cmd_spec) in self._plugin_commands.items():
            if cmd_name not in self._commands:
                def _make_runner(plugin_name: str, command_name: str) -> Callable[..., int]:
                    def _run_plugin_cmd(args: Any) -> int:
                        extra = list(getattr(args, "plugin_args", None) or [])
                        return self.plugin_loader.execute_plugin(
                            plugin_name,
                            extra,
                            command_name=command_name,
                        )
                    return _run_plugin_cmd

                self._commands[cmd_name] = CommandSpec(
                    name=cmd_name,
                    group="plugin",
                    description=cmd_spec.description or manifest.description,
                    usage=cmd_spec.usage or cmd_name,
                    handler=_make_runner(manifest.name, cmd_name),
                    is_plugin=True,
                    plugin_name=manifest.name,
                )
        return dict(self._plugin_commands)

    def get(self, name: str) -> Optional[CommandSpec]:
        return self._commands.get(name)

    def plugin_commands(self) -> dict[str, tuple[PluginManifest, PluginCommandSpec]]:
        return dict(self._plugin_commands)

    def all_commands(self) -> list[CommandSpec]:
        return [self._commands[k] for k in sorted(self._commands)]
