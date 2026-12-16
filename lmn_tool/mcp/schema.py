"""MCP tool dataclass and strict JSON Schema validation helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class MCPTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]
    required_permissions: tuple[str, ...] = field(default_factory=tuple)
    output_schema: Optional[dict[str, Any]] = None
    sensitive: bool = False
    source: str = "builtin"

    def to_mcp_schema(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }
        if self.output_schema:
            payload["outputSchema"] = self.output_schema
        return payload


def _matches_type(value: Any, expected_type: str) -> bool:
    if expected_type == "object":
        return isinstance(value, dict)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "null":
        return value is None
    return True


def validate_against_schema(
    schema: Optional[dict[str, Any]],
    value: Any,
    *,
    path: str = "arguments",
) -> Optional[str]:
    """Validate JSON-like values against an MCP JSON Schema subset."""
    if not schema:
        return None

    expected_type = schema.get("type")
    if isinstance(expected_type, str) and not _matches_type(value, expected_type):
        return f"Invalid {path}: expected {expected_type}, got {type(value).__name__}."

    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and value not in enum_values:
        return f"Invalid {path}: value must be one of {enum_values}."

    if isinstance(value, str):
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if isinstance(min_len, int) and len(value) < min_len:
            return f"Invalid {path}: string shorter than minLength {min_len}."
        if isinstance(max_len, int) and len(value) > max_len:
            return f"Invalid {path}: string exceeds maxLength {max_len}."

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            return f"Invalid {path}: value {value} is below minimum {minimum}."
        if isinstance(maximum, (int, float)) and value > maximum:
            return f"Invalid {path}: value {value} exceeds maximum {maximum}."

    if isinstance(value, list):
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                err = validate_against_schema(item_schema, item, path=f"{path}[{idx}]")
                if err:
                    return err

    if isinstance(value, dict):
        required = schema.get("required")
        if isinstance(required, list):
            for req_key in required:
                if req_key not in value or value[req_key] is None:
                    return f"Missing required parameter '{req_key}' in {path}."

        properties = schema.get("properties")
        prop_map = properties if isinstance(properties, dict) else {}

        if schema.get("additionalProperties") is False:
            unknown = [k for k in value if k not in prop_map]
            if unknown:
                return f"Unknown parameter(s) in {path}: {', '.join(sorted(unknown))}."

        for key, prop_val in value.items():
            prop_schema = prop_map.get(key)
            if isinstance(prop_schema, dict):
                err = validate_against_schema(prop_schema, prop_val, path=f"{path}.{key}")
                if err:
                    return err

    return None
