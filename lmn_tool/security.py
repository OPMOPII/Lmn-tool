"""Local security scanner for exposed secrets, sensitive files, and common misconfigurations."""

from __future__ import annotations

import argparse
import os
import re
import stat
from pathlib import Path

from lmn_tool.utils import error, ok, paint, title, warn

IGNORE_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".dart_tool",
    ".gradle",
}

SENSITIVE_FILENAMES = {
    ".env",
    ".env.local",
    ".env.production",
    "id_rsa",
    "id_ed25519",
    "credentials.json",
    "keystore.jks",
}

SENSITIVE_EXTENSIONS = {".pem", ".key", ".p12", ".jks", ".keystore"}

SECRET_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    ("Google API Key", re.compile(r"\b(AIza[0-9A-Za-z\-_]{30,45})\b"), "HIGH"),
    ("OpenAI / Token Key", re.compile(r"\b(sk-[A-Za-z0-9]{20,})\b"), "HIGH"),
    ("GitHub PAT", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{24,})\b"), "HIGH"),
    ("AWS Access Key", re.compile(r"\b(AKIA[0-9A-Z]{16})\b"), "HIGH"),
    ("Private Key Block", re.compile(r"(-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)"), "HIGH"),
    (
        "Hardcoded Secret Assignment",
        re.compile(r"(?i)(?:api_key|secret_key|password|private_key|auth_token)\s*[:=]\s*[\"']([^\"'\s]{10,})[\"']"),
        "MEDIUM",
    ),
]

PLACEHOLDER_TOKENS = ("example", "placeholder", "your_", "changeme", "dummy", "sample", "xxxx", "<")


def _mask(secret: str) -> str:
    if len(secret) <= 8:
        return "***"
    return f"{secret[:5]}***{secret[-3:]}"


def _is_gitignored(root: Path, rel_path: str) -> bool:
    gi = root / ".gitignore"
    if not gi.is_file():
        return False
    content = gi.read_text(encoding="utf-8", errors="replace")
    name = Path(rel_path).name
    return any(
        line.strip() in {name, rel_path, f"*{Path(name).suffix}"}
        for line in content.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )


def scan_directory(root: Path) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    if not (root / ".gitignore").is_file():
        findings.append(
            {
                "severity": "LOW",
                "file": ".",
                "issue": "Missing .gitignore file (sensitive files or build outputs could be committed)",
            }
        )

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
        for fname in filenames:
            fpath = Path(dirpath) / fname
            if fpath.is_symlink():
                continue
            rel = str(fpath.relative_to(root))

            if (fname in SENSITIVE_FILENAMES or fpath.suffix.lower() in SENSITIVE_EXTENSIONS) and not _is_gitignored(root, rel):
                findings.append(
                    {
                        "severity": "MEDIUM",
                        "file": rel,
                        "issue": f"Sensitive file '{fname}' is not ignored in .gitignore",
                    }
                )

            try:
                st = fpath.stat()
                if stat.S_IMODE(st.st_mode) & 0o002:
                    findings.append(
                        {
                            "severity": "LOW",
                            "file": rel,
                            "issue": "World-writable file permissions (o+w)",
                        }
                    )
                if st.st_size > 512_000:
                    continue
                raw = fpath.read_bytes()
                if b"\x00" in raw:
                    continue
                text = raw.decode("utf-8", errors="replace")
            except OSError:
                continue

            for lineno, line in enumerate(text.splitlines(), 1):
                for label, pattern, severity in SECRET_PATTERNS:
                    m = pattern.search(line)
                    if not m:
                        continue
                    val = m.group(1)
                    if any(tok in val.lower() for tok in PLACEHOLDER_TOKENS):
                        continue
                    findings.append(
                        {
                            "severity": severity,
                            "file": f"{rel}:{lineno}",
                            "issue": f"Possible {label} ({_mask(val)})",
                        }
                    )
    return findings


def cmd_security(args: argparse.Namespace) -> int:
    action = getattr(args, "action", None) or "scan"
    if action != "scan":
        error("Usage: lmn security scan [path]")
        return 2
    target = Path(getattr(args, "path", None) or ".").expanduser().resolve()
    if not target.is_dir():
        error(f"Directory does not exist: {target}")
        return 2

    title(f"Security Scan: {target}")
    findings = scan_directory(target)
    if not findings:
        ok("No exposed secrets or obvious security issues detected.")
        return 0

    for item in findings:
        sev = item["severity"]
        color = "31;1" if sev == "HIGH" else ("33;1" if sev == "MEDIUM" else "36")
        print(f"  [{paint(sev, color)}] {item['file']} — {item['issue']}")

    high_count = sum(1 for f in findings if f["severity"] == "HIGH")
    warn(f"\nFound {len(findings)} issue(s) ({high_count} high severity).")
    return 1 if high_count > 0 else 0
