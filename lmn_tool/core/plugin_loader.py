"""Modular, AST-validated plugin discovery and execution engine for Lmn Tool."""

from __future__ import annotations

import ast
import importlib.util
import inspect
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from lmn_tool.core.logger import audit_log, get_logger
from lmn_tool.core.security import SecurityPolicy
from lmn_tool.utils import DATA_DIR

USER_PLUGINS_DIR = DATA_DIR / "plugins"
logger = get_logger("lmn_tool.plugins")


def repo_plugins_dir() -> Path:
    return Path(__file__).resolve().parent.parent.parent / "plugins"


@dataclass(frozen=True)
class PluginCommandSpec:
    name: str
    description: str = ""
    usage: str = ""
    handler: str = "run"
    input_schema: Optional[dict[str, Any]] = None
    output_schema: Optional[dict[str, Any]] = None
    sensitive: bool = False


@dataclass
class PluginManifest:
    name: str
    version: str
    description: str
    commands: list[PluginCommandSpec]
    permissions: list[str]
    metadata: dict[str, Any]
    entrypoint: Path
    plugin_dir: Path
    format: str  # "folder" or "file"
    builtin: bool
    input_schema: Optional[dict[str, Any]] = None
    output_schema: Optional[dict[str, Any]] = None
    valid: bool = True
    validation_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "commands": [
                {
                    "name": c.name,
                    "description": c.description,
                    "usage": c.usage or c.name,
                    "handler": c.handler,
                    **({"inputSchema": c.input_schema} if c.input_schema else {}),
                    **({"outputSchema": c.output_schema} if c.output_schema else {}),
                }
                for c in self.commands
            ],
            "permissions": list(self.permissions),
            "metadata": dict(self.metadata),
            "entrypoint": str(self.entrypoint),
            "format": self.format,
            "builtin": self.builtin,
            **({"inputSchema": self.input_schema} if self.input_schema else {}),
            **({"outputSchema": self.output_schema} if self.output_schema else {}),
            "valid": self.valid,
            "validation_errors": list(self.validation_errors),
        }


@dataclass(frozen=True)
class PluginContext:
    plugin_name: str
    plugin_dir: Path
    permissions: tuple[str, ...]
    security_policy: SecurityPolicy


def _parse_commands_field(raw_commands: Any, fallback_name: str, fallback_desc: str) -> list[PluginCommandSpec]:
    specs: list[PluginCommandSpec] = []
    if isinstance(raw_commands, list):
        for item in raw_commands:
            if isinstance(item, str) and item.strip():
                specs.append(PluginCommandSpec(name=item.strip(), description=fallback_desc, handler="run"))
            elif isinstance(item, dict) and item.get("name"):
                in_schema = item.get("inputSchema") or item.get("input_schema")
                out_schema = item.get("outputSchema") or item.get("output_schema")
                specs.append(
                    PluginCommandSpec(
                        name=str(item["name"]).strip(),
                        description=str(item.get("description") or fallback_desc),
                        usage=str(item.get("usage") or item["name"]).strip(),
                        handler=str(item.get("handler") or "run").strip(),
                        input_schema=dict(in_schema) if isinstance(in_schema, dict) else None,
                        output_schema=dict(out_schema) if isinstance(out_schema, dict) else None,
                        sensitive=bool(item.get("sensitive", False)),
                    )
                )
    elif isinstance(raw_commands, dict):
        for cmd_name, meta in raw_commands.items():
            if isinstance(meta, dict):
                in_schema = meta.get("inputSchema") or meta.get("input_schema")
                out_schema = meta.get("outputSchema") or meta.get("output_schema")
                specs.append(
                    PluginCommandSpec(
                        name=str(cmd_name).strip(),
                        description=str(meta.get("description") or fallback_desc),
                        usage=str(meta.get("usage") or cmd_name).strip(),
                        handler=str(meta.get("handler") or "run").strip(),
                        input_schema=dict(in_schema) if isinstance(in_schema, dict) else None,
                        output_schema=dict(out_schema) if isinstance(out_schema, dict) else None,
                        sensitive=bool(meta.get("sensitive", False)),
                    )
                )
            else:
                specs.append(
                    PluginCommandSpec(
                        name=str(cmd_name).strip(),
                        description=str(meta or fallback_desc),
                        handler="run",
                    )
                )
    if not specs:
        specs.append(PluginCommandSpec(name=fallback_name, description=fallback_desc, handler="run"))
    return specs


def _extract_ast_metadata(py_file: Path) -> dict[str, Any]:
    """Read PLUGIN_* constants safely from Python AST without executing code."""
    source = py_file.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(py_file))
    info: dict[str, Any] = {"_source": source}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            for key in targets:
                if key.startswith("PLUGIN_"):
                    try:
                        info[key] = ast.literal_eval(node.value)
                    except (ValueError, SyntaxError):
                        pass
    return info


class PluginLoader:
    """Automatic startup plugin discovery, permission validator, and runtime dispatcher."""

    def __init__(
        self,
        security_policy: Optional[SecurityPolicy] = None,
        plugin_dirs: Optional[list[Path]] = None,
    ) -> None:
        self.security_policy = security_policy or SecurityPolicy()
        self.plugin_dirs = plugin_dirs
        self._cache: Optional[dict[str, PluginManifest]] = None

    def get_search_dirs(self) -> list[tuple[Path, bool]]:
        if self.plugin_dirs is not None:
            repo_dir = repo_plugins_dir().resolve()
            return [(d, d.resolve() == repo_dir) for d in self.plugin_dirs]
        return [
            (repo_plugins_dir(), True),
            (USER_PLUGINS_DIR, False),
        ]

    def _validate_manifest(
        self,
        *,
        name: str,
        version: str,
        description: str,
        commands: list[PluginCommandSpec],
        permissions: list[str],
        metadata: dict[str, Any],
        entrypoint: Path,
        plugin_dir: Path,
        fmt: str,
        builtin: bool,
        input_schema: Optional[dict[str, Any]] = None,
        output_schema: Optional[dict[str, Any]] = None,
    ) -> PluginManifest:
        errors: list[str] = []
        if not name:
            errors.append("Missing plugin name.")
        if not entrypoint.is_file():
            errors.append(f"Entrypoint not found: {entrypoint.name}")
        elif not self.security_policy.is_path_within(entrypoint, plugin_dir):
            errors.append(f"Entrypoint escapes plugin directory: {entrypoint}")

        perm_res = self.security_policy.validate_permissions(permissions)
        if not perm_res.allowed:
            errors.append(perm_res.reason)

        if entrypoint.is_file() and not errors:
            try:
                source = entrypoint.read_text(encoding="utf-8")
                ast_res = self.security_policy.validate_plugin_source(
                    source, permissions, filename=str(entrypoint)
                )
                if not ast_res.allowed:
                    errors.append(ast_res.reason)
            except (OSError, UnicodeDecodeError) as exc:
                errors.append(f"Could not read plugin entrypoint: {exc}")

        return PluginManifest(
            name=name,
            version=version,
            description=description,
            commands=commands,
            permissions=permissions,
            metadata=metadata,
            entrypoint=entrypoint,
            plugin_dir=plugin_dir,
            format=fmt,
            builtin=builtin,
            input_schema=input_schema,
            output_schema=output_schema,
            valid=len(errors) == 0,
            validation_errors=errors,
        )

    def _load_folder_plugin(self, subdir: Path, builtin: bool) -> Optional[PluginManifest]:
        manifest_file = subdir / "plugin.json"
        if not manifest_file.is_file():
            manifest_file = subdir / "manifest.json"

        metadata: dict[str, Any] = {}
        name = subdir.name
        version = "1.0.0"
        description = "Lmn Tool plugin"
        permissions: list[str] = []
        raw_commands: Any = None
        input_schema: Optional[dict[str, Any]] = None
        output_schema: Optional[dict[str, Any]] = None
        entry_rel = "main.py" if (subdir / "main.py").is_file() else "__init__.py"

        if manifest_file.is_file():
            try:
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("Manifest JSON must be an object.")
                raw_meta = data.get("metadata")
                if isinstance(raw_meta, dict):
                    metadata = dict(raw_meta)
                name = str(metadata.get("name") or data.get("name") or subdir.name).strip()
                version = str(data.get("version") or metadata.get("version") or "1.0.0").strip()
                description = str(data.get("description") or metadata.get("description") or description).strip()
                raw_perms = data.get("permissions")
                if isinstance(raw_perms, list):
                    permissions = [str(p).strip() for p in raw_perms if str(p).strip()]
                raw_commands = data.get("commands")
                raw_in_schema = data.get("inputSchema") or data.get("input_schema")
                raw_out_schema = data.get("outputSchema") or data.get("output_schema")
                if isinstance(raw_in_schema, dict):
                    input_schema = dict(raw_in_schema)
                if isinstance(raw_out_schema, dict):
                    output_schema = dict(raw_out_schema)
                if data.get("entrypoint"):
                    entry_rel = str(data["entrypoint"])
                elif metadata.get("entrypoint"):
                    entry_rel = str(metadata["entrypoint"])
            except (OSError, json.JSONDecodeError, ValueError) as exc:
                return PluginManifest(
                    name=name,
                    version=version,
                    description=description,
                    commands=[],
                    permissions=[],
                    metadata={},
                    entrypoint=subdir / entry_rel,
                    plugin_dir=subdir,
                    format="folder",
                    builtin=builtin,
                    valid=False,
                    validation_errors=[f"Invalid {manifest_file.name}: {exc}"],
                )
        else:
            entrypoint = subdir / entry_rel
            if not entrypoint.is_file():
                return None
            try:
                ast_meta = _extract_ast_metadata(entrypoint)
                raw_meta = ast_meta.get("PLUGIN_METADATA")
                if isinstance(raw_meta, dict):
                    metadata = dict(raw_meta)
                name = str(ast_meta.get("PLUGIN_NAME") or metadata.get("name") or subdir.name)
                version = str(ast_meta.get("PLUGIN_VERSION") or "1.0.0")
                description = str(ast_meta.get("PLUGIN_DESCRIPTION") or description)
                raw_perms = ast_meta.get("PLUGIN_PERMISSIONS")
                if isinstance(raw_perms, (list, tuple)):
                    permissions = [str(p).strip() for p in raw_perms if str(p).strip()]
                raw_commands = ast_meta.get("PLUGIN_COMMANDS")
                raw_in_schema = ast_meta.get("PLUGIN_INPUT_SCHEMA")
                raw_out_schema = ast_meta.get("PLUGIN_OUTPUT_SCHEMA")
                if isinstance(raw_in_schema, dict):
                    input_schema = dict(raw_in_schema)
                if isinstance(raw_out_schema, dict):
                    output_schema = dict(raw_out_schema)
            except (OSError, SyntaxError, UnicodeDecodeError) as exc:
                return PluginManifest(
                    name=name,
                    version=version,
                    description=description,
                    commands=[],
                    permissions=[],
                    metadata={},
                    entrypoint=entrypoint,
                    plugin_dir=subdir,
                    format="folder",
                    builtin=builtin,
                    valid=False,
                    validation_errors=[f"Failed to parse {entrypoint.name}: {exc}"],
                )

        entrypoint = subdir / entry_rel
        commands = _parse_commands_field(raw_commands, name, description)
        if not metadata:
            metadata = {"name": name}
        return self._validate_manifest(
            name=name,
            version=version,
            description=description,
            commands=commands,
            permissions=permissions,
            metadata=metadata,
            entrypoint=entrypoint,
            plugin_dir=subdir,
            fmt="folder",
            builtin=builtin,
            input_schema=input_schema,
            output_schema=output_schema,
        )

    def _load_file_plugin(self, py_file: Path, builtin: bool) -> Optional[PluginManifest]:
        try:
            ast_meta = _extract_ast_metadata(py_file)
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            return PluginManifest(
                name=py_file.stem,
                version="1.0.0",
                description="Invalid Python plugin",
                commands=[],
                permissions=[],
                metadata={},
                entrypoint=py_file,
                plugin_dir=py_file.parent,
                format="file",
                builtin=builtin,
                valid=False,
                validation_errors=[f"Syntax/read error: {exc}"],
            )

        raw_meta = ast_meta.get("PLUGIN_METADATA")
        metadata = dict(raw_meta) if isinstance(raw_meta, dict) else {"name": py_file.stem}
        name = str(ast_meta.get("PLUGIN_NAME") or metadata.get("name") or py_file.stem)
        version = str(ast_meta.get("PLUGIN_VERSION") or "1.0.0")
        description = str(ast_meta.get("PLUGIN_DESCRIPTION") or "Custom Lmn plugin")
        raw_perms = ast_meta.get("PLUGIN_PERMISSIONS")
        permissions = (
            [str(p).strip() for p in raw_perms if str(p).strip()]
            if isinstance(raw_perms, (list, tuple))
            else []
        )
        raw_in = ast_meta.get("PLUGIN_INPUT_SCHEMA")
        raw_out = ast_meta.get("PLUGIN_OUTPUT_SCHEMA")
        commands = _parse_commands_field(ast_meta.get("PLUGIN_COMMANDS"), name, description)
        return self._validate_manifest(
            name=name,
            version=version,
            description=description,
            commands=commands,
            permissions=permissions,
            metadata=metadata,
            entrypoint=py_file,
            plugin_dir=py_file.parent,
            fmt="file",
            builtin=builtin,
            input_schema=dict(raw_in) if isinstance(raw_in, dict) else None,
            output_schema=dict(raw_out) if isinstance(raw_out, dict) else None,
        )

    def discover(self, *, force_refresh: bool = False) -> dict[str, PluginManifest]:
        if self._cache is not None and not force_refresh:
            return dict(self._cache)

        discovered: dict[str, PluginManifest] = {}
        for folder, is_builtin in self.get_search_dirs():
            if not folder.is_dir():
                continue
            for entry in sorted(folder.iterdir(), key=lambda p: p.name):
                if entry.name.startswith(("_", ".")):
                    continue
                manifest: Optional[PluginManifest] = None
                if entry.is_dir():
                    manifest = self._load_folder_plugin(entry, is_builtin)
                elif entry.is_file() and entry.suffix == ".py":
                    manifest = self._load_file_plugin(entry, is_builtin)
                if manifest:
                    discovered[manifest.name] = manifest

        self._cache = dict(discovered)
        return discovered

    def get_command_map(self) -> dict[str, tuple[PluginManifest, PluginCommandSpec]]:
        """Map every auto-discovered plugin command name to its manifest & command spec."""
        mapping: dict[str, tuple[PluginManifest, PluginCommandSpec]] = {}
        for manifest in self.discover().values():
            if not manifest.valid:
                continue
            for cmd in manifest.commands:
                if cmd.name and cmd.name not in mapping:
                    mapping[cmd.name] = (manifest, cmd)
        return mapping

    def load_module(self, manifest: PluginManifest):
        module_name = f"lmn_plugin_{manifest.name.replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(module_name, str(manifest.entrypoint))
        if not spec or not spec.loader:
            raise ImportError(f"Could not create module spec for {manifest.entrypoint}")
        mod = importlib.util.module_from_spec(spec)
        if manifest.format == "folder":
            plugin_dir_str = str(manifest.plugin_dir)
            if plugin_dir_str not in sys.path:
                sys.path.insert(0, plugin_dir_str)
        spec.loader.exec_module(mod)
        return mod

    def execute_plugin(
        self,
        name: str,
        extra_args: list[str],
        *,
        command_name: Optional[str] = None,
    ) -> int:
        plugins = self.discover()
        manifest = plugins.get(name)
        handler_name = "run"

        if manifest is None:
            cmd_match = self.get_command_map().get(command_name or name)
            if cmd_match:
                manifest, cmd_spec = cmd_match
                handler_name = cmd_spec.handler
        elif command_name:
            for cmd_spec in manifest.commands:
                if cmd_spec.name == command_name:
                    handler_name = cmd_spec.handler
                    break

        if not manifest:
            raise LookupError(f"Plugin not found: '{name}'")

        if not manifest.valid:
            reasons = "; ".join(manifest.validation_errors) or "Manifest validation failed."
            audit_log("plugin_execute", actor=manifest.name, status="blocked", details={"reason": reasons})
            raise PermissionError(f"Plugin '{manifest.name}' failed validation: {reasons}")

        # Enforce declared permissions on non-empty security-sensitive capabilities
        perm_check = self.security_policy.validate_permissions(manifest.permissions)
        if not perm_check.allowed:
            audit_log("plugin_execute", actor=manifest.name, status="blocked", details={"reason": perm_check.reason})
            raise PermissionError(perm_check.reason)

        mod = self.load_module(manifest)
        fn = getattr(mod, handler_name, None) or getattr(mod, "run", None)
        if not callable(fn):
            raise RuntimeError(f"Plugin '{manifest.name}' must define a callable '{handler_name}(args)' function.")

        ctx = PluginContext(
            plugin_name=manifest.name,
            plugin_dir=manifest.plugin_dir,
            permissions=tuple(manifest.permissions),
            security_policy=self.security_policy,
        )
        sig = inspect.signature(fn)
        audit_log(
            "plugin_execute",
            actor=manifest.name,
            status="started",
            details={"command": command_name or manifest.name, "permissions": manifest.permissions},
        )
        if len(sig.parameters) >= 2:
            result = int(fn(extra_args, ctx) or 0)
        else:
            result = int(fn(extra_args) or 0)
        logger.info("Executed plugin %s (%s) -> exit=%s", manifest.name, handler_name, result)
        return result
