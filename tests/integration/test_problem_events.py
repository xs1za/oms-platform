import importlib
import io
import logging
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


ROOT = Path(__file__).resolve().parents[3]
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
DB_SKIP_REASON = "TEST_DATABASE_URL is not set; PostgreSQL problem event tests are skipped"


def import_service_modules(service: str, *modules: str):
    for name in list(sys.modules):
        if name == "app" or name.startswith("app."):
            del sys.modules[name]
    sys.path.insert(0, str(ROOT / service))
    try:
        return tuple(importlib.import_module(module) for module in modules)
    finally:
        sys.path.pop(0)


def import_service_module(service: str, module: str):
    return import_service_modules(service, module)[0]


def base_event(event_id: str = "event-1", **extra):
    event = {
        "event_id": event_id,
        "event_type": "operations.shift.status_changed",
        "schema_version": 1,
        "occurred_at": "2026-10-05T12:00:00Z",
        "correlation_id": "corr-1",
        "producer": "OMS5",
        "shift_id": "shift-1",
        "previous_status": "A20_SOURCING",
        "new_status": "A30_CHOICE",
        "reason": "performer_assigned",
    }
    event.update(extra)
    return event


class ProblemEventsPureLogicTest(unittest.TestCase):
    def setUp(self):
        self.problem_events, self.store_module = import_service_modules(
            "OMS3", "app.problem_events", "app.problem_event_store"
        )

    def test_comment_is_stripped_and_validated(self):
        validate = self.problem_events.validate_comment

        self.assertEqual(validate("  fixed  "), "fixed")
        self.assertEqual(validate("x" * 1000), "x" * 1000)
        for value in (None, "", "   ", "\t\n"):
            with self.assertRaises(self.problem_events.ActionRejected) as raised:
                validate(value)
            self.assertEqual(raised.exception.status_code, 422)
            self.assertEqual(raised.exception.code, "comment_required")
            self.assertEqual(raised.exception.message, "Comment is required")
        with self.assertRaises(self.problem_events.ActionRejected) as raised:
            validate("x" * 1001)
        self.assertEqual(raised.exception.code, "comment_too_long")
        self.assertEqual(raised.exception.message, "Comment must be at most 1000 characters")

    def test_action_matrix_matches_specification(self):
        matrix = {
            "pending": {"reprocess", "ignore", "manual_review", "dlq"},
            "retry_scheduled": {"ignore", "manual_review", "dlq"},
            "manual_review": {"reprocess", "ignore", "dlq"},
            "dlq": {"ignore", "manual_review"},
            "ignored": {"manual_review", "dlq"},
            "retrying": {"reprocess", "ignore", "dlq"},
            "resolved": set(),
        }
        codes = {
            "reprocess": "problem_event_not_reprocessable",
            "ignore": "problem_event_not_ignorable",
            "manual_review": "problem_event_not_reviewable",
            "dlq": "problem_event_not_dlqable",
        }
        for status, allowed in matrix.items():
            for action in codes:
                with self.subTest(status=status, action=action):
                    code = self.problem_events.action_rejection_code(status, action)
                    self.assertEqual(code, None if action in allowed else codes[action])

        # A stalled queued/processing action is treated as manual_review.
        self.assertIsNone(self.problem_events.action_rejection_code("manual_review", "reprocess"))
        self.assertEqual(
            self.problem_events.action_rejection_code("manual_review", "manual_review"),
            "problem_event_not_reviewable",
        )

    def test_rejection_messages_use_actual_status(self):
        self.assertEqual(
            self.problem_events.rejection_message("reprocess", "dlq"),
            "Problem event cannot be reprocessed from status dlq",
        )
        self.assertEqual(
            self.problem_events.rejection_message("ignore", "resolved"),
            "Problem event cannot be ignored from status resolved",
        )
        self.assertEqual(
            self.problem_events.rejection_message("manual_review", "ignored"),
            "Problem event cannot be moved to manual review from status ignored",
        )
        self.assertEqual(
            self.problem_events.rejection_message("dlq", "resolved"),
            "Problem event cannot be moved to DLQ from status resolved",
        )

    def test_cursor_roundtrip_and_invalid_values(self):
        first_failed_at = datetime(2026, 11, 10, 12, 15, 22, tzinfo=timezone.utc)
        problem_event_id = uuid4()

        encoded = self.store_module.encode_cursor(first_failed_at, problem_event_id)
        decoded_at, decoded_id = self.store_module.decode_cursor(encoded)

        self.assertEqual(decoded_at, first_failed_at)
        self.assertEqual(decoded_id, problem_event_id)
        self.assertNotIn("=", encoded)
        for invalid in ("", "not-a-cursor", "e30", "W10="):
            with self.assertRaises(self.store_module.InvalidCursor):
                self.store_module.decode_cursor(invalid)

    def test_trace_id_from_traceparent(self):
        trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
        self.assertEqual(
            self.problem_events.trace_id_from_traceparent(f"00-{trace_id}-00f067aa0ba902b7-01"),
            trace_id,
        )
        for invalid in (
            None,
            "",
            "garbage",
            f"00-{trace_id}-short-01",
            f"00-{'0' * 32}-00f067aa0ba902b7-01",
            f"00-{trace_id}-{'0' * 16}-01",
            f"00-{trace_id}-00f067aa0ba902b7-0",
        ):
            with self.subTest(traceparent=invalid):
                generated = self.problem_events.trace_id_from_traceparent(invalid)
                self.assertRegex(generated, r"^[0-9a-f]{32}$")
                self.assertNotEqual(generated, "0" * 32)


@unittest.skipUnless(TEST_DATABASE_URL, DB_SKIP_REASON)
class ProblemEventDatabaseTest(unittest.TestCase):
    service = "OMS3"

    @classmethod
    def setUpClass(cls):
        cls.problem_events, cls.store_module = import_service_modules(
            cls.service, "app.problem_events", "app.problem_event_store"
        )
        cls.settings = cls.problem_events.settings
        cls.settings.database_url = TEST_DATABASE_URL
        cls.settings.service_name = cls.service
        cls.store = cls.problem_events.problem_event_store
        cls.store.migrate()

    def setUp(self):
        with self.connection() as connection:
            connection.execute(
                """
                TRUNCATE problem_event_actions, problem_event_outbox, audit_outbox,
                         processed_shift_status_events, problem_events CASCADE
                """
            )

    def connection(self):
        return psycopg.connect(TEST_DATABASE_URL, row_factory=dict_row)

    def register(self, event, error_type="business", error_code="store_not_found", metadata=None):
        return self.problem_events.register_problem_event(
            event,
            self.problem_events.EventProcessingError(error_type, error_code, "Test error"),
            self.service,
            metadata,
        )

    def accept(self, problem_event_id, action, comment="fixed", trace_id=None):
        return self.problem_events.perform_manual_action(
            problem_event_id,
            action,
            comment,
            actor_id="operations",
            actor_name=None,
            trace_id=trace_id or "4bf92f3577b34da6a3ce929d0e0e4736",
        )

    def reject(self, problem_event_id, action, comment="fixed"):
        with self.assertRaises(self.problem_events.ActionRejected) as raised:
            self.accept(problem_event_id, action, comment)
        return raised.exception

    def update_event(self, problem_event_id, **values):
        columns = {
            "status": "status",
            "manual_action_status": "manual_action_status",
            "manual_action_result": "manual_action_result",
            "last_manual_action_at": "last_manual_action_at",
            "processing_started_at": "processing_started_at",
            "processing_lease_until": "processing_lease_until",
            "first_failed_at": "first_failed_at",
        }
        assignments = ", ".join(f"{columns[key]} = %s" for key in values)
        with self.connection() as connection:
            connection.execute(
                f"UPDATE problem_events SET {assignments} WHERE id = %s",
                [*values.values(), problem_event_id],
            )

    def scalar(self, query, parameters=()):
        with self.connection() as connection:
            return connection.execute(query, parameters).fetchone()

    def test_business_event_is_pending_without_retry(self):
        item = self.register(base_event(external_store_id="missing"))

        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["attempt_count"], 0)
        self.assertEqual(item["processing_generation"], 0)
        self.assertIsNone(item["next_retry_at"])
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_outbox")["total"], 0)

    def test_contract_event_goes_to_dlq(self):
        item = self.register(base_event(event_id="event-contract"), error_type="contract", error_code="unsupported_schema_version")

        self.assertEqual(item["status"], "dlq")
        self.assertEqual(item["error_type"], "contract")
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_outbox")["total"], 0)

    def test_technical_event_schedules_retry_outbox(self):
        item = self.register(
            base_event(event_id="event-technical", reason="force_technical_error"),
            error_type="technical",
            error_code="temporary_dependency_error",
            metadata={"source_topic": "operations.shift.status_changed", "source_partition": 0, "source_offset": 1, "kafka_key": "shift-1"},
        )

        self.assertEqual(item["status"], "retry_scheduled")
        self.assertEqual(item["attempt_count"], 1)
        self.assertEqual(item["last_retry_interval"], "5m")
        self.assertEqual(item["processing_generation"], 1)
        outbox = self.scalar("SELECT * FROM problem_event_outbox")
        self.assertEqual(outbox["routing_key"], "problem-events.retry.5m")
        self.assertEqual(outbox["body"], {"problem_event_id": item["id"], "processing_generation": 1})
        self.assertEqual(outbox["processing_generation"], 1)
        self.assertIsNone(outbox["published_at"])
        self.assertFalse(outbox["dead"])

    def test_three_retries_then_manual_review(self):
        event = base_event(event_id="event-retries", reason="force_technical_error")
        for _ in range(4):
            item = self.register(event, error_type="technical", error_code="temporary_dependency_error")

        self.assertEqual(item["attempt_count"], 4)
        self.assertEqual(item["status"], "manual_review")
        self.assertIsNone(item["next_retry_at"])
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_outbox")["total"], 3)

    def test_reprocess_writes_event_action_outbox_and_audit_atomically(self):
        item = self.register(base_event(external_store_id="missing"))
        trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"

        summary = self.accept(item["id"], "reprocess", comment="  Fixed cause  ", trace_id=trace_id)

        self.assertEqual(summary["status"], "retry_scheduled")
        self.assertEqual(summary["manual_action_status"], "queued")
        self.assertEqual(summary["manual_action_result"], None)
        self.assertEqual(summary["last_manual_action"], "reprocess")
        self.assertEqual(summary["last_manual_action_by"], "operations")
        self.assertEqual(summary["last_manual_comment"], "Fixed cause")
        self.assertEqual(summary["attempt_count"], 0)
        self.assertIsNone(summary["next_retry_at"])
        self.assertIsNone(summary["last_retry_interval"])
        self.assertEqual(summary["processing_generation"], 1)
        self.assertGreater(summary["version"], item["version"])

        action = self.scalar("SELECT * FROM problem_event_actions")
        self.assertEqual(action["action"], "reprocess")
        self.assertEqual(action["actor_id"], "operations")
        self.assertIsNone(action["actor_name"])
        self.assertEqual(action["trace_id"], trace_id)
        self.assertEqual(action["comment"], "Fixed cause")
        self.assertEqual(action["from_status"], "pending")
        self.assertEqual(action["to_status"], "retry_scheduled")
        self.assertEqual(action["status"], "queued")
        self.assertIsNone(action["result"])
        self.assertEqual(action["processing_generation"], 1)

        outbox = self.scalar("SELECT * FROM problem_event_outbox")
        self.assertEqual(outbox["routing_key"], "problem-events.reprocess.manual")
        self.assertEqual(outbox["body"], {"problem_event_id": item["id"], "processing_generation": 1})
        self.assertEqual(outbox["processing_generation"], 1)

        audit = self.scalar("SELECT * FROM audit_outbox")
        payload = audit["payload"]
        self.assertEqual(audit["service"], self.service)
        self.assertEqual(audit["event_type"], "problem_event_action")
        self.assertEqual(audit["topic"], "oms.audit.v1")
        self.assertEqual(audit["message_key"], item["id"])
        self.assertEqual(payload["audit_id"], str(audit["audit_id"]))
        self.assertEqual(payload["problem_event_id"], item["id"])
        self.assertEqual(payload["correlation_id"], "corr-1")
        self.assertEqual(payload["trace_id"], trace_id)
        self.assertEqual(payload["action_id"], str(action["id"]))
        self.assertEqual(payload["action"], "reprocess")
        self.assertEqual(payload["action_status"], "queued")
        self.assertEqual(payload["from_status"], "pending")
        self.assertEqual(payload["to_status"], "retry_scheduled")
        self.assertIsNone(payload["result"])
        self.assertEqual(payload["processing_generation"], 1)
        self.assertNotIn("comment", payload)
        self.assertNotIn("payload", payload)
        self.assertRegex(payload["trace_id"], r"^[0-9a-f]{32}$")

    def test_second_reprocess_is_rejected_and_queues_one_message(self):
        item = self.register(base_event(external_store_id="missing"))
        self.accept(item["id"], "reprocess")

        rejected = self.reject(item["id"], "reprocess")

        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(rejected.code, "manual_action_in_progress")
        self.assertEqual(rejected.message, "Manual action is already in progress")
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_actions")["total"], 1)
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_outbox")["total"], 1)
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM audit_outbox")["total"], 1)

    def test_blank_comment_does_not_mutate_event(self):
        item = self.register(base_event(external_store_id="missing"))

        rejected = self.reject(item["id"], "reprocess", comment="   ")

        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(rejected.code, "comment_required")
        stored = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(stored["status"], "pending")
        self.assertEqual(stored["version"], item["version"])
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_actions")["total"], 0)
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_outbox")["total"], 0)
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM audit_outbox")["total"], 0)

    def test_comment_length_boundary(self):
        item = self.register(base_event(external_store_id="missing"))

        rejected = self.reject(item["id"], "ignore", comment="x" * 1001)
        self.assertEqual(rejected.code, "comment_too_long")
        summary = self.accept(item["id"], "ignore", comment="  " + "x" * 1000 + "  ")
        self.assertEqual(summary["status"], "ignored")
        stored = self.scalar("SELECT last_manual_comment FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(stored["last_manual_comment"], "x" * 1000)

    def test_status_action_matrix(self):
        scenarios = [
            ("dlq", "reprocess", "problem_event_not_reprocessable"),
            ("retry_scheduled", "reprocess", "problem_event_not_reprocessable"),
            ("ignored", "reprocess", "problem_event_not_reprocessable"),
            ("resolved", "reprocess", "problem_event_not_reprocessable"),
            ("ignored", "ignore", "problem_event_not_ignorable"),
            ("resolved", "ignore", "problem_event_not_ignorable"),
            ("manual_review", "manual_review", "problem_event_not_reviewable"),
            ("resolved", "manual_review", "problem_event_not_reviewable"),
            ("dlq", "dlq", "problem_event_not_dlqable"),
            ("resolved", "dlq", "problem_event_not_dlqable"),
        ]
        for index, (status, action, code) in enumerate(scenarios):
            with self.subTest(status=status, action=action):
                item = self.register(base_event(event_id=f"matrix-{index}", external_store_id="missing"))
                self.update_event(item["id"], status=status, manual_action_status=None, processing_started_at=None, processing_lease_until=None)
                rejected = self.reject(item["id"], action)
                self.assertEqual(rejected.status_code, 409)
                self.assertEqual(rejected.code, code)
                self.assertIn(f"from status {status}", rejected.message)

    def test_allowed_transitions(self):
        transitions = [
            ("pending", "manual_review", "manual_review"),
            ("dlq", "ignore", "ignored"),
            ("ignored", "manual_review", "manual_review"),
            ("manual_review", "dlq", "dlq"),
            ("manual_review", "reprocess", "retry_scheduled"),
        ]
        for index, (status, action, target) in enumerate(transitions):
            with self.subTest(status=status, action=action):
                item = self.register(base_event(event_id=f"transition-{index}", external_store_id="missing"))
                self.update_event(item["id"], status=status, manual_action_status=None, processing_started_at=None, processing_lease_until=None)
                summary = self.accept(item["id"], action)
                self.assertEqual(summary["status"], target)
                self.assertEqual(summary["manual_action_status"], "finished" if action != "reprocess" else "queued")
                self.assertEqual(summary["manual_action_result"], "applied" if action != "reprocess" else None)

    def test_stalled_action_is_superseded(self):
        item = self.register(base_event(external_store_id="missing"))
        self.accept(item["id"], "reprocess")
        self.update_event(
            item["id"],
            last_manual_action_at=datetime.now(timezone.utc) - timedelta(seconds=10),
            processing_started_at=None,
        )
        self.settings.problem_events_manual_action_stale_seconds = 1
        try:
            summary = self.accept(item["id"], "ignore")
        finally:
            self.settings.problem_events_manual_action_stale_seconds = 600

        self.assertEqual(summary["status"], "ignored")
        self.assertFalse(summary["manual_action_stalled"])
        previous = self.scalar(
            "SELECT status, result FROM problem_event_actions WHERE action = 'reprocess'"
        )
        self.assertEqual(previous["status"], "failed")
        self.assertEqual(previous["result"], "superseded")
        old_outbox = self.scalar("SELECT dead FROM problem_event_outbox WHERE routing_key = 'problem-events.reprocess.manual'")
        self.assertTrue(old_outbox["dead"])

    def test_active_lease_blocks_all_actions(self):
        item = self.register(base_event(external_store_id="missing"))
        self.update_event(
            item["id"],
            status="retrying",
            manual_action_status=None,
            processing_lease_until=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        for action in ("reprocess", "ignore", "manual_review", "dlq"):
            with self.subTest(action=action):
                rejected = self.reject(item["id"], action)
                self.assertEqual(rejected.code, "manual_action_in_progress")

    def test_stale_retrying_allows_reprocess(self):
        item = self.register(base_event(external_store_id="missing"))
        self.update_event(
            item["id"],
            status="retrying",
            manual_action_status="queued",
            last_manual_action_at=datetime.now(timezone.utc) - timedelta(seconds=10),
            processing_started_at=None,
            processing_lease_until=None,
        )
        self.settings.problem_events_manual_action_stale_seconds = 1
        try:
            summary = self.accept(item["id"], "reprocess")
        finally:
            self.settings.problem_events_manual_action_stale_seconds = 600
        self.assertEqual(summary["status"], "retry_scheduled")

    def test_reprocess_resets_attempts_and_retry_fields(self):
        item = self.register(
            base_event(event_id="event-reset", reason="force_technical_error"),
            error_type="technical",
            error_code="temporary_dependency_error",
        )
        self.assertEqual(item["attempt_count"], 1)
        self.assertIsNotNone(item["next_retry_at"])
        # Reprocess is intentionally forbidden from retry_scheduled; use a state
        # that reached manual review after the retry budget was exhausted.
        self.update_event(item["id"], status="manual_review")

        summary = self.accept(item["id"], "reprocess")

        self.assertEqual(summary["attempt_count"], 0)
        self.assertIsNone(summary["next_retry_at"])
        self.assertIsNone(summary["last_retry_interval"])
        self.assertEqual(summary["status"], "retry_scheduled")

    def test_list_returns_summaries_without_payload_and_paginates_stably(self):
        created = []
        for index in range(4):
            item = self.register(base_event(event_id=f"list-{index}", external_store_id="missing"))
            created.append(item)
        base_time = datetime(2026, 11, 10, 12, 0, tzinfo=timezone.utc)
        with self.connection() as connection:
            for index, item in enumerate(created):
                connection.execute(
                    "UPDATE problem_events SET first_failed_at = %s WHERE id = %s",
                    (base_time + timedelta(minutes=index), item["id"]),
                )

        first_page, cursor = self.problem_events.list_problem_events(limit=2)
        self.assertEqual(len(first_page), 2)
        self.assertIsNotNone(cursor)
        self.assertEqual([item["event_id"] for item in first_page], ["list-3", "list-2"])
        for item in first_page:
            self.assertNotIn("payload", item)
            self.assertNotIn("manual_actions", item)

        # A newer event inserted between page requests must not shift the cursor.
        newer = self.register(base_event(event_id="list-new", external_store_id="missing"))
        with self.connection() as connection:
            connection.execute(
                "UPDATE problem_events SET first_failed_at = %s WHERE id = %s",
                (base_time + timedelta(minutes=10), newer["id"]),
            )

        second_page, next_cursor = self.problem_events.list_problem_events(limit=2, cursor=cursor)
        self.assertEqual([item["event_id"] for item in second_page], ["list-1", "list-0"])
        self.assertIsNone(next_cursor)

    def test_list_filters_and_updated_since(self):
        business = self.register(base_event(event_id="filter-business", external_store_id="missing"))
        self.register(base_event(event_id="filter-contract", schema_version=2), error_type="contract", error_code="unsupported_schema_version")

        by_status, _ = self.problem_events.list_problem_events(status="pending")
        self.assertEqual([item["event_id"] for item in by_status], ["filter-business"])
        by_error, _ = self.problem_events.list_problem_events(error_code="unsupported_schema_version")
        self.assertEqual([item["event_id"] for item in by_error], ["filter-contract"])
        by_shift, _ = self.problem_events.list_problem_events(shift_id="shift-1")
        self.assertEqual(len(by_shift), 2)
        since = datetime.now(timezone.utc) + timedelta(seconds=5)
        empty, _ = self.problem_events.list_problem_events(updated_since=since)
        self.assertEqual(empty, [])
        by_updated, _ = self.problem_events.list_problem_events(updated_since=datetime.now(timezone.utc) - timedelta(minutes=5))
        self.assertGreaterEqual(len(by_updated), 2)
        self.assertIn(business["id"], {item["id"] for item in by_updated})

    def test_invalid_cursor_is_reported(self):
        with self.assertRaises(self.store_module.InvalidCursor) as raised:
            self.problem_events.list_problem_events(cursor="broken-cursor")
        self.assertEqual(str(raised.exception), "Cursor is invalid")

    def test_card_contains_payload_and_last_twenty_actions(self):
        item = self.register(
            base_event(event_id="card-event", external_store_id="missing"),
            metadata={"source_topic": "operations.shift.status_changed", "source_partition": 2, "source_offset": 42, "kafka_key": "shift-1"},
        )
        self.accept(item["id"], "ignore", comment="first")
        with self.connection() as connection:
            now = datetime.now(timezone.utc)
            for index in range(25):
                connection.execute(
                    """
                    INSERT INTO problem_event_actions (
                        id, problem_event_id, action, actor_id, actor_name, trace_id, comment,
                        from_status, to_status, requested_at, processing_generation, status,
                        result, processing_started_at, finished_at, worker_id
                    ) VALUES (%s, %s, 'ignore', 'operations', NULL, %s, %s, 'pending', 'ignored',
                              %s, %s, 'finished', 'applied', NULL, %s, NULL)
                    """,
                    (
                        uuid4(),
                        item["id"],
                        "0" * 31 + "1",
                        f"comment-{index}",
                        now + timedelta(seconds=index + 1),
                        100 + index,
                        now + timedelta(seconds=index + 1),
                    ),
                )

        card = self.problem_events.get_problem_event(item["id"])

        self.assertEqual(card["id"], item["id"])
        self.assertEqual(card["payload"]["event_id"], "card-event")
        self.assertEqual(card["source_offset"], 42)
        self.assertEqual(len(card["manual_actions"]), 20)
        requested = [action["requested_at"] for action in card["manual_actions"]]
        self.assertEqual(requested, sorted(requested, reverse=True))
        self.assertEqual(card["manual_actions"][0]["comment"], "comment-24")

    def test_event_without_correlation_id_writes_null_correlation(self):
        event = base_event(event_id="no-correlation", external_store_id="missing")
        event.pop("correlation_id")
        item = self.register(event)
        self.accept(item["id"], "ignore")
        audit = self.scalar("SELECT payload FROM audit_outbox")
        self.assertIsNone(audit["payload"]["correlation_id"])

    def test_trace_id_is_generated_when_traceparent_is_invalid(self):
        item = self.register(base_event(event_id="generated-trace", external_store_id="missing"))
        trace_id = self.problem_events.trace_id_from_traceparent("invalid")
        self.accept(item["id"], "ignore", trace_id=trace_id)
        action = self.scalar("SELECT trace_id FROM problem_event_actions")
        audit = self.scalar("SELECT payload FROM audit_outbox")
        self.assertEqual(action["trace_id"], trace_id)
        self.assertEqual(audit["payload"]["trace_id"], trace_id)

    def test_shift_status_deduplication_is_persistent(self):
        event_id = "dedup-event"
        self.assertFalse(self.problem_events.shift_event_processed(event_id))
        self.problem_events.mark_shift_event_processed(event_id, "shift-1")
        self.assertTrue(self.problem_events.shift_event_processed(event_id))
        self.problem_events.mark_shift_event_processed(event_id, "shift-1")
        total = self.scalar(
            "SELECT count(*) AS total FROM processed_shift_status_events WHERE event_id = %s",
            (event_id,),
        )["total"]
        self.assertEqual(total, 1)

    def test_concurrent_requests_produce_one_accept_and_one_conflict(self):
        item = self.register(base_event(event_id="concurrent", external_store_id="missing"))
        from concurrent.futures import ThreadPoolExecutor

        def run():
            try:
                self.accept(item["id"], "reprocess")
                return "accepted"
            except self.problem_events.ActionRejected as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: run(), range(2)))

        self.assertEqual(sorted(results), ["accepted", "manual_action_in_progress"])
        self.assertEqual(self.scalar("SELECT count(*) AS total FROM problem_event_outbox")["total"], 1)


@unittest.skipUnless(TEST_DATABASE_URL, DB_SKIP_REASON)
class ConcurrentRegistrationTest(ProblemEventDatabaseTest):
    def test_two_registrations_create_one_row(self):
        event = base_event(event_id="duplicate-registration", external_store_id="missing")
        self.register(event)
        self.register(event)
        total = self.scalar("SELECT count(*) AS total FROM problem_events WHERE event_id = %s", (event["event_id"],))["total"]
        self.assertEqual(total, 1)


@unittest.skipUnless(TEST_DATABASE_URL, DB_SKIP_REASON)
class Oms3Oms4ParityTest(unittest.TestCase):
    def setUp(self):
        with psycopg.connect(TEST_DATABASE_URL) as connection:
            connection.execute(
                """
                TRUNCATE problem_event_actions, problem_event_outbox, audit_outbox,
                         processed_shift_status_events, problem_events CASCADE
                """
            )

    def run_scenario(self, service: str):
        problem_events = import_service_module(service, "app.problem_events")
        problem_events.settings.database_url = TEST_DATABASE_URL
        problem_events.settings.service_name = service
        problem_events.problem_event_store.migrate()
        item = problem_events.register_problem_event(
            base_event(event_id=f"parity-{service}", external_store_id="missing"),
            problem_events.EventProcessingError("business", "store_not_found", "Store is not registered in platform"),
            service,
        )
        summary = problem_events.perform_manual_action(
            item["id"],
            "reprocess",
            "  parity  ",
            actor_id="operations",
            actor_name=None,
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        )
        try:
            problem_events.perform_manual_action(
                item["id"],
                "reprocess",
                "again",
                actor_id="operations",
                actor_name=None,
                trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
            )
        except problem_events.ActionRejected as exc:
            rejected = (exc.status_code, exc.code, exc.message)
        else:
            rejected = None

        with psycopg.connect(TEST_DATABASE_URL, row_factory=dict_row) as connection:
            audit = connection.execute(
                "SELECT payload FROM audit_outbox WHERE message_key = %s",
                (item["id"],),
            ).fetchone()["payload"]
        return item, summary, rejected, audit

    def test_oms3_and_oms4_return_same_fields_codes_and_texts(self):
        oms3_item, oms3_summary, oms3_rejected, oms3_audit = self.run_scenario("OMS3")
        oms4_item, oms4_summary, oms4_rejected, oms4_audit = self.run_scenario("OMS4")

        self.assertEqual(set(oms3_item), set(oms4_item))
        self.assertEqual(set(oms3_summary), set(oms4_summary))
        for key in oms3_summary:
            if key in {"id", "event_id", "consumer_service", "updated_at", "last_manual_action_at", "first_failed_at", "last_failed_at"}:
                continue
            self.assertEqual(oms3_summary[key], oms4_summary[key], key)
        self.assertEqual(oms3_rejected, oms4_rejected)
        self.assertEqual({key for key in oms3_audit if key != "audit_id"}, {key for key in oms4_audit if key != "audit_id"})
        self.assertEqual(oms3_audit["service"], "OMS3")
        self.assertEqual(oms4_audit["service"], "OMS4")
        self.assertEqual(oms3_audit["action"], oms4_audit["action"])
        self.assertEqual(oms3_audit["action_status"], oms4_audit["action_status"])
        self.assertEqual(oms3_audit["to_status"], oms4_audit["to_status"])
        self.assertEqual(oms3_audit["trace_id"], oms4_audit["trace_id"])


class Oms3LoggingConfigTest(unittest.TestCase):
    def test_configure_logging_is_idempotent_and_formats_extra_fields(self):
        logging_config = import_service_module("OMS3", "app.logging_config")
        root_logger = logging.getLogger()
        original_handlers = list(root_logger.handlers)
        try:
            root_logger.handlers = []
            logging_config.configure_logging()
            logging_config.configure_logging()
            import_service_module("OMS3", "app.main")
            import_service_module("OMS3", "app.main")
            oms_handlers = [handler for handler in root_logger.handlers if getattr(handler, "_oms3_configured", False)]
            self.assertEqual(len(oms_handlers), 1)

            stream = io.StringIO()
            oms_handlers[0].stream = stream
            logger = logging.getLogger("app.test")
            logger.info(
                "Accepted manual problem event action",
                extra={
                    "event_id": "event-1",
                    "shift_id": "shift-1",
                    "problem_event_id": "problem-1",
                    "action": "reprocess",
                    "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
                    "comment_length": 7,
                    "processing_generation": 2,
                },
            )

            output = stream.getvalue()
            self.assertIn("Accepted manual problem event action", output)
            self.assertIn("action=reprocess", output)
            self.assertIn("trace_id=4bf92f3577b34da6a3ce929d0e0e4736", output)
            self.assertIn("comment_length=7", output)
        finally:
            root_logger.handlers = original_handlers


class Oms4LoggingConfigTest(unittest.TestCase):
    def test_oms4_configure_logging_is_idempotent_and_formats_extra_fields(self):
        logging_config = import_service_module("OMS4", "app.logging_config")
        root_logger = logging.getLogger()
        original_handlers = list(root_logger.handlers)
        try:
            root_logger.handlers = []
            logging_config.configure_logging()
            logging_config.configure_logging()
            import_service_module("OMS4", "app.main")
            import_service_module("OMS4", "app.main")
            oms_handlers = [handler for handler in root_logger.handlers if getattr(handler, "_oms4_configured", False)]
            self.assertEqual(len(oms_handlers), 1)

            stream = io.StringIO()
            oms_handlers[0].stream = stream
            logger = logging.getLogger("app.test")
            logger.info(
                "Processed shift status notification decision",
                extra={
                    "event_id": "event-1",
                    "shift_id": "shift-1",
                    "notification_required": True,
                    "action": "ignore",
                    "result": "applied",
                },
            )

            output = stream.getvalue()
            self.assertIn("Processed shift status notification decision", output)
            self.assertIn("notification_required=True", output)
            self.assertIn("action=ignore", output)
        finally:
            root_logger.handlers = original_handlers


if __name__ == "__main__":
    unittest.main()
