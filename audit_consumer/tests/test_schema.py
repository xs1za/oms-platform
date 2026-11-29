import unittest
from pathlib import Path

from helpers import event
from schema import AuditSchema, AuditValidationError, MessageDecodeError, decode_message, event_key

SCHEMA = Path(__file__).resolve().parents[2] / "contracts" / "audit_event.schema.json"


class SchemaTests(unittest.TestCase):
    def setUp(self):
        self.schema = AuditSchema(SCHEMA)

    def test_valid_event_passes(self):
        self.schema.validate(event())

    def test_unknown_fields_are_allowed(self):
        self.schema.validate(event(extra_field={"nested": True}))

    def test_missing_audit_id_is_rejected(self):
        value = event()
        del value["audit_id"]
        with self.assertRaisesRegex(AuditValidationError, "audit_id"):
            self.schema.validate(value)

    def test_trace_id_must_be_32_lowercase_hex(self):
        with self.assertRaisesRegex(AuditValidationError, "trace_id"):
            self.schema.validate(event(trace_id="NOT-A-TRACE"))

    def test_correlation_id_may_be_null(self):
        self.schema.validate(event(correlation_id=None))

    def test_invalid_occurred_at_is_rejected(self):
        with self.assertRaisesRegex(AuditValidationError, "occurred_at"):
            self.schema.validate(event(occurred_at="not-a-date"))

    def test_decode_rejects_non_object_json(self):
        with self.assertRaises(MessageDecodeError):
            decode_message(b"[]")

    def test_decode_rejects_invalid_json(self):
        with self.assertRaises(MessageDecodeError):
            decode_message(b"{")

    def test_event_key_uses_problem_event_id(self):
        self.assertEqual(event_key(event(), b"raw"), b"6f1c2f4e-8a4b-4c2e-9c3d-7b1a0e5d2f44")
        self.assertEqual(event_key(None, b"raw"), b"raw")


if __name__ == "__main__":
    unittest.main()
