import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from init_topics import TopicSpec, parse_topic_specs


class ParseTopicSpecsTests(unittest.TestCase):
    def test_parses_partitions_and_merges_default_configs(self):
        specs = parse_topic_specs(
            """
            oms.audit.v1:3:retention.ms=2592000000,cleanup.policy=delete
            employee.created:1
            """,
            {"min.insync.replicas": "1"},
        )
        self.assertEqual(
            specs,
            [
                TopicSpec(
                    name="oms.audit.v1",
                    partitions=3,
                    configs={
                        "min.insync.replicas": "1",
                        "retention.ms": "2592000000",
                        "cleanup.policy": "delete",
                    },
                ),
                TopicSpec(
                    name="employee.created",
                    partitions=1,
                    configs={"min.insync.replicas": "1"},
                ),
            ],
        )

    def test_topic_config_overrides_default(self):
        specs = parse_topic_specs(
            "oms.audit.v1:6:min.insync.replicas=2",
            {"min.insync.replicas": "1"},
        )
        self.assertEqual(specs[0].configs["min.insync.replicas"], "2")

    def test_rejects_missing_partitions(self):
        with self.assertRaisesRegex(ValueError, "expected topic:partitions"):
            parse_topic_specs("oms.audit.v1", {})

    def test_rejects_non_integer_partitions(self):
        with self.assertRaisesRegex(ValueError, "must be an integer"):
            parse_topic_specs("oms.audit.v1:three", {})

    def test_rejects_empty_inventory(self):
        with self.assertRaisesRegex(ValueError, "at least one topic"):
            parse_topic_specs("   \n", {})

    def test_rejects_malformed_config(self):
        with self.assertRaisesRegex(ValueError, "expected key=value"):
            parse_topic_specs("oms.audit.v1:3:cleanup.policy", {})


if __name__ == "__main__":
    unittest.main()
