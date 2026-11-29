import json
import unittest

from helpers import event
from opensearch_writer import (
    OpenSearchWriteError,
    OpenSearchWriter,
    bulk_body,
    deduplicate,
    index_name_for,
)
from settings import Settings


def ok_item(audit_id):
    return {"index": {"_id": audit_id, "status": 201}}


def error_item(audit_id):
    return {"index": {"_id": audit_id, "status": 503, "error": {"type": "unavailable"}}}


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def bulk(self, **kwargs):
        self.calls.append(kwargs)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class WriterTests(unittest.TestCase):
    def test_index_name_uses_occurred_at_in_utc(self):
        self.assertEqual(
            index_name_for("oms-audit", "2026-11-16T23:30:00-03:00"),
            "oms-audit-2026.11.17",
        )
        self.assertEqual(
            index_name_for("oms-audit", "2026-11-16T09:12:31Z"),
            "oms-audit-2026.11.16",
        )

    def test_bulk_body_uses_audit_id_as_document_id(self):
        body = bulk_body("oms-audit", [event(extra_field="kept")])
        action, document = body.strip().split("\n")
        self.assertEqual(
            json.loads(action),
            {"index": {"_index": "oms-audit-2026.11.16", "_id": event()["audit_id"]}},
        )
        self.assertEqual(json.loads(document)["extra_field"], "kept")
        self.assertNotIn("refresh", body)

    def test_duplicate_events_are_deduplicated(self):
        self.assertEqual(len(deduplicate([event(), event()])), 1)

    def test_retries_only_failed_documents(self):
        first = event()
        second = event(audit_id="1d7a6f6e-5b1e-4f4e-9e4a-0f6a2d8c1b12")
        client = FakeClient(
            [
                {"errors": True, "items": [ok_item(first["audit_id"]), error_item(second["audit_id"])]},
                {"errors": False, "items": [ok_item(second["audit_id"])]},
            ]
        )
        sleeps = []
        writer = OpenSearchWriter(Settings(), client=client, sleep=sleeps.append)
        self.assertEqual(writer.index([first, second]), 2)
        self.assertEqual(sleeps, [1.0])
        retry_lines = client.calls[1]["body"].strip().split("\n")
        self.assertIn(second["audit_id"], retry_lines[0])
        self.assertNotIn(first["audit_id"], client.calls[1]["body"])

    def test_exhausted_retries_raise_without_commit(self):
        first = event()
        client = FakeClient(
            [
                {"errors": True, "items": [error_item(first["audit_id"])]}
                for _ in range(6)
            ]
        )
        sleeps = []
        writer = OpenSearchWriter(Settings(), client=client, sleep=sleeps.append)
        with self.assertRaises(OpenSearchWriteError) as caught:
            writer.index([first])
        self.assertEqual(caught.exception.failed_documents, 1)
        self.assertEqual(sleeps, [1.0, 2.0, 4.0, 8.0, 16.0])
        self.assertEqual(len(client.calls), 6)

    def test_transport_error_is_retried(self):
        first = event()
        client = FakeClient(
            [
                RuntimeError("connection refused"),
                {"errors": False, "items": [ok_item(first["audit_id"])]},
            ]
        )
        sleeps = []
        writer = OpenSearchWriter(Settings(), client=client, sleep=sleeps.append)
        self.assertEqual(writer.index([first]), 1)
        self.assertEqual(sleeps, [1.0])

    def test_bulk_response_with_wrong_item_count_is_rejected(self):
        first = event()
        client = FakeClient([{"errors": False, "items": []}])
        writer = OpenSearchWriter(Settings(), client=client, sleep=lambda _delay: None)
        with self.assertRaises(OpenSearchWriteError):
            writer.index([first])


if __name__ == "__main__":
    unittest.main()
