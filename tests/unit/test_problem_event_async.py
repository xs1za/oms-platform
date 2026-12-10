import importlib
import os
import sys
import threading
import unittest
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]


def import_service_modules(service: str, *modules: str):
    for name in list(sys.modules):
        if name == "app" or name.startswith("app."):
            del sys.modules[name]
    sys.path.insert(0, str(ROOT / service))
    try:
        return tuple(importlib.import_module(module) for module in modules)
    finally:
        sys.path.pop(0)


class BackoffAndOutcomeTest(unittest.TestCase):
    def setUp(self):
        self.problem_events = import_service_modules("OMS3", "app.problem_events")[0]

    def test_outbox_backoff_is_exponential_capped_and_jittered(self):
        backoff = self.problem_events.outbox_backoff_seconds

        self.assertEqual(backoff(0, 300, random_value=0), 5.0)
        self.assertEqual(backoff(1, 300, random_value=0), 10.0)
        self.assertEqual(backoff(2, 300, random_value=0), 20.0)
        self.assertEqual(backoff(10, 300, random_value=0), 300.0)
        self.assertEqual(backoff(0, 300, random_value=1), 6.0)
        self.assertEqual(backoff(10, 300, random_value=1), 360.0)
        for attempts in (0, 1, 2, 5):
            self.assertLessEqual(
                backoff(attempts, 300, random_value=0.5),
                backoff(attempts, 300, random_value=0) * 1.2 + 0.001,
            )

    def test_retry_plan_uses_5m_15m_1h_then_stops(self):
        labels = [self.problem_events.retry_plan(attempt)[0] for attempt in (1, 2, 3)]
        self.assertEqual(labels, ["5m", "15m", "1h"])
        self.assertIsNone(self.problem_events.retry_plan(4))
        self.assertIsNone(self.problem_events.retry_plan(0))

    def test_processing_outcome_matrix(self):
        classify = self.problem_events.classify_processing_outcome

        self.assertEqual(classify(None, 0, 3)["to_status"], "resolved")
        self.assertEqual(classify(None, 0, 3)["result"], "resolved")

        first = classify("technical", 0, 3)
        self.assertEqual((first["to_status"], first["attempt_count"]), ("retry_scheduled", 1))
        self.assertEqual(first["last_retry_interval"], "5m")

        third = classify("technical", 2, 3)
        self.assertEqual((third["to_status"], third["attempt_count"]), ("retry_scheduled", 3))
        self.assertEqual(third["last_retry_interval"], "1h")

        exhausted = classify("technical", 3, 3)
        self.assertEqual((exhausted["to_status"], exhausted["attempt_count"]), ("manual_review", 4))
        self.assertIsNone(exhausted["retry_routing_key"])

        self.assertEqual(classify("business", 0, 3)["to_status"], "pending")
        self.assertEqual(classify("contract", 0, 3)["to_status"], "dlq")
        self.assertNotEqual(classify("contract", 0, 3)["to_status"], "retry_scheduled")

    def test_relay_selects_exchange_from_routing_key(self):
        relay = import_service_modules("OMS3", "app.problem_event_relay")[0]
        self.assertEqual(
            relay.exchange_for_routing_key("problem-events.retry.15m"),
            self.problem_events.settings.problem_events_retry_exchange,
        )
        self.assertEqual(
            relay.exchange_for_routing_key("problem-events.reprocess.manual"),
            self.problem_events.settings.problem_events_reprocess_exchange,
        )


class ImportTransformationTest(unittest.TestCase):
    def setUp(self):
        self.problem_events, self.importer = import_service_modules(
            "OMS3", "app.problem_events", "app.problem_event_import"
        )

    def record(self, **extra):
        record = {
            "id": "11111111-1111-4111-8111-111111111111",
            "event_id": "event-import-1",
            "event_type": "operations.shift.status_changed",
            "schema_version": 1,
            "correlation_id": "corr-1",
            "producer": "OMS5",
            "source_topic": "operations.shift.status_changed",
            "source_partition": 0,
            "source_offset": 10,
            "kafka_key": "shift-1",
            "shift_id": "shift-1",
            "payload": {"event_id": "event-import-1"},
            "error_type": "technical",
            "error_code": "temporary_dependency_error",
            "error_message": "Temporary dependency error",
            "status": "retry_scheduled",
            "attempt_count": 2,
            "max_attempts": 3,
            "first_failed_at": "2026-11-01T10:00:00Z",
            "last_failed_at": "2026-11-02T10:00:00Z",
            "last_manual_action_at": "2026-11-03T10:00:00Z",
            "next_retry_at": "2026-11-02T10:15:00Z",
            "last_retry_interval": "15m",
            "last_manual_action": "reprocess",
            "last_manual_action_by": "operations",
            "last_manual_comment": "kept",
            "consumer_service": "OMS3",
        }
        record.update(extra)
        return record

    def test_retry_status_becomes_manual_review_and_history_is_kept(self):
        transformed = self.importer.transform_record(self.record(), "OMS3")

        self.assertEqual(transformed["status"], "manual_review")
        self.assertIsNone(transformed["next_retry_at"])
        self.assertIsNone(transformed["last_retry_interval"])
        self.assertEqual(transformed["last_manual_action"], "reprocess")
        self.assertEqual(transformed["last_manual_comment"], "kept")
        self.assertEqual(
            transformed["updated_at"],
            datetime(2026, 11, 3, 10, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            transformed["created_at"],
            datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc),
        )

    def test_retrying_becomes_manual_review(self):
        self.assertEqual(
            self.importer.transform_record(self.record(status="retrying"), "OMS3")["status"],
            "manual_review",
        )

    def test_business_and_terminal_statuses_are_preserved(self):
        for status in ("pending", "manual_review", "dlq", "ignored", "resolved"):
            with self.subTest(status=status):
                self.assertEqual(
                    self.importer.transform_record(self.record(status=status), "OMS3")["status"],
                    status,
                )

    def test_invalid_uuid_status_payload_and_service_are_rejected(self):
        invalid = [
            self.record(id="not-a-uuid"),
            self.record(status="broken"),
            self.record(payload=None),
            self.record(consumer_service="OMS4"),
        ]
        for record in invalid:
            with self.subTest(record=record.get("id")):
                with self.assertRaises(ValueError):
                    self.importer.transform_record(record, "OMS3")

        with self.assertRaises(ValueError):
            self.importer.validate_records(invalid, "OMS3", allow_invalid=False)
        valid, errors = self.importer.validate_records(invalid, "OMS3", allow_invalid=True)
        self.assertEqual(valid, [])
        self.assertEqual(len(errors), len(invalid))

    def test_checksum_is_order_independent(self):
        first = self.importer.checksum(["b", "a", "c"])
        second = self.importer.checksum(["c", "a", "b"])
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, self.importer.checksum(["a", "b"]))

    def test_updated_at_uses_first_failed_at_when_other_dates_are_missing(self):
        record = self.record()
        record.pop("last_failed_at")
        record.pop("last_manual_action_at")
        transformed = self.importer.transform_record(record, "OMS3")
        self.assertEqual(transformed["last_failed_at"], transformed["first_failed_at"])
        self.assertEqual(transformed["updated_at"], transformed["first_failed_at"])


TOPOLOGY_ENV_BY_SERVICE = {
    "OMS3": {
        "PROBLEM_EVENTS_RETRY_EXCHANGE": "problem-events.retry.exchange",
        "PROBLEM_EVENTS_REPROCESS_EXCHANGE": "problem-events.reprocess.exchange",
        "PROBLEM_EVENTS_RETRY_5M_QUEUE": "problem-events.retry.5m",
        "PROBLEM_EVENTS_RETRY_15M_QUEUE": "problem-events.retry.15m",
        "PROBLEM_EVENTS_RETRY_1H_QUEUE": "problem-events.retry.1h",
        "PROBLEM_EVENTS_REPROCESS_QUEUE": "problem-events.reprocess",
        "PROBLEM_EVENTS_MANUAL_REPROCESS_QUEUE": "problem-events.reprocess.manual",
    },
    "OMS4": {
        "PROBLEM_EVENTS_RETRY_EXCHANGE": "problem-events.retry.exchange.oms4",
        "PROBLEM_EVENTS_REPROCESS_EXCHANGE": "problem-events.reprocess.exchange.oms4",
        "PROBLEM_EVENTS_RETRY_5M_QUEUE": "problem-events.retry.5m.oms4",
        "PROBLEM_EVENTS_RETRY_15M_QUEUE": "problem-events.retry.15m.oms4",
        "PROBLEM_EVENTS_RETRY_1H_QUEUE": "problem-events.retry.1h.oms4",
        "PROBLEM_EVENTS_REPROCESS_QUEUE": "problem-events.reprocess.oms4",
        "PROBLEM_EVENTS_MANUAL_REPROCESS_QUEUE": "problem-events.reprocess.manual.oms4",
    },
}


class TopologyBindingTest(unittest.TestCase):
    class RecordingChannel:
        def __init__(self):
            self.bindings = []

        def exchange_declare(self, exchange, exchange_type, durable):
            pass

        def queue_declare(self, queue, durable, arguments=None):
            pass

        def queue_bind(self, queue, exchange, routing_key):
            self.bindings.append(
                {"queue": queue, "exchange": exchange, "routing_key": routing_key}
            )

    def test_retry_queue_bindings_use_queue_names_as_routing_keys(self):
        for service, env in TOPOLOGY_ENV_BY_SERVICE.items():
            with self.subTest(service=service), mock.patch.dict(os.environ, env, clear=False):
                problem_events = import_service_modules(service, "app.problem_events")[0]
                channel = self.RecordingChannel()

                problem_events.declare_problem_events_topology(channel)

                settings = problem_events.settings
                retry_bindings = {
                    item["queue"]: item["routing_key"]
                    for item in channel.bindings
                    if item["exchange"] == settings.problem_events_retry_exchange
                }
                for _interval, _delay, queue_name in problem_events.RETRY_INTERVALS:
                    self.assertEqual(retry_bindings[queue_name], queue_name)

    def test_reprocess_bindings_keep_static_routing_keys(self):
        for service, env in TOPOLOGY_ENV_BY_SERVICE.items():
            with self.subTest(service=service), mock.patch.dict(os.environ, env, clear=False):
                problem_events = import_service_modules(service, "app.problem_events")[0]
                channel = self.RecordingChannel()

                problem_events.declare_problem_events_topology(channel)

                settings = problem_events.settings
                routing_keys = {
                    item["queue"]: item["routing_key"]
                    for item in channel.bindings
                    if item["exchange"] == settings.problem_events_reprocess_exchange
                }
                self.assertEqual(
                    routing_keys[settings.problem_events_reprocess_queue],
                    "problem-events.reprocess",
                )
                self.assertEqual(
                    routing_keys[settings.problem_events_manual_reprocess_queue],
                    "problem-events.reprocess.manual",
                )


class RelayHeartbeatTest(unittest.TestCase):
    def _run_idle_relay(self, service):
        relay = import_service_modules(service, "app.problem_event_relay")[0]
        stop = threading.Event()
        observed = {"time_limit": None, "run_once": 0}

        class FakeChannel:
            def confirm_delivery(self):
                pass

        class FakeConnection:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def channel(self):
                return FakeChannel()

            def process_data_events(self, time_limit):
                observed["time_limit"] = time_limit
                stop.set()

        class FakeTime:
            def sleep(self, seconds):
                stop.set()

        def fake_run_once(publisher):
            observed["run_once"] += 1
            if observed["run_once"] > 5:
                raise RuntimeError("relay does not service the idle connection")
            return 0, 0, 0

        relay.create_connection = lambda: FakeConnection()
        relay.declare_problem_events_topology = lambda channel: None
        relay.run_once = fake_run_once
        relay.time = FakeTime()

        relay.run_forever(stop)
        return observed

    def test_idle_relay_services_connection_instead_of_sleeping(self):
        for service in ("OMS3", "OMS4"):
            with self.subTest(service=service):
                observed = self._run_idle_relay(service)

                self.assertEqual(observed["run_once"], 1)
                self.assertEqual(observed["time_limit"], 1)


ALLOWED_ACTIONS_MATRIX = {
    "pending": ["reprocess", "ignore", "manual_review", "dlq"],
    "retry_scheduled": ["ignore", "manual_review", "dlq"],
    "manual_review": ["reprocess", "ignore", "dlq"],
    "retrying": ["reprocess", "ignore", "dlq"],
    "dlq": ["ignore", "manual_review"],
    "ignored": ["manual_review", "dlq"],
    "resolved": [],
}


class AllowedActionsTest(unittest.TestCase):
    @staticmethod
    def row(**extra):
        row = {
            "status": "pending",
            "manual_action_status": None,
            "processing_started_at": None,
            "last_manual_action_at": None,
            "processing_lease_until": None,
        }
        row.update(extra)
        return row

    def test_status_matrix_matches_for_both_services(self):
        for service in ("OMS3", "OMS4"):
            with self.subTest(service=service):
                problem_events = import_service_modules(service, "app.problem_events")[0]
                for status, expected in ALLOWED_ACTIONS_MATRIX.items():
                    with self.subTest(status=status):
                        self.assertEqual(
                            problem_events.allowed_actions_for(self.row(status=status)),
                            expected,
                        )

    def test_action_in_progress_blocks_all_actions(self):
        now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
        row = self.row(
            status="retry_scheduled",
            manual_action_status="processing",
            processing_started_at=now,
        )
        for service in ("OMS3", "OMS4"):
            with self.subTest(service=service):
                problem_events = import_service_modules(service, "app.problem_events")[0]
                self.assertEqual(problem_events.allowed_actions_for(row, now), [])

    def test_stalled_action_uses_manual_review_policy(self):
        now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
        row = self.row(
            status="retry_scheduled",
            manual_action_status="processing",
            processing_started_at=now - timedelta(seconds=601),
        )
        for service in ("OMS3", "OMS4"):
            with self.subTest(service=service):
                problem_events = import_service_modules(service, "app.problem_events")[0]
                self.assertEqual(
                    problem_events.allowed_actions_for(row, now),
                    ["reprocess", "ignore", "dlq"],
                )

    def test_active_processing_lease_blocks_actions(self):
        now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
        row = self.row(
            status="retrying",
            processing_lease_until=now + timedelta(seconds=60),
        )
        for service in ("OMS3", "OMS4"):
            with self.subTest(service=service):
                problem_events = import_service_modules(service, "app.problem_events")[0]
                self.assertEqual(problem_events.allowed_actions_for(row, now), [])


if __name__ == "__main__":
    unittest.main()
