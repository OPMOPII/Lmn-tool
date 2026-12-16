"""Secure, allowlisted Android Bridge connected to Lmn Tool via real ADB."""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import secrets
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from lmn_tool.core.config import ConfigManager
from lmn_tool.core.logger import audit_log, get_logger, redact_secrets
from lmn_tool.utils import DATA_DIR

BRIDGE_DIR = DATA_DIR / "bridge"
BRIDGE_STATE_FILE = BRIDGE_DIR / "state.json"
logger = get_logger("lmn_tool.bridge")

SERIAL_RE = re.compile(r"^[A-Za-z0-9._:\-]+$")


@dataclass(frozen=True)
class BridgeActionSpec:
    name: str
    description: str
    adb_args: tuple[str, ...]
    requires_device: bool = True
    requires_approval: bool = True


SAFE_BRIDGE_ACTIONS: dict[str, BridgeActionSpec] = {
    "adb_devices": BridgeActionSpec(
        name="adb_devices",
        description="List physically or TCP-attached ADB devices",
        adb_args=("devices", "-l"),
        requires_device=False,
        requires_approval=False,
    ),
    "device_info": BridgeActionSpec(
        name="device_info",
        description="Read Android device model, OS release, and ABI",
        adb_args=("shell", "getprop"),
    ),
    "battery_info": BridgeActionSpec(
        name="battery_info",
        description="Read battery status and charge level via dumpsys",
        adb_args=("shell", "dumpsys", "battery"),
    ),
    "storage_info": BridgeActionSpec(
        name="storage_info",
        description="Read /data filesystem disk usage safely",
        adb_args=("shell", "df", "-h", "/data"),
    ),
    "packages_list": BridgeActionSpec(
        name="packages_list",
        description="List third-party installed Android app package IDs",
        adb_args=("shell", "pm", "list", "packages", "-3"),
    ),
    "logcat_tail": BridgeActionSpec(
        name="logcat_tail",
        description="Read the last 50 logcat entries (secrets redacted)",
        adb_args=("logcat", "-d", "-t", "50"),
    ),
}


@dataclass(frozen=True)
class BridgeDevice:
    serial: str
    state: str
    model: str = ""
    transport: str = "usb"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BridgeStatus:
    enabled: bool
    adb_available: bool
    adb_path: str
    connected: bool
    approved: bool
    emergency_stopped: bool
    active_serial: str
    session_id: str
    devices: list[BridgeDevice] = field(default_factory=list)
    allowed_actions: tuple[str, ...] = tuple(sorted(SAFE_BRIDGE_ACTIONS))
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "adb_available": self.adb_available,
            "adb_path": self.adb_path,
            "connected": self.connected,
            "approved": self.approved,
            "emergency_stopped": self.emergency_stopped,
            "active_serial": self.active_serial,
            "session_id": self.session_id,
            "devices": [d.to_dict() for d in self.devices],
            "allowed_actions": list(self.allowed_actions),
            "note": self.note,
        }


@dataclass
class BridgeActionResult:
    ok: bool
    action: str
    serial: str
    exit_code: int
    output: str = ""
    error: str = ""
    code: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_bridge_enabled(config_manager: Optional[ConfigManager] = None) -> bool:
    env_flag = os.environ.get("LMN_BRIDGE_ENABLED", "").strip().lower()
    if env_flag in {"0", "false", "no", "off"}:
        return False
    if env_flag in {"1", "true", "yes", "on"}:
        return True
    cfg = (config_manager or ConfigManager()).load()
    return bool(getattr(cfg, "bridge_enabled", True))


def parse_adb_devices(raw_output: str) -> list[BridgeDevice]:
    devices: list[BridgeDevice] = []
    for line in raw_output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("List of devices") or stripped.startswith("*"):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1]
                break
        transport = "tcp" if ":" in serial else "usb"
        devices.append(BridgeDevice(serial=serial, state=state, model=model, transport=transport))
    return devices


class AndroidBridge:
    """Isolated, explicit-approval ADB bridge with emergency stop and strict allowlists."""

    def __init__(
        self,
        *,
        config_manager: Optional[ConfigManager] = None,
        state_file: Optional[Path] = None,
    ) -> None:
        self.config_manager = config_manager or ConfigManager()
        self.state_file = state_file or BRIDGE_STATE_FILE

    def _read_state(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_state(self, state: dict[str, Any]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(self.state_file, 0o600)
        except OSError:
            pass

    def _run_adb(self, args: list[str], *, timeout: int = 8) -> tuple[int, str, str]:
        adb_bin = shutil.which("adb")
        if not adb_bin:
            return 127, "", "adb executable not found in PATH"
        try:
            proc = subprocess.run(
                [adb_bin, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            return proc.returncode, proc.stdout or "", proc.stderr or ""
        except subprocess.TimeoutExpired:
            return 124, "", f"adb timed out after {timeout}s"
        except OSError as exc:
            return 1, "", str(exc)

    def discover_devices(self) -> list[BridgeDevice]:
        rc, out, _err = self._run_adb(["devices", "-l"], timeout=5)
        if rc != 0:
            return []
        return parse_adb_devices(out)

    def get_status(self) -> BridgeStatus:
        enabled = is_bridge_enabled(self.config_manager)
        adb_bin = shutil.which("adb") or ""
        state = self._read_state()
        emergency_stopped = bool(state.get("emergency_stopped", False))
        approved = bool(state.get("approved", False)) and not emergency_stopped
        saved_serial = str(state.get("active_serial") or "").strip()
        session_id = str(state.get("session_id") or "")

        devices = self.discover_devices() if (enabled and adb_bin) else []
        ready_devices = [d for d in devices if d.state == "device"]

        active_serial = ""
        connected = False
        note = ""
        if not enabled:
            note = "Bridge disabled by config/env (enable via: lmn config set bridge_enabled true)."
        elif emergency_stopped:
            note = "EMERGENCY STOP active. Re-authorize explicitly before using bridge actions."
        elif not adb_bin:
            note = "adb is not installed. Bridge is disconnected (install android-tools)."
        elif not ready_devices:
            if devices:
                states = ", ".join(f"{d.serial}:{d.state}" for d in devices)
                note = f"No authorized online device ready ({states})."
            else:
                note = "No Android device connected over USB or ADB TCP."
        else:
            if saved_serial and any(d.serial == saved_serial for d in ready_devices):
                active_serial = saved_serial
            elif len(ready_devices) == 1 and approved:
                active_serial = ready_devices[0].serial
            connected = bool(active_serial and approved)
            if not approved:
                note = f"Device detected ({ready_devices[0].serial}) — explicit user approval required."

        return BridgeStatus(
            enabled=enabled,
            adb_available=bool(adb_bin),
            adb_path=adb_bin,
            connected=connected,
            approved=approved,
            emergency_stopped=emergency_stopped,
            active_serial=active_serial,
            session_id=session_id if connected else "",
            devices=devices,
            note=note,
        )

    def approve_and_connect(
        self,
        *,
        serial: Optional[str] = None,
        target_host: Optional[str] = None,
        approved: bool = False,
    ) -> tuple[bool, str, BridgeStatus]:
        if not is_bridge_enabled(self.config_manager):
            return False, "Android bridge is disabled.", self.get_status()
        if not approved:
            return False, "Explicit user approval is required (--approve or interactive confirmation).", self.get_status()
        adb_bin = shutil.which("adb")
        if not adb_bin:
            return False, "Cannot connect: 'adb' binary is not installed. Never faking device connection.", self.get_status()

        if target_host:
            host_clean = target_host.strip()
            if not SERIAL_RE.fullmatch(host_clean):
                return False, f"Invalid ADB TCP target: {target_host}", self.get_status()
            rc, out, err = self._run_adb(["connect", host_clean], timeout=10)
            if rc != 0 or "unable to connect" in (out + err).lower() or "failed" in (out + err).lower():
                msg = (err or out).strip() or f"adb connect {host_clean} failed"
                audit_log("android_bridge_connect", actor="bridge", status="failed", details={"target": host_clean})
                return False, msg, self.get_status()

        devices = self.discover_devices()
        ready = [d for d in devices if d.state == "device"]
        if not ready:
            audit_log("android_bridge_connect", actor="bridge", status="disconnected", details={"devices": len(devices)})
            return False, "No authorized online Android device found via 'adb devices -l'.", self.get_status()

        chosen = ready[0]
        if serial:
            clean_serial = serial.strip()
            if not SERIAL_RE.fullmatch(clean_serial):
                return False, f"Invalid device serial format: {serial}", self.get_status()
            matched = next((d for d in ready if d.serial == clean_serial), None)
            if not matched:
                return False, f"Device '{clean_serial}' is not online in 'adb devices -l'.", self.get_status()
            chosen = matched
        elif len(ready) > 1 and not target_host:
            serials = ", ".join(d.serial for d in ready)
            return False, f"Multiple devices connected ({serials}). Pass --serial <id>.", self.get_status()

        session_id = "br_" + secrets.token_hex(8)
        self._write_state(
            {
                "approved": True,
                "approved_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "emergency_stopped": False,
                "active_serial": chosen.serial,
                "session_id": session_id,
            }
        )
        audit_log(
            "android_bridge_connect",
            actor="bridge",
            status="connected",
            details={"serial": chosen.serial, "session_id": session_id},
        )
        return True, f"Connected and approved Android Bridge for '{chosen.serial}' ({session_id}).", self.get_status()

    def execute_action(
        self,
        action_name: str,
        *,
        approved_now: bool = False,
    ) -> BridgeActionResult:
        spec = SAFE_BRIDGE_ACTIONS.get(action_name)
        if spec is None:
            audit_log("android_bridge_denied", actor="bridge", status="denied", details={"action": action_name})
            return BridgeActionResult(
                ok=False,
                action=action_name,
                serial="",
                exit_code=2,
                error=f"Action '{action_name}' is not in the Android Bridge allowlist.",
                code="not_allowlisted",
            )

        status = self.get_status()
        if not status.enabled:
            return BridgeActionResult(
                ok=False,
                action=action_name,
                serial="",
                exit_code=1,
                error="Android Bridge is disabled.",
                code="disabled",
            )
        if status.emergency_stopped:
            return BridgeActionResult(
                ok=False,
                action=action_name,
                serial="",
                exit_code=1,
                error="Android Bridge emergency stop is active. Re-authorize via 'lmn bridge connect --approve'.",
                code="emergency_stopped",
            )
        if not status.adb_available:
            return BridgeActionResult(
                ok=False,
                action=action_name,
                serial="",
                exit_code=127,
                error="adb is not installed; bridge cannot execute device actions.",
                code="adb_missing",
            )

        if not spec.requires_device:
            rc, out, err = self._run_adb(list(spec.adb_args), timeout=8)
            return BridgeActionResult(
                ok=rc == 0,
                action=action_name,
                serial="",
                exit_code=rc,
                output=redact_secrets(out),
                error=redact_secrets(err),
                code="ok" if rc == 0 else "adb_error",
            )

        if not status.approved and not approved_now:
            audit_log("android_bridge_denied", actor="bridge", status="unapproved", details={"action": action_name})
            return BridgeActionResult(
                ok=False,
                action=action_name,
                serial=status.active_serial,
                exit_code=1,
                error="Explicit user approval is required before running device actions.",
                code="approval_required",
            )

        ready = [d for d in status.devices if d.state == "device"]
        target_serial = status.active_serial or (ready[0].serial if len(ready) == 1 else "")
        if not target_serial or not any(d.serial == target_serial for d in ready):
            return BridgeActionResult(
                ok=False,
                action=action_name,
                serial=target_serial,
                exit_code=1,
                error="No live connected & authorized Android device found.",
                code="disconnected",
            )

        cmd = ["-s", target_serial, *spec.adb_args]
        rc, out, err = self._run_adb(cmd, timeout=12)
        if action_name == "device_info" and rc == 0:
            interesting = (
                "ro.product.manufacturer",
                "ro.product.model",
                "ro.build.version.release",
                "ro.build.version.sdk",
                "ro.product.cpu.abi",
            )
            filtered = [line for line in out.splitlines() if any(k in line for k in interesting)]
            out = "\n".join(filtered) if filtered else out
        audit_log(
            "android_bridge_action",
            actor="bridge",
            status="ok" if rc == 0 else "error",
            details={"action": action_name, "serial": target_serial, "exit_code": rc},
        )
        return BridgeActionResult(
            ok=rc == 0,
            action=action_name,
            serial=target_serial,
            exit_code=rc,
            output=redact_secrets(out[:32_768]),
            error=redact_secrets(err[:4_096]),
            code="ok" if rc == 0 else "adb_error",
        )

    def emergency_stop(self, *, disconnect_tcp: bool = True) -> tuple[bool, str]:
        state = self._read_state()
        serial = str(state.get("active_serial") or "").strip()
        if disconnect_tcp and serial and ":" in serial and shutil.which("adb"):
            self._run_adb(["disconnect", serial], timeout=4)
        self._write_state(
            {
                "approved": False,
                "emergency_stopped": True,
                "stopped_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "active_serial": "",
                "session_id": "",
            }
        )
        audit_log(
            "android_bridge_emergency_stop",
            actor="bridge",
            status="revoked",
            details={"previous_serial": serial},
        )
        return True, "Android Bridge emergency-stopped and all approvals revoked."

    def revoke_access(self) -> tuple[bool, str]:
        state = self._read_state()
        serial = str(state.get("active_serial") or "").strip()
        if serial and ":" in serial and shutil.which("adb"):
            self._run_adb(["disconnect", serial], timeout=4)
        self._write_state(
            {
                "approved": False,
                "emergency_stopped": False,
                "revoked_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "active_serial": "",
                "session_id": "",
            }
        )
        audit_log("android_bridge_revoke", actor="bridge", status="revoked", details={"previous_serial": serial})
        return True, "Android Bridge session and approval revoked."
