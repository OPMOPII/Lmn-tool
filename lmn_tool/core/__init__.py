"""Core platform package exporting backward-compatible APIs and v2 architecture modules."""

from lmn_tool.commands.doctor import DOCTOR_PRIMARY_PACKAGES, DoctorCheck, DoctorReport, cmd_doctor, run_doctor_checks
from lmn_tool.commands.update import (
    _create_update_backup,
    cmd_all_update,
    cmd_update,
    fetch_update_bytes,
    read_embedded_version,
    version_tuple,
)
from lmn_tool.core.cli import (
    HELP_SECTIONS,
    SECTION_ALIASES,
    build_parser,
    cmd_config,
    cmd_help,
    cmd_self_test,
    cmd_version,
    main,
    print_help,
)
from lmn_tool.core.command_loader import CommandRegistry, CommandSpec
from lmn_tool.core.config import ConfigManager, LmnConfig
from lmn_tool.core.logger import audit_log, get_logger, read_audit_logs
from lmn_tool.core.plugin_loader import PluginCommandSpec, PluginLoader, PluginManifest
from lmn_tool.core.security import SecurityPolicy, ValidationResult
from lmn_tool.installer import fetch_latest_version

__all__ = [
    "CommandRegistry",
    "CommandSpec",
    "ConfigManager",
    "DOCTOR_PRIMARY_PACKAGES",
    "DoctorCheck",
    "DoctorReport",
    "HELP_SECTIONS",
    "LmnConfig",
    "PluginCommandSpec",
    "PluginLoader",
    "PluginManifest",
    "SECTION_ALIASES",
    "SecurityPolicy",
    "ValidationResult",
    "_create_update_backup",
    "audit_log",
    "build_parser",
    "cmd_all_update",
    "cmd_config",
    "cmd_doctor",
    "cmd_help",
    "cmd_self_test",
    "cmd_update",
    "cmd_version",
    "fetch_latest_version",
    "fetch_update_bytes",
    "get_logger",
    "main",
    "print_help",
    "read_audit_logs",
    "read_embedded_version",
    "run_doctor_checks",
    "version_tuple",
]
