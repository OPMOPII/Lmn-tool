#!/usr/bin/env bash
set -euo pipefail

REPO="${LMN_REPO:-OPMOPII/Lmn-tool}"
BRANCH="${LMN_BRANCH:-main}"
RAW_BASE="https://raw.githubusercontent.com/${REPO}/${BRANCH}"
INSTALL_DIR="${HOME}/.local/share/lmn-tool"
BIN_DIR="${HOME}/bin"
LOCAL_BIN="${HOME}/.local/bin"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERR] python3 is required. On Termux run: pkg install python git" >&2
  exit 1
fi

echo "[*] Installing Lmn Tool from ${REPO} (${BRANCH})..."
mkdir -p "${INSTALL_DIR}" "${BIN_DIR}" "${LOCAL_BIN}"

python3 - "${RAW_BASE}" "${INSTALL_DIR}" "${BIN_DIR}/lmn" "${LOCAL_BIN}/lmn" <<'PY'
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

raw_base, install_dir_str, bin_target, local_bin_target = sys.argv[1:5]
install_dir = Path(install_dir_str)
cb = int(time.time())

def fetch(rel: str) -> bytes:
    last_exc = None
    for attempt in range(3):
        req = urllib.request.Request(
            f"{raw_base}/{rel}?cb={int(time.time())}",
            headers={
                "User-Agent": "lmn-installer",
                "Cache-Control": "no-cache, no-store, max-age=0",
                "Pragma": "no-cache",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.read()
        except Exception as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    raise last_exc

manifest = json.loads(fetch("version.json").decode("utf-8"))
files = dict(manifest.get("files") or {})
if "lmn" not in files and manifest.get("sha256"):
    files["lmn"] = manifest["sha256"]

with tempfile.TemporaryDirectory(prefix="lmn-install-") as _tmp:
    staged = {}
    for rel, expected_sha in files.items():
        data = fetch(rel)
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected_sha.lower():
            raise SystemExit(f"[ERR] SHA-256 mismatch for {rel}")
        if rel == "lmn" or rel.endswith(".py"):
            compile(data.decode("utf-8"), rel, "exec")
        elif rel.endswith(".json"):
            json.loads(data.decode("utf-8"))
        staged[rel] = data

    for rel, data in staged.items():
        dest = install_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    # Remove obsolete legacy modules (e.g., old core.py / utils.py) & __pycache__
    pkg_dir = install_dir / "lmn_tool"
    if (
        pkg_dir.is_dir()
        and "lmn_tool/__init__.py" in staged
        and "lmn_tool/core/cli.py" in staged
        and "lmn_tool/commands/update/__init__.py" in staged
    ):
        for old_py in pkg_dir.rglob("*.py"):
            rel_old = str(old_py.relative_to(install_dir)).replace(os.sep, "/")
            if rel_old not in staged:
                old_py.unlink(missing_ok=True)
        for cache_dir in pkg_dir.rglob("__pycache__"):
            if cache_dir.is_dir():
                shutil.rmtree(cache_dir, ignore_errors=True)

entry = install_dir / "lmn"
entry.chmod(entry.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

targets = [Path(bin_target), Path(local_bin_target)]
prefix_env = os.environ.get("PREFIX", "").strip()
if prefix_env:
    prefix_bin = Path(prefix_env) / "bin" / "lmn"
    if prefix_bin.parent.is_dir():
        targets.append(prefix_bin)

for link in targets:
    try:
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(entry)
    except OSError:
        pass

print(f"[OK] Installed Lmn Tool v{manifest['version']} to {install_dir}")
PY

if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]] && [[ ":${PATH}:" != *":${LOCAL_BIN}:"* ]]; then
  echo "[!] Add ~/bin to your PATH:"
  echo "    echo 'export PATH=\"\$HOME/bin:\$PATH\"' >> ~/.bashrc && source ~/.bashrc"
fi

echo "[OK] Run 'lmn help' or 'lmn self-test' to get started."
