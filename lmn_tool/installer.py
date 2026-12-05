"""Lmn Install Manager — JSON-driven developer environment installer & checker."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from lmn_tool import VERSION
from lmn_tool.history import record_event
from lmn_tool.utils import (
    DATA_DIR,
    error,
    get_terminal_width,
    info_line,
    is_termux,
    ok,
    paint,
    prompt_yes_no,
    run_command,
    title,
    warn,
)

CATEGORY_ORDER = ["languages", "mobile", "web", "tools", "system"]
DEFAULT_CATEGORY_LABELS = {
    "languages": "Languages",
    "mobile": "Mobile Development",
    "web": "Web Development",
    "tools": "Tools",
    "system": "System",
}

PACKAGE_ALIASES = {
    "py": "python",
    "python3": "python",
    "nodejs": "node",
    "node.js": "node",
    "jdk": "java",
    "openjdk": "java",
    "kotlinc": "kotlin",
    "golang": "go",
    "rustc": "rust",
    "cargo": "rust",
    "adb": "android-tools",
    "android": "android-tools",
    "gh": "github-cli",
    "github": "github-cli",
}


def get_packages_dir() -> Path:
    """Locate the directory containing packages/*.json."""
    env_dir = os.environ.get("LMN_PACKAGES_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser()
        if p.is_dir():
            return p

    candidates = [
        Path(__file__).resolve().parent.parent / "packages",
        DATA_DIR / "packages",
        Path.cwd() / "packages",
    ]
    for candidate in candidates:
        if candidate.is_dir() and any(candidate.glob("*.json")):
            return candidate
    return candidates[0]


def load_packages() -> dict[str, dict[str, Any]]:
    """Load all tool definitions dynamically from packages/*.json."""
    pkg_dir = get_packages_dir()
    registry: dict[str, dict[str, Any]] = {}
    if not pkg_dir.is_dir():
        return registry

    for json_file in sorted(pkg_dir.glob("*.json")):
        try:
            raw = json.loads(json_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or json_file.stem).strip().lower()
        if not name:
            continue
        cat = str(raw.get("category") or "tools").strip().lower()
        raw["name"] = name
        raw["display_name"] = str(raw.get("display_name") or name.title())
        raw["category"] = cat
        raw["category_label"] = str(
            raw.get("category_label") or DEFAULT_CATEGORY_LABELS.get(cat, cat.title())
        )
        raw["order"] = int(raw.get("order", 999))
        binaries = raw.get("binaries")
        if not isinstance(binaries, list) or not binaries:
            primary = str(raw.get("binary") or name).strip()
            raw["binaries"] = [primary]
        raw.setdefault("binary", raw["binaries"][0])
        raw.setdefault("description", f"{raw['display_name']} developer tool.")
        raw.setdefault("required_for", [])
        raw.setdefault("requirements", [])
        raw.setdefault("install", {})
        raw.setdefault("update", {})
        raw.setdefault("remove", {})
        registry[name] = raw
    return registry


def resolve_package(query: str, registry: Optional[dict[str, dict[str, Any]]] = None) -> Optional[dict[str, Any]]:
    reg = registry if registry is not None else load_packages()
    key = query.strip().lower()
    if key in reg:
        return reg[key]
    aliased = PACKAGE_ALIASES.get(key)
    if aliased and aliased in reg:
        return reg[aliased]
    return None


def _group_packages(registry: dict[str, dict[str, Any]]) -> list[tuple[str, str, list[dict[str, Any]]]]:
    by_cat: dict[str, list[dict[str, Any]]] = {}
    labels: dict[str, str] = dict(DEFAULT_CATEGORY_LABELS)
    for spec in registry.values():
        cat = spec["category"]
        labels[cat] = spec["category_label"]
        by_cat.setdefault(cat, []).append(spec)

    ordered_cats = list(CATEGORY_ORDER)
    for extra in sorted(by_cat):
        if extra not in ordered_cats:
            ordered_cats.append(extra)

    groups: list[tuple[str, str, list[dict[str, Any]]]] = []
    for cat in ordered_cats:
        items = by_cat.get(cat)
        if not items:
            continue
        items.sort(key=lambda s: (int(s.get("order", 999)), s["name"]))
        groups.append((cat, labels.get(cat, cat.title()), items))
    return groups


def _find_binary(spec: dict[str, Any]) -> Optional[str]:
    if spec["name"] == "python":
        for candidate in ("python3", "python"):
            found = shutil.which(candidate)
            if found:
                return found
        return sys.executable

    extra_dirs = [
        Path.home() / ".local" / "bin",
        Path.home() / ".local" / "share" / "flutter" / "bin",
        Path.home() / ".local" / "share" / "kotlin" / "kotlinc" / "bin",
        Path.home() / ".cargo" / "bin",
        Path.home() / ".npm-global" / "bin",
        Path.home() / "bin",
    ]
    for bin_name in spec.get("binaries", [spec.get("binary", spec["name"])]):
        found = shutil.which(str(bin_name))
        if found:
            return found
        for d in extra_dirs:
            candidate = d / str(bin_name)
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def inspect_package_status(spec: dict[str, Any]) -> tuple[bool, str, str]:
    """Return (installed, clean_version, raw_first_line)."""
    bin_path = _find_binary(spec)
    if not bin_path:
        return False, "", ""

    check_cmd = str(spec.get("check") or f"{bin_path} --version").strip()
    parts = shlex.split(check_cmd)
    if parts:
        parts[0] = bin_path

    raw_line = "Installed"
    try:
        res = run_command(parts, timeout=5)
        lines = [line.strip() for line in (res.stdout or "").splitlines() if line.strip()]
        if lines:
            raw_line = lines[0]
    except (OSError, subprocess.TimeoutExpired):
        pass

    version = ""
    regex = spec.get("version_regex")
    if isinstance(regex, str) and regex:
        match = re.search(regex, raw_line)
        if match:
            version = match.group(1)
    if not version:
        fallback = re.search(r"v?(\d+\.\d+(?:\.\d+)?)", raw_line)
        if fallback:
            version = fallback.group(1)
    return True, version, raw_line


def _parse_ver_nums(ver: str) -> Optional[tuple[int, ...]]:
    m = re.search(r"(\d+(?:\.\d+){0,3})", ver.strip())
    if not m:
        return None
    return tuple(int(p) for p in m.group(1).split("."))


def compare_versions(installed_ver: str, latest_ver: str) -> Optional[int]:
    """Return -1 if installed < latest, 0 if equal, 1 if installed > latest, or None."""
    a = _parse_ver_nums(installed_ver)
    b = _parse_ver_nums(latest_ver)
    if a is None or b is None:
        return None
    length = max(len(a), len(b))
    pa = a + (0,) * (length - len(a))
    pb = b + (0,) * (length - len(b))
    if pa < pb:
        return -1
    if pa > pb:
        return 1
    return 0


def _fetch_json(url: str, timeout: int = 4) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"lmn-tool/{VERSION}",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(1_500_000).decode("utf-8"))


def fetch_latest_version(spec: dict[str, Any], timeout: int = 4) -> Optional[str]:
    """Best-effort upstream version check with strict offline fallback."""
    strategy = spec.get("latest_strategy")
    if not isinstance(strategy, dict):
        return None
    kind = str(strategy.get("type") or "none").lower()
    if kind in {"none", ""}:
        return None

    try:
        if kind == "npm":
            pkg = str(strategy.get("package") or spec["name"])
            data = _fetch_json(f"https://registry.npmjs.org/{pkg}/latest", timeout=timeout)
            return str(data.get("version") or "").strip() or None

        if kind == "github_release":
            repo = str(strategy.get("repo") or "")
            if not repo:
                return None
            data = _fetch_json(f"https://api.github.com/repos/{repo}/releases/latest", timeout=timeout)
            tag = str(data.get("tag_name") or "").strip().lstrip("v")
            m = re.search(r"(\d+(?:[._]\d+){1,3})", tag)
            if m:
                return m.group(1).replace("_", ".")
            return tag or None

        if kind == "flutter_releases":
            url = str(strategy.get("url") or "")
            data = _fetch_json(url, timeout=timeout)
            stable_hash = (data.get("current_release") or {}).get("stable")
            for rel in data.get("releases") or []:
                if rel.get("hash") == stable_hash:
                    return str(rel.get("version") or "").lstrip("v") or None
            return None

        if kind == "node_lts":
            url = str(strategy.get("url") or "https://nodejs.org/dist/index.json")
            data = _fetch_json(url, timeout=timeout)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("lts"):
                        return str(item.get("version") or "").lstrip("v") or None
            return None

        if kind == "go_dl":
            url = str(strategy.get("url") or "https://go.dev/dl/?mode=json")
            data = _fetch_json(url, timeout=timeout)
            if isinstance(data, list) and data:
                ver = str(data[0].get("version") or "").removeprefix("go")
                return ver or None
            return None

        if kind == "endoflife":
            url = str(strategy.get("url") or "")
            data = _fetch_json(url, timeout=timeout)
            if isinstance(data, list) and data:
                return str(data[0].get("latest") or "") or None
            return None

        if kind == "adoptium_lts":
            url = str(strategy.get("url") or "")
            data = _fetch_json(url, timeout=timeout)
            lts = data.get("most_recent_lts")
            return str(lts) if lts else None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError, KeyError):
        return None
    return None


def _platform_key() -> str:
    return "termux" if is_termux() else "linux"


def _steps_for_action(spec: dict[str, Any], action: str) -> list[str]:
    block = spec.get(action)
    if not isinstance(block, dict):
        return []
    key = _platform_key()
    raw = block.get(key) or block.get("linux") or block.get("termux") or []
    return [str(s) for s in raw if str(s).strip()]


def _prepare_shell_step(step: str) -> str:
    stripped = step.strip()
    if stripped.startswith("sudo "):
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        if is_termux() or is_root or not shutil.which("sudo"):
            return stripped[5:].strip()
    return stripped


def _build_exec_env() -> dict[str, str]:
    env = os.environ.copy()
    home = Path.home()
    extra_bins = [
        str(home / ".local" / "bin"),
        str(home / ".local" / "share" / "flutter" / "bin"),
        str(home / ".local" / "share" / "kotlin" / "kotlinc" / "bin"),
        str(home / ".cargo" / "bin"),
        str(home / ".npm-global" / "bin"),
        str(home / "bin"),
    ]
    existing_path = env.get("PATH", "")
    parts = [p for p in existing_path.split(os.pathsep) if p]
    merged = extra_bins + [p for p in parts if p not in extra_bins]
    env["PATH"] = os.pathsep.join(merged)
    env.setdefault("DEBIAN_FRONTEND", "noninteractive")
    if not env.get("npm_config_prefix") and not env.get("NPM_CONFIG_PREFIX") and not is_termux():
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        if not is_root and not os.access("/usr/local", os.W_OK):
            npm_global = home / ".npm-global"
            npm_global.mkdir(parents=True, exist_ok=True)
            env["npm_config_prefix"] = str(npm_global)
            env["NPM_CONFIG_PREFIX"] = str(npm_global)
    return env


def _execute_steps(steps: list[str], action_label: str) -> bool:
    if not steps:
        warn(f"No automated commands defined for {action_label} on {_platform_key()}.")
        return False

    bash_bin = shutil.which("bash") or "/bin/sh"
    exec_env = _build_exec_env()
    total = len(steps)
    for idx, raw_step in enumerate(steps, 1):
        cmd_str = _prepare_shell_step(raw_step)
        print(f"  [{idx}/{total}] {cmd_str}")
        try:
            proc = subprocess.run([bash_bin, "-c", cmd_str], env=exec_env, check=False)
        except OSError as exc:
            error(f"Step failed to launch: {exc}")
            return False
        if proc.returncode != 0:
            error(f"Command failed with exit code {proc.returncode}: {cmd_str}")
            return False
    return True


def _show_package_info(spec: dict[str, Any]) -> None:
    cols = get_terminal_width()
    title(f"{spec['display_name']} ({spec['name']})")
    print(textwrap.fill(str(spec["description"]), width=max(26, cols - 2)))
    if spec.get("homepage"):
        print(f"Homepage    : {spec['homepage']}")
    print(f"Size        : {spec.get('size_hint') or 'Varies by platform'}")
    reqs = spec.get("requirements") or []
    print(f"Requires    : {', '.join(reqs) if reqs else 'None'}")
    req_for = spec.get("required_for") or []
    if req_for:
        print("Required for:")
        for item in req_for:
            print(f"  - {item}")
    steps = _steps_for_action(spec, "install")
    if steps:
        print(f"Steps ({_platform_key()}):")
        for step in steps:
            print(f"  $ {_prepare_shell_step(step)}")
    notes = (spec.get("install") or {}).get("notes")
    if notes:
        print(textwrap.fill(f"Note: {notes}", width=max(26, cols - 2)))


def render_package_info(pkg_name: str) -> int:
    """Display comprehensive information for `lmn install info <tool>`."""
    registry = load_packages()
    spec = resolve_package(pkg_name, registry)
    if not spec:
        error(f"Unknown package: '{pkg_name}'. Run 'lmn install --help' to list packages.")
        return 2

    installed, current_ver, _raw = inspect_package_status(spec)
    latest = fetch_latest_version(spec, timeout=3)
    cols = get_terminal_width()

    title(f"{spec['display_name']} ({spec['name']})")
    print(textwrap.fill(str(spec["description"]), width=max(26, cols - 2)))
    print()
    print(f"Category    : {spec['category_label']}")
    print(f"Size        : {spec.get('size_hint') or 'Varies by platform'}")
    reqs = spec.get("requirements") or []
    print(f"Requirements: {', '.join(reqs) if reqs else 'None'}")
    if spec.get("homepage"):
        print(f"Homepage    : {spec['homepage']}")
    status_text = (
        paint(f"Installed ({current_ver or 'detected'}) ✓", "32;1")
        if installed
        else paint("Not installed ✗", "31")
    )
    print(f"Status      : {status_text}")
    print(f"Latest      : {latest or 'Unavailable offline'}")
    req_for = spec.get("required_for") or []
    if req_for:
        print("Used for    :")
        for item in req_for:
            print(f"  - {item}")
    steps = _steps_for_action(spec, "install")
    if steps:
        print(f"Install ({_platform_key()}):")
        for step in steps:
            print(f"  $ {_prepare_shell_step(step)}")
    return 0


def _prompt_install_action(display_name: str) -> str:
    print("\n[y] Yes  [n] No  [i] Information")
    while True:
        try:
            raw = input("Choice [y/n/i]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            raise KeyboardInterrupt
        if raw in {"y", "yes"}:
            return "y"
        if raw in {"n", "no", ""}:
            return "n"
        if raw in {"i", "info", "information"}:
            return "i"
        warn("Please enter y (Yes), n (No), or i (Information).")


def _install_requirements_if_needed(spec: dict[str, Any], registry: dict[str, dict[str, Any]], auto_yes: bool) -> bool:
    for req_name in spec.get("requirements") or []:
        req_spec = resolve_package(str(req_name), registry)
        if not req_spec:
            continue
        installed, _, _ = inspect_package_status(req_spec)
        if installed:
            continue
        warn(f"Missing dependency: {req_spec['display_name']} ({req_spec['name']})")
        if not auto_yes:
            if not prompt_yes_no(f"Install required dependency {req_spec['display_name']} first?", default=True):
                warn(f"Skipped dependency {req_spec['display_name']}; installation may not succeed.")
                return False
        print(f"Installing dependency {req_spec['display_name']}...")
        if not _execute_steps(_steps_for_action(req_spec, "install"), req_spec["display_name"]):
            return False
    return True


def _perform_install(spec: dict[str, Any], registry: dict[str, dict[str, Any]], auto_yes: bool = False) -> int:
    if not _install_requirements_if_needed(spec, registry, auto_yes):
        error(f"Prerequisites for {spec['display_name']} were not installed.")
        return 1

    print(f"\nInstalling {spec['display_name']}...")
    success = _execute_steps(_steps_for_action(spec, "install"), spec["display_name"])
    if not success:
        error(f"Could not complete {spec['display_name']} installation.")
        return 1

    installed, ver, _raw = inspect_package_status(spec)
    record_event(
        "tool_install",
        f"{spec['display_name']}{f' ({ver})' if ver else ''}",
        undo_data={"type": "remove_tool", "package": spec["name"]},
    )
    if installed:
        ver_label = f" ({ver})" if ver else ""
        print(paint("✓", "32;1") + f" {spec['display_name']}{ver_label} installed successfully")
        return 0

    warn(f"{spec['display_name']} files were installed, but '{spec['binary']}' is not in PATH yet.")
    print("Restart your shell or add ~/.local/bin to PATH, then run: lmn installed")
    return 0


def render_install_help() -> int:
    cols = get_terminal_width()
    registry = load_packages()
    groups = _group_packages(registry)

    title("Lmn Install Manager")
    print("\nAvailable packages:")
    wrap_w = max(24, cols - 4)
    for _cat, label, items in groups:
        print(f"\n{paint(label + ':', '36;1')}")
        names = "  ".join(item["name"] for item in items)
        print(
            textwrap.fill(
                names,
                width=wrap_w,
                initial_indent="  ",
                subsequent_indent="  ",
            )
        )

    print("\nCommands:")
    cmds = [
        ("lmn install <package>", "Check, install, or update a tool"),
        ("lmn install info <pkg>", "Show size, requirements & version info"),
        ("lmn installed", "Show installed vs missing dev tools"),
        ("lmn remove <package>", "Remove a tool with confirmation"),
    ]
    if cols < 64:
        for usage, desc in cmds:
            print(f"  {paint(usage, '32;1')}")
            print(textwrap.fill(desc, width=wrap_w, initial_indent="    ", subsequent_indent="    "))
    else:
        for usage, desc in cmds:
            print(f"  {usage:<24} {desc}")
    return 0


def cmd_installed(_args: argparse.Namespace) -> int:
    cols = get_terminal_width()
    registry = load_packages()
    groups = _group_packages(registry)

    title("Installed Development Environment")
    installed_count = 0
    total_count = 0

    for _cat, label, items in groups:
        print(f"\n{paint(label + ':', '36;1')}")
        for spec in items:
            total_count += 1
            is_inst, ver, raw = inspect_package_status(spec)
            if is_inst:
                installed_count += 1
                ver_text = ver or (raw if len(raw) <= 18 else "")
                suffix = f" {ver_text}" if ver_text else ""
                line = f"  {paint('✓', '32;1')} {spec['display_name']}{suffix}"
            else:
                hint = f" (lmn install {spec['name']})" if cols >= 54 else ""
                line = f"  {paint('✗', '31')} {spec['display_name']}{hint}"
            print(line)

    print(f"\nDetected {installed_count} of {total_count} managed tools.")
    return 0


def install_package_by_name(pkg_name: str, *, auto_yes: bool = False) -> int:
    registry = load_packages()
    spec = resolve_package(pkg_name, registry)
    if not spec:
        error(f"Unknown package: '{pkg_name}'.")
        print("Run 'lmn install --help' to view available packages, or 'lmn pkg install <name>' for OS packages.")
        return 2

    display = spec["display_name"]
    print(f"Checking {display}...")
    installed, current_ver, raw_line = inspect_package_status(spec)

    if installed:
        print(paint("✓", "32;1") + f" {display} installed")
        print(f"Current version: {raw_line or current_ver}")
        print("\nChecking updates...")
        latest = fetch_latest_version(spec)
        if not latest:
            info_line("Could not verify latest remote version (offline or rate-limited).")
            return 0
        cmp = compare_versions(current_ver, latest)
        if cmp == -1:
            print("A newer version is available.")
            print(f"Installed: {current_ver}")
            print(f"Latest: {latest}")
            should_update = auto_yes or prompt_yes_no(f"\nUpdate {display} now?", default=True)
            if not should_update:
                print("Keeping current version.")
                return 0
            print(f"\nUpdating {display}...")
            if _execute_steps(_steps_for_action(spec, "update"), display):
                _, new_ver, _ = inspect_package_status(spec)
                if new_ver and new_ver == current_ver and compare_versions(new_ver, latest) == -1:
                    warn(
                        f"{display} remained at {new_ver} (system repository may not provide {latest} yet)."
                    )
                    return 0
                record_event("tool_update", f"{display} {current_ver} -> {new_ver or latest}")
                print(paint("✓", "32;1") + f" Updated successfully ({new_ver or latest})")
                return 0
            error(f"Update for {display} did not complete.")
            return 1
        ok(f"{display} is up to date ({current_ver or latest}).")
        return 0

    # Not installed
    print(f"{display} was not found.")
    req_for = spec.get("required_for") or []
    if req_for:
        print("\nRequired for:")
        for item in req_for:
            print(f"- {item}")

    if auto_yes:
        return _perform_install(spec, registry, auto_yes=True)

    print(f"\nInstall {display} now?")
    while True:
        choice = _prompt_install_action(display)
        if choice == "i":
            _show_package_info(spec)
            print(f"\nInstall {display} now?")
            continue
        if choice == "n":
            print("Installation cancelled.")
            return 0
        return _perform_install(spec, registry, auto_yes=False)


def ensure_tool_installed(pkg_name: str, *, auto_yes: bool = False) -> bool:
    """Check if a required tool is installed; offer to install via Install Manager if missing."""
    registry = load_packages()
    spec = resolve_package(pkg_name, registry)
    if not spec:
        return False

    display = spec["display_name"]
    print(f"Checking {display}...")
    installed, ver, _ = inspect_package_status(spec)
    if installed:
        ver_str = f" {ver}" if ver else ""
        print(paint("✓", "32;1") + f" {display}{ver_str} installed")
        return True

    print(f"\n{display} is required.")
    if not auto_yes and not prompt_yes_no("Install now?", default=True):
        return False

    code = _perform_install(spec, registry, auto_yes=auto_yes)
    if code != 0:
        return False
    now_installed, _, _ = inspect_package_status(spec)
    return now_installed


def cmd_install(args: argparse.Namespace) -> int:
    if getattr(args, "show_help", False):
        return render_install_help()

    packages = list(getattr(args, "packages", None) or [])
    pm = getattr(args, "pm", None)
    if pm:
        from lmn_tool.package import cmd_pkg_install
        return cmd_pkg_install(args)

    if not packages:
        return render_install_help()

    if packages[0].lower() == "info":
        if len(packages) < 2:
            error("Usage: lmn install info <package>")
            return 2
        return render_package_info(packages[1])

    auto_yes = bool(getattr(args, "yes", False))
    registry = load_packages()
    if len(packages) == 1:
        spec = resolve_package(packages[0], registry)
        if spec:
            return install_package_by_name(spec["name"], auto_yes=auto_yes)

    # Check if all arguments are managed packages
    resolved = [resolve_package(p, registry) for p in packages]
    if all(r is not None for r in resolved):
        rc = 0
        for r in resolved:
            assert r is not None
            rc = install_package_by_name(r["name"], auto_yes=auto_yes)
            if rc != 0:
                return rc
        return rc

    # Fallback compatibility for direct OS package names (v2.0.x)
    from lmn_tool.package import cmd_pkg_install

    if not auto_yes:
        if not prompt_yes_no(
            f"'{ ' '.join(packages) }' is not in packages/*.json. Install via OS package manager?",
            default=False,
        ):
            print("Installation cancelled.")
            return 0
    return cmd_pkg_install(args)


def cmd_remove(args: argparse.Namespace) -> int:
    packages = list(getattr(args, "packages", None) or [])
    pm = getattr(args, "pm", None)
    if pm:
        from lmn_tool.package import cmd_pkg_uninstall
        return cmd_pkg_uninstall(args)

    if not packages:
        error("Usage: lmn remove <package>")
        return 2

    auto_yes = bool(getattr(args, "yes", False))
    registry = load_packages()
    if len(packages) == 1:
        spec = resolve_package(packages[0], registry)
        if spec:
            display = spec["display_name"]
            installed, _, _ = inspect_package_status(spec)
            if not installed:
                warn(f"{display} does not appear to be installed.")
                return 0
            if not auto_yes:
                if not prompt_yes_no(f"Warning: You are removing {display}. Continue?", default=False):
                    print("Removal cancelled.")
                    return 0
            print(f"Removing {display}...")
            if _execute_steps(_steps_for_action(spec, "remove"), display):
                record_event(
                    "tool_remove",
                    display,
                    undo_data={"type": "reinstall_tool", "package": spec["name"]},
                )
                ok(f"Removed {display}.")
                return 0
            return 1

    # Fallback compatibility with OS package manager
    if not auto_yes:
        if not prompt_yes_no(
            f"Warning: You are removing {', '.join(packages)}. Continue?",
            default=False,
        ):
            print("Removal cancelled.")
            return 0
    from lmn_tool.package import cmd_pkg_uninstall
    return cmd_pkg_uninstall(args)
