import logging
import os
import sys
import time
from dataclasses import dataclass

from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import (
    RESOURCE_TOPIC,
    AdminClient,
    AlterConfigOpType,
    ConfigEntry,
    ConfigResource,
    NewPartitions,
    NewTopic,
)

logger = logging.getLogger(__name__)

BOOTSTRAP_TIMEOUT_SECONDS = 5.0
BOOTSTRAP_RETRY_SECONDS = 5.0


@dataclass(frozen=True)
class TopicSpec:
    name: str
    partitions: int
    configs: dict[str, str]


def parse_topic_specs(raw: str, default_configs: dict[str, str]) -> list[TopicSpec]:
    """Parse ``topic:partitions[:key=value,...]`` entries separated by whitespace."""
    specs: list[TopicSpec] = []
    for item in raw.split():
        name, separator, rest = item.partition(":")
        if not name or not separator:
            raise ValueError(f"invalid topic spec {item!r}: expected topic:partitions")
        partitions_text, separator, configs_text = rest.partition(":")
        try:
            partitions = int(partitions_text)
        except ValueError as exc:
            raise ValueError(
                f"invalid topic spec {item!r}: partitions must be an integer"
            ) from exc
        if partitions < 1:
            raise ValueError(f"invalid topic spec {item!r}: partitions must be positive")

        configs = dict(default_configs)
        if separator:
            if not configs_text:
                raise ValueError(f"invalid topic spec {item!r}: empty topic configs")
            for pair in configs_text.split(","):
                key, config_separator, value = pair.partition("=")
                if not key or not config_separator or not value:
                    raise ValueError(
                        f"invalid topic spec {item!r}: expected key=value in {pair!r}"
                    )
                configs[key] = value

        specs.append(TopicSpec(name=name, partitions=partitions, configs=configs))

    if not specs:
        raise ValueError("KAFKA_TOPICS must contain at least one topic")
    return specs


def wait_for_broker(admin: AdminClient) -> None:
    while True:
        try:
            admin.list_topics(timeout=BOOTSTRAP_TIMEOUT_SECONDS)
            return
        except KafkaException as exc:
            logger.info("Waiting for Kafka: %s", exc)
            time.sleep(BOOTSTRAP_RETRY_SECONDS)


def create_missing_topics(admin: AdminClient, specs: list[TopicSpec], replication_factor: int) -> None:
    existing = admin.list_topics(timeout=10).topics
    missing = [spec for spec in specs if spec.name not in existing]
    if not missing:
        return

    futures = admin.create_topics(
        [
            NewTopic(
                spec.name,
                num_partitions=spec.partitions,
                replication_factor=replication_factor,
                config=spec.configs,
            )
            for spec in missing
        ],
        operation_timeout=30,
    )
    for name, future in futures.items():
        try:
            future.result()
            logger.info("Created topic %s", name)
        except KafkaException as exc:
            error = exc.args[0] if exc.args else None
            if isinstance(error, KafkaError) and error.code() == KafkaError.TOPIC_ALREADY_EXISTS:
                logger.info("Topic %s already exists", name)
                continue
            raise


def ensure_partition_counts(admin: AdminClient, specs: list[TopicSpec]) -> None:
    partitions_by_topic = admin.list_topics(timeout=10).topics
    new_partitions = []
    for spec in specs:
        metadata = partitions_by_topic.get(spec.name)
        if metadata is None:
            raise RuntimeError(f"topic {spec.name} is missing after creation")
        current = len(metadata.partitions)
        if current < spec.partitions:
            logger.info(
                "Increasing partitions for topic %s from %s to %s",
                spec.name,
                current,
                spec.partitions,
            )
            new_partitions.append(NewPartitions(spec.name, spec.partitions))
        elif current > spec.partitions:
            logger.warning(
                "Topic %s has %s partitions, expected %s; not shrinking",
                spec.name,
                current,
                spec.partitions,
            )

    if not new_partitions:
        return
    futures = admin.create_partitions(new_partitions, operation_timeout=30)
    for name, future in futures.items():
        future.result()
        logger.info("Updated partitions for topic %s", name)


def apply_topic_configs(admin: AdminClient, specs: list[TopicSpec]) -> None:
    resources = [
        ConfigResource(
            RESOURCE_TOPIC,
            spec.name,
            incremental_configs=[
                ConfigEntry(key, value, incremental_operation=AlterConfigOpType.SET)
                for key, value in spec.configs.items()
            ],
        )
        for spec in specs
    ]
    futures = admin.incremental_alter_configs(resources)
    for name, future in futures.items():
        future.result()
        logger.info("Applied configs for topic %s", name)


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    bootstrap_servers = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "").strip()
    if not bootstrap_servers:
        logger.error("KAFKA_BOOTSTRAP_SERVERS is required")
        return 2

    default_configs = {
        "min.insync.replicas": os.environ.get("KAFKA_TOPIC_MIN_INSYNC_REPLICAS", "1")
    }
    try:
        specs = parse_topic_specs(os.environ.get("KAFKA_TOPICS", ""), default_configs)
        replication_factor = int(os.environ.get("KAFKA_TOPIC_REPLICATION_FACTOR", "1"))
    except ValueError as exc:
        logger.error("%s", exc)
        return 2
    if replication_factor < 1:
        logger.error("KAFKA_TOPIC_REPLICATION_FACTOR must be positive")
        return 2

    admin = AdminClient(
        {
            "bootstrap.servers": bootstrap_servers,
            "client.id": "kafka-topics-init",
            "socket.timeout.ms": 10000,
        }
    )
    wait_for_broker(admin)
    create_missing_topics(admin, specs, replication_factor)
    ensure_partition_counts(admin, specs)
    apply_topic_configs(admin, specs)
    logger.info("Kafka topics are ready: %s", ", ".join(spec.name for spec in specs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
