from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
from e2e_support import wait_until

COMPOSE_FILE = Path(__file__).with_name("docker-compose.oms5.yml")


@dataclass
class DockerStack:
    project: str
    env: dict[str, str]
    app_url: str
    database_url: str
    fake_oms1_url: str

    def compose(self, *args: str, stdin: str | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["docker", "compose", "-p", self.project, "-f", str(COMPOSE_FILE), *args],
            check=False,
            env=self.env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def db_one(self, query: str, params: tuple = ()) -> tuple:
        with psycopg.connect(self.database_url, autocommit=True) as connection, connection.cursor() as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()

    def db_execute(self, query: str, params: tuple = ()) -> None:
        with psycopg.connect(self.database_url, autocommit=True) as connection, connection.cursor() as cursor:
            cursor.execute(query, params)

    def kafka(self, script: str, args: list[str], stdin: str | None = None, timeout: int = 90) -> subprocess.CompletedProcess:
        return self.compose("exec", "-T", "kafka", f"/opt/kafka/bin/{script}", *args, stdin=stdin, timeout=timeout)

    def wait_kafka(self, timeout: int = 120) -> None:
        wait_until(
            lambda: self.kafka(
                "kafka-broker-api-versions.sh",
                ["--bootstrap-server", "localhost:9092"],
                timeout=25,
            ).returncode == 0,
            timeout=timeout,
            interval=2,
            description="Kafka broker readiness",
        )

    def outbox_rows(self, assignment_id: str) -> list[dict[str, Any]]:
        with psycopg.connect(self.database_url, autocommit=True) as connection, connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT topic, event_type, person_id, assignment_id, aggregate_version,
                       payload, published_at, attempts
                FROM operations_outbox
                WHERE assignment_id = %s
                ORDER BY created_at, id
                """,
                (assignment_id,),
            )
            rows = cursor.fetchall()
        return [
            {
                "topic": row[0],
                "event_type": row[1],
                "person_id": row[2],
                "assignment_id": row[3],
                "aggregate_version": row[4],
                "payload": row[5],
                "published_at": row[6],
                "attempts": row[7],
            }
            for row in rows
        ]

    def wait_published(
        self,
        assignment_id: str,
        event_type: str,
        *,
        topic: str | None = None,
        timeout: int = 90,
    ) -> dict[str, Any]:
        def find() -> dict[str, Any] | None:
            rows = [
                row
                for row in self.outbox_rows(assignment_id)
                if row["event_type"] == event_type and (topic is None or row["topic"] == topic)
            ]
            return rows[0] if rows and rows[0]["published_at"] else None

        description = f"{event_type} publication" + (f" on {topic}" if topic else "")
        return wait_until(find, timeout=timeout, interval=1, description=description)

    def outbox_state(
        self,
        assignment_id: str,
        event_type: str,
        *,
        topic: str | None = None,
    ) -> tuple:
        if topic is None:
            return self.db_one(
                """
                SELECT attempts, published_at
                FROM operations_outbox
                WHERE assignment_id = %s AND event_type = %s
                """,
                (assignment_id, event_type),
            )
        return self.db_one(
            """
            SELECT attempts, published_at
            FROM operations_outbox
            WHERE assignment_id = %s AND event_type = %s AND topic = %s
            """,
            (assignment_id, event_type, topic),
        )

    def count_campaign_rows(self, shift_id: str) -> tuple[int, int]:
        campaigns = self.db_one("SELECT count(*) FROM offer_campaigns WHERE shift_id = %s", (shift_id,))[0]
        offers = self.db_one("SELECT count(*) FROM shift_offers WHERE shift_id = %s", (shift_id,))[0]
        return int(campaigns), int(offers)

    def count_outbox_for_shift(self, shift_id: str) -> int:
        return int(
            self.db_one(
                "SELECT count(*) FROM operations_outbox WHERE payload->'payload'->>'shift_id' = %s",
                (shift_id,),
            )[0]
        )

    def assignment_row(self, assignment_id: str) -> tuple:
        return self.db_one(
            "SELECT engagement_type, completed_at FROM shift_assignments WHERE id = %s",
            (assignment_id,),
        )

    def consumed_messages(self, topic: str, timeout_ms: int = 8000) -> list[tuple[str | None, dict[str, Any]]]:
        result = self.kafka(
            "kafka-console-consumer.sh",
            [
                "--bootstrap-server", "localhost:9092",
                "--topic", topic,
                "--from-beginning",
                "--timeout-ms", str(timeout_ms),
                "--property", "print.key=true",
                "--property", "key.separator=|",
            ],
            timeout=timeout_ms // 1000 + 60,
        )
        messages: list[tuple[str | None, dict[str, Any]]] = []
        for line in result.stdout.splitlines():
            key, separator, value = line.strip().partition("|")
            if not separator:
                continue
            try:
                messages.append((key, json.loads(value)))
            except ValueError:
                continue
        return messages
