"""System diagnostics and telemetry commands (info, cpu, ram, storage, battery, network)."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from lmn_tool.utils import (
    HOME,
    error,
    human_bytes,
    is_termux,
    run_command,
    title,
    warn,
)


def cmd_info(_args: argparse.Namespace) -> int:
    title("System information")
    print(f"Platform       : {platform.platform()}")
    print(f"System         : {platform.system()} {platform.release()}")
    print(f"Machine        : {platform.machine() or 'Unknown'}")
    print(f"Python         : {platform.python_version()}")
    print(f"Architecture   : {'64-bit' if sys.maxsize > 2**32 else '32-bit'}")
    print(f"Termux         : {'Yes' if is_termux() else 'Not detected'}")
    print(f"Home           : {HOME}")
    return 0


import sys  # noqa: E402


def cmd_cpu(_args: argparse.Namespace) -> int:
    title("CPU information")
    print(f"Architecture : {platform.machine() or 'Unknown'}")
    print(f"Logical cores: {os.cpu_count() or 'Unknown'}")
    cpuinfo = Path("/proc/cpuinfo")
    model: Optional[str] = None
    if cpuinfo.is_file():
        try:
            for line in cpuinfo.read_text(errors="replace").splitlines():
                lower = line.lower()
                if lower.startswith(("model name", "hardware", "processor\t", "cpu model")):
                    candidate = line.split(":", 1)[-1].strip()
                    if candidate and not candidate.isdigit():
                        model = candidate
                        break
        except OSError:
            pass
    print(f"CPU model    : {model or 'Not exposed by the system'}")
    return 0


def cmd_ram(_args: argparse.Namespace) -> int:
    title("Memory (RAM) information")
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        warn("/proc/meminfo is unavailable on this device.")
        return 0
    values: dict[str, int] = {}
    try:
        for line in meminfo.read_text(errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].endswith(":"):
                try:
                    values[parts[0][:-1]] = int(parts[1]) * 1024
                except ValueError:
                    pass
    except OSError as exc:
        error(f"Could not read memory information: {exc}")
        return 1
    total = values.get("MemTotal")
    available = values.get("MemAvailable", values.get("MemFree"))
    swap_total = values.get("SwapTotal")
    if total is not None:
        print(f"Total     : {human_bytes(total)}")
    if available is not None:
        print(f"Available : {human_bytes(available)}")
    if total is not None and available is not None:
        used = max(0, total - available)
        pct = (used / total * 100) if total else 0.0
        print(f"In use*   : {human_bytes(used)} ({pct:.1f}%)")
    if swap_total:
        print(f"Swap      : {human_bytes(swap_total)}")
    print("*Approximate system reading; Android may restrict visibility.")
    return 0


def cmd_storage(args: argparse.Namespace) -> int:
    raw = getattr(args, "path", None) or str(HOME)
    path = Path(raw).expanduser().resolve()
    if not path.exists():
        error(f"Path does not exist: {path}")
        return 2
    try:
        usage = shutil.disk_usage(path)
    except OSError as exc:
        error(f"Could not read storage information: {exc}")
        return 1
    title(f"Storage: {path}")
    print(f"Total : {human_bytes(usage.total)}")
    print(f"Used  : {human_bytes(usage.used)}")
    print(f"Free  : {human_bytes(usage.free)}")
    if usage.total:
        print(f"Usage : {usage.used / usage.total * 100:.1f}%")
    return 0


def cmd_battery(_args: argparse.Namespace) -> int:
    title("Battery information")
    if shutil.which("termux-battery-status"):
        res = run_command(["termux-battery-status"], timeout=6)
        if res.returncode == 0 and res.stdout:
            try:
                data = json.loads(res.stdout)
                print(f"Percentage  : {data.get('percentage', 'Unknown')}%")
                print(f"Status      : {data.get('status', 'Unknown')}")
                print(f"Plugged     : {data.get('plugged', 'Unknown')}")
                print(f"Health      : {data.get('health', 'Unknown')}")
                print(f"Temperature : {data.get('temperature', 'Unknown')} C")
                return 0
            except json.JSONDecodeError:
                pass

    power_dir = Path("/sys/class/power_supply")
    if power_dir.is_dir():
        for supply in sorted(power_dir.iterdir()):
            cap = supply / "capacity"
            status = supply / "status"
            if cap.is_file():
                pct = cap.read_text(errors="replace").strip()
                st = status.read_text(errors="replace").strip() if status.is_file() else "Unknown"
                print(f"Device      : {supply.name}")
                print(f"Percentage  : {pct}%")
                print(f"Status      : {st}")
                return 0

    warn("Battery telemetry unavailable. On Termux, install Termux:API (pkg install termux-api).")
    return 0


def cmd_network(_args: argparse.Namespace) -> int:
    title("Network status")
    hostname = socket.gethostname()
    print(f"Hostname    : {hostname}")

    local_ip = "Unavailable"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(2)
            sock.connect(("8.8.8.8", 80))
            local_ip = sock.getsockname()[0]
    except OSError:
        pass
    print(f"Local IP    : {local_ip}")

    dns_ok = False
    try:
        socket.gethostbyname("github.com")
        dns_ok = True
    except OSError:
        pass
    print(f"DNS (GitHub): {'OK' if dns_ok else 'Unreachable'}")

    https_status = "Unreachable"
    try:
        req = urllib.request.Request(
            "https://api.github.com/zen",
            headers={"User-Agent": "lmn-tool"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            https_status = f"OK (HTTP {resp.status})"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        https_status = f"Failed ({exc})"
    print(f"HTTPS check : {https_status}")
    return 0
