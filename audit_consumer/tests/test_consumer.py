import json
import threading
import unittest
from pathlib import Path

from confluent_kafka import KafkaError, KafkaException

from helpers import encoded, event
from kafka_consumer import (
    AuditBatchProcessor,
    AuditConsumer,
    AuditRecord,
    DlqPublisher,
    FatalPipelineError,
    is_retriable_kafka_error,
    process_and_commit,
    records_from_messages,
)
from opensearch_writer import OpenSearchWriteError
from schema import AuditSchema
from settings import Settings

SCHEMA = Path(__file__).resolve().parents[2] / "contracts" / "audit_event.schema.json"


class FakeWriter:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def index(self, events):
        self.calls.append(list(events))
        if self.error:
            raise self.error
        return len(self.calls[-1])


class FakeDlq:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def publish(self, record, decoded, reason):
        self.calls.append((record, decoded, reason))
        if self.error:
            raise self.error


class FakeProducer:
    def __init__(self):
        self.calls = []
        self.flush_result = 0
        self.fail_error = None

    def produce(self, **kwargs):
        self.calls.append(kwargs)

    def flush(self, _timeout):
        if self.fail_error:
            # Simulate a failed delivery report, which the publisher collects.
            callback = self.calls[-1]["on_delivery"]
            callback(self.fail_error, None)
        return self.flush_result


class FakeKafkaConsumer:
    def __init__(self, outcomes, stop_event):
        self._outcomes = list(outcomes)
        self._stop_event = stop_event
        self.consume_calls = 0
        self.subscriptions = []
        self.closed = False

    def subscribe(self, topics):
        self.subscriptions.append(list(topics))

    def consume(self, **_kwargs):
        self.consume_calls += 1
        if self._outcomes:
            outcome = self._outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        self._stop_event.set()
        return []

    def assignment(self):
        return []

    def close(self):
        self.closed = True


class FakeKafkaMessage:
    def __init__(self, error):
        self._error = error

    def error(self):
        return self._error


def record(value=b"", *, partition=0, offset=1, key=None):
    return AuditRecord(
        topic="oms.audit.v1",
        partition=partition,
        offset=offset,
        key=key,
        value=value,
        timestamp_ms=0,
    )


class ConsumerTests(unittest.TestCase):
    def setUp(self):
        self.schema = AuditSchema(SCHEMA)

    def test_valid_batch_is_indexed_then_committed(self):
        writer = FakeWriter()
        commits = []
        processor = AuditBatchProcessor(self.schema, writer, FakeDlq())
        result = process_and_commit(processor, [record(encoded(event()))], lambda: commits.append(1))
        self.assertEqual(result.indexed, 1)
        self.assertEqual(len(writer.calls), 1)
        self.assertEqual(commits, [1])

    def test_duplicate_delivery_is_indexed_once(self):
        writer = FakeWriter()
        processor = AuditBatchProcessor(self.schema, writer, FakeDlq())
        result = processor.process([record(encoded(event())), record(encoded(event()))])
        self.assertEqual(result.indexed, 1)
        self.assertEqual(len(writer.calls[0]), 1)

    def test_invalid_schema_goes_to_dlq_and_commits(self):
        writer = FakeWriter()
        dlq = FakeDlq()
        commits = []
        invalid = event()
        del invalid["audit_id"]
        processor = AuditBatchProcessor(self.schema, writer, dlq)
        result = process_and_commit(processor, [record(encoded(invalid))], lambda: commits.append(1))
        self.assertEqual(result.dlq, 1)
        self.assertEqual(writer.calls, [])
        self.assertEqual(len(dlq.calls), 1)
        self.assertIn("audit_id", dlq.calls[0][2])
        self.assertEqual(commits, [1])

    def test_invalid_trace_id_goes_to_dlq(self):
        writer = FakeWriter()
        dlq = FakeDlq()
        processor = AuditBatchProcessor(self.schema, writer, dlq)
        processor.process([record(encoded(event(trace_id="uppercase")))])
        self.assertEqual(len(dlq.calls), 1)
        self.assertIn("trace_id", dlq.calls[0][2])

    def test_open_search_failure_does_not_commit(self):
        writer = FakeWriter(OpenSearchWriteError("unavailable"))
        commits = []
        processor = AuditBatchProcessor(self.schema, writer, FakeDlq())
        with self.assertRaises(OpenSearchWriteError):
            process_and_commit(processor, [record(encoded(event()))], lambda: commits.append(1))
        self.assertEqual(commits, [])

    def test_valid_events_are_indexed_before_invalid_dlq(self):
        writer = FakeWriter()
        dlq = FakeDlq()
        processor = AuditBatchProcessor(self.schema, writer, dlq)
        result = processor.process(
            [record(encoded(event())), record(b'{"not":"valid"}')],
        )
        self.assertEqual(result.indexed, 1)
        self.assertEqual(result.dlq, 1)
        self.assertEqual(len(dlq.calls), 1)

    def test_dlq_payload_has_reason_offset_and_raw_message(self):
        producer = FakeProducer()
        publisher = DlqPublisher(Settings(), producer=producer)
        publisher.publish(record(b"{bad", offset=42), None, "message is not valid JSON")
        call = producer.calls[0]
        payload = json.loads(call["value"])
        self.assertEqual(payload["source_offset"], 42)
        self.assertTrue(payload["raw_message_base64"])
        self.assertIn("not valid JSON", payload["reason"])
        self.assertEqual(call["topic"], "oms.audit.v1.dlq")

    def test_dlq_delivery_failure_is_reported(self):
        producer = FakeProducer()
        producer.fail_error = "broker down"
        publisher = DlqPublisher(Settings(), producer=producer)
        with self.assertRaisesRegex(RuntimeError, "broker down"):
            publisher.publish(record(b"{}", offset=1), None, "bad")

    def test_message_errors_are_raised(self):
        class FakeError:
            def code(self):
                return -1

        with self.assertRaises(Exception):
            records_from_messages([FakeKafkaMessage(FakeError())])

    def test_retriable_error_classification(self):
        unknown_topic = KafkaException(
            KafkaError(KafkaError.UNKNOWN_TOPIC_OR_PART, "Subscribed topic not available")
        )
        invalid_group = KafkaException(KafkaError(KafkaError.INVALID_GROUP_ID, "bad group"))
        self.assertTrue(is_retriable_kafka_error(unknown_topic))
        self.assertFalse(is_retriable_kafka_error(invalid_group))

    def test_unknown_topic_is_retried_without_restart(self):
        stop_event = threading.Event()
        unknown_topic = KafkaException(
            KafkaError(KafkaError.UNKNOWN_TOPIC_OR_PART, "Subscribed topic not available")
        )
        fake = FakeKafkaConsumer([unknown_topic, []], stop_event)
        consumer = AuditConsumer(
            Settings(kafka_retry_backoff_seconds="0"),
            self.schema,
            FakeWriter(),
            FakeDlq(),
            consumer_factory=lambda _config: fake,
        )

        consumer.run(stop_event)

        self.assertGreaterEqual(fake.consume_calls, 2)
        self.assertEqual(fake.subscriptions, [["oms.audit.v1"]])
        self.assertTrue(fake.closed)

    def test_unknown_topic_message_error_is_retried_without_restart(self):
        stop_event = threading.Event()
        error_message = FakeKafkaMessage(
            KafkaError(KafkaError.UNKNOWN_TOPIC_OR_PART, "Subscribed topic not available")
        )
        fake = FakeKafkaConsumer([[error_message], []], stop_event)
        consumer = AuditConsumer(
            Settings(kafka_retry_backoff_seconds="0"),
            self.schema,
            FakeWriter(),
            FakeDlq(),
            consumer_factory=lambda _config: fake,
        )

        consumer.run(stop_event)

        self.assertGreaterEqual(fake.consume_calls, 2)
        self.assertTrue(fake.closed)

    def test_non_retriable_kafka_error_is_fatal(self):
        stop_event = threading.Event()
        invalid_group = KafkaException(KafkaError(KafkaError.INVALID_GROUP_ID, "bad group"))
        fake = FakeKafkaConsumer([invalid_group], stop_event)
        consumer = AuditConsumer(
            Settings(kafka_retry_backoff_seconds="0"),
            self.schema,
            FakeWriter(),
            FakeDlq(),
            consumer_factory=lambda _config: fake,
        )

        with self.assertRaises(FatalPipelineError):
            consumer.run(stop_event)

        self.assertEqual(fake.consume_calls, 1)
        self.assertTrue(fake.closed)


if __name__ == "__main__":
    unittest.main()
