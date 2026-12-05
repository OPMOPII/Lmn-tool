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
import stat
import sys
import tempfile
import urllib.request
from pathlib import Path

raw_base, install_dir_str, bin_target, local_bin_target = sys.argv[1:5]
install_dir = Path(install_dir_str)

def fetch(rel: str) -> bytes:
    req = urllib.request.Request(
        f"{raw_base}/{rel}",
        headers={"User-Agent": "lmn-installer", "Cache-Control": "no-cache"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()

manifest = json.loads(fetch("version.json").decode("utf-8"))
files = manifest.get("files") or {"lmn": manifest["sha256"]}

with tempfile.TemporaryDirectory(prefix="lmn-install-") as tmp:
    staged = {}
    for rel, expected_sha in files.items():
        data = fetch(rel)
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected_sha.lower():
            raise SystemExit(f"[ERR] SHA-256 mismatch for {rel}")
        staged[rel] = data

    for rel, data in staged.items():
        dest = install_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

entry = install_dir / "lmn"
entry.chmod(entry.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

for link_str in (bin_target, local_bin_target):
    link = Path(link_str)
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(entry)

print(f"[OK] Installed Lmn Tool v{manifest['version']} to {install_dir}")
PY

if [[ ":${PATH}:" != *":${BIN_DIR}:"* ]] && [[ ":${PATH}:" != *":${LOCAL_BIN}:"* ]]; then
  echo "[!] Add ~/bin to your PATH:"
  echo "    echo 'export PATH=\"\$HOME/bin:\$PATH\"' >> ~/.bashrc && source ~/.bashrc"
fi

echo "[OK] Run 'lmn help' or 'lmn self-test' to get started."
