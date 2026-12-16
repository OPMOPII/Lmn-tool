"""Plugin CLI command handler (`lmn plugin list|info|install|remove|run`)."""

from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

from lmn_tool import VERSION
from lmn_tool.core.logger import audit_log
from lmn_tool.core.plugin_loader import PluginLoader, USER_PLUGINS_DIR, repo_plugins_dir
from lmn_tool.core.security import SecurityPolicy
from lmn_tool.history import record_event
from lmn_tool.utils import DATA_DIR, error, ok, paint, prompt_yes_no, safe_project_name, title, warn


def _loader() -> PluginLoader:
    return PluginLoader(security_policy=SecurityPolicy())


def _register_plugin_templates(manifest_templates: object, mod: object = None) -> None:
    tpls = manifest_templates if isinstance(manifest_templates, list) else getattr(mod, "PLUGIN_TEMPLATES", None)
    if not isinstance(tpls, list):
        return
    tpl_dir = DATA_DIR / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    for tpl in tpls:
        if isinstance(tpl, dict) and tpl.get("name"):
            tname = str(tpl["name"]).strip().lower()
            (tpl_dir / f"{tname}.json").write_text(json.dumps(tpl, indent=2) + "\n", encoding="utf-8")


def run_plugin(name: str, extra_args: list[str], *, loader: Optional[PluginLoader] = None) -> int:
    active_loader = loader or _loader()
    try:
        return active_loader.execute_plugin(name, extra_args)
    except LookupError:
        error(f"Plugin not found: '{name}'. Run 'lmn plugin list'.")
        return 2
    except (PermissionError, RuntimeError, ImportError) as exc:
        error(str(exc))
        return 1


def cmd_plugin(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "list"
    target = getattr(args, "target", None)
    auto_yes = bool(getattr(args, "yes", False))
    extra = list(getattr(args, "plugin_args", None) or [])
    loader = _loader()

    if action == "list":
        plugins = loader.discover(force_refresh=True)
        title("Lmn Plugins")
        if not plugins:
            print("No plugins installed.")
            return 0
        for name, manifest in sorted(plugins.items()):
            tag = "built-in" if manifest.builtin else "user"
            fmt = manifest.format
            cmds = ", ".join(c.name for c in manifest.commands) or name
            perms = ", ".join(manifest.permissions) or "none"
            status_badge = paint("OK", "32") if manifest.valid else paint("INVALID", "31")
            print(f"  {paint(name, '32;1'):<18} v{manifest.version} ({tag}, {fmt}) [{status_badge}]")
            print(f"      {manifest.description}")
            print(f"      Commands: {cmds}  |  Permissions: {perms}")
        print("\nRun a plugin: lmn plugin run <name> [args...]  (or 'lmn <plugin-command>')")
        return 0

    if action in {"info", "inspect"}:
        if not target:
            error("Usage: lmn plugin info <name>")
            return 2
        plugins = loader.discover(force_refresh=True)
        manifest = plugins.get(target)
        if not manifest:
            error(f"Plugin not found: '{target}'.")
            return 2
        title(f"Plugin Info: {manifest.name}")
        print(f"Version     : {manifest.version}")
        print(f"Format      : {manifest.format} ({'built-in' if manifest.builtin else 'user'})")
        print(f"Description : {manifest.description}")
        print(f"Entrypoint  : {manifest.entrypoint}")
        print(f"Permissions : {', '.join(manifest.permissions) or 'none'}")
        print(f"Commands    : {', '.join(c.name for c in manifest.commands) or manifest.name}")
        print(f"Hooks       : {', '.join(manifest.hooks.keys()) or 'none'}")
        print(f"MCP Export  : {manifest.mcp_tools}")
        eff_cfg = loader.get_plugin_config(manifest.name, manifest=manifest)
        if eff_cfg:
            print(f"Config      : {json.dumps(eff_cfg)}")
        if manifest.metadata:
            print(f"Metadata    : {json.dumps(manifest.metadata)}")
        if not manifest.valid:
            for err_msg in manifest.validation_errors:
                error(f"Validation  : {err_msg}")
        return 0 if manifest.valid else 1

    if action == "config":
        if not target:
            error("Usage: lmn plugin config <plugin-name> [key value]")
            return 2
        if len(extra) >= 2:
            try:
                updated = loader.set_plugin_config(target, extra[0], extra[1])
            except LookupError as exc:
                error(str(exc))
                return 2
            ok(f"Updated plugin config for '{target}': {json.dumps(updated)}")
            return 0
        plugins = loader.discover(force_refresh=True)
        if target not in plugins:
            error(f"Plugin not found: '{target}'.")
            return 2
        eff_cfg = loader.get_plugin_config(target, manifest=plugins[target])
        title(f"Plugin Config: {target}")
        print(json.dumps(eff_cfg, indent=2))
        return 0

    if action == "run":
        if not target:
            error("Usage: lmn plugin run <name> [args...]")
            return 2
        return run_plugin(target, extra, loader=loader)

    if action == "install":
        if not target:
            error("Usage: lmn plugin install <name|path|https://...>")
            return 2
        USER_PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
        src_path = Path(target).expanduser()
        sec = SecurityPolicy()

        # Folder plugin local install
        if src_path.is_dir():
            dest_dir = USER_PLUGINS_DIR / src_path.name
            if not safe_project_name(src_path.name):
                error("Invalid plugin folder name.")
                return 2
            temp_loader = PluginLoader(security_policy=sec, plugin_dirs=[src_path.parent])
            candidates = temp_loader.discover(force_refresh=True)
            found = next((m for m in candidates.values() if m.plugin_dir.resolve() == src_path.resolve()), None)
            if not found or not found.valid:
                errs = "; ".join(found.validation_errors) if found else "Missing plugin.json or main.py"
                error(f"Folder plugin validation failed: {errs}")
                return 1
            if dest_dir.exists():
                shutil.rmtree(dest_dir)
            shutil.copytree(src_path, dest_dir)
            _register_plugin_templates(found.metadata.get("templates"))
            record_event(
                "plugin_install",
                found.name,
                undo_data={"type": "remove_dir", "path": str(dest_dir)},
            )
            audit_log("plugin_install", actor=found.name, status="ok", details={"path": str(dest_dir)})
            ok(f"Installed folder plugin '{found.name}' -> {dest_dir}")
            return 0

        payload_bytes: bytes
        plugin_filename: str

        if src_path.is_file() and src_path.suffix == ".py":
            payload_bytes = src_path.read_bytes()
            plugin_filename = src_path.name
        elif target.startswith("https://"):
            if not auto_yes and not prompt_yes_no(f"Download and install plugin from '{target}'?", default=False):
                print("Cancelled.")
                return 0
            try:
                req = urllib.request.Request(target, headers={"User-Agent": f"lmn-tool/{VERSION}"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    payload_bytes = resp.read(250_000)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                error(f"Could not download plugin: {exc}")
                return 1
            parsed = urllib.parse.urlparse(target)
            plugin_filename = Path(parsed.path).name or "plugin.py"
            if not plugin_filename.endswith(".py"):
                plugin_filename += ".py"
        elif safe_project_name(target):
            builtin_dir = repo_plugins_dir() / target
            builtin_file = repo_plugins_dir() / f"{target}.py"
            if builtin_dir.is_dir():
                dest_dir = USER_PLUGINS_DIR / target
                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                shutil.copytree(builtin_dir, dest_dir)
                record_event("plugin_install", target, undo_data={"type": "remove_dir", "path": str(dest_dir)})
                ok(f"Installed plugin '{target}' -> {dest_dir}")
                return 0
            if builtin_file.is_file():
                payload_bytes = builtin_file.read_bytes()
                plugin_filename = builtin_file.name
            else:
                if not re.fullmatch(r"[A-Za-z0-9_-]+", target):
                    error("Invalid plugin name.")
                    return 2
                url = f"https://raw.githubusercontent.com/OPMOPII/Lmn-tool/main/plugins/{target}.py"
                if not auto_yes and not prompt_yes_no(f"Install plugin '{target}' from OPMOPII/Lmn-tool?", default=True):
                    print("Cancelled.")
                    return 0
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": f"lmn-tool/{VERSION}"})
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        payload_bytes = resp.read(250_000)
                    plugin_filename = f"{target}.py"
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    error(f"Plugin '{target}' not found locally or on GitHub: {exc}")
                    return 1
        else:
            error("Provide a valid plugin name, .py file, folder path, or HTTPS URL.")
            return 2

        try:
            source_text = payload_bytes.decode("utf-8")
            tree = ast.parse(source_text, filename=plugin_filename)
            declared_perms: list[str] = []
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name) and t.id == "PLUGIN_PERMISSIONS":
                            val = ast.literal_eval(node.value)
                            if isinstance(val, (list, tuple)):
                                declared_perms = [str(x) for x in val]
            perm_res = sec.validate_permissions(declared_perms)
            if not perm_res.allowed:
                error(perm_res.reason)
                return 1
            ast_res = sec.validate_plugin_source(source_text, declared_perms, filename=plugin_filename)
            if not ast_res.allowed:
                error(ast_res.reason)
                return 1
        except (UnicodeDecodeError, SyntaxError, ValueError) as exc:
            error(f"Plugin failed security/syntax validation: {exc}")
            return 1

        dest = USER_PLUGINS_DIR / plugin_filename
        dest.write_bytes(payload_bytes)

        try:
            manifest = loader.discover(force_refresh=True).get(plugin_filename.removesuffix(".py"))
            if manifest and manifest.valid:
                mod = loader.load_module(manifest)
                _register_plugin_templates(manifest.metadata.get("templates"), mod)
        except Exception:
            pass

        record_event(
            "plugin_install",
            plugin_filename.removesuffix(".py"),
            undo_data={"type": "remove_file", "path": str(dest)},
        )
        audit_log("plugin_install", actor=plugin_filename.removesuffix(".py"), status="ok")
        ok(f"Installed plugin '{plugin_filename.removesuffix('.py')}' -> {dest}")
        return 0

    if action == "remove":
        if not target or not safe_project_name(target):
            error("Usage: lmn plugin remove <name>")
            return 2
        clean_name = target.removesuffix(".py")
        dest_file = USER_PLUGINS_DIR / f"{clean_name}.py"
        dest_dir = USER_PLUGINS_DIR / clean_name
        if not dest_file.is_file() and not dest_dir.is_dir():
            warn(f"User plugin '{target}' is not installed in {USER_PLUGINS_DIR}.")
            return 0
        label = dest_dir.name if dest_dir.is_dir() else dest_file.name
        if not auto_yes and not prompt_yes_no(f"Warning: Remove plugin '{label}'?", default=False):
            print("Cancelled.")
            return 0
        if dest_dir.is_dir():
            shutil.rmtree(dest_dir)
        else:
            dest_file.unlink()
        audit_log("plugin_remove", actor=clean_name, status="ok")
        ok(f"Removed plugin: {label}")
        return 0

    error("Unknown plugin action. Use list, info, config, install, remove, or run.")
    return 2
