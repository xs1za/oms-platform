import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


class MessageDecodeError(ValueError):
    pass


class AuditValidationError(ValueError):
    pass


def decode_message(raw: bytes | None) -> dict[str, Any]:
    if raw is None:
        raise MessageDecodeError("message value is empty")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MessageDecodeError(f"message is not valid UTF-8: {exc}") from exc
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MessageDecodeError(f"message is not valid JSON: {exc.msg} at line {exc.lineno}") from exc
    if not isinstance(value, dict):
        raise MessageDecodeError("message must be a JSON object")
    return value


def event_key(event: dict[str, Any] | None, raw: bytes | None) -> bytes | None:
    if isinstance(event, dict):
        problem_event_id = event.get("problem_event_id")
        if isinstance(problem_event_id, str) and problem_event_id:
            return problem_event_id.encode("utf-8")
    if raw:
        return raw
    return None


class AuditSchema:
    def __init__(self, path: str | Path):
        schema = json.loads(Path(path).read_text(encoding="utf-8"))
        self._validator = Draft202012Validator(schema, format_checker=FormatChecker())

    def validate(self, event: dict[str, Any]) -> None:
        errors = sorted(self._validator.iter_errors(event), key=lambda error: list(error.path))
        if not errors:
            return
        first = errors[0]
        location = ".".join(str(part) for part in first.absolute_path) or "<root>"
        raise AuditValidationError(f"{location}: {first.message}")
