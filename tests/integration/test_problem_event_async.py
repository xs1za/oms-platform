import importlib
import json
import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

_HERE = Path(__file__).resolve()
ROOT = (
    Path(os.environ["TEST_REPO_ROOT"])
    if os.environ.get("TEST_REPO_ROOT")
    else (_HERE.parents[3] if len(_HERE.parents) > 3 else _HERE.parent)
)
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
TEST_RABBITMQ_URL = os.environ.get("TEST_RABBITMQ_URL")
TEST_KAFKA_BOOTSTRAP_SERVERS = os.environ.get("TEST_KAFKA_BOOTSTRAP_SERVERS")
TEST_KAFKA_TOPIC = os.environ.get("TEST_KAFKA_TOPIC", "oms.audit.v1")
SERVICE = os.environ.get("TEST_SERVICE", "OMS3")
DB_SKIP_REASON = "TEST_DATABASE_URL is not set; PostgreSQL problem event async tests are skipped"


def import_service_modules(service: str, *modules: str):
    service_root = Path(os.environ.get("TEST_SERVICE_ROOT") or (ROOT / service))
    for name in list(sys.modules):
        if name == "app" or name.startswith("app."):
            del sys.modules[name]
    sys.path.insert(0, str(service_root))
    try:
        return tuple(importlib.import_module(module) for module in modules)
    finally:
        sys.path.pop(0)


def base_event(event_id: str = "event-async-1", **extra):
    event = {
        "event_id": event_id,
        "event_type": "operations.shift.status_changed",
        "schema_version": 1,
        "occurred_at": "2026-10-05T12:00:00Z",
        "correlation_id": "corr-async",
        "producer": "OMS5",
        "shift_id": "shift-async",
        "previous_status": "A20_SOURCING",
        "new_status": "A30_CHOICE",
        "reason": "performer_assigned",
    }
    event.update(extra)
    return event


@unittest.skipUnless(TEST_DATABASE_URL, DB_SKIP_REASON)
class ProblemEventAsyncDatabaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        (
            cls.problem_events,
            cls.store_module,
            cls.worker,
            cls.relay,
            cls.audit_relay,
            cls.retention,
            cls.importer,
        ) = import_service_modules(
            SERVICE,
            "app.problem_events",
            "app.problem_event_store",
            "app.problem_event_worker",
            "app.problem_event_relay",
            "app.audit_relay",
            "app.problem_event_retention",
            "app.problem_event_import",
        )
        cls.settings = cls.problem_events.settings
        cls.settings.database_url = TEST_DATABASE_URL
        cls.settings.service_name = SERVICE
        cls.settings.problem_events_outbox_max_attempts = 10
        cls.settings.audit_outbox_max_attempts = 10
        cls.settings.problem_events_reaper_interval_seconds = 1
        cls.settings.problem_events_lease_seconds = 30
        cls.settings.problem_events_lease_heartbeat_seconds = 5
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

    def scalar(self, query, parameters=()):
        with self.connection() as connection:
            return connection.execute(query, parameters).fetchone()

    def register_business(self, event_id="event-async-1", **event_extra):
        return self.problem_events.register_problem_event(
            base_event(event_id=event_id, **event_extra),
            self.problem_events.EventProcessingError("business", "store_not_found", "Store is not registered"),
            SERVICE,
        )

    def manual_action(self, problem_event_id, action="reprocess"):
        return self.problem_events.perform_manual_action(
            problem_event_id,
            action,
            "retry please",
            actor_id="operations",
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        )

    def test_claim_sets_lease_action_processing_and_audit(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]

        claim = self.store.claim_problem_event(item["id"], generation, "worker-test")

        self.assertEqual(claim["decision"], "claimed")
        self.assertEqual(claim["event"]["status"], "retrying")
        self.assertIsNotNone(claim["event"]["processing_started_at"])
        self.assertEqual(claim["event"]["processing_worker_id"], "worker-test")
        self.assertIsNotNone(claim["event"]["processing_lease_until"])
        action = self.scalar("SELECT * FROM problem_event_actions")
        self.assertEqual(action["status"], "processing")
        self.assertEqual(action["worker_id"], "worker-test")
        self.assertIsNotNone(action["processing_started_at"])
        audit = self.scalar("SELECT payload FROM audit_outbox ORDER BY created_at DESC LIMIT 1")["payload"]
        self.assertEqual(audit["action_status"], "processing")
        self.assertEqual(audit["action_id"], str(action["id"]))

    def test_success_resolves_event_and_finishes_action(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]
        self.store.claim_problem_event(item["id"], generation, "worker-test")

        result = self.store.finalize_problem_event(
            item["id"],
            generation,
            "worker-test",
            to_status="resolved",
            result="resolved",
            attempt_count=0,
            last_retry_interval=None,
            next_retry_at=None,
            retry_routing_key=None,
            new_generation=generation,
            resolved=True,
        )

        self.assertFalse(result["fenced"])
        event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(event["status"], "resolved")
        self.assertEqual(event["manual_action_status"], "finished")
        self.assertEqual(event["manual_action_result"], "resolved")
        self.assertIsNone(event["processing_lease_until"])
        self.assertEqual(event["resolved_by"], "reprocessor")
        action = self.scalar("SELECT * FROM problem_event_actions")
        self.assertEqual((action["status"], action["result"]), ("finished", "resolved"))
        self.assertIsNotNone(action["finished_at"])
        audits = self.scalar("SELECT payload FROM audit_outbox ORDER BY created_at DESC LIMIT 1")["payload"]
        self.assertEqual((audits["action_status"], audits["result"]), ("finished", "resolved"))

    def test_fencing_blocks_stale_worker_and_records_audit(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]
        self.store.claim_problem_event(item["id"], generation, "worker-test")

        result = self.store.finalize_problem_event(
            item["id"],
            generation,
            "another-worker",
            to_status="resolved",
            result="resolved",
            attempt_count=0,
            last_retry_interval=None,
            next_retry_at=None,
            retry_routing_key=None,
            new_generation=generation,
            resolved=True,
        )

        self.assertTrue(result["fenced"])
        event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(event["status"], "retrying")
        audit = self.scalar("SELECT payload FROM audit_outbox ORDER BY created_at DESC LIMIT 1")["payload"]
        self.assertEqual(audit["result"], "skipped_stale_generation")

    def test_technical_failure_schedules_retry_and_fails_action(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]
        claim = self.store.claim_problem_event(item["id"], generation, "worker-test")

        plan = self.problem_events.classify_processing_outcome(
            "technical", claim["attempt_count"], claim["max_attempts"]
        )
        result = self.store.finalize_problem_event(
            item["id"],
            generation,
            "worker-test",
            to_status=plan["to_status"],
            result="temporary_dependency_error",
            attempt_count=plan["attempt_count"],
            last_retry_interval=plan["last_retry_interval"],
            next_retry_at=datetime.now(timezone.utc) + plan["retry_delay"],
            retry_routing_key=plan["retry_routing_key"],
            new_generation=generation + 1,
            resolved=False,
        )

        self.assertFalse(result["fenced"])
        event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(event["status"], "retry_scheduled")
        self.assertEqual(event["attempt_count"], 1)
        self.assertEqual(event["last_retry_interval"], "5m")
        self.assertEqual(event["processing_generation"], generation + 1)
        self.assertEqual(event["manual_action_result"], "temporary_dependency_error")
        action = self.scalar("SELECT * FROM problem_event_actions")
        self.assertEqual((action["status"], action["result"]), ("failed", "temporary_dependency_error"))
        outbox = self.scalar(
            "SELECT * FROM problem_event_outbox WHERE routing_key = 'problem-events.retry.5m'"
        )
        self.assertEqual(outbox["processing_generation"], generation + 1)
        self.assertEqual(outbox["body"], {"problem_event_id": item["id"], "processing_generation": generation + 1})
        audit = self.scalar("SELECT payload FROM audit_outbox ORDER BY created_at DESC LIMIT 1")["payload"]
        self.assertEqual((audit["action_status"], audit["result"]), ("failed", "temporary_dependency_error"))

    def test_exhausted_attempts_go_to_manual_review_without_retry(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]
        claim = self.store.claim_problem_event(item["id"], generation, "worker-test")
        plan = self.problem_events.classify_processing_outcome(
            "technical", claim["max_attempts"], claim["max_attempts"]
        )

        self.store.finalize_problem_event(
            item["id"],
            generation,
            "worker-test",
            to_status=plan["to_status"],
            result="temporary_dependency_error",
            attempt_count=plan["attempt_count"],
            last_retry_interval=plan["last_retry_interval"],
            next_retry_at=None,
            retry_routing_key=plan["retry_routing_key"],
            new_generation=generation,
            resolved=False,
        )

        event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(event["status"], "manual_review")
        self.assertEqual(event["attempt_count"], claim["max_attempts"] + 1)
        self.assertEqual(
            self.scalar("SELECT count(*) AS total FROM problem_event_outbox WHERE routing_key LIKE 'problem-events.retry.%%'")["total"],
            0,
        )

    def test_three_retries_then_manual_review(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]

        for attempt in range(1, 5):
            claim = self.store.claim_problem_event(item["id"], generation, f"worker-{attempt}")
            self.assertEqual(claim["decision"], "claimed")
            plan = self.problem_events.classify_processing_outcome(
                "technical", claim["attempt_count"], claim["max_attempts"]
            )
            new_generation = generation + 1 if plan["retry_routing_key"] else generation
            self.store.finalize_problem_event(
                item["id"],
                generation,
                f"worker-{attempt}",
                to_status=plan["to_status"],
                result="temporary_dependency_error",
                attempt_count=plan["attempt_count"],
                last_retry_interval=plan["last_retry_interval"],
                next_retry_at=(
                    datetime.now(timezone.utc) + plan["retry_delay"]
                    if plan["retry_delay"] is not None
                    else None
                ),
                retry_routing_key=plan["retry_routing_key"],
                new_generation=new_generation,
                resolved=False,
            )
            generation = new_generation
            event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
            if attempt < 4:
                self.assertEqual(event["status"], "retry_scheduled")
                self.assertEqual(event["attempt_count"], attempt)
            else:
                self.assertEqual(event["status"], "manual_review")
                self.assertEqual(event["attempt_count"], 4)

        event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(event["manual_action_result"], "temporary_dependency_error")
        self.assertEqual(
            self.scalar(
                "SELECT count(*) AS total FROM problem_event_outbox WHERE routing_key LIKE 'problem-events.retry.%%'"
            )["total"],
            3,
        )

    def test_duplicate_and_stale_generation_do_not_change_event(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]
        first = self.store.claim_problem_event(item["id"], generation, "worker-test")
        self.assertEqual(first["decision"], "claimed")
        version = self.scalar("SELECT version FROM problem_events WHERE id = %s", (item["id"],))["version"]

        duplicate = self.store.claim_problem_event(item["id"], generation, "worker-two")
        self.assertEqual(duplicate["decision"], "duplicate")
        self.assertEqual(self.scalar("SELECT version FROM problem_events WHERE id = %s", (item["id"],))["version"], version)

        with self.connection() as connection:
            connection.execute(
                "UPDATE problem_events SET processing_generation = processing_generation + 1 WHERE id = %s",
                (item["id"],),
            )
        stale = self.store.claim_problem_event(item["id"], generation, "worker-three")
        self.assertEqual(stale["decision"], "stale_generation")
        audit = self.scalar("SELECT payload FROM audit_outbox ORDER BY created_at DESC LIMIT 1")["payload"]
        self.assertEqual(audit["result"], "skipped_stale_generation")

    def test_reaper_recovers_expired_lease_and_marks_worker_lost(self):
        item = self.register_business()
        summary = self.manual_action(item["id"])
        generation = summary["processing_generation"]
        self.store.claim_problem_event(item["id"], generation, "worker-dead")
        with self.connection() as connection:
            connection.execute(
                "UPDATE problem_events SET processing_lease_until = now() - interval '1 minute' WHERE id = %s",
                (item["id"],),
            )

        recovered = self.store.reap_expired_leases(self.problem_events.RETRY_INTERVALS)

        self.assertTrue(any(row["problem_event_id"] == item["id"] for row in recovered))
        event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(event["status"], "retry_scheduled")
        self.assertEqual(event["attempt_count"], 1)
        self.assertEqual(event["manual_action_result"], "worker_lost")
        action = self.scalar("SELECT * FROM problem_event_actions")
        self.assertEqual((action["status"], action["result"]), ("failed", "worker_lost"))
        audit = self.scalar("SELECT payload FROM audit_outbox ORDER BY created_at DESC LIMIT 1")["payload"]
        self.assertEqual(audit["result"], "worker_lost")

    def test_outbox_failure_marks_dead_and_queue_unavailable(self):
        item = self.register_business()
        self.manual_action(item["id"])
        with self.connection() as connection:
            connection.execute("UPDATE problem_event_outbox SET attempts = 1")

        published, failed, dead = self.store.publish_problem_event_outbox_batch(
            10,
            lambda rows: (_ for _ in ()).throw(RuntimeError("broker down")),
            backoff=lambda attempts, maximum: 0,
            max_attempts=2,
            backoff_max_seconds=300,
        )

        self.assertEqual((published, failed, dead), (0, 1, 1))
        outbox = self.scalar("SELECT * FROM problem_event_outbox")
        self.assertTrue(outbox["dead"])
        self.assertEqual(outbox["attempts"], 2)
        self.assertIn("broker down", outbox["last_error"])
        event = self.scalar("SELECT * FROM problem_events WHERE id = %s", (item["id"],))
        self.assertEqual(event["status"], "manual_review")
        self.assertEqual(event["manual_action_result"], "queue_unavailable")
        action = self.scalar("SELECT * FROM problem_event_actions")
        self.assertEqual((action["status"], action["result"]), ("failed", "queue_unavailable"))

    def test_audit_outbox_failure_marks_dead(self):
        item = self.register_business()
        self.manual_action(item["id"])
        with self.connection() as connection:
            connection.execute("UPDATE audit_outbox SET attempts = 9")

        published, failed, dead = self.store.publish_audit_outbox_batch(
            10,
            lambda rows: (_ for _ in ()).throw(RuntimeError("kafka down")),
            backoff=lambda attempts, maximum: 0,
            max_attempts=10,
            backoff_max_seconds=300,
        )

        self.assertEqual((published, failed, dead), (0, 1, 1))
        row = self.scalar("SELECT * FROM audit_outbox")
        self.assertTrue(row["dead"])
        self.assertEqual(row["attempts"], 10)
        self.assertIn("kafka down", row["last_error"])

    def test_retention_keeps_dlq_and_recent_rows(self):
        old = datetime.now(timezone.utc) - timedelta(days=31)
        recent = datetime.now(timezone.utc) - timedelta(days=29)
        with self.connection() as connection:
            old_event = uuid4()
            dlq_event = uuid4()
            for identifier, event_id, status, updated in (
                (old_event, "old-resolved", "resolved", old),
                (dlq_event, "old-dlq", "dlq", old),
            ):
                connection.execute(
                    """
                    INSERT INTO problem_events (
                        id, event_id, payload, error_type, error_code, status,
                        first_failed_at, last_failed_at, consumer_service, created_at, updated_at
                    ) VALUES (%s, %s, '{}'::jsonb, 'business', 'store_not_found', %s, %s, %s, %s, %s, %s)
                    """,
                    (identifier, event_id, status, old, old, SERVICE, old, updated),
                )
            connection.execute(
                """
                INSERT INTO problem_event_actions (
                    id, problem_event_id, action, actor_id, trace_id, comment, from_status,
                    to_status, requested_at, processing_generation, status, result, finished_at
                ) VALUES (%s, %s, 'ignore', 'operations', %s, 'old', 'pending', 'ignored', %s, 1, 'finished', 'applied', %s)
                """,
                (uuid4(), old_event, "a" * 32, old, old),
            )
            connection.execute(
                """
                INSERT INTO problem_event_actions (
                    id, problem_event_id, action, actor_id, trace_id, comment, from_status,
                    to_status, requested_at, processing_generation, status, result, finished_at
                ) VALUES (%s, %s, 'ignore', 'operations', %s, 'recent', 'pending', 'ignored', %s, 1, 'finished', 'applied', %s)
                """,
                (uuid4(), dlq_event, "b" * 32, recent, recent),
            )

        deleted_actions = self.store.delete_problem_event_actions(1000, 30)
        deleted_events = self.store.delete_terminal_problem_events(1000, 30)

        self.assertEqual(deleted_actions, 1)
        self.assertEqual(deleted_events, 1)
        remaining = self.scalar("SELECT event_id FROM problem_events")["event_id"]
        self.assertEqual(remaining, "old-dlq")
        self.assertEqual(
            self.scalar("SELECT count(*) AS total FROM problem_event_actions WHERE problem_event_id = %s", (dlq_event,))["total"],
            1,
        )

    def test_import_is_idempotent_and_transforms_retry_status(self):
        record = {
            "id": "22222222-2222-4222-8222-222222222222",
            "event_id": "import-event-1",
            "event_type": "operations.shift.status_changed",
            "payload": {"event_id": "import-event-1"},
            "error_type": "technical",
            "error_code": "temporary_dependency_error",
            "status": "retry_scheduled",
            "first_failed_at": "2026-11-01T10:00:00Z",
            "last_failed_at": "2026-11-01T10:05:00Z",
            "consumer_service": SERVICE,
            "attempt_count": 1,
            "max_attempts": 3,
            "last_manual_action": "reprocess",
        }
        transformed = [self.importer.transform_record(record, SERVICE)]

        self.assertEqual(self.store.insert_imported_problem_events(transformed), 1)
        self.assertEqual(self.store.insert_imported_problem_events(transformed), 0)
        row = self.scalar("SELECT * FROM problem_events WHERE event_id = 'import-event-1'")
        self.assertEqual(row["status"], "manual_review")
        self.assertIsNone(row["next_retry_at"])
        self.assertEqual(row["processing_generation"], 0)
        self.assertIsNone(row["manual_action_status"])
        self.assertEqual(
            self.scalar("SELECT count(*) AS total FROM problem_event_actions")["total"],
            0,
        )

    def test_real_rabbitmq_relay_publishes_id_and_generation_only(self):
        if not TEST_RABBITMQ_URL:
            self.skipTest("TEST_RABBITMQ_URL is not set; RabbitMQ relay test is skipped")
        import pika

        self.settings.rabbitmq_url = TEST_RABBITMQ_URL
        item = self.register_business()
        self.manual_action(item["id"])
        with pika.BlockingConnection(pika.URLParameters(TEST_RABBITMQ_URL)) as connection:
            channel = connection.channel()
            self.problem_events.declare_problem_events_topology(channel)
            channel.queue_purge(self.settings.problem_events_manual_reprocess_queue)
            channel.confirm_delivery()

            published, failed, dead = self.store.publish_problem_event_outbox_batch(
                10,
                lambda rows: self.relay.publish_batch(channel, rows),
                backoff=self.problem_events.outbox_backoff_seconds,
                max_attempts=10,
                backoff_max_seconds=300,
            )
            self.assertEqual((published, failed, dead), (1, 0, 0))
            method, properties, body = channel.basic_get(
                self.settings.problem_events_manual_reprocess_queue, auto_ack=True
            )
        self.assertIsNotNone(method)
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(set(payload), {"problem_event_id", "processing_generation"})
        self.assertEqual(payload["problem_event_id"], item["id"])
        self.assertEqual(properties.content_type, "application/json")
        self.assertEqual(properties.delivery_mode, 2)
        self.assertTrue(properties.message_id)
        self.assertIsNotNone(
            self.scalar("SELECT published_at FROM problem_event_outbox")["published_at"]
        )

    def test_real_kafka_audit_relay_publishes_key_and_schema_version(self):
        if not TEST_KAFKA_BOOTSTRAP_SERVERS:
            self.skipTest(
                "TEST_KAFKA_BOOTSTRAP_SERVERS is not set; Kafka audit relay test is skipped"
            )
        from confluent_kafka import Consumer

        self.settings.kafka_bootstrap_servers = TEST_KAFKA_BOOTSTRAP_SERVERS
        item = self.register_business()
        self.manual_action(item["id"])
        producer = self.audit_relay.create_producer()
        published, failed, dead = self.store.publish_audit_outbox_batch(
            10,
            lambda rows: self.audit_relay.publish_batch(producer, rows),
            backoff=self.problem_events.outbox_backoff_seconds,
            max_attempts=10,
            backoff_max_seconds=300,
        )
        self.assertEqual((published, failed, dead), (1, 0, 0))
        expected = self.scalar("SELECT audit_id, payload FROM audit_outbox")
        self.assertIsNotNone(self.scalar("SELECT published_at FROM audit_outbox")["published_at"])

        consumer = Consumer(
            {
                "bootstrap.servers": TEST_KAFKA_BOOTSTRAP_SERVERS,
                "group.id": f"problem-event-test-{uuid4()}",
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            }
        )
        consumer.subscribe([TEST_KAFKA_TOPIC])
        deadline = time.time() + 15
        found = None
        try:
            while time.time() < deadline and found is None:
                message = consumer.poll(1.0)
                if message is None or message.error():
                    continue
                if message.key() is None or message.key().decode("utf-8") != item["id"]:
                    continue
                payload = json.loads(message.value().decode("utf-8"))
                if payload.get("audit_id") == str(expected["audit_id"]):
                    found = (message, payload)
        finally:
            consumer.close()
        self.assertIsNotNone(found, "audit event was not found in Kafka")
        message, payload = found
        headers = dict(message.headers() or [])
        self.assertEqual(headers.get("schema_version"), b"1")
        self.assertEqual(payload["problem_event_id"], item["id"])


if __name__ == "__main__":
    unittest.main()
