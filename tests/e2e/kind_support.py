from __future__ import annotations

import base64
import json
import os
import subprocess
import time
from typing import Any
from uuid import uuid4

from e2e_support import request, wait_until
from tracker import RunTracker

NAMESPACE = os.getenv("OMS5_E2E_KIND_NAMESPACE", "oms")
# Internal routes and /auth/verify are not exposed through Gateway. The Kind
# suite talks to services directly, so start the port-forwards from README first.
APP_URL = os.getenv("OMS5_E2E_KIND_APP_URL", "http://127.0.0.1:8005").rstrip("/")
OMS1_URL = os.getenv("OMS5_E2E_KIND_OMS1_URL", "http://127.0.0.1:8001").rstrip("/")
OMS2_URL = os.getenv("OMS5_E2E_KIND_OMS2_URL", "http://127.0.0.1:8002").rstrip("/")
DEPLOYMENT = os.getenv("OMS5_E2E_KIND_DEPLOYMENT", "oms5")
DB_DEPLOYMENT = os.getenv("OMS5_E2E_KIND_DB_DEPLOYMENT", "oms5-postgres")
KAFKA_POD = os.getenv("OMS5_E2E_KIND_KAFKA_POD", "kafka-0")
KAFKA_BOOTSTRAP = os.getenv("OMS5_E2E_KIND_KAFKA_BOOTSTRAP", "kafka:9092")
OPERATOR_USERNAME = os.getenv("OMS5_E2E_KIND_OPERATOR_USERNAME", "qa.operator.1")
OPERATOR_PASSWORD = os.getenv("OMS5_E2E_KIND_OPERATOR_PASSWORD")
SERVICE_SECRET_NAME = os.getenv("OMS5_E2E_KIND_SERVICE_SECRET_NAME", "oms1-secret")
SERVICE_SECRET_KEY = os.getenv("OMS5_E2E_KIND_SERVICE_SECRET_KEY", "OMS2_SERVICE_SECRET")
INTERNAL_SECRET_NAME = os.getenv("OMS5_E2E_KIND_INTERNAL_SECRET_NAME", "oms5-secret")
INTERNAL_SECRET_KEY = os.getenv("OMS5_E2E_KIND_INTERNAL_SECRET_KEY", "OMS5_INTERNAL_SERVICE_SECRET")


def kubectl(*args: str, stdin: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["kubectl", "-n", NAMESPACE, *args],
        check=False,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def checked_kubectl(*args: str, stdin: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    result = kubectl(*args, stdin=stdin, timeout=timeout)
    if result.returncode != 0:
        raise AssertionError(f"kubectl {' '.join(args)} failed:\n{result.stderr}")
    return result


def secret(name: str, key: str) -> str:
    result = checked_kubectl("get", "secret", name, "-o", "json")
    data = json.loads(result.stdout)["data"]
    return base64.b64decode(data[key]).decode("utf-8")


def create_oms2_performer(auth_token: str) -> int:
    """Create a real OMS2 Person and PerformerProfile for OMS5 booking-state checks."""
    suffix = uuid4().hex[:8]
    auth_headers = {"Authorization": f"Bearer {auth_token}"}
    person = request(
        "POST",
        f"{OMS2_URL}/api/v1/people",
        {
            "surname": f"KindE2E{suffix}",
            "firstname": "Performer",
            "patronymic": "",
            "gender": "U",
            "contacts": [],
        },
        headers={**auth_headers, "Idempotency-Key": str(uuid4())},
    )
    if person.status != 201:
        raise AssertionError(f"OMS2 person creation failed: {person.status} {person.text}")
    person_id = int(person.body["person_id"])
    profile = request(
        "PUT",
        f"{OMS2_URL}/api/v1/people/{person_id}/performer-profile",
        {
            "profile_status": "active",
            "engagement_type": "self_employed",
            "medical_book_status": "food",
            "change_reason": "Kind E2E setup",
        },
        headers={**auth_headers, "Idempotency-Key": str(uuid4())},
    )
    if profile.status not in (200, 201):
        raise AssertionError(f"OMS2 performer profile setup failed: {profile.status} {profile.text}")
    return person_id


def sql(query: str) -> list[str]:
    result = checked_kubectl(
        "exec", f"deploy/{DB_DEPLOYMENT}", "--",
        "psql", "-U", "oms5", "-d", "oms5", "-t", "-A", "-c", query,
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def sql_literal(value: str | int) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def in_list(values: set[str] | set[int]) -> str:
    return ", ".join(sql_literal(value) for value in sorted(values))


def cleanup(run: RunTracker) -> None:
    statements: list[str] = []
    outbox_filters: list[str] = []
    if run.person_ids:
        outbox_filters.append(f"person_id IN ({in_list(run.person_ids)})")
    if run.assignment_ids:
        outbox_filters.append(f"assignment_id IN ({in_list(run.assignment_ids)})")
    if run.shift_ids:
        outbox_filters.append(f"payload->'payload'->>'shift_id' IN ({in_list(run.shift_ids)})")
    if outbox_filters:
        statements.append(f"DELETE FROM operations_outbox WHERE {' OR '.join(outbox_filters)}")

    if run.shift_ids:
        shift_ids = in_list(run.shift_ids)
        delete_offer_views = (
            "DELETE FROM shift_offer_views WHERE offer_id IN "
            f"(SELECT id FROM shift_offers WHERE shift_id IN ({shift_ids}))"
        )
        statements.extend(
            [
                f"DELETE FROM timesheets WHERE shift_id IN ({shift_ids})",
                delete_offer_views,
                f"DELETE FROM shift_assignments WHERE shift_id IN ({shift_ids})",
                f"DELETE FROM shift_offers WHERE shift_id IN ({shift_ids})",
                f"DELETE FROM offer_campaigns WHERE shift_id IN ({shift_ids})",
                f"DELETE FROM shift_status_history WHERE shift_id IN ({shift_ids})",
                f"DELETE FROM shifts WHERE id IN ({shift_ids})",
            ]
        )
    if run.client_ids:
        statements.append(f"DELETE FROM clients WHERE id IN ({in_list(run.client_ids)})")
    if run.person_ids:
        person_ids = in_list(run.person_ids)
        statements.extend(
            [
                f"DELETE FROM person_event_inbox WHERE aggregate_id IN ({person_ids})",
                f"DELETE FROM person_consumer_state WHERE aggregate_id IN ({person_ids})",
            ]
        )
    if run.performer_ids or run.person_ids:
        filters: list[str] = []
        if run.performer_ids:
            filters.append(f"id IN ({in_list(run.performer_ids)})")
        if run.person_ids:
            filters.append(f"person_id IN ({in_list(run.person_ids)})")
        statements.append(f"DELETE FROM performers WHERE {' OR '.join(filters)}")

    if not statements:
        return
    query = "; ".join(statements) + ";"
    last_error: Exception | None = None
    for _ in range(3):
        try:
            sql(query)
            return
        except Exception as exc:  # noqa: BLE001 - retried below, then reported
            last_error = exc
            time.sleep(2)
    raise RuntimeError(f"Kind E2E cleanup did not complete: {last_error}")


def kafka(script: str, args: list[str], stdin: str | None = None, timeout: int = 90) -> subprocess.CompletedProcess:
    return kubectl("exec", "-i", KAFKA_POD, "--", f"/opt/kafka/bin/{script}", *args, stdin=stdin, timeout=timeout)


def outbox_rows(assignment_id: str) -> list[dict[str, Any]]:
    rows = sql(
        "SELECT topic, event_type, person_id, assignment_id, payload::text, published_at, attempts "
        f"FROM operations_outbox WHERE assignment_id = {sql_literal(assignment_id)} ORDER BY created_at, id"
    )
    result = []
    for line in rows:
        topic, event_type, person_id, assignment_id_value, payload_text, published_at, attempts = line.split("|")
        result.append(
            {
                "topic": topic,
                "event_type": event_type,
                "person_id": int(person_id),
                "assignment_id": assignment_id_value,
                "payload": json.loads(payload_text),
                "published_at": published_at or None,
                "attempts": int(attempts),
            }
        )
    return result


def wait_published(
    assignment_id: str,
    event_type: str,
    *,
    topic: str | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    def find() -> dict[str, Any] | None:
        rows = [
            row
            for row in outbox_rows(assignment_id)
            if row["event_type"] == event_type and (topic is None or row["topic"] == topic)
        ]
        return rows[0] if rows and rows[0]["published_at"] else None

    description = f"{event_type} publication" + (f" on {topic}" if topic else "")
    return wait_until(find, timeout=timeout, interval=1, description=description)


def count_campaign_rows(shift_id: str) -> tuple[int, int]:
    campaigns = int(sql(f"SELECT count(*) FROM offer_campaigns WHERE shift_id = {sql_literal(shift_id)}")[0])
    offers = int(sql(f"SELECT count(*) FROM shift_offers WHERE shift_id = {sql_literal(shift_id)}")[0])
    return campaigns, offers


def assignment_engagement(assignment_id: str) -> tuple[str, str]:
    row = sql(f"SELECT engagement_type, completed_at FROM shift_assignments WHERE id = {sql_literal(assignment_id)}")[0]
    engagement_type, completed_at = row.split("|")
    return engagement_type, completed_at


def kafka_offsets(topic: str) -> dict[int, int]:
    result = kafka(
        "kafka-get-offsets.sh",
        ["--bootstrap-server", KAFKA_BOOTSTRAP, "--topic", topic, "--time", "-1"],
        timeout=60,
    )
    if result.returncode != 0:
        raise AssertionError(f"kafka-get-offsets failed: {result.stderr}")
    offsets: dict[int, int] = {}
    for line in result.stdout.splitlines():
        parts = line.strip().split(":")
        if len(parts) != 3:
            continue
        _, partition, offset = parts
        try:
            offsets[int(partition)] = int(offset)
        except ValueError:
            continue
    if not offsets:
        raise AssertionError(f"No offsets returned for topic {topic}: {result.stdout!r}")
    return offsets


def _consume_partition(topic: str, partition: int, offset: int, timeout_ms: int) -> list[tuple[str | None, dict[str, Any]]]:
    result = kafka(
        "kafka-console-consumer.sh",
        [
            "--bootstrap-server", KAFKA_BOOTSTRAP,
            "--topic", topic,
            "--partition", str(partition),
            "--offset", str(offset),
            "--timeout-ms", str(timeout_ms),
            "--property", "print.key=true",
            "--property", "key.separator=|",
        ],
        timeout=timeout_ms // 1000 + 60,
    )
    if result.returncode != 0:
        raise AssertionError(f"kafka-console-consumer failed: {result.stderr}")
    messages: list[tuple[str | None, dict[str, Any]]] = []
    for line in result.stdout.splitlines():
        key, separator, value = line.strip().partition("|")
        if not separator:
            continue
        try:
            messages.append((key, json.loads(value)))
        except ValueError:
            continue
    return messages


def messages_since(topic: str, baseline: dict[int, int], timeout_ms: int = 3000) -> list[tuple[str | None, dict[str, Any]]]:
    current = kafka_offsets(topic)
    messages: list[tuple[str | None, dict[str, Any]]] = []
    for partition, start in baseline.items():
        if current.get(partition, start) <= start:
            continue
        messages.extend(_consume_partition(topic, partition, start, timeout_ms))
    return messages


def wait_messages_since(
    topic: str,
    baseline: dict[int, int],
    *,
    key: int,
    expected_types: tuple[str, ...],
    timeout: int = 60,
) -> list[dict[str, Any]]:
    def find() -> list[dict[str, Any]] | None:
        messages = [value for message_key, value in messages_since(topic, baseline) if message_key == str(key)]
        types = [message.get("event_type") for message in messages]
        if all(types.count(event_type) == 1 for event_type in expected_types):
            return messages
        return None

    return wait_until(find, timeout=timeout, interval=2, description=f"{expected_types} on {topic}")
