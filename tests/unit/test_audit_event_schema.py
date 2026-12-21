import json
import unittest
from copy import deepcopy
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


class AuditEventSchemaTest(unittest.TestCase):
    def test_notification_settings_update_matches_shared_contract(self):
        schema_path = (
            Path(__file__).parents[2] / "contracts" / "audit_event.schema.json"
        )
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        event = {
            "audit_id": "6a9f4a6e-4d14-445b-955c-8c02fca47733",
            "schema_version": 1,
            "event_type": "notification_settings.updated",
            "service": "OMS4",
            "problem_event_id": None,
            "correlation_id": None,
            "trace_id": "0123456789abcdef0123456789abcdef",
            "action_id": None,
            "action": "notification_settings.updated",
            "action_status": "finished",
            "actor_id": "admin-1",
            "actor_name": "admin@example.com",
            "from_status": None,
            "to_status": None,
            "result": "applied",
            "processing_generation": 0,
            "occurred_at": "2026-12-20T12:00:00Z",
            "requested_keys": ["NOTIFICATION_STATS_MIN_SAMPLE"],
            "changed_keys": ["NOTIFICATION_STATS_MIN_SAMPLE"],
            "changes": [
                {
                    "key": "NOTIFICATION_STATS_MIN_SAMPLE",
                    "old_value": 3,
                    "new_value": 5,
                    "old_source": "default",
                    "new_source": "override",
                }
            ],
        }

        errors = list(
            Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(
                event
            )
        )
        self.assertEqual(errors, [])

        validator = Draft202012Validator(schema, format_checker=FormatChecker())
        invalid_events = {
            "worker_missing_problem_event_id": deepcopy(event),
            "problem_event_with_settings_action": deepcopy(event),
            "settings_with_problem_event_id": deepcopy(event),
            "settings_with_reprocess_action": deepcopy(event),
            "settings_with_dlq_action": deepcopy(event),
        }
        invalid_events["worker_missing_problem_event_id"].update(
            event_type="problem_event_worker_event",
            problem_event_id=None,
            action="dlq",
        )
        invalid_events["problem_event_with_settings_action"].update(
            event_type="problem_event_action",
            problem_event_id="6a9f4a6e-4d14-445b-955c-8c02fca47733",
        )
        invalid_events["settings_with_problem_event_id"].update(
            problem_event_id="6a9f4a6e-4d14-445b-955c-8c02fca47733",
        )
        invalid_events["settings_with_reprocess_action"].update(action="reprocess")
        invalid_events["settings_with_dlq_action"].update(action="dlq")

        for name, invalid_event in invalid_events.items():
            with self.subTest(case=name):
                self.assertTrue(list(validator.iter_errors(invalid_event)))


if __name__ == "__main__":
    unittest.main()
