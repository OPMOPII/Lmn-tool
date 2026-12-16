"""Core help, config, version, self-test helpers, and modular CLI parser/dispatcher."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import tempfile
import textwrap
from pathlib import Path
from typing import Optional, Sequence

from lmn_tool import APP_NAME, UPDATE_BRANCH, UPDATE_REPO, VERSION
from lmn_tool.ai import cmd_ask, cmd_commit, cmd_explain, cmd_fix, cmd_review
from lmn_tool.analyzer import cmd_analyze, cmd_deploy, cmd_detect, cmd_fix_smart
from lmn_tool.android import cmd_adb, cmd_apk, cmd_build, cmd_gradle, cmd_sign
from lmn_tool.commands.bridge import cmd_bridge
from lmn_tool.commands.doctor import DOCTOR_PRIMARY_PACKAGES, cmd_doctor
from lmn_tool.commands.git import cmd_clone, cmd_git, cmd_pull, cmd_push, cmd_release, cmd_status as cmd_github_status, cmd_sync
from lmn_tool.commands.mcp import cmd_mcp
from lmn_tool.commands.plugins import cmd_plugin
from lmn_tool.commands.python import cmd_python
from lmn_tool.commands.sandbox import cmd_sandbox
from lmn_tool.commands.update import cmd_all_update, cmd_update, version_tuple
from lmn_tool.core.command_loader import CommandRegistry
from lmn_tool.core.config import ConfigManager
from lmn_tool.core.logger import audit_log, get_logger
from lmn_tool.core.plugin_loader import PluginLoader
from lmn_tool.core.security import SecurityPolicy
from lmn_tool.dev import cmd_flutter, cmd_web
from lmn_tool.env_transfer import cmd_export, cmd_import, cmd_profile, cmd_upgrade
from lmn_tool.history import cmd_history
from lmn_tool.installer import cmd_install, cmd_installed, cmd_remove, load_packages
from lmn_tool.legacy import (
    cmd_backup,
    cmd_clean,
    cmd_date,
    cmd_hash,
    cmd_notes,
    cmd_random,
    cmd_size,
    cmd_timer,
    cmd_tree,
)
from lmn_tool.ops import cmd_find, cmd_status as cmd_env_status
from lmn_tool.package import (
    cmd_pkg_install,
    cmd_pkg_list,
    cmd_pkg_search,
    cmd_pkg_uninstall,
    cmd_pkg_update,
)
from lmn_tool.project import (
    cmd_create_legacy,
    cmd_new,
    cmd_project_delete,
    cmd_project_doctor,
    cmd_project_list,
    cmd_project_open,
    cmd_project_rename,
    cmd_project_search,
    cmd_template_list,
)
from lmn_tool.security import cmd_security
from lmn_tool.system import cmd_battery, cmd_cpu, cmd_info, cmd_network, cmd_ram, cmd_storage
from lmn_tool.utils import (
    CACHE_DIR,
    CONFIG_FILE,
    HOME,
    NOTES_FILE,
    error,
    get_terminal_width,
    human_bytes,
    is_termux,
    load_config,
    ok,
    paint,
    show_banner,
    title,
)
from lmn_tool.workspace import cmd_workspace

logger = get_logger("lmn_tool.cli")

HELP_SECTIONS: dict[str, dict[str, object]] = {
    "core": {
        "label": "Core",
        "commands": [
            ("help [section]", "Show grouped commands or a section"),
            ("version", "Show Lmn Tool version & build info"),
            ("status [--check]", "Show environment status summary"),
            ("upgrade check", "Check Lmn & tool updates safely"),
            ("update [core|plugins|all]", "Update Lmn core and/or plugins"),
            ("all update [-y]", "Update Lmn Tool and all dev tools"),
            ("doctor [--json]", "Full check: SDKs, env, storage & net"),
            ("export [file]", "Export tools & settings to ZIP"),
            ("import <zip>", "Restore settings & tools from ZIP"),
            ("config [show|get|set|reset]", "Inspect or update configuration"),
            ("history [undo]", "Show action history or undo last"),
            ("self-test", "Run built-in verification tests"),
        ],
    },
    "sandbox": {
        "label": "Sandbox",
        "commands": [
            ("sandbox python -c CODE", "Run isolated Python code safely"),
            ("sandbox node -c CODE", "Run isolated Node.js code safely"),
            ("sandbox python <file>", "Execute Python script in sandbox"),
            ("sandbox node <file>", "Execute Node script in sandbox"),
        ],
    },
    "mcp": {
        "label": "MCP Server",
        "commands": [
            ("mcp start [--remote|--stdio]", "Start MCP server (local, remote, stdio)"),
            ("mcp stop", "Stop background MCP server"),
            ("mcp restart", "Restart background MCP server"),
            ("mcp status [--json]", "Show MCP mode, TLS & endpoint"),
            ("mcp tools [--json]", "List all registered MCP tools"),
            ("mcp token create <name>", "Issue Bearer token for remote MCP"),
            ("mcp token list|rotate|revoke", "Manage MCP authentication tokens"),
            ("mcp bundle [out.zip]", "Build ChatGPT Plugin & MCP ZIP"),
        ],
    },
    "project": {
        "label": "Project",
        "commands": [
            ("new [name] [--template T]", "Smart interactive project wizard"),
            ("template list", "List reusable project templates"),
            ("analyze [path]", "Detect project type, SDKs & gaps"),
            ("detect [path]", "Detect stack & missing dependencies"),
            ("fix [path] [-y]", "Smart auto-fix or AI error fix"),
            ("deploy [path] [-y]", "Build & package APK, web or release"),
            ("project doctor [target]", "Inspect project dependencies & Git"),
            ("open <name>", "Show project path or open in $EDITOR"),
            ("list [path]", "List projects in ~/Projects"),
            ("rename <old> <new>", "Rename a project folder"),
            ("delete <name> [-y]", "Delete a project folder safely"),
            ("search <query>", "Search projects by name"),
        ],
    },
    "workspace": {
        "label": "Workspace",
        "commands": [
            ("workspace list", "List workspace presets & stacks"),
            ("workspace create <name>", "Create a developer stack preset"),
            ("workspace check [name]", "Check readiness of workspace tools"),
            ("profile [name]", "Inspect or apply developer profile"),
        ],
    },
    "install": {
        "label": "Install Manager",
        "commands": [
            ("install <package>", "Check, install, or update a tool"),
            ("install info <package>", "Show size, requirements & version"),
            ("install --help", "List all languages, SDKs & tools"),
            ("installed", "Show installed vs missing dev tools"),
            ("remove <package>", "Remove tool with confirmation"),
        ],
    },
    "github": {
        "label": "GitHub",
        "commands": [
            ("clone <repo> [dest]", "Clone URL or owner/repo shorthand"),
            ("github status", "Show concise Git status & branch"),
            ("pull [remote] [branch]", "Pull latest commits"),
            ("push [remote] [branch]", "Push commits to remote"),
            ("sync", "Fetch --all --prune and pull --rebase"),
            ("release <tag>", "Create Git tag or GitHub release"),
        ],
    },
    "android": {
        "label": "Android",
        "commands": [
            ("build [task]", "Build Android (./gradlew assembleDebug)"),
            ("apk [path]", "Locate built APK files and sizes"),
            ("sign <apk>", "Sign APK with apksigner or jarsigner"),
            ("gradle <args...>", "Run ./gradlew or system gradle"),
            ("adb <args...>", "Run adb (default: adb devices)"),
        ],
    },
    "bridge": {
        "label": "Android Bridge",
        "commands": [
            ("bridge status [--json]", "Show ADB bridge connection & safety"),
            ("bridge connect [--approve]", "Pair & approve real ADB device"),
            ("bridge actions", "List allowlisted safe bridge actions"),
            ("bridge exec <action>", "Run allowlisted read-only ADB action"),
            ("bridge stop | revoke", "Emergency stop & revoke device access"),
        ],
    },
    "flutter": {
        "label": "Flutter",
        "commands": [
            ("flutter doctor", "Check Flutter SDK & targets"),
            ("flutter devices", "List available devices/emulators"),
            ("flutter build [target]", "Build Flutter app (default: apk)"),
            ("flutter run", "Run Flutter app on target device"),
            ("flutter clean", "Clean Flutter build artifacts"),
        ],
    },
    "web": {
        "label": "Web Development",
        "commands": [
            ("web serve [dir] [-p port]", "Serve static HTML/JS locally"),
            ("web dev", "Run package.json dev script"),
            ("web build", "Run package.json production build"),
        ],
    },
    "ai": {
        "label": "AI Assistant",
        "commands": [
            ("ask <prompt...>", "Ask a coding or Termux question"),
            ("explain <file|text>", "Explain code or a command"),
            ("review <file>", "Review file for bugs & quality"),
            ("fix <file|error>", "Suggest fixes for code or error"),
            ("commit [--apply]", "Generate commit msg from git diff"),
        ],
    },
    "plugin": {
        "label": "Plugins",
        "commands": [
            ("plugin list", "List built-in and user plugins"),
            ("plugin info <name>", "Inspect metadata, hooks & config"),
            ("plugin config <name>", "View or update plugin configuration"),
            ("plugin install <src>", "Install plugin (.py, folder, URL)"),
            ("plugin run <name> [args]", "Execute an installed plugin"),
            ("plugin remove <name>", "Remove user plugin safely"),
        ],
    },
    "security": {
        "label": "Security",
        "commands": [
            ("security scan [path]", "Scan project for exposed secrets"),
        ],
    },
    "package": {
        "label": "Package Manager",
        "commands": [
            ("pkg install <pkgs...>", "Install OS packages via pkg/apt"),
            ("pkg uninstall <pkgs...>", "Remove OS packages"),
            ("pkg update", "Update OS package manager indexes"),
            ("pkg search <query>", "Search OS packages"),
            ("pkg list", "List OS-installed packages"),
        ],
    },
    "system": {
        "label": "System",
        "commands": [
            ("info", "Show platform, Python & Termux info"),
            ("cpu", "Show CPU arch, cores & model"),
            ("ram", "Show memory usage (alias: memory)"),
            ("storage [path]", "Show disk usage"),
            ("battery", "Show battery percentage & status"),
            ("network", "Show local IP, DNS & GitHub check"),
        ],
    },
    "utils": {
        "label": "Utilities (v1.x compatible)",
        "commands": [
            ("find <name>", "Search projects, repos, APKs & tools"),
            ("notes [add|list|search|clear]", "Manage local quick notes"),
            ("backup <path>", "Create timestamped ZIP backup"),
            ("backup auto | restore [zip]", "Auto backup env or restore ZIP"),
            ("clean [-y]", "Clean Lmn Tool cache"),
            ("clean smart [-y]", "Clean cache, build dirs & old zips"),
            ("tree [path] [--depth N]", "Display directory tree"),
            ("size <path>", "Measure file or folder size"),
            ("hash <path>", "Compute SHA-256 checksum"),
            ("timer <seconds>", "Terminal countdown timer"),
            ("random [min] [max]", "Generate random integer"),
            ("date [--utc]", "Show local or UTC date/time"),
        ],
    },
}

SECTION_ALIASES = {
    "core": "core",
    "basics": "core",
    "upgrade": "core",
    "sandbox": "sandbox",
    "mcp": "mcp",
    "project": "project",
    "projects": "project",
    "template": "project",
    "templates": "project",
    "analyze": "project",
    "deploy": "project",
    "workspace": "workspace",
    "workspaces": "workspace",
    "profile": "workspace",
    "profiles": "workspace",
    "install": "install",
    "installer": "install",
    "github": "github",
    "git": "github",
    "android": "android",
    "bridge": "bridge",
    "flutter": "flutter",
    "web": "web",
    "ai": "ai",
    "development": "development",
    "dev": "development",
    "plugin": "plugin",
    "plugins": "plugin",
    "security": "security",
    "sec": "security",
    "package": "package",
    "packages": "package",
    "pkg": "package",
    "system": "system",
    "sys": "system",
    "utils": "utils",
    "util": "utils",
}


def _print_help_items(commands: list[tuple[str, str]], cols: int) -> None:
    if cols < 72:
        wrap_width = max(24, cols - 4)
        for usage, desc in commands:
            print(f"  {paint(usage, '32;1')}")
            print(
                textwrap.fill(
                    desc,
                    width=wrap_width,
                    initial_indent="    ",
                    subsequent_indent="    ",
                )
            )
    else:
        col_width = 28
        desc_width = max(28, cols - col_width - 4)
        for usage, desc in commands:
            wrapped = textwrap.wrap(desc, width=desc_width) or [""]
            print(f"  {paint(usage.ljust(col_width), '32;1')} {wrapped[0]}")
            for extra in wrapped[1:]:
                print(f"  {' ' * col_width} {extra}")


def print_help(section: Optional[str] = None) -> int:
    cols = get_terminal_width()
    if section:
        key = SECTION_ALIASES.get(section.lower())
        if key == "development":
            title("Development (android, flutter, web, ai)")
            for dev_key in ("android", "flutter", "web", "ai"):
                info = HELP_SECTIONS[dev_key]
                title(f"{info['label']}  [{dev_key}]")
                _print_help_items(info["commands"], cols)  # type: ignore[arg-type]
            print(f"\nTip: Run {paint('lmn help', '36')} to view all groups.")
            return 0
        if not key or key not in HELP_SECTIONS:
            error(f"Unknown help section: '{section}'.")
            print("Available sections: " + ", ".join([*HELP_SECTIONS.keys(), "development"]))
            return 2
        info = HELP_SECTIONS[key]
        title(str(info["label"]))
        _print_help_items(info["commands"], cols)  # type: ignore[arg-type]
        if key == "install":
            print(f"\nTip: Run {paint('lmn install --help', '36')} to see all 19 managed packages.")
        else:
            print(f"\nTip: Run {paint('lmn help', '36')} to view all groups.")
        return 0

    show_banner()
    if cols < 64:
        print("\nUsage: lmn <cmd>  |  lmn <group> <cmd>")
        print("Filter: lmn help <section>")
        print(
            textwrap.fill(
                "Sections: " + ", ".join([*HELP_SECTIONS.keys(), "development"]),
                width=max(24, cols - 1),
                subsequent_indent="  ",
            )
        )
    else:
        print("\nUsage: lmn <command> [options]  |  lmn <group> <command> [options]")
        print("Filter: lmn help <core|sandbox|mcp|project|install|development|github|plugin|system|utils>")

    for key, info in HELP_SECTIONS.items():
        title(f"{info['label']}  [{key}]")
        _print_help_items(info["commands"], cols)  # type: ignore[arg-type]

    print("\nExamples:")
    print("  lmn sandbox python -c \"print(42)\"")
    print("  lmn mcp tools")
    print("  lmn install flutter")
    print("  lmn doctor")
    return 0


def cmd_help(args: argparse.Namespace) -> int:
    return print_help(getattr(args, "section", None))


def cmd_version(_args: argparse.Namespace) -> int:
    root = Path(__file__).resolve().parent.parent.parent
    mode = "Termux" if is_termux() else "Linux"
    pkg_count = len(load_packages())
    tpl_dir = root / "templates"
    tpl_count = len(list(tpl_dir.glob("*.json"))) if tpl_dir.is_dir() else 0
    plug_count = len(PluginLoader().discover())
    print(f"{APP_NAME} {VERSION}")
    print(f"Build   : v{VERSION} ({UPDATE_REPO}@{UPDATE_BRANCH})")
    print(f"System  : {platform.system()} {platform.machine()} ({mode})")
    print(f"Python  : {platform.python_version()}")
    print(f"Updater : GitHub raw + SHA-256 verification")
    print(f"Root    : {root} ({pkg_count} packages, {tpl_count} templates, {plug_count} plugins)")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "show"
    key = getattr(args, "key", None)
    value = getattr(args, "value", None)
    mgr = ConfigManager(CONFIG_FILE)
    cfg = load_config()

    if action == "show":
        title(f"Configuration ({CONFIG_FILE})")
        for k, v in cfg.items():
            print(f"{k:<26}: {v}")
        return 0
    if action == "get":
        if not key:
            error("Usage: lmn config get KEY")
            return 2
        if key not in cfg:
            error(f"Unknown config key: {key}")
            return 2
        print(cfg[key])
        return 0
    if action == "set":
        if not key or value is None:
            error("Usage: lmn config set KEY VALUE")
            return 2
        updated = mgr.set(key, value).to_dict()
        audit_log("config_set", actor="cli", status="ok", details={"key": key})
        ok(f"Updated config: {key} = {updated[key]}")
        return 0
    if action == "reset":
        mgr.reset()
        audit_log("config_reset", actor="cli", status="ok")
        ok("Configuration reset to defaults.")
        return 0

    error("Unknown config action. Use show, get, set, or reset.")
    return 2


def cmd_self_test(_args: argparse.Namespace) -> int:
    title("Lmn Tool self-test")
    passed = 0
    failed = 0

    def check(label: str, fn) -> None:
        nonlocal passed, failed
        try:
            fn()
            ok(label)
            passed += 1
        except Exception as exc:  # noqa: BLE001
            error(f"{label}: {exc}")
            failed += 1

    check("Version format is semantic", lambda: version_tuple(VERSION))
    check("Human bytes formatting", lambda: (_ for _ in ()).throw(AssertionError("bad")) if human_bytes(1024) != "1.0 KB" else None)
    check("All help sections populated", lambda: (_ for _ in ()).throw(AssertionError("missing")) if len(HELP_SECTIONS) < 9 else None)

    def _test_config_roundtrip() -> None:
        cfg = load_config()
        assert "projects_dir" in cfg and "ai_model" in cfg and "mcp_enabled" in cfg

    check("Configuration loader", _test_config_roundtrip)

    def _test_temp_workspace() -> None:
        from lmn_tool.project import scaffold_project

        with tempfile.TemporaryDirectory(prefix="lmn-selftest-") as tmp:
            root = Path(tmp)
            target = scaffold_project(
                name="SampleApp",
                root=root,
                project_type="Script",
                language="Python",
                package_name="sample_app",
                with_readme=True,
                with_git=False,
                with_src=True,
                runnable=True,
            )
            assert (target / "README.md").is_file()
            assert (target / "src" / "main.py").is_file()
            compile((target / "src" / "main.py").read_text(encoding="utf-8"), "main.py", "exec")

    check("Project scaffolding generator", _test_temp_workspace)

    def _test_packages_registry() -> None:
        pkgs = load_packages()
        assert len(pkgs) >= 15, f"Expected >= 15 packages, got {len(pkgs)}"
        for required_pkg in ("flutter", "python", "node", "java", "kotlin", "git"):
            assert required_pkg in pkgs, f"Missing packages/{required_pkg}.json"

    check("Packages JSON registry", _test_packages_registry)

    def _test_sandbox_and_plugins() -> None:
        from lmn_tool.sandbox import SandboxRunner

        loader = PluginLoader()
        plugins = loader.discover(force_refresh=True)
        assert "hello" in plugins and "env-report" in plugins
        res = SandboxRunner().run_python("print(6 * 7)")
        assert res.success and res.stdout.strip() == "42", f"Sandbox failed: {res.stderr}"

    check("Plugin auto-discovery & Python sandbox", _test_sandbox_and_plugins)

    def _test_manifest_sync() -> None:
        repo_root = Path(__file__).resolve().parent.parent.parent
        manifest_path = repo_root / "version.json"
        if manifest_path.is_file():
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert data.get("version") == VERSION, f"{data.get('version')} != {VERSION}"
            entry = repo_root / "lmn"
            if entry.is_file():
                raw_bytes = entry.read_bytes()
                src = raw_bytes.decode("utf-8")
                digest = hashlib.sha256(raw_bytes).hexdigest()
                assert data.get("sha256") == digest, "lmn sha256 mismatch in version.json"
                assert 'APP_NAME = "Lmn Tool"' in src and "def main(" in src, (
                    "lmn missing v1.x updater compatibility markers"
                )
            files_map = data.get("files") or {}
            for sub_name, glob_pats in (
                ("lmn_tool", ("*.py",)),
                ("packages", ("*.json",)),
                ("templates", ("*.json",)),
                ("plugins", ("*.py", "*.json")),
            ):
                sub_dir = repo_root / sub_name
                if sub_dir.is_dir():
                    for pat in glob_pats:
                        for f in sub_dir.rglob(pat):
                            rel = str(f.relative_to(repo_root)).replace(os.sep, "/")
                            assert rel in files_map, f"Missing {rel} in version.json"
                            assert files_map[rel] == hashlib.sha256(f.read_bytes()).hexdigest(), (
                                f"SHA-256 mismatch for {rel} in version.json"
                            )

    check("Local version.json & v1.x updater compatibility", _test_manifest_sync)

    _ = CACHE_DIR, NOTES_FILE
    print(f"\nSelf-test summary: {passed} passed, {failed} failed.")
    return 0 if failed == 0 else 1


def _register_core_subcommands(sub, include_top_status: bool = False) -> None:
    p = sub.add_parser("help", help="Show commands or a specific section")
    p.add_argument("section", nargs="?", help="Optional section name")
    p.set_defaults(func=cmd_help)

    p = sub.add_parser("version", help="Show Lmn Tool version and build info")
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("update", help="Check and install updates (core, plugins, or all)")
    p.add_argument("scope", nargs="?", choices=("core", "plugins", "all"), default="core")
    p.add_argument("--check", action="store_true", help="Check for updates without installing")
    p.add_argument("-f", "--force", action="store_true", help="Force reinstall/sync even if version matches")
    p.add_argument("-y", "--yes", action="store_true")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("doctor", help="Inspect tools, SDKs, env vars, storage, and internet")
    p.add_argument("--json", action="store_true")
    p.add_argument("--offline", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("config", help="Inspect or modify Lmn Tool configuration")
    p.add_argument("action", nargs="?", choices=("show", "get", "set", "reset"), default="show")
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("self-test", help="Run built-in Lmn Tool verification tests")
    p.set_defaults(func=cmd_self_test)

    if include_top_status:
        p = sub.add_parser("status", help="Show developer environment status summary")
        p.add_argument("--check", action="store_true", help="Also check remote tool updates")
        p.set_defaults(func=cmd_env_status)


def _register_project_subcommands(sub, include_legacy_aliases: bool = True) -> None:
    p = sub.add_parser("new", help="Interactive smart project wizard")
    p.add_argument("name", nargs="*", help="Project name (can contain spaces)")
    p.add_argument("--path", help="Parent projects directory")
    p.add_argument("--template", help="Project template name (see: lmn template list)")
    p.add_argument("--type", choices=("Android", "Website", "Script", "Library", "CLI Tool"), help="Project type")
    p.add_argument("--lang", help="Language or framework")
    p.add_argument("--pkg", help="Package or module name")
    p.add_argument("--readme", dest="readme", action="store_true", default=None)
    p.add_argument("--no-readme", dest="readme", action="store_false")
    p.add_argument("--git", dest="git", action="store_true", default=None)
    p.add_argument("--no-git", dest="git", action="store_false")
    p.add_argument("--src", dest="src", action="store_true", default=None)
    p.add_argument("--no-src", dest="src", action="store_false")
    p.add_argument("--runnable", dest="runnable", action="store_true", default=None)
    p.add_argument("--no-runnable", dest="runnable", action="store_false")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("open", help="Show or open a project in $EDITOR")
    p.add_argument("name", help="Project folder name")
    p.set_defaults(func=cmd_project_open)

    list_name = "list" if not include_legacy_aliases else "projects"
    p = sub.add_parser(list_name, help="List projects in ~/Projects")
    p.add_argument("path", nargs="?", help="Optional directory to list")
    p.set_defaults(func=cmd_project_list)

    p = sub.add_parser("rename", help="Rename a project")
    p.add_argument("old_name")
    p.add_argument("new_name")
    p.set_defaults(func=cmd_project_rename)

    p = sub.add_parser("delete", help="Delete a project")
    p.add_argument("name")
    p.add_argument("-y", "--yes", action="store_true")
    p.set_defaults(func=cmd_project_delete)

    p = sub.add_parser("search", help="Search projects by name")
    p.add_argument("query")
    p.set_defaults(func=cmd_project_search)

    if not include_legacy_aliases:
        p = sub.add_parser("doctor", help="Inspect project dependencies, Git, SDK & files")
        p.add_argument("target", nargs="?", default=".")
        p.set_defaults(func=cmd_project_doctor)

        p = sub.add_parser("template", help="List reusable project templates")
        p.add_argument("action", nargs="?", choices=("list",), default="list")
        p.set_defaults(func=cmd_template_list)
    else:
        p = sub.add_parser("create", help="Legacy quick project scaffold (basic/python/web)")
        p.add_argument("name", nargs="?", help="Project folder name")
        p.add_argument("kind", nargs="?", choices=("basic", "python", "web"), default="basic")
        p.add_argument("--path", help="Parent folder (default: ~/Projects)")
        p.set_defaults(func=cmd_create_legacy)


def _register_github_subcommands(sub, include_status: bool = True) -> None:
    p = sub.add_parser("clone", help="Clone a Git repository or owner/repo")
    p.add_argument("repo")
    p.add_argument("dest", nargs="?")
    p.set_defaults(func=cmd_clone)

    if include_status:
        p = sub.add_parser("status", help="Show Git repository status")
        p.set_defaults(func=cmd_github_status)

    p = sub.add_parser("pull", help="Pull updates from remote")
    p.add_argument("remote", nargs="?")
    p.add_argument("branch", nargs="?")
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("push", help="Push commits to remote")
    p.add_argument("remote", nargs="?")
    p.add_argument("branch", nargs="?")
    p.set_defaults(func=cmd_push)

    p = sub.add_parser("sync", help="Fetch and pull --rebase repository")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("release", help="Create a Git tag or GitHub release")
    p.add_argument("tag")
    p.add_argument("--title")
    p.add_argument("--notes")
    p.set_defaults(func=cmd_release)


def _register_android_subcommands(sub) -> None:
    p = sub.add_parser("build", help="Build Android project with Gradle")
    p.add_argument("task", nargs="?", default="assembleDebug")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("apk", help="Find and inspect generated APK files")
    p.add_argument("path", nargs="?", default=".")
    p.set_defaults(func=cmd_apk)

    p = sub.add_parser("sign", help="Sign an APK file")
    p.add_argument("apk")
    p.add_argument("--keystore")
    p.add_argument("--alias", default="androiddebugkey")
    p.set_defaults(func=cmd_sign)

    p = sub.add_parser("gradle", help="Run ./gradlew or gradle")
    p.add_argument("gradle_args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_gradle)

    p = sub.add_parser("adb", help="Run ADB command (default: devices)")
    p.add_argument("adb_args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_adb)


def _register_ai_subcommands(sub, include_fix: bool = True) -> None:
    p = sub.add_parser("ask", help="Ask AI a coding or Termux question")
    p.add_argument("prompt", nargs="*")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("explain", help="Explain a file or code snippet")
    p.add_argument("target", nargs="*")
    p.set_defaults(func=cmd_explain)

    p = sub.add_parser("review", help="Review a file for bugs and improvements")
    p.add_argument("target", nargs="*")
    p.set_defaults(func=cmd_review)

    if include_fix:
        p = sub.add_parser("fix", help="Suggest fixes for a file or error")
        p.add_argument("target", nargs="*")
        p.set_defaults(func=cmd_fix)

    p = sub.add_parser("commit", help="Generate a commit message from git diff")
    p.add_argument("--apply", action="store_true", help="Commit immediately using generated message")
    p.set_defaults(func=cmd_commit)


def _register_flutter_subcommands(sub) -> None:
    for action, desc in (
        ("doctor", "Check Flutter SDK environment"),
        ("devices", "List available Flutter target devices"),
        ("build", "Build Flutter app (default: apk)"),
        ("run", "Run Flutter app on connected device"),
        ("clean", "Clean Flutter build directory"),
    ):
        p = sub.add_parser(action, help=desc)
        p.add_argument("flutter_args", nargs=argparse.REMAINDER)
        p.set_defaults(func=cmd_flutter, action=action)


def _register_web_subcommands(sub) -> None:
    for action, desc in (
        ("serve", "Serve static website locally"),
        ("dev", "Run package.json dev script"),
        ("build", "Run package.json build script"),
    ):
        p = sub.add_parser(action, help=desc)
        p.add_argument("web_args", nargs=argparse.REMAINDER)
        p.set_defaults(func=cmd_web, action=action)


def _register_package_subcommands(sub, top_level: bool = False) -> None:
    if top_level:
        p = sub.add_parser("install", help="Check, install, or update a development tool", add_help=False)
        p.add_argument("packages", nargs="*")
        p.add_argument("-h", "--help", action="store_true", dest="show_help")
        p.add_argument("-y", "--yes", action="store_true")
        p.add_argument("--pm", help="Package manager override (pkg, apt, pip, npm)")
        p.set_defaults(func=cmd_install)

        p = sub.add_parser("installed", help="Show installed vs missing development tools")
        p.set_defaults(func=cmd_installed)

        for rm_name in ("remove", "uninstall"):
            p = sub.add_parser(rm_name, help="Remove an installed tool with confirmation")
            p.add_argument("packages", nargs="+")
            p.add_argument("-y", "--yes", action="store_true")
            p.add_argument("--pm", help="Package manager override")
            p.set_defaults(func=cmd_remove)
    else:
        p = sub.add_parser("install", help="Install packages via pkg/apt/pip/npm")
        p.add_argument("packages", nargs="+")
        p.add_argument("--pm", help="Package manager override (pkg, apt, pip, npm)")
        p.set_defaults(func=cmd_pkg_install)

        p = sub.add_parser("uninstall", help="Uninstall packages")
        p.add_argument("packages", nargs="+")
        p.add_argument("--pm", help="Package manager override")
        p.set_defaults(func=cmd_pkg_uninstall)

        p = sub.add_parser("update", help="Update/upgrade packages")
        p.add_argument("--pm", help="Package manager override")
        p.set_defaults(func=cmd_pkg_update)

        p = sub.add_parser("search", help="Search packages")
        p.add_argument("query")
        p.add_argument("--pm", help="Package manager override")
        p.set_defaults(func=cmd_pkg_search)

        p = sub.add_parser("list", help="List installed packages")
        p.add_argument("--pm", help="Package manager override")
        p.set_defaults(func=cmd_pkg_list)


def _register_system_subcommands(sub, include_memory_alias: bool = True) -> None:
    p = sub.add_parser("info", help="Show system and Python information")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("cpu", help="Show CPU information")
    p.set_defaults(func=cmd_cpu)

    p = sub.add_parser("ram", help="Show memory (RAM) usage")
    p.set_defaults(func=cmd_ram)

    if include_memory_alias:
        p = sub.add_parser("memory", help="Alias for ram")
        p.set_defaults(func=cmd_ram)

    p = sub.add_parser("storage", help="Show disk usage")
    p.add_argument("path", nargs="?", default=str(HOME))
    p.set_defaults(func=cmd_storage)

    p = sub.add_parser("battery", help="Show battery status")
    p.set_defaults(func=cmd_battery)

    p = sub.add_parser("network", help="Show network and GitHub connectivity")
    p.set_defaults(func=cmd_network)


def build_parser(
    *,
    plugin_loader: Optional[PluginLoader] = None,
    command_registry: Optional[CommandRegistry] = None,
) -> argparse.ArgumentParser:
    loader = plugin_loader or PluginLoader(security_policy=SecurityPolicy())
    registry = command_registry or CommandRegistry(plugin_loader=loader)
    registry.discover_plugins()

    parser = argparse.ArgumentParser(
        prog="lmn",
        description=f"{APP_NAME} v{VERSION} — modular developer & AI platform for Termux and Linux.",
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="store_true", dest="show_help")
    sub = parser.add_subparsers(dest="command")

    # Grouped namespaces
    core_p = sub.add_parser("core", help="Core commands (help, version, status, update, doctor, config, self-test)")
    _register_core_subcommands(core_p.add_subparsers(dest="subcommand"), include_top_status=True)

    proj_p = sub.add_parser("project", help="Project commands (new, doctor, template, open, list, rename, delete, search)")
    _register_project_subcommands(proj_p.add_subparsers(dest="subcommand"), include_legacy_aliases=False)

    gh_p = sub.add_parser("github", help="Git/GitHub commands (clone, push, pull, release, sync, status)")
    _register_github_subcommands(gh_p.add_subparsers(dest="subcommand"), include_status=True)

    and_p = sub.add_parser("android", help="Android commands (build, apk, sign, gradle, adb)")
    _register_android_subcommands(and_p.add_subparsers(dest="subcommand"))

    flt_p = sub.add_parser("flutter", help="Flutter commands (doctor, devices, build, run, clean)")
    _register_flutter_subcommands(flt_p.add_subparsers(dest="subcommand"))

    web_p = sub.add_parser("web", help="Web development commands (serve, dev, build)")
    _register_web_subcommands(web_p.add_subparsers(dest="subcommand"))

    dev_p = sub.add_parser("development", help="Development groups (android, flutter, web, ai)")
    dev_p.set_defaults(subcommand=None)

    ai_p = sub.add_parser("ai", help="AI assistant commands (ask, explain, review, fix, commit)")
    _register_ai_subcommands(ai_p.add_subparsers(dest="subcommand"))

    for pkg_group in ("pkg", "package"):
        pkg_p = sub.add_parser(pkg_group, help="Package commands (install, uninstall, update, search, list)")
        _register_package_subcommands(pkg_p.add_subparsers(dest="subcommand"), top_level=False)

    sys_p = sub.add_parser("system", help="System commands (info, cpu, ram, storage, battery, network)")
    _register_system_subcommands(sys_p.add_subparsers(dest="subcommand"), include_memory_alias=True)

    # New v2.x platform modules: MCP & Sandbox & Python
    mcp_p = sub.add_parser("mcp", help="MCP Server control (start, stop, restart, status, tools, token, bundle, help)")
    mcp_p.add_argument(
        "action",
        nargs="?",
        choices=("start", "stop", "restart", "status", "tools", "token", "bundle", "export-zip", "help"),
        default="status",
    )
    mcp_p.add_argument("subaction", nargs="?", help="Subcommand or output path (create/list/rotate/revoke or zip path)")
    mcp_p.add_argument("target", nargs="?", help="Token name or ID")
    mcp_p.add_argument("--stdio", action="store_true", help="Run MCP server over stdio JSON-RPC")
    mcp_p.add_argument("--foreground", action="store_true", help="Run MCP HTTP/HTTPS server in foreground")
    mcp_p.add_argument("--local", action="store_true", help="Run in local loopback mode")
    mcp_p.add_argument("--remote", action="store_true", help="Run in remote mode (Bearer auth + TLS/proxy required)")
    mcp_p.add_argument("--mode", choices=("local", "remote"), help="Server mode (local or remote)")
    mcp_p.add_argument("--behind-proxy", action="store_true", help="Trust HTTPS reverse proxy (Nginx/Cloudflare)")
    mcp_p.add_argument("--require-auth", action="store_true", help="Require Bearer authentication even locally")
    mcp_p.add_argument("--tls-cert", help="Path to TLS certificate PEM file")
    mcp_p.add_argument("--tls-key", help="Path to TLS private key PEM file")
    mcp_p.add_argument("--scopes", help="Comma-separated scopes for mcp token create")
    mcp_p.add_argument("--days", type=int, help="Optional token expiration in days")
    mcp_p.add_argument("--url", help="Public HTTPS URL for ChatGPT Plugin / MCP bundle")
    mcp_p.add_argument("--host", help="Bind host (default from config)")
    mcp_p.add_argument("--port", type=int, help="Bind port (default from config)")
    mcp_p.add_argument("--json", action="store_true", help="Output JSON")
    mcp_p.set_defaults(func=cmd_mcp)

    sbx_p = sub.add_parser("sandbox", help="Isolated execution sandbox (python, node)")
    sbx_p.add_argument("runtime", nargs="?", choices=("python", "node"))
    sbx_p.add_argument("target", nargs="?", help="Script path or inline code")
    sbx_p.add_argument("-c", "--code", dest="code", help="Inline code to execute")
    sbx_p.add_argument("--timeout", type=int, help="Timeout in seconds")
    sbx_p.add_argument("--stdin", dest="stdin_data", help="Standard input string")
    sbx_p.add_argument("--json", action="store_true", help="Output structured JSON")
    sbx_p.add_argument("script_args", nargs="*")
    sbx_p.set_defaults(func=cmd_sandbox)

    br_p = sub.add_parser("bridge", help="Connected Android Bridge (status, connect, actions, exec, revoke, stop)")
    br_p.add_argument(
        "action",
        nargs="?",
        choices=("status", "connect", "approve", "actions", "exec", "revoke", "disconnect", "stop", "emergency-stop", "help"),
        default="status",
    )
    br_p.add_argument("target", nargs="?", help="Action name, serial, or ADB TCP host:port")
    br_p.add_argument("--serial", help="Specific ADB device serial")
    br_p.add_argument("--approve", action="store_true", help="Explicitly approve Android Bridge device access")
    br_p.add_argument("-y", "--yes", action="store_true", help="Alias for --approve")
    br_p.add_argument("--json", action="store_true", help="Output JSON")
    br_p.set_defaults(func=cmd_bridge)

    py_p = sub.add_parser("python", help="Inspect Python environment or run code in sandbox")
    py_p.add_argument("target", nargs="?")
    py_p.add_argument("-c", "--code", dest="code")
    py_p.add_argument("--timeout", type=int)
    py_p.add_argument("--json", action="store_true")
    py_p.add_argument("script_args", nargs="*")
    py_p.set_defaults(func=cmd_python)

    # Smart developer environment commands
    all_p = sub.add_parser("all", help="Full environment commands (lmn all update)")
    all_sub = all_p.add_subparsers(dest="subcommand")
    all_upd = all_sub.add_parser("update", help="Update Lmn Tool and all installed dev tools")
    all_upd.add_argument("-y", "--yes", action="store_true")
    all_upd.set_defaults(func=cmd_all_update)

    ws_p = sub.add_parser("workspace", help="Manage developer workspace presets")
    ws_p.add_argument("action", nargs="?", choices=("list", "create", "check"), default="list")
    ws_p.add_argument("name", nargs="?")
    ws_p.add_argument("--tools", help="Comma-separated tool list")
    ws_p.add_argument("-y", "--yes", action="store_true")
    ws_p.set_defaults(func=cmd_workspace)

    tpl_p = sub.add_parser("template", help="List reusable project templates")
    tpl_p.add_argument("action", nargs="?", choices=("list",), default="list")
    tpl_p.set_defaults(func=cmd_template_list)

    find_p = sub.add_parser("find", help="Search projects, git repos, APKs, files & tools")
    find_p.add_argument("query", nargs="?")
    find_p.set_defaults(func=cmd_find)

    hist_p = sub.add_parser("history", help="View action history or undo the last change")
    hist_p.add_argument("action", nargs="?", choices=("list", "undo"), default="list")
    hist_p.add_argument("--limit", type=int, default=25)
    hist_p.add_argument("-y", "--yes", action="store_true")
    hist_p.set_defaults(func=cmd_history)

    plug_p = sub.add_parser("plugin", help="Manage and run Lmn Tool plugins")
    plug_p.add_argument("action", nargs="?", choices=("list", "info", "inspect", "config", "install", "remove", "run"), default="list")
    plug_p.add_argument("target", nargs="?")
    plug_p.add_argument("plugin_args", nargs="*")
    plug_p.add_argument("-y", "--yes", action="store_true")
    plug_p.set_defaults(func=cmd_plugin)

    sec_p = sub.add_parser("security", help="Scan project directories for exposed secrets & risks")
    sec_p.add_argument("action", nargs="?", choices=("scan",), default="scan")
    sec_p.add_argument("path", nargs="?")
    sec_p.set_defaults(func=cmd_security)

    an_p = sub.add_parser("analyze", help="Inspect project type, language, tools & gaps")
    an_p.add_argument("path", nargs="?")
    an_p.set_defaults(func=cmd_analyze)

    det_p = sub.add_parser("detect", help="Detect environment stack & missing tools")
    det_p.add_argument("path", nargs="?")
    det_p.set_defaults(func=cmd_detect)

    fix_p = sub.add_parser("fix", help="Smart auto-fix project issues or fix code/errors via AI")
    fix_p.add_argument("target", nargs="*")
    fix_p.add_argument("-y", "--yes", action="store_true")
    fix_p.add_argument("--auto", action="store_true")
    fix_p.set_defaults(func=cmd_fix_smart)

    dep_p = sub.add_parser("deploy", help="Build and package release artifacts for detected project")
    dep_p.add_argument("path", nargs="?")
    dep_p.add_argument("--target", dest="target_kind")
    dep_p.add_argument("-y", "--yes", action="store_true")
    dep_p.set_defaults(func=cmd_deploy)

    upg_p = sub.add_parser("upgrade", help="Check available updates safely (`lmn upgrade check`)")
    upg_p.add_argument("action", nargs="?", choices=("check", "all"), default="check")
    upg_p.add_argument("-y", "--yes", action="store_true")
    upg_p.set_defaults(func=cmd_upgrade)

    prof_p = sub.add_parser("profile", help="Inspect or apply a developer environment profile")
    prof_p.add_argument("name", nargs="?")
    prof_p.add_argument("-y", "--yes", action="store_true")
    prof_p.set_defaults(func=cmd_profile)

    exp_p = sub.add_parser("export", help="Export developer environment & tools manifest to ZIP")
    exp_p.add_argument("output", nargs="?")
    exp_p.set_defaults(func=cmd_export)

    imp_p = sub.add_parser("import", help="Import developer environment snapshot ZIP")
    imp_p.add_argument("archive", nargs="?")
    imp_p.add_argument("-y", "--yes", action="store_true")
    imp_p.set_defaults(func=cmd_import)

    # Flat top-level shortcuts & full v1.x compatibility
    _register_core_subcommands(sub, include_top_status=True)
    _register_project_subcommands(sub, include_legacy_aliases=True)
    _register_github_subcommands(sub, include_status=False)
    _register_android_subcommands(sub)
    _register_ai_subcommands(sub, include_fix=False)
    _register_package_subcommands(sub, top_level=True)
    _register_system_subcommands(sub, include_memory_alias=True)

    # Legacy & smart cleanup/backup utility commands
    p = sub.add_parser("clean", help="Remove Lmn cache or run smart cleanup")
    p.add_argument("action", nargs="?", choices=("smart",))
    p.add_argument("-y", "--yes", action="store_true")
    p.set_defaults(func=cmd_clean)

    p = sub.add_parser("git", help="Run Git in the current folder")
    p.add_argument("git_args", nargs=argparse.REMAINDER)
    p.set_defaults(func=cmd_git)

    p = sub.add_parser("backup", help="Create backup ZIP, auto backup, or restore archive")
    p.add_argument("path", nargs="?")
    p.add_argument("archive", nargs="?")
    p.add_argument("-y", "--yes", action="store_true")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("notes", help="Save, list, search, or clear notes")
    p.add_argument("action", nargs="?", choices=("add", "list", "search", "clear"), default="add")
    p.add_argument("text", nargs="*")
    p.add_argument("-y", "--yes", action="store_true")
    p.set_defaults(func=cmd_notes)

    p = sub.add_parser("timer", help="Start a countdown in seconds")
    p.add_argument("seconds", type=int)
    p.set_defaults(func=cmd_timer)

    p = sub.add_parser("random", help="Generate a random integer")
    p.add_argument("minimum", nargs="?", type=int, default=1)
    p.add_argument("maximum", nargs="?", type=int, default=100)
    p.set_defaults(func=cmd_random)

    p = sub.add_parser("size", help="Calculate the size of a file or folder")
    p.add_argument("path")
    p.set_defaults(func=cmd_size)

    p = sub.add_parser("tree", help="Show a folder tree")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--depth", type=int, default=3)
    p.add_argument("--limit", type=int, default=300)
    p.set_defaults(func=cmd_tree)

    p = sub.add_parser("hash", help="Calculate a file's SHA-256 hash")
    p.add_argument("path")
    p.set_defaults(func=cmd_hash)

    p = sub.add_parser("date", help="Show current date and time")
    p.add_argument("--utc", action="store_true")
    p.set_defaults(func=cmd_date)

    # Auto-register discovered plugin commands without overwriting built-ins
    existing_choices = set(sub.choices.keys())
    for cmd_name, (manifest, cmd_spec) in registry.plugin_commands().items():
        if cmd_name in existing_choices:
            continue
        plg_p = sub.add_parser(cmd_name, add_help=False, help=f"[Plugin: {manifest.name}] {cmd_spec.description}")
        plg_p.add_argument("plugin_args", nargs=argparse.REMAINDER)

        def _make_handler(m_name: str, c_name: str):
            def _handle(ns: argparse.Namespace) -> int:
                return loader.execute_plugin(m_name, list(getattr(ns, "plugin_args", None) or []), command_name=c_name)
            return _handle

        plg_p.set_defaults(func=_make_handler(manifest.name, cmd_name), is_plugin_command=True)
        existing_choices.add(cmd_name)

    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    plugin_loader: Optional[PluginLoader] = None,
    command_registry: Optional[CommandRegistry] = None,
) -> int:
    parser = build_parser(plugin_loader=plugin_loader, command_registry=command_registry)
    args, unknown = parser.parse_known_args(argv)
    if unknown:
        if getattr(args, "is_plugin_command", False) or (
            getattr(args, "command", None) == "plugin" and getattr(args, "action", None) == "run"
        ):
            existing_extra = list(getattr(args, "plugin_args", None) or [])
            args.plugin_args = [*existing_extra, *unknown]
        else:
            parser.error(f"unrecognized arguments: {' '.join(unknown)}")

    if getattr(args, "show_help", False) and not args.command:
        return print_help(None)
    if not args.command:
        return print_help(None)

    group_map = {
        "core": "core",
        "sandbox": "sandbox",
        "mcp": "mcp",
        "project": "project",
        "github": "github",
        "android": "android",
        "flutter": "flutter",
        "web": "web",
        "development": "development",
        "ai": "ai",
        "pkg": "package",
        "package": "package",
        "system": "system",
    }
    if args.command in group_map and not getattr(args, "subcommand", None) and not getattr(args, "func", None):
        return print_help(group_map[args.command])
    if args.command == "all" and not getattr(args, "subcommand", None):
        return cmd_all_update(args)

    func = getattr(args, "func", None)
    if not func:
        return print_help(None)

    try:
        return int(func(args))
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
    except BrokenPipeError:
        return 0
    except PermissionError as exc:
        error(f"Permission denied: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        logger.exception("Unhandled error during command '%s'", args.command)
        error(f"Unexpected error: {type(exc).__name__}: {exc}")
        return 1
