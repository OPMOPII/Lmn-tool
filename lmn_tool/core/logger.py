"""Structured logging and security audit trail for Lmn Tool."""

from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

from lmn_tool.utils import DATA_DIR

_SECRET_RE = re.compile(
    r"(AIza[0-9A-Za-z\-_]{20,}|sk-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"
)


def _resolve_logs_dir() -> Path:
    override = os.environ.get("LMN_LOG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return DATA_DIR / "logs"


def redact_secrets(text: str) -> str:
    """Mask accidental secret tokens before persisting logs."""
    return _SECRET_RE.sub(lambda m: f"{m.group(1)[:4]}***{m.group(1)[-3:]}", text)


class _SecretRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        return True


def get_logger(name: str = "lmn_tool") -> logging.Logger:
    """Return a configured logger writing structured records to ~/.local/share/lmn-tool/logs/lmn.log."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    level_name = os.environ.get("LMN_LOG_LEVEL", "INFO").upper()
    logger.setLevel(getattr(logging, level_name, logging.INFO))
    logger.propagate = False

    logs_dir = _resolve_logs_dir()
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = logs_dir / "lmn.log"
        handler = logging.FileHandler(log_file, encoding="utf-8")
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        handler.setFormatter(formatter)
        handler.addFilter(_SecretRedactingFilter())
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())

    return logger


def audit_log(
    event: str,
    *,
    actor: str = "cli",
    status: str = "ok",
    details: Optional[dict[str, Any]] = None,
) -> Path | None:
    """Append a structured JSON-line security/platform audit event."""
    payload = {
        "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "event": event,
        "actor": actor,
        "status": status,
        "details": details or {},
    }
    serialized = redact_secrets(json.dumps(payload, default=str))
    get_logger("lmn_tool.audit").info("%s %s (%s)", event, status, serialized)

    logs_dir = _resolve_logs_dir()
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        audit_file = logs_dir / "audit.jsonl"
        with audit_file.open("a", encoding="utf-8") as fh:
            fh.write(serialized + "\n")
        return audit_file
    except OSError:
        return None


def read_audit_logs(limit: int = 50) -> list[dict[str, Any]]:
    """Return the most recent audit log records."""
    audit_file = _resolve_logs_dir() / "audit.jsonl"
    if not audit_file.is_file():
        return []
    records: list[dict[str, Any]] = []
    try:
        lines = audit_file.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in lines[-max(1, limit) :]:
            if not line.strip():
                continue
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                records.append(parsed)
    except (OSError, json.JSONDecodeError):
        return []
    return records
