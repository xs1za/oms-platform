from functools import cached_property

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    kafka_bootstrap_servers: str = "kafka.oms.svc.cluster.local:9092"
    audit_topic: str = "oms.audit.v1"
    audit_dlq_topic: str = "oms.audit.v1.dlq"
    consumer_group: str = "platform.oms-audit"

    opensearch_url: str = "http://opensearch.oms.svc.cluster.local:9200"
    opensearch_index_prefix: str = "oms-audit"
    opensearch_username: str | None = None
    opensearch_password: str | None = None
    opensearch_timeout_seconds: float = 10.0
    opensearch_max_retries: int = 5
    opensearch_retry_backoff_seconds: str = "1,2,4,8,16"

    batch_size: int = Field(default=500, ge=1, le=5000)
    batch_timeout_seconds: float = Field(default=1.0, gt=0)
    kafka_retry_backoff_seconds: str = "1,2,4,8,16,30"
    metrics_port: int = Field(default=8080, ge=1, le=65535)
    schema_path: str = "/app/schema/audit_event.schema.json"
    log_level: str = "INFO"

    @cached_property
    def open_search_retry_delays(self) -> tuple[float, ...]:
        values: list[float] = []
        for item in self.opensearch_retry_backoff_seconds.split(","):
            item = item.strip()
            if not item:
                continue
            values.append(float(item))
        if not values:
            raise ValueError("OPENSEARCH_RETRY_BACKOFF_SECONDS must contain at least one delay")
        return tuple(values)

    @cached_property
    def kafka_retry_delays(self) -> tuple[float, ...]:
        values: list[float] = []
        for item in self.kafka_retry_backoff_seconds.split(","):
            item = item.strip()
            if not item:
                continue
            values.append(float(item))
        if not values:
            raise ValueError("KAFKA_RETRY_BACKOFF_SECONDS must contain at least one delay")
        for value in values:
            if value < 0:
                raise ValueError("KAFKA_RETRY_BACKOFF_SECONDS must not contain negative delays")
        return tuple(values)
