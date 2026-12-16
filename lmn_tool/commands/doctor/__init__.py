"""Enhanced environment diagnostics (`lmn doctor [--json] [--offline]`)."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from lmn_tool import VERSION
from lmn_tool.core.config import ConfigManager
from lmn_tool.core.plugin_loader import PluginLoader
from lmn_tool.installer import inspect_package_status, load_packages
from lmn_tool.utils import (
    BACKUPS_DIR,
    CONFIG_DIR,
    DATA_DIR,
    get_projects_root,
    get_terminal_width,
    human_bytes,
    is_termux,
    paint,
    title,
)

DOCTOR_PRIMARY_PACKAGES = [
    "python",
    "git",
    "java",
    "kotlin",
    "flutter",
    "gradle",
    "node",
    "npm",
    "android-tools",
]

SENSITIVE_ENV_VARS = ("GEMINI_API_KEY", "OPENAI_API_KEY", "GITHUB_TOKEN", "GH_TOKEN")
INSPECTED_ENV_VARS = ("HOME", "PREFIX", "TERMUX_VERSION", "JAVA_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT")


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    category: str
    ok: bool
    status: str
    detail: str = ""


@dataclass
class DoctorReport:
    version: str
    platform: str
    machine: str
    termux: bool
    tools_found: int
    tools_total: int
    checks: list[DoctorCheck] = field(default_factory=list)
    missing_tools: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "platform": self.platform,
            "machine": self.machine,
            "termux": self.termux,
            "tools_found": self.tools_found,
            "tools_total": self.tools_total,
            "missing_tools": list(self.missing_tools),
            "checks": [asdict(c) for c in self.checks],
        }


def _check_internet(timeout: float = 2.0) -> tuple[bool, str]:
    try:
        with socket.create_connection(("github.com", 443), timeout=timeout):
            return True, "Reachable (github.com:443)"
    except OSError as exc:
        return False, f"Offline or unreachable ({type(exc).__name__})"


def run_doctor_checks(
    *,
    config_manager: Optional[ConfigManager] = None,
    plugin_loader: Optional[PluginLoader] = None,
    check_network: bool = True,
) -> DoctorReport:
    cfg_mgr = config_manager or ConfigManager()
    loader = plugin_loader or PluginLoader()
    registry = load_packages()

    checks: list[DoctorCheck] = []
    missing_tools: list[str] = []
    found = 0
    total = 0

    for pkg_name in DOCTOR_PRIMARY_PACKAGES:
        spec = registry.get(pkg_name)
        if not spec:
            continue
        total += 1
        installed, ver, raw = inspect_package_status(spec)
        display = str(spec.get("display_name", pkg_name))
        if installed:
            found += 1
            checks.append(
                DoctorCheck(
                    name=display,
                    category="tools",
                    ok=True,
                    status="installed",
                    detail=ver or raw or "installed",
                )
            )
        else:
            missing_tools.append(pkg_name)
            checks.append(
                DoctorCheck(
                    name=display,
                    category="tools",
                    ok=False,
                    status="missing",
                    detail=f"Install: lmn install {pkg_name}",
                )
            )

    # Android SDK check
    sdk_root = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or ""
    sdk_exists = bool(sdk_root and Path(sdk_root).expanduser().is_dir())
    adb_path = shutil.which("adb")
    sdkmanager_path = shutil.which("sdkmanager")
    checks.append(
        DoctorCheck(
            name="ANDROID_HOME",
            category="android",
            ok=sdk_exists,
            status="configured" if sdk_exists else "unset",
            detail=sdk_root if sdk_exists else "Set ANDROID_HOME or ANDROID_SDK_ROOT",
        )
    )
    checks.append(
        DoctorCheck(
            name="adb",
            category="android",
            ok=bool(adb_path),
            status="installed" if adb_path else "missing",
            detail=adb_path or "Install: lmn install android-tools",
        )
    )
    checks.append(
        DoctorCheck(
            name="sdkmanager",
            category="android",
            ok=bool(sdkmanager_path),
            status="installed" if sdkmanager_path else "missing",
            detail=sdkmanager_path or "Optional CLI SDK manager",
        )
    )

    # Environment variables (never expose secret values)
    for var_name in INSPECTED_ENV_VARS:
        val = os.environ.get(var_name)
        checks.append(
            DoctorCheck(
                name=var_name,
                category="env",
                ok=bool(val),
                status="set" if val else "unset",
                detail=val if val else "Not set",
            )
        )
    for secret_name in SENSITIVE_ENV_VARS:
        is_set = bool(os.environ.get(secret_name))
        checks.append(
            DoctorCheck(
                name=secret_name,
                category="env",
                ok=True,
                status="set (masked)" if is_set else "unset",
                detail="Configured in environment (redacted)" if is_set else "Not set",
            )
        )

    # Storage
    projects_root = get_projects_root()
    storage_probe = projects_root if projects_root.exists() else Path.home()
    try:
        usage = shutil.disk_usage(storage_probe)
        free_mb = usage.free / (1024 * 1024)
        checks.append(
            DoctorCheck(
                name=f"Disk ({storage_probe})",
                category="storage",
                ok=free_mb >= 500,
                status="ok" if free_mb >= 500 else "low",
                detail=f"{human_bytes(usage.free)} free / {human_bytes(usage.total)} total",
            )
        )
    except OSError as exc:
        checks.append(DoctorCheck(name="Disk", category="storage", ok=False, status="error", detail=str(exc)))

    # Permissions & Paths
    repo_root = Path(__file__).resolve().parents[3]
    entry_path = repo_root / "lmn"
    if entry_path.is_file():
        is_exec = os.access(entry_path, os.X_OK)
        checks.append(
            DoctorCheck(
                name="CLI entrypoint",
                category="permissions",
                ok=is_exec,
                status="executable" if is_exec else "not-executable",
                detail="executable" if is_exec else f"run: chmod +x {entry_path}",
            )
        )

    for label, path in (
        ("Projects dir", projects_root),
        ("Backups dir", BACKUPS_DIR),
        ("Config dir", CONFIG_DIR),
        ("Data dir", DATA_DIR),
    ):
        probe = path
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        writable = probe.exists() and os.access(probe, os.W_OK | os.X_OK)
        checks.append(
            DoctorCheck(
                name=label,
                category="permissions",
                ok=writable,
                status="writable" if writable else "not-writable",
                detail="writable" if writable else "not writable",
            )
        )

    # Internet check
    if check_network:
        net_ok, net_detail = _check_internet()
    else:
        net_ok, net_detail = True, "Skipped (--offline)"
    checks.append(
        DoctorCheck(
            name="GitHub HTTPS",
            category="internet",
            ok=net_ok,
            status="online" if net_ok else "offline",
            detail=net_detail,
        )
    )

    # Python runtime & packaging modules
    py_ver = platform.python_version()
    py_ok = sys.version_info >= (3, 10)
    checks.append(
        DoctorCheck(
            name="Python runtime",
            category="platform",
            ok=py_ok,
            status="ok" if py_ok else "outdated",
            detail=f"Python {py_ver} ({sys.executable})",
        )
    )

    # Required platform packages, plugins, sandbox, MCP remote config, and Android bridge
    pkgs_ok = len(registry) >= 15
    tpl_dir = repo_root / "templates"
    tpl_count = len(list(tpl_dir.glob("*.json"))) if tpl_dir.is_dir() else 0
    plugins = loader.discover(force_refresh=True)
    valid_plugins = sum(1 for m in plugins.values() if m.valid)
    cfg = cfg_mgr.load()

    checks.append(
        DoctorCheck(
            name="Package manifests",
            category="platform",
            ok=pkgs_ok,
            status="ok" if pkgs_ok else "incomplete",
            detail=f"{len(registry)} packages, {tpl_count} templates",
        )
    )
    checks.append(
        DoctorCheck(
            name="Plugins",
            category="platform",
            ok=valid_plugins == len(plugins),
            status="ok" if valid_plugins == len(plugins) else "warning",
            detail=f"{valid_plugins}/{len(plugins)} valid plugin(s)",
        )
    )

    # Sandbox readiness
    node_bin = shutil.which("node")
    sandbox_net = "open" if cfg.sandbox_allow_network else "isolated"
    checks.append(
        DoctorCheck(
            name="Sandbox",
            category="platform",
            ok=True,
            status="ready",
            detail=f"python=ready, node={'ready' if node_bin else 'missing'}, network={sandbox_net}, timeout={cfg.sandbox_timeout}s",
        )
    )

    # MCP readiness & remote security check
    from lmn_tool.mcp import MCPAuthManager, is_mcp_enabled

    mcp_on = is_mcp_enabled(cfg_mgr)
    mcp_scheme = "https" if (cfg.mcp_tls_cert and cfg.mcp_tls_key) else "http"
    active_tokens = MCPAuthManager().active_token_count()
    remote_ok = True
    remote_note = f"{mcp_scheme}://{cfg.mcp_host}:{cfg.mcp_port}/mcp ({cfg.mcp_mode})"
    if mcp_on and (cfg.mcp_mode == "remote" or cfg.mcp_require_auth):
        has_transport = bool((cfg.mcp_tls_cert and cfg.mcp_tls_key) or cfg.mcp_behind_proxy)
        if active_tokens == 0:
            remote_ok = False
            remote_note = "remote/auth enabled but 0 active tokens (run: lmn mcp token create)"
        elif cfg.mcp_mode == "remote" and not has_transport:
            remote_ok = False
            remote_note = "remote mode needs TLS certs or mcp_behind_proxy=true"
        else:
            remote_note = f"{cfg.mcp_mode} auth ({active_tokens} token(s), proxy={cfg.mcp_behind_proxy})"

    checks.append(
        DoctorCheck(
            name="MCP module",
            category="platform",
            ok=remote_ok,
            status="disabled" if not mcp_on else ("ready" if remote_ok else "needs-setup"),
            detail=remote_note,
        )
    )

    # Android Bridge status
    from lmn_tool.bridge import AndroidBridge

    br_status = AndroidBridge(config_manager=cfg_mgr).get_status()
    br_detail = (
        "emergency-stopped"
        if br_status.emergency_stopped
        else (f"connected ({br_status.active_serial})" if br_status.connected else (br_status.note or "disconnected"))
    )
    checks.append(
        DoctorCheck(
            name="Android Bridge",
            category="platform",
            ok=not br_status.emergency_stopped,
            status="disabled" if not br_status.enabled else ("connected" if br_status.connected else ("stopped" if br_status.emergency_stopped else "disconnected")),
            detail=br_detail,
        )
    )

    # Run optional `on_doctor` plugin hooks safely
    hook_results = loader.run_hook("on_doctor", {"version": VERSION})
    for hres in hook_results:
        checks.append(
            DoctorCheck(
                name=f"Hook ({hres['plugin']})",
                category="platform",
                ok=bool(hres.get("ok")),
                status="ok" if hres.get("ok") else "hook-error",
                detail=str(hres.get("result") or hres.get("error") or "executed"),
            )
        )

    return DoctorReport(
        version=VERSION,
        platform=platform.system(),
        machine=platform.machine(),
        termux=is_termux(),
        tools_found=found,
        tools_total=total,
        checks=checks,
        missing_tools=missing_tools,
    )


def cmd_doctor(args: argparse.Namespace) -> int:
    as_json = bool(getattr(args, "json", False))
    offline = bool(getattr(args, "offline", False))
    report = run_doctor_checks(check_network=not offline)

    if as_json:
        print(json.dumps(report.to_dict(), indent=2))
        return 0

    cols = get_terminal_width()
    title("Lmn Doctor — Environment Health")

    print(f"\n{paint('Development Tools:', '36;1')}")
    for chk in report.checks:
        if chk.category != "tools":
            continue
        if chk.ok:
            ver_label = chk.detail
            if len(ver_label) > max(12, cols - 24):
                ver_label = ver_label[: max(12, cols - 25)] + "…"
            print(f"  {paint('✓', '32;1')} {chk.name:<14} {ver_label}")
        else:
            if cols >= 56:
                print(f"  {paint('✗', '31')} {chk.name:<14} {chk.detail}")
            else:
                print(f"  {paint('✗', '31')} {chk.name}")
                print(f"      -> {chk.detail}")
    print(f"\nDetected {report.tools_found} of {report.tools_total} core tools.")

    print(f"\n{paint('Android SDK & Runtime:', '36;1')}")
    for chk in report.checks:
        if chk.category == "android":
            mark = paint("✓", "32;1") if chk.ok else paint("-", "33")
            print(f"  {mark} {chk.name:<14}: {chk.status} ({chk.detail})")

    print(f"\n{paint('Environment & Network:', '36;1')}")
    for chk in report.checks:
        if chk.category in {"env", "internet", "platform"}:
            if chk.category == "env" and chk.name not in {"JAVA_HOME", "ANDROID_HOME", "PREFIX", "GEMINI_API_KEY"}:
                continue
            mark = paint("✓", "32;1") if chk.ok else paint("!", "33;1")
            print(f"  {mark} {chk.name:<14}: {chk.detail if chk.category != 'env' else chk.status}")

    print(f"\n{paint('Storage:', '36;1')}")
    for chk in report.checks:
        if chk.category == "storage":
            mark = paint("✓", "32;1") if chk.ok else paint("!", "33;1")
            print(f"  {mark} {chk.name}: {chk.detail}")

    print(f"\n{paint('Permissions & Paths:', '36;1')}")
    for chk in report.checks:
        if chk.category == "permissions":
            mark = paint("✓", "32;1") if chk.ok else paint("✗", "31")
            print(f"  {mark} {chk.name:<14} : {chk.detail}")

    if report.missing_tools:
        print("\nTip: Run 'lmn installed' for all 19 tools or 'lmn install <name>' to set up missing tools.")
    return 0
