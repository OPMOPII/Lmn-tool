"""Developer workspace presets and verification (`lmn workspace create|check|list`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from lmn_tool.history import record_event
from lmn_tool.installer import ensure_tool_installed, inspect_package_status, load_packages, resolve_package
from lmn_tool.utils import DATA_DIR, error, ok, paint, prompt_yes_no, safe_project_name, title, warn

WORKSPACES_DIR = DATA_DIR / "workspaces"

PRESET_WORKSPACES: dict[str, dict[str, object]] = {
    "mobile-dev": {
        "description": "Mobile & Android / Flutter development stack",
        "tools": ["flutter", "java", "android-tools", "git", "gradle"],
    },
    "web-dev": {
        "description": "Modern web frontend & Node.js development stack",
        "tools": ["node", "npm", "vite", "git"],
    },
    "ai-dev": {
        "description": "AI, scripting & API automation workspace",
        "tools": ["python", "node", "git", "curl"],
    },
    "python-dev": {
        "description": "Python scripting, CLI, and API development stack",
        "tools": ["python", "git", "curl"],
    },
    "systems-dev": {
        "description": "Go, Rust, and native C/C++ build toolchain",
        "tools": ["go", "rust", "cmake", "make", "git"],
    },
}

WORKSPACE_ALIASES: dict[str, str] = {
    "mobile": "mobile-dev",
    "android": "mobile-dev",
    "web": "web-dev",
    "ai": "ai-dev",
    "python": "python-dev",
    "systems": "systems-dev",
}


def _resolve_workspace_name(name: str) -> str:
    lower = name.strip().lower()
    return WORKSPACE_ALIASES.get(lower, name.strip())


def _workspace_file(name: str) -> Path:
    return WORKSPACES_DIR / f"{name}.json"


def _load_workspace(name: str) -> dict[str, object] | None:
    resolved = _resolve_workspace_name(name)
    for candidate in (name, resolved):
        path = _workspace_file(candidate)
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError):
                return None
    if resolved in PRESET_WORKSPACES:
        return {"name": resolved, **PRESET_WORKSPACES[resolved]}
    return None


def cmd_workspace(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "list"
    name = getattr(args, "name", None)
    auto_yes = bool(getattr(args, "yes", False))

    if action == "list":
        title("Developer Workspaces")
        WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
        saved = {p.stem: _load_workspace(p.stem) for p in sorted(WORKSPACES_DIR.glob("*.json"))}
        print(f"\n{paint('Built-in Presets:', '36;1')}")
        for pname, spec in PRESET_WORKSPACES.items():
            tools = ", ".join(spec["tools"])  # type: ignore[arg-type]
            print(f"  {paint(f'{pname:<14}', '32;1')} {spec['description']} [{tools}]")
        if saved:
            print(f"\n{paint('Saved Workspaces:', '36;1')}")
            for sname, spec in saved.items():
                if not spec:
                    continue
                tools = ", ".join(spec.get("tools") or [])  # type: ignore[arg-type]
                print(f"  {paint(f'{sname:<14}', '36;1')} [{tools}]")
        print("\nUsage: lmn workspace create <name> | lmn workspace check <name>")
        return 0

    if action == "create":
        if not name or not safe_project_name(name):
            error("Usage: lmn workspace create <name> [--tools t1,t2,...]")
            return 2
        resolved_name = _resolve_workspace_name(name)
        tools_arg = getattr(args, "tools", None)
        if tools_arg:
            tools = [t.strip() for t in str(tools_arg).split(",") if t.strip()]
            desc = f"Custom workspace ({resolved_name})"
        elif resolved_name in PRESET_WORKSPACES:
            tools = list(PRESET_WORKSPACES[resolved_name]["tools"])  # type: ignore[arg-type]
            desc = str(PRESET_WORKSPACES[resolved_name]["description"])
        else:
            tools = ["git", "python", "node"]
            desc = f"Developer workspace ({resolved_name})"
        name = resolved_name

        WORKSPACES_DIR.mkdir(parents=True, exist_ok=True)
        dest = _workspace_file(name)
        payload = {"name": name, "description": desc, "tools": tools}
        dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        record_event(
            "workspace_create",
            f"{name} ({', '.join(tools)})",
            undo_data={"type": "remove_file", "path": str(dest)},
        )

        title(f"Workspace Created: {name}")
        print(f"Config : {dest}")
        print(f"Tools  : {', '.join(tools)}\n")

        registry = load_packages()
        missing: list[str] = []
        for tool in tools:
            spec = resolve_package(tool, registry)
            if not spec:
                warn(f"Unknown managed tool: {tool}")
                continue
            installed, ver, _ = inspect_package_status(spec)
            if installed:
                print(f"  {paint('✓', '32;1')} {spec['display_name']} ({ver or 'installed'})")
            else:
                print(f"  {paint('✗', '31')} {spec['display_name']} (missing)")
                missing.append(spec["name"])

        if missing:
            print(f"\nMissing tools: {', '.join(missing)}")
            if auto_yes or prompt_yes_no("Install missing workspace tools now?", default=False):
                for pkg_name in missing:
                    ensure_tool_installed(pkg_name, auto_yes=auto_yes)
            else:
                print("Tip: Install missing tools anytime with: lmn install <tool>")
        else:
            ok(f"Workspace '{name}' is ready.")
        return 0

    if action == "check":
        target_name = _resolve_workspace_name(name or "mobile-dev")
        spec = _load_workspace(target_name)
        if not spec:
            error(f"Workspace '{target_name}' not found. Run 'lmn workspace list'.")
            return 2
        tools = [str(t) for t in (spec.get("tools") or [])]  # type: ignore[arg-type]
        title(f"Workspace Check: {target_name}")
        registry = load_packages()
        ok_count = 0
        for tool in tools:
            pkg_spec = resolve_package(tool, registry)
            if not pkg_spec:
                print(f"  {paint('?', '33')} {tool:<16} (unmanaged)")
                continue
            installed, ver, _ = inspect_package_status(pkg_spec)
            if installed:
                ok_count += 1
                print(f"  {paint('✓', '32;1')} {pkg_spec['display_name']:<16} {ver or 'Installed'}")
            else:
                print(f"  {paint('✗', '31')} {pkg_spec['display_name']:<16} Fix: lmn install {pkg_spec['name']}")
        print(f"\nWorkspace readiness: {ok_count}/{len(tools)} tools ready.")
        return 0 if ok_count == len(tools) else 1

    error("Unknown workspace action. Use create, check, or list.")
    return 2
