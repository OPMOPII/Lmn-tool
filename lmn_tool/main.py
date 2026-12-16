"""Modular dependency-injected entrypoint for the Lmn Tool platform."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from lmn_tool.core.cli import main as cli_main
from lmn_tool.core.command_loader import CommandRegistry
from lmn_tool.core.config import ConfigManager
from lmn_tool.core.plugin_loader import PluginLoader
from lmn_tool.core.security import SecurityPolicy
from lmn_tool.mcp import MCPServer, MCPToolRegistry
from lmn_tool.sandbox import SandboxRunner


@dataclass
class LmnPlatform:
    """Dependency injection container wiring core, plugins, sandbox, and MCP."""

    config_manager: ConfigManager = field(default_factory=ConfigManager)
    security_policy: Optional[SecurityPolicy] = None
    plugin_loader: Optional[PluginLoader] = None
    command_registry: Optional[CommandRegistry] = None
    sandbox_runner: Optional[SandboxRunner] = None
    mcp_server: Optional[MCPServer] = None

    def __post_init__(self) -> None:
        if self.security_policy is None:
            self.security_policy = SecurityPolicy(config_manager=self.config_manager)
        if self.plugin_loader is None:
            self.plugin_loader = PluginLoader(security_policy=self.security_policy)
        if self.command_registry is None:
            self.command_registry = CommandRegistry(plugin_loader=self.plugin_loader)
        if self.sandbox_runner is None:
            self.sandbox_runner = SandboxRunner(
                security_policy=self.security_policy,
                config_manager=self.config_manager,
            )
        if self.mcp_server is None:
            registry = MCPToolRegistry(
                config_manager=self.config_manager,
                security_policy=self.security_policy,
                sandbox_runner=self.sandbox_runner,
                plugin_loader=self.plugin_loader,
            )
            self.mcp_server = MCPServer(registry=registry, config_manager=self.config_manager)


def main(argv: Optional[Sequence[str]] = None) -> int:
    platform_ctx = LmnPlatform()
    return cli_main(
        argv,
        plugin_loader=platform_ctx.plugin_loader,
        command_registry=platform_ctx.command_registry,
    )


if __name__ == "__main__":
    raise SystemExit(main())
