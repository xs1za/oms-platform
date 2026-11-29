from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

REGISTRY = CollectorRegistry()

consumer_lag = Gauge(
    "audit_consumer_lag",
    "Difference between the Kafka high watermark and the consumer position.",
    ["partition"],
    registry=REGISTRY,
)
consumer_messages_total = Counter(
    "audit_consumer_messages_total",
    "Audit messages processed by result.",
    ["result"],
    registry=REGISTRY,
)
batch_duration_seconds = Histogram(
    "audit_consumer_batch_duration_seconds",
    "Duration of a consumed audit batch.",
    registry=REGISTRY,
)
dlq_total = Counter(
    "audit_consumer_dlq_total",
    "Audit messages sent to the DLQ topic by reason.",
    ["reason"],
    registry=REGISTRY,
)
opensearch_failures_total = Counter(
    "audit_consumer_opensearch_failures_total",
    "Batches that could not be indexed after all OpenSearch retries.",
    registry=REGISTRY,
)
consumer_ready = Gauge(
    "audit_consumer_ready",
    "1 when the consumer loop is running and OpenSearch writes are healthy.",
    registry=REGISTRY,
)
