"""Backward-compatible facade for `lmn_tool.cli`."""

from lmn_tool.core.cli import (
    _register_ai_subcommands,
    _register_android_subcommands,
    _register_core_subcommands,
    _register_flutter_subcommands,
    _register_github_subcommands,
    _register_package_subcommands,
    _register_project_subcommands,
    _register_system_subcommands,
    _register_web_subcommands,
    build_parser,
    main,
)

__all__ = [
    "_register_ai_subcommands",
    "_register_android_subcommands",
    "_register_core_subcommands",
    "_register_flutter_subcommands",
    "_register_github_subcommands",
    "_register_package_subcommands",
    "_register_project_subcommands",
    "_register_system_subcommands",
    "_register_web_subcommands",
    "build_parser",
    "main",
]
