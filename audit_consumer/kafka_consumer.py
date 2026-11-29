import base64
import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from confluent_kafka import Consumer, KafkaError, KafkaException, Producer

import metrics as app_metrics
from opensearch_writer import OpenSearchWriteError, deduplicate
from schema import (
    AuditSchema,
    AuditValidationError,
    MessageDecodeError,
    decode_message,
    event_key,
)
from settings import Settings

logger = logging.getLogger(__name__)


class FatalPipelineError(RuntimeError):
    pass


# Errors that mean "the dependency is not ready yet" rather than "the pipeline
# is broken". They are retried in place so a missing topic or a broker restart
# does not turn into a CrashLoopBackOff.
_RETRIABLE_KAFKA_ERROR_CODES = frozenset(
    code
    for code in (
        KafkaError.UNKNOWN_TOPIC_OR_PART,
        getattr(KafkaError, "UNKNOWN_TOPIC_ID", None),
        KafkaError._ALL_BROKERS_DOWN,
        KafkaError._TRANSPORT,
    )
    if code is not None
)


def is_retriable_kafka_error(exc: KafkaException) -> bool:
    if not exc.args:
        return False
    error = exc.args[0]
    code = error.code() if hasattr(error, "code") else error
    return code in _RETRIABLE_KAFKA_ERROR_CODES


@dataclass(frozen=True)
class AuditRecord:
    topic: str
    partition: int
    offset: int
    key: bytes | None
    value: bytes | None
    timestamp_ms: int


@dataclass(frozen=True)
class BatchResult:
    indexed: int = 0
    dlq: int = 0


class DlqPublisher:
    def __init__(self, settings: Settings, *, producer: Producer | None = None):
        self._topic = settings.audit_dlq_topic
        self._producer = producer or Producer(
            {
                "bootstrap.servers": settings.kafka_bootstrap_servers,
                "acks": "all",
                "enable.idempotence": True,
                "compression.type": "zstd",
                "linger.ms": 20,
                "message.timeout.ms": 10000,
            }
        )

    def publish(self, record: AuditRecord, event: dict[str, Any] | None, reason: str) -> None:
        errors: list[str] = []

        def delivery_report(error, _message) -> None:
            if error is not None:
                errors.append(str(error))

        payload = {
            "audit_event": event,
            "raw_message_base64": (
                base64.b64encode(record.value).decode("ascii") if record.value else None
            ),
            "reason": reason,
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "source_topic": record.topic,
            "source_partition": record.partition,
            "source_offset": record.offset,
        }
        self._producer.produce(
            topic=self._topic,
            key=event_key(event, record.value),
            value=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
            on_delivery=delivery_report,
        )
        remaining = self._producer.flush(10)
        if remaining:
            errors.append(f"{remaining} DLQ messages were not delivered")
        if errors:
            raise RuntimeError(errors[0])


def reason_label(reason: str) -> str:
    if reason.startswith("message is") or reason.startswith("message value"):
        return "invalid_json"
    return "schema"


class AuditBatchProcessor:
    def __init__(self, schema: AuditSchema, writer, dlq: DlqPublisher):
        self._schema = schema
        self._writer = writer
        self._dlq = dlq

    def process(self, records: Iterable[AuditRecord]) -> BatchResult:
        valid: list[tuple[AuditRecord, dict[str, Any]]] = []
        invalid: list[tuple[AuditRecord, dict[str, Any] | None, str]] = []
        for record in records:
            try:
                event = decode_message(record.value)
                self._schema.validate(event)
            except (MessageDecodeError, AuditValidationError) as exc:
                event = None
                if record.value:
                    try:
                        decoded = decode_message(record.value)
                    except MessageDecodeError:
                        decoded = None
                    event = decoded
                invalid.append((record, event, str(exc)))
                continue
            valid.append((record, event))

        unique_events = deduplicate(event for _record, event in valid)
        if unique_events:
            self._writer.index(unique_events)

        for record, event, reason in invalid:
            self._dlq.publish(record, event, reason)
            app_metrics.dlq_total.labels(reason=reason_label(reason)).inc()

        return BatchResult(indexed=len(unique_events), dlq=len(invalid))


def process_and_commit(
    processor: AuditBatchProcessor,
    records: list[AuditRecord],
    commit: Callable[[], None],
) -> BatchResult:
    result = processor.process(records)
    commit()
    return result


def records_from_messages(messages: Iterable[Any]) -> list[AuditRecord]:
    records: list[AuditRecord] = []
    for message in messages:
        error = message.error()
        if error is not None:
            if error.code() == KafkaError._PARTITION_EOF:
                continue
            raise KafkaException(error)
        timestamp_type, timestamp_ms = message.timestamp()
        del timestamp_type
        records.append(
            AuditRecord(
                topic=message.topic(),
                partition=message.partition(),
                offset=message.offset(),
                key=message.key(),
                value=message.value(),
                timestamp_ms=timestamp_ms,
            )
        )
    return records


class AuditConsumer:
    def __init__(
        self,
        settings: Settings,
        schema: AuditSchema,
        writer,
        dlq: DlqPublisher,
        *,
        consumer_factory: Callable[[dict[str, Any]], Consumer] = Consumer,
    ):
        self._settings = settings
        self._processor = AuditBatchProcessor(schema, writer, dlq)
        self._consumer_factory = consumer_factory
        self._lag_partitions: set[int] = set()
        self._running = False
        self._ready = False
        self._fatal = False

    @property
    def running(self) -> bool:
        return self._running and not self._fatal

    @property
    def ready(self) -> bool:
        return self._running and self._ready and not self._fatal

    def _build_consumer(self) -> Consumer:
        return self._consumer_factory(
            {
                "bootstrap.servers": self._settings.kafka_bootstrap_servers,
                "group.id": self._settings.consumer_group,
                "client.id": f"{self._settings.consumer_group}-{threading.get_ident()}",
                "enable.auto.commit": False,
                "auto.offset.reset": "earliest",
                "enable.partition.eof": False,
                "session.timeout.ms": 45000,
                "max.poll.interval.ms": 300000,
                "partition.assignment.strategy": "cooperative-sticky",
            }
        )

    def run(self, stop_event: threading.Event) -> None:
        consumer = self._build_consumer()
        consumer.subscribe([self._settings.audit_topic])
        self._running = True
        logger.info(
            json.dumps(
                {
                    "event": "consumer_started",
                    "topic": self._settings.audit_topic,
                    "group": self._settings.consumer_group,
                }
            )
        )
        try:
            retry_attempt = 0
            waiting_for_kafka = False
            while not stop_event.is_set():
                try:
                    messages = consumer.consume(
                        num_messages=self._settings.batch_size,
                        timeout=self._settings.batch_timeout_seconds,
                    )
                    if messages:
                        self._handle_messages(consumer, messages, stop_event)
                    self._update_lag(consumer)
                except KafkaException as exc:
                    if not is_retriable_kafka_error(exc):
                        raise
                    delays = self._settings.kafka_retry_delays
                    delay = delays[min(retry_attempt, len(delays) - 1)]
                    retry_attempt += 1
                    log = logger.warning if not waiting_for_kafka else logger.debug
                    log(
                        json.dumps(
                            {
                                "event": "kafka_unavailable",
                                "topic": self._settings.audit_topic,
                                "group": self._settings.consumer_group,
                                "attempt": retry_attempt,
                                "retry_in_seconds": delay,
                                "error": str(exc),
                            }
                        )
                    )
                    waiting_for_kafka = True
                    if stop_event.wait(delay):
                        break
                    continue
                if self._ready:
                    waiting_for_kafka = False
                    retry_attempt = 0
        except FatalPipelineError:
            self._fatal = True
            self._ready = False
            app_metrics.consumer_ready.set(0)
            raise
        except KafkaException as exc:
            self._fatal = True
            self._ready = False
            app_metrics.consumer_ready.set(0)
            raise FatalPipelineError(f"Kafka consumer failed: {exc}") from exc
        finally:
            self._running = False
            app_metrics.consumer_ready.set(0)
            try:
                consumer.close()
            except Exception:  # noqa: BLE001 - close is best-effort during shutdown.
                logger.exception("Kafka consumer close failed")

    def _handle_messages(
        self,
        consumer: Consumer,
        messages: list[Any],
        stop_event: threading.Event,
    ) -> None:
        started = time.perf_counter()
        try:
            records = records_from_messages(messages)
            if not records:
                return
            result = process_and_commit(
                self._processor,
                records,
                lambda: consumer.commit(asynchronous=False),
            )
        except OpenSearchWriteError as exc:
            app_metrics.opensearch_failures_total.inc()
            logger.error(
                json.dumps(
                    {
                        "event": "opensearch_batch_failed",
                        "failed_documents": exc.failed_documents,
                        "error": str(exc),
                    }
                )
            )
            raise FatalPipelineError(str(exc)) from exc
        except KafkaException:
            # Retriable Kafka errors (for example a topic that is not visible
            # yet) are handled by the run loop. Do not commit offsets.
            raise
        except Exception as exc:
            logger.error(
                json.dumps({"event": "batch_failed", "error": str(exc)}),
            )
            raise FatalPipelineError(str(exc)) from exc
        finally:
            app_metrics.batch_duration_seconds.observe(time.perf_counter() - started)
        app_metrics.consumer_messages_total.labels(result="indexed").inc(result.indexed)
        if result.dlq:
            app_metrics.consumer_messages_total.labels(result="dlq").inc(result.dlq)
        if stop_event.is_set():
            logger.info(json.dumps({"event": "consumer_stop_requested"}))

    def _update_lag(self, consumer: Consumer) -> None:
        assignment = consumer.assignment()
        if not assignment:
            return
        if not self._ready and not self._fatal:
            self._ready = True
            app_metrics.consumer_ready.set(1)
            logger.info(
                json.dumps(
                    {
                        "event": "consumer_ready",
                        "topic": self._settings.audit_topic,
                        "group": self._settings.consumer_group,
                    }
                )
            )
        try:
            positions = consumer.position(assignment)
        except Exception as exc:  # noqa: BLE001 - lag is diagnostic, not a commit gate.
            logger.debug("Kafka position lookup failed: %s", exc)
            return
        current: set[int] = set()
        for topic_partition, position in zip(assignment, positions):
            partition = topic_partition.partition
            current.add(partition)
            try:
                _low, high = consumer.get_watermark_offsets(topic_partition, timeout=1.0)
            except Exception as exc:  # noqa: BLE001 - lag is diagnostic.
                logger.debug("Kafka watermark lookup failed for %s: %s", topic_partition, exc)
                continue
            offset = position.offset
            if offset < 0:
                try:
                    committed = consumer.committed([topic_partition], timeout=1.0)[0].offset
                except Exception:  # noqa: BLE001 - lag is diagnostic.
                    committed = -1
                offset = committed if committed >= 0 else 0
            lag = max(0, high - offset)
            app_metrics.consumer_lag.labels(partition=str(partition)).set(lag)
        for partition in self._lag_partitions - current:
            try:
                app_metrics.consumer_lag.remove(str(partition))
            except KeyError:
                pass
        self._lag_partitions = current
