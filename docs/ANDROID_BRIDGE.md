# Lmn Tool Android Bridge Guide

The **Android Bridge** (`lmn_tool/bridge/`) is an independent, explicit-approval module connecting Lmn Tool to a physical or ADB-over-TCP Android device via `adb` (Android Debug Bridge).

> **Honest Connection Guarantee**: Lmn Tool **never fakes or simulates** an Android phone connection. If `adb` is missing or no authorized device appears in `adb devices -l`, the bridge reports `disconnected` and refuses device actions.

## Prerequisites

- Install `adb` (`lmn install android-tools` on Termux/Linux).
- Enable **USB Debugging** (or Wireless Debugging) on the Android device and accept the RSA debugging prompt on the phone.

## CLI Commands

```bash
lmn bridge status [--json]            # Show module state, ADB path, device & approval status
lmn bridge actions                    # List all strictly allowlisted safe actions
lmn bridge connect --approve          # Connect & explicitly authorize the attached device
lmn bridge connect 192.168.1.25:5555 --approve  # Pair over ADB TCP with explicit approval
lmn bridge exec device_info           # Run an allowlisted read-only action
lmn bridge revoke                     # Revoke approval & clear active bridge session
lmn bridge stop                       # EMERGENCY STOP: revoke access & halt bridge immediately
```

## Security & Allowlist Controls

1. **Explicit User Approval**: Every session requires `--approve` (or interactive `[y/N]` confirmation) before device commands can run.
2. **Strict Action Allowlist**: Only predefined, read-only `adb` commands are permitted:
   - `adb_devices` — list connected ADB devices
   - `device_info` — read model, Android release, SDK level, and CPU ABI
   - `battery_info` — read `dumpsys battery` status
   - `storage_info` — read `/data` disk usage (`df -h /data`)
   - `packages_list` — list third-party package IDs (`pm list packages -3`)
   - `logcat_tail` — read the last 50 `logcat` lines (secrets redacted)
3. **No Arbitrary Shell**: Arbitrary `adb shell` strings are rejected.
4. **Emergency Stop (`lmn bridge stop`)**: Writes `emergency_stopped: true` in `~/.local/share/lmn-tool/bridge/state.json` (`0600`), revokes active session approval, disconnects ADB TCP targets, and blocks all future bridge calls until re-authorized with `lmn bridge connect --approve`.
5. **Audit Logging**: Connects, denials, executions, revocations, and emergency stops are recorded in `~/.local/share/lmn-tool/logs/audit.jsonl`.

## Troubleshooting

- **`adb is not installed`**: Run `lmn install android-tools` (or `pkg install android-tools` on Termux).
- **`No authorized online device ready (unauthorized)`**: Unlock your phone and tap **Allow USB debugging**.
- **`EMERGENCY STOP active`**: Clear the lock by explicitly re-approving a device with `lmn bridge connect --approve`.
- **`Permission denied / approval_required`**: Run `lmn bridge connect --approve` or pass `--approve` when explicitly confirming the action.
