import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from opensearchpy import OpenSearch

from settings import Settings

logger = logging.getLogger(__name__)


class OpenSearchWriteError(RuntimeError):
    def __init__(self, message: str, *, failed_documents: int = 0):
        super().__init__(message)
        self.failed_documents = failed_documents


def index_name_for(prefix: str, occurred_at: str) -> str:
    value = occurred_at.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return f"{prefix}-{parsed.astimezone(timezone.utc).strftime('%Y.%m.%d')}"


def deduplicate(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for event in events:
        audit_id = str(event["audit_id"])
        if audit_id in seen:
            continue
        seen.add(audit_id)
        result.append(event)
    return result


def bulk_body(prefix: str, events: Iterable[dict[str, Any]]) -> str:
    lines: list[str] = []
    for event in deduplicate(events):
        action = {
            "index": {
                "_index": index_name_for(prefix, str(event["occurred_at"])),
                "_id": str(event["audit_id"]),
            }
        }
        lines.append(json.dumps(action, separators=(",", ":"), ensure_ascii=False))
        lines.append(json.dumps(event, separators=(",", ":"), ensure_ascii=False))
    return "\n".join(lines) + "\n"


def failed_events(
    response: dict[str, Any],
    events_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    items = response.get("items")
    if not isinstance(items, list) or len(items) != len(events_by_id):
        raise OpenSearchWriteError("bulk response item count does not match the request")
    failed: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not item:
            raise OpenSearchWriteError("bulk response contains an invalid item")
        operation = next(iter(item.values()))
        if not isinstance(operation, dict):
            raise OpenSearchWriteError("bulk response contains an invalid operation")
        status = int(operation.get("status", 0))
        if 200 <= status < 300:
            continue
        audit_id = str(operation.get("_id", ""))
        event = events_by_id.get(audit_id)
        if event is None:
            raise OpenSearchWriteError(f"bulk response references unknown document {audit_id!r}")
        failed.append(event)
    return failed


class OpenSearchWriter:
    def __init__(
        self,
        settings: Settings,
        *,
        client: OpenSearch | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._prefix = settings.opensearch_index_prefix
        self._timeout = settings.opensearch_timeout_seconds
        self._delays = settings.open_search_retry_delays
        self._sleep = sleep
        self._client = client or self._build_client(settings)

    @staticmethod
    def _build_client(settings: Settings) -> OpenSearch:
        kwargs: dict[str, Any] = {
            "hosts": [settings.opensearch_url],
            "timeout": settings.opensearch_timeout_seconds,
            "max_retries": settings.opensearch_max_retries,
            "retry_on_timeout": True,
            "retry_on_status": (429, 502, 503, 504),
            "http_compress": True,
        }
        if settings.opensearch_username:
            kwargs["http_auth"] = (
                settings.opensearch_username,
                settings.opensearch_password or "",
            )
        return OpenSearch(**kwargs)

    def close(self) -> None:
        self._client.close()

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except Exception:  # noqa: BLE001 - health check must not raise.
            return False

    def index(self, events: Iterable[dict[str, Any]]) -> int:
        pending = deduplicate(events)
        total = len(pending)
        attempt = 0
        last_error: Exception | None = None
        while pending:
            body = bulk_body(self._prefix, pending)
            try:
                response = self._client.bulk(
                    body=body,
                    refresh=False,
                    request_timeout=self._timeout,
                )
            except Exception as exc:  # noqa: BLE001 - every transport error is retried.
                last_error = exc
                response = None
            else:
                if not isinstance(response, dict):
                    raise OpenSearchWriteError("bulk response is not a JSON object")
                items = response.get("items")
                if not isinstance(items, list) or len(items) != len(pending):
                    raise OpenSearchWriteError(
                        "bulk response item count does not match the request"
                    )
                if not response.get("errors"):
                    return total
                events_by_id = {str(event["audit_id"]): event for event in pending}
                pending = failed_events(response, events_by_id)
                if not pending:
                    return total
                last_error = OpenSearchWriteError(
                    f"{len(pending)} documents were rejected by OpenSearch"
                )
                logger.warning(
                    "OpenSearch bulk rejected %s documents (attempt %s)",
                    len(pending),
                    attempt + 1,
                )
            if attempt >= len(self._delays):
                break
            delay = self._delays[attempt]
            attempt += 1
            logger.warning(
                "OpenSearch bulk attempt %s failed: %s; retrying in %ss",
                attempt,
                last_error,
                delay,
            )
            self._sleep(delay)
        raise OpenSearchWriteError(
            f"OpenSearch indexing failed after {attempt + 1} attempts: {last_error}",
            failed_documents=len(pending),
        )
