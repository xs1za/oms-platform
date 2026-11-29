"""Integration checks for the OMS audit pipeline.

Run inside the cluster with the consumer image, or locally with port-forwarded
Kafka and OpenSearch:

    KAFKA_BOOTSTRAP_SERVERS=... OPENSEARCH_URL=... python tests/integration_test.py

The script is intentionally a standalone unittest module so it can run as a
Kubernetes Job without pytest.
"""

import json
import os
import time
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from confluent_kafka import Consumer, Producer
from opensearchpy import OpenSearch

KAFKA = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "kafka.oms.svc.cluster.local:9092")
OPENSEARCH = os.environ.get("OPENSEARCH_URL", "http://opensearch.oms.svc.cluster.local:9200")
TOPIC = os.environ.get("AUDIT_TOPIC", "oms.audit.v1")
DLQ = os.environ.get("AUDIT_DLQ_TOPIC", "oms.audit.v1.dlq")
PREFIX = os.environ.get("OPENSEARCH_INDEX_PREFIX", "oms-audit")
WAIT_SECONDS = float(os.environ.get("AUDIT_PIPELINE_WAIT_SECONDS", "60"))


def event(audit_id: str, **changes):
    value = {
        "audit_id": audit_id,
        "schema_version": 1,
        "event_type": "problem_event_action",
        "service": "OMS3",
        "problem_event_id": str(uuid4()),
        "correlation_id": "22222222-2222-2222-2222-222222222000",
        "trace_id": uuid4().hex,
        "action_id": str(uuid4()),
        "action": "reprocess",
        "action_status": "queued",
        "actor_id": "operations",
        "actor_name": None,
        "from_status": "pending",
        "to_status": "retry_scheduled",
        "result": None,
        "processing_generation": 1,
        "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    value.update(changes)
    return value


class AuditPipelineIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.producer = Producer(
            {
                "bootstrap.servers": KAFKA,
                "acks": "all",
                "enable.idempotence": True,
            }
        )
        cls.client = OpenSearch([OPENSEARCH], timeout=10)

    @classmethod
    def tearDownClass(cls):
        cls.producer.flush(10)
        cls.client.close()

    def publish(self, value: bytes, key: bytes | None = None):
        self.producer.produce(TOPIC, value=value, key=key)
        self.producer.flush(10)

    def wait_for_doc(self, audit_id: str):
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            response = self.client.search(
                index=f"{PREFIX}-*",
                body={"query": {"term": {"audit_id": audit_id}}, "size": 1},
            )
            hits = response.get("hits", {}).get("hits", [])
            if hits:
                return hits[0]
            time.sleep(1)
        self.fail(f"document {audit_id} did not appear within {WAIT_SECONDS}s")

    def test_valid_duplicate_and_correlation_null(self):
        audit_id = str(uuid4())
        value = event(audit_id)
        self.publish(json.dumps(value, separators=(",", ":")).encode())
        hit = self.wait_for_doc(audit_id)
        self.assertEqual(hit["_id"], audit_id)
        self.assertTrue(hit["_index"].startswith(f"{PREFIX}-"))
        self.assertNotIn("comment", hit["_source"])
        self.assertNotIn("payload", hit["_source"])

        self.publish(json.dumps(value, separators=(",", ":")).encode())
        time.sleep(2)
        response = self.client.search(
            index=f"{PREFIX}-*",
            body={"query": {"term": {"audit_id": audit_id}}, "size": 10},
        )
        self.assertEqual(response["hits"]["total"]["value"], 1)

        null_id = str(uuid4())
        self.publish(
            json.dumps(event(null_id, correlation_id=None), separators=(",", ":")).encode()
        )
        self.assertIsNone(self.wait_for_doc(null_id)["_source"]["correlation_id"])

        aliases = self.client.indices.get_alias(name=PREFIX)
        self.assertIn(hit["_index"], aliases)

    def test_missing_required_field_and_bad_trace_go_to_dlq(self):
        marker = f"it-dlq-{uuid4()}"
        bad = {"audit_id": str(uuid4()), "schema_version": 1, "it_marker": marker}
        self.publish(json.dumps(bad, separators=(",", ":")).encode())
        self.assertDlqMarker(marker)

        marker2 = f"it-dlq-{uuid4()}"
        bad_trace = event(str(uuid4()), trace_id="NOT-32-HEX", it_marker=marker2)
        self.publish(json.dumps(bad_trace, separators=(",", ":")).encode())
        self.assertDlqMarker(marker2)

        response = self.client.search(
            index=f"{PREFIX}-*",
            body={"query": {"term": {"it_marker": marker}}, "size": 1},
        )
        self.assertEqual(response["hits"]["total"]["value"], 0)

    def assertDlqMarker(self, marker: str):
        consumer = Consumer(
            {
                "bootstrap.servers": KAFKA,
                "group.id": f"audit-it-{uuid4()}",
                "auto.offset.reset": "earliest",
                "enable.auto.commit": False,
            }
        )
        consumer.subscribe([DLQ])
        deadline = time.monotonic() + WAIT_SECONDS
        try:
            while time.monotonic() < deadline:
                message = consumer.poll(1)
                if message is None or message.error():
                    continue
                payload = json.loads(message.value())
                found = json.dumps(payload.get("audit_event"), ensure_ascii=False)
                if marker in found:
                    return
            self.fail(f"DLQ message with marker {marker} did not appear")
        finally:
            consumer.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
