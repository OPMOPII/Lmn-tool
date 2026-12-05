"""Main argument parser and grouped/flat command dispatcher."""

from __future__ import annotations

import argparse
from typing import Optional, Sequence

from lmn_tool import APP_NAME, VERSION
from lmn_tool.ai import cmd_ask, cmd_commit, cmd_explain, cmd_fix, cmd_review
from lmn_tool.android import cmd_adb, cmd_apk, cmd_build, cmd_gradle, cmd_sign
from lmn_tool.core import (
    cmd_all_update,
    cmd_config,
    cmd_doctor,
    cmd_help,
    cmd_self_test,
    cmd_update,
    cmd_version,
    print_help,
)
from lmn_tool.dev import cmd_flutter, cmd_web
from lmn_tool.github import cmd_clone, cmd_pull, cmd_push, cmd_release, cmd_status as cmd_github_status, cmd_sync
from lmn_tool.history import cmd_history
from lmn_tool.installer import cmd_install, cmd_installed, cmd_remove
from lmn_tool.legacy import (
    cmd_backup,
    cmd_clean,
    cmd_date,
    cmd_git,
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
from lmn_tool.plugins import cmd_plugin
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
from lmn_tool.utils import HOME, error
from lmn_tool.workspace import cmd_workspace


def _register_core_subcommands(sub, include_top_status: bool = False) -> None:
    p = sub.add_parser("help", help="Show commands or a specific section")
    p.add_argument("section", nargs="?", help="Optional section name")
    p.set_defaults(func=cmd_help)

    p = sub.add_parser("version", help="Show Lmn Tool version and build info")
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("update", help="Check for and install GitHub updates")
    p.add_argument("--check", action="store_true", help="Check for updates without installing")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("doctor", help="Check common development tools")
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


def _register_ai_subcommands(sub) -> None:
    p = sub.add_parser("ask", help="Ask AI a coding or Termux question")
    p.add_argument("prompt", nargs="*")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("explain", help="Explain a file or code snippet")
    p.add_argument("target", nargs="*")
    p.set_defaults(func=cmd_explain)

    p = sub.add_parser("review", help="Review a file for bugs and improvements")
    p.add_argument("target", nargs="*")
    p.set_defaults(func=cmd_review)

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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lmn",
        description=f"{APP_NAME} v{VERSION} — organized toolbox for Termux and Linux.",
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

    # New v2.2 top-level smart developer environment commands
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
    plug_p.add_argument("action", nargs="?", choices=("list", "install", "remove", "run"), default="list")
    plug_p.add_argument("target", nargs="?")
    plug_p.add_argument("plugin_args", nargs="*")
    plug_p.add_argument("-y", "--yes", action="store_true")
    plug_p.set_defaults(func=cmd_plugin)

    sec_p = sub.add_parser("security", help="Scan project directories for exposed secrets & risks")
    sec_p.add_argument("action", nargs="?", choices=("scan",), default="scan")
    sec_p.add_argument("path", nargs="?")
    sec_p.set_defaults(func=cmd_security)

    # Flat top-level shortcuts & full v1.x compatibility
    _register_core_subcommands(sub, include_top_status=True)
    _register_project_subcommands(sub, include_legacy_aliases=True)
    _register_github_subcommands(sub, include_status=False)
    _register_android_subcommands(sub)
    _register_ai_subcommands(sub)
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

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if getattr(args, "show_help", False) and not args.command:
        return print_help(None)
    if not args.command:
        return print_help(None)

    # If user typed a group name without a subcommand (e.g. `lmn android`), show that section's help
    group_map = {
        "core": "core",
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
    if args.command in group_map and not getattr(args, "subcommand", None):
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
    except Exception as exc:  # noqa: BLE001
        error(f"Unexpected error: {type(exc).__name__}: {exc}")
        return 1
