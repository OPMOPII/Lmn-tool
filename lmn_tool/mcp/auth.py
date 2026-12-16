"""Bearer token authentication, permission scopes, and rate limiting for MCP."""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Optional

from lmn_tool.core.logger import audit_log
from lmn_tool.core.security import VALID_PERMISSIONS
from lmn_tool.utils import DATA_DIR

DEFAULT_TOKEN_FILE = DATA_DIR / "mcp" / "tokens.json"

ALL_MCP_SCOPES: frozenset[str] = frozenset(
    set(VALID_PERMISSIONS) | {"approve_sensitive", "admin"}
)
DEFAULT_MCP_SCOPES: tuple[str, ...] = (
    "system_info",
    "read_files",
    "git_read",
    "run_sandbox",
)


def _hash_token(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def _utc_now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _normalize_scopes(scopes: Optional[Iterable[str]]) -> tuple[str, ...]:
    if not scopes:
        return DEFAULT_MCP_SCOPES
    cleaned: list[str] = []
    for raw in scopes:
        item = str(raw).strip()
        if not item:
            continue
        if item in {"*", "all"}:
            return tuple(sorted(ALL_MCP_SCOPES))
        if item not in ALL_MCP_SCOPES:
            raise ValueError(
                f"Unknown MCP scope '{item}'. Allowed: {', '.join(sorted(ALL_MCP_SCOPES))}"
            )
        if item not in cleaned:
            cleaned.append(item)
    return tuple(cleaned) if cleaned else DEFAULT_MCP_SCOPES


@dataclass
class MCPTokenRecord:
    token_id: str
    name: str
    token_hash: str
    token_prefix: str
    scopes: tuple[str, ...]
    created_at: str
    expires_at: str = ""
    revoked: bool = False
    last_used_at: str = ""

    def is_expired(self, now: Optional[_dt.datetime] = None) -> bool:
        if not self.expires_at:
            return False
        current = now or _utc_now()
        try:
            exp = _dt.datetime.fromisoformat(self.expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=_dt.timezone.utc)
            return current >= exp
        except ValueError:
            return True

    def expanded_scopes(self) -> set[str]:
        if "admin" in self.scopes:
            return set(ALL_MCP_SCOPES)
        return set(self.scopes)

    def to_public_dict(self) -> dict[str, object]:
        return {
            "token_id": self.token_id,
            "name": self.name,
            "token_prefix": self.token_prefix,
            "scopes": list(self.scopes),
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "revoked": self.revoked,
            "expired": self.is_expired(),
            "last_used_at": self.last_used_at,
        }


class MCPAuthManager:
    """Manages hashed Bearer tokens, rotation, revocation, and constant-time checks."""

    def __init__(self, token_file: Optional[Path] = None) -> None:
        self.token_file = token_file or DEFAULT_TOKEN_FILE
        self._lock = threading.Lock()

    def _read_records(self) -> list[MCPTokenRecord]:
        if not self.token_file.is_file():
            return []
        try:
            raw = json.loads(self.token_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = raw.get("tokens") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return []
        records: list[MCPTokenRecord] = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            token_hash = str(entry.get("token_hash") or "")
            if not token_hash:
                continue
            raw_scopes = entry.get("scopes")
            scopes = tuple(str(s) for s in raw_scopes) if isinstance(raw_scopes, list) else DEFAULT_MCP_SCOPES
            records.append(
                MCPTokenRecord(
                    token_id=str(entry.get("token_id") or ""),
                    name=str(entry.get("name") or "default"),
                    token_hash=token_hash,
                    token_prefix=str(entry.get("token_prefix") or "lmn_mcp_***"),
                    scopes=scopes,
                    created_at=str(entry.get("created_at") or ""),
                    expires_at=str(entry.get("expires_at") or ""),
                    revoked=bool(entry.get("revoked", False)),
                    last_used_at=str(entry.get("last_used_at") or ""),
                )
            )
        return records

    def _write_records(self, records: list[MCPTokenRecord]) -> None:
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {"tokens": [asdict(rec) for rec in records]}
        self.token_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(self.token_file, 0o600)
        except OSError:
            pass

    def create_token(
        self,
        name: str,
        *,
        scopes: Optional[Iterable[str]] = None,
        ttl_days: Optional[int] = None,
    ) -> tuple[MCPTokenRecord, str]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Token name cannot be empty.")
        normalized_scopes = _normalize_scopes(scopes)
        plaintext = f"lmn_mcp_{secrets.token_urlsafe(32)}"
        now = _utc_now()
        expires_at = ""
        if ttl_days is not None:
            if ttl_days <= 0:
                raise ValueError("ttl_days must be a positive integer.")
            expires_at = (now + _dt.timedelta(days=int(ttl_days))).isoformat()

        record = MCPTokenRecord(
            token_id=secrets.token_hex(6),
            name=clean_name,
            token_hash=_hash_token(plaintext),
            token_prefix=plaintext[:14] + "...",
            scopes=normalized_scopes,
            created_at=now.isoformat(),
            expires_at=expires_at,
            revoked=False,
        )
        with self._lock:
            records = self._read_records()
            records.append(record)
            self._write_records(records)

        audit_log(
            "mcp_token_created",
            actor="cli",
            status="ok",
            details={"token_id": record.token_id, "name": record.name, "scopes": list(record.scopes)},
        )
        return record, plaintext

    def list_tokens(self) -> list[MCPTokenRecord]:
        with self._lock:
            return self._read_records()

    def active_token_count(self) -> int:
        now = _utc_now()
        env_present = bool(os.environ.get("LMN_MCP_TOKEN", "").strip())
        stored_active = sum(
            1 for rec in self.list_tokens() if not rec.revoked and not rec.is_expired(now)
        )
        return stored_active + (1 if env_present else 0)

    def revoke_token(self, identifier: str) -> bool:
        target = identifier.strip()
        if not target:
            return False
        changed = False
        with self._lock:
            records = self._read_records()
            for rec in records:
                if (rec.token_id == target or rec.name == target) and not rec.revoked:
                    rec.revoked = True
                    changed = True
            if changed:
                self._write_records(records)
        if changed:
            audit_log("mcp_token_revoked", actor="cli", status="ok", details={"identifier": target})
        return changed

    def rotate_token(
        self,
        identifier: str,
        *,
        ttl_days: Optional[int] = None,
    ) -> tuple[MCPTokenRecord, str]:
        target = identifier.strip()
        if not target:
            raise ValueError("Token identifier or name is required.")
        with self._lock:
            records = self._read_records()
            matched: Optional[MCPTokenRecord] = None
            for rec in records:
                if (rec.token_id == target or rec.name == target) and not rec.revoked:
                    matched = rec
                    break
            if matched is None:
                raise LookupError(f"Active token not found: '{target}'")
            matched.revoked = True
            scopes = matched.scopes
            new_name = matched.name
            self._write_records(records)

        new_rec, plaintext = self.create_token(new_name, scopes=scopes, ttl_days=ttl_days)
        audit_log(
            "mcp_token_rotated",
            actor="cli",
            status="ok",
            details={"old_token_id": matched.token_id, "new_token_id": new_rec.token_id, "name": new_name},
        )
        return new_rec, plaintext

    def verify_bearer(self, auth_header: Optional[str]) -> Optional[MCPTokenRecord]:
        if not auth_header:
            return None
        parts = auth_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            return None
        token = parts[1].strip()
        if not token:
            return None
        candidate_hash = _hash_token(token)
        now = _utc_now()

        # Optional environment token override (never hardcoded; explicit operator config)
        env_token = os.environ.get("LMN_MCP_TOKEN", "").strip()
        if env_token and hmac.compare_digest(candidate_hash, _hash_token(env_token)):
            env_scopes_raw = os.environ.get("LMN_MCP_TOKEN_SCOPES", "").strip()
            try:
                env_scopes = (
                    _normalize_scopes(s for s in env_scopes_raw.split(",") if s.strip())
                    if env_scopes_raw
                    else DEFAULT_MCP_SCOPES
                )
            except ValueError:
                env_scopes = DEFAULT_MCP_SCOPES
            return MCPTokenRecord(
                token_id="env",
                name="env:LMN_MCP_TOKEN",
                token_hash=candidate_hash,
                token_prefix="env:***",
                scopes=env_scopes,
                created_at=now.isoformat(),
            )

        matched_rec: Optional[MCPTokenRecord] = None
        with self._lock:
            records = self._read_records()
            for rec in records:
                if hmac.compare_digest(candidate_hash, rec.token_hash):
                    if rec.revoked or rec.is_expired(now):
                        return None
                    rec.last_used_at = now.isoformat()
                    matched_rec = rec
            if matched_rec is not None:
                self._write_records(records)
        return matched_rec


class SlidingWindowRateLimiter:
    """Thread-safe per-client sliding-window request rate limiter."""

    def __init__(self, max_requests_per_minute: int = 60, window_seconds: int = 60) -> None:
        self.max_requests = max(1, int(max_requests_per_minute))
        self.window_seconds = max(1, int(window_seconds))
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, client_key: str) -> tuple[bool, int, int]:
        """Return (allowed, remaining, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.get(client_key)
            if bucket is None:
                bucket = deque()
                self._buckets[client_key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                oldest = bucket[0]
                retry_after = max(1, int(self.window_seconds - (now - oldest)) + 1)
                return False, 0, retry_after
            bucket.append(now)
            remaining = max(0, self.max_requests - len(bucket))
            return True, remaining, 0
