"""Typed dataclass configuration manager for Lmn Tool."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from lmn_tool.utils import CONFIG_DIR, CONFIG_FILE, DEFAULT_CONFIG, PROJECTS_DIR


@dataclass
class LmnConfig:
    """Strongly typed Lmn Tool runtime configuration."""

    projects_dir: str = str(PROJECTS_DIR)
    default_branch: str = "main"
    ai_model: str = "gemini-4-hydrogen"
    package_prefix: str = "com.lmn"
    color: bool = True
    mcp_enabled: bool = True
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8765
    sandbox_timeout: int = 10
    sandbox_allow_network: bool = False
    strict_plugin_permissions: bool = True
    allowed_dangerous_commands: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "LmnConfig":
        known_fields = {
            "projects_dir",
            "default_branch",
            "ai_model",
            "package_prefix",
            "color",
            "mcp_enabled",
            "mcp_host",
            "mcp_port",
            "sandbox_timeout",
            "sandbox_allow_network",
            "strict_plugin_permissions",
            "allowed_dangerous_commands",
        }
        extra = {k: v for k, v in raw.items() if k not in known_fields}
        allowed_raw = raw.get("allowed_dangerous_commands")
        allowed_cmds = [str(item) for item in allowed_raw] if isinstance(allowed_raw, list) else []
        return cls(
            projects_dir=str(raw.get("projects_dir", str(PROJECTS_DIR))),
            default_branch=str(raw.get("default_branch", "main")),
            ai_model=str(raw.get("ai_model", "gemini-4-hydrogen")),
            package_prefix=str(raw.get("package_prefix", "com.lmn")),
            color=bool(raw.get("color", True)),
            mcp_enabled=bool(raw.get("mcp_enabled", True)),
            mcp_host=str(raw.get("mcp_host", "127.0.0.1")),
            mcp_port=int(raw.get("mcp_port", 8765)),
            sandbox_timeout=max(1, min(120, int(raw.get("sandbox_timeout", 10)))),
            sandbox_allow_network=bool(raw.get("sandbox_allow_network", False)),
            strict_plugin_permissions=bool(raw.get("strict_plugin_permissions", True)),
            allowed_dangerous_commands=allowed_cmds,
            extra=extra,
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        extra = data.pop("extra", {})
        return {**DEFAULT_CONFIG, **extra, **data}


class ConfigManager:
    """Dependency-injectable manager for reading and updating Lmn Tool configuration."""

    def __init__(self, config_file: Path = CONFIG_FILE) -> None:
        self.config_file = config_file

    def load(self) -> LmnConfig:
        raw = dict(DEFAULT_CONFIG)
        if self.config_file.is_file():
            try:
                parsed = json.loads(self.config_file.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    raw.update(parsed)
            except (OSError, json.JSONDecodeError):
                pass
        return LmnConfig.from_dict(raw)

    def save(self, config: LmnConfig | dict[str, Any]) -> None:
        payload = config.to_dict() if isinstance(config, LmnConfig) else dict(config)
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def get(self, key: str) -> Any:
        data = self.load().to_dict()
        if key not in data:
            raise KeyError(key)
        return data[key]

    def set(self, key: str, raw_value: str) -> LmnConfig:
        data = self.load().to_dict()
        if key in {"color", "mcp_enabled", "sandbox_allow_network", "strict_plugin_permissions"}:
            data[key] = raw_value.lower() in {"1", "true", "yes", "on"}
        elif key in {"mcp_port", "sandbox_timeout"}:
            data[key] = int(raw_value)
        elif key == "allowed_dangerous_commands":
            data[key] = [p.strip() for p in raw_value.split(",") if p.strip()]
        else:
            data[key] = raw_value
        cfg = LmnConfig.from_dict(data)
        self.save(cfg)
        return cfg

    def reset(self) -> LmnConfig:
        cfg = LmnConfig.from_dict(dict(DEFAULT_CONFIG))
        self.save(cfg)
        return cfg


_ = CONFIG_DIR
