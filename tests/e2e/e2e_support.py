from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

DEFAULT_TIMEOUT_SECONDS = 40


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: Any
    text: str


def request(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> HttpResponse:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    merged_headers = {"Content-Type": "application/json"}
    merged_headers.update(headers or {})
    request_item = urllib.request.Request(url, data=data, method=method, headers=merged_headers)
    try:
        with urllib.request.urlopen(request_item, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return HttpResponse(response.status, _parse_json(raw), raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return HttpResponse(exc.code, _parse_json(raw), raw)


def _parse_json(raw: str) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


def wait_until(
    predicate: Callable[[], Any],
    *,
    timeout: float,
    interval: float = 1.0,
    description: str,
) -> Any:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            value = predicate()
        except Exception as exc:  # noqa: BLE001 - the last error is reported below
            last_error = exc
            value = None
        if value:
            return value
        time.sleep(interval)
    suffix = f"; last error: {last_error}" if last_error else ""
    raise AssertionError(f"Timed out waiting for {description}{suffix}")


def assert_stable(sample: Callable[[], Any], *, seconds: float, description: str) -> None:
    """Assert that a sampled value does not change for the given period."""
    baseline = sample()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(1)
        current = sample()
        assert current == baseline, f"{description} changed: {baseline!r} -> {current!r}"


def read_flag(name: str) -> bool:
    return os.getenv(name, "").lower() in {"1", "true", "yes"}


def unique_person_id() -> int:
    return int(uuid4().int % 9_000_000_000) + 10_000_000_000


def utcnow() -> datetime:
    return datetime.now(UTC)


def utc_iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
