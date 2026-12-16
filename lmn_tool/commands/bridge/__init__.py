"""CLI handler for connected Android Bridge (`lmn bridge status|connect|actions|exec|revoke|stop`)."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING, Optional

from lmn_tool.utils import error, ok, paint, prompt_yes_no, title, warn

if TYPE_CHECKING:
    from lmn_tool.bridge import AndroidBridge


def cmd_bridge(args: argparse.Namespace, *, bridge: Optional["AndroidBridge"] = None) -> int:
    from lmn_tool.bridge import AndroidBridge, SAFE_BRIDGE_ACTIONS

    action = getattr(args, "action", None) or "status"
    target = (getattr(args, "target", None) or "").strip()
    serial = getattr(args, "serial", None)
    as_json = bool(getattr(args, "json", False))
    approve_flag = bool(getattr(args, "approve", False) or getattr(args, "yes", False))

    active_bridge = bridge or AndroidBridge()

    if action == "help":
        from lmn_tool.core.cli import print_help

        return print_help("bridge")

    if action == "status":
        st = active_bridge.get_status()
        if as_json:
            print(json.dumps(st.to_dict(), indent=2))
            return 0
        title("Lmn Android Bridge Status")
        print(f"Module    : {'enabled' if st.enabled else 'disabled'}")
        print(f"ADB       : {st.adb_path or 'not installed'}")
        conn_lbl = paint("connected", "32;1") if st.connected else paint("disconnected", "33")
        print(f"State     : {conn_lbl}")
        print(f"Approved  : {'yes' if st.approved else 'no'}")
        if st.emergency_stopped:
            print(f"Safety    : {paint('EMERGENCY STOP ACTIVE', '31;1')}")
        if st.active_serial:
            print(f"Device    : {st.active_serial} (session {st.session_id})")
        if st.devices:
            print("Detected  :")
            for dev in st.devices:
                model_str = f" ({dev.model})" if dev.model else ""
                print(f"  - {dev.serial} [{dev.state}, {dev.transport}]{model_str}")
        if st.note:
            warn(st.note)
        return 0

    if action == "actions":
        if as_json:
            payload = [
                {
                    "name": spec.name,
                    "description": spec.description,
                    "requires_device": spec.requires_device,
                    "requires_approval": spec.requires_approval,
                }
                for spec in SAFE_BRIDGE_ACTIONS.values()
            ]
            print(json.dumps({"actions": payload}, indent=2))
            return 0
        title("Android Bridge Allowlisted Actions")
        for spec in SAFE_BRIDGE_ACTIONS.values():
            print(f"  {paint(spec.name, '32;1'):<16} {spec.description}")
        return 0

    if action in {"connect", "approve"}:
        if not approve_flag:
            approve_flag = prompt_yes_no(
                "Allow Lmn Tool Android Bridge to access the connected ADB device (read-only allowlist)?",
                default=False,
            )
        target_host = target if (target and ":" in target) else None
        chosen_serial = serial or (target if (target and ":" not in target) else None)
        success, message, st = active_bridge.approve_and_connect(
            serial=chosen_serial,
            target_host=target_host,
            approved=approve_flag,
        )
        if as_json:
            print(json.dumps({"ok": success, "message": message, "status": st.to_dict()}, indent=2))
            return 0 if success else 1
        if success:
            ok(message)
            return 0
        error(message)
        return 1

    if action == "exec":
        if not target:
            error("Usage: lmn bridge exec <action_name>  (see: lmn bridge actions)")
            return 2
        res = active_bridge.execute_action(target, approved_now=approve_flag)
        if as_json:
            print(json.dumps(res.to_dict(), indent=2))
            return 0 if res.ok else 1
        if not res.ok:
            error(res.error or f"Bridge action '{target}' failed.")
            return res.exit_code or 1
        if res.output.strip():
            print(res.output.rstrip())
        else:
            ok(f"Executed '{target}' on {res.serial or 'adb'}.")
        return 0

    if action in {"stop", "emergency-stop"}:
        _, msg = active_bridge.emergency_stop()
        if as_json:
            print(json.dumps({"stopped": True, "message": msg}, indent=2))
            return 0
        ok(msg)
        return 0

    if action in {"revoke", "disconnect"}:
        _, msg = active_bridge.revoke_access()
        if as_json:
            print(json.dumps({"revoked": True, "message": msg}, indent=2))
            return 0
        ok(msg)
        return 0

    error("Unknown bridge action. Use status, connect, approve, actions, exec, revoke, stop, or help.")
    return 2
