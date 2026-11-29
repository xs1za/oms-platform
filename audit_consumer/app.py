import json
import logging
import signal
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from kafka_consumer import AuditConsumer, DlqPublisher, FatalPipelineError
from metrics import REGISTRY
from opensearch_writer import OpenSearchWriter
from schema import AuditSchema
from settings import Settings


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in (
            "event",
            "topic",
            "group",
            "partition",
            "offset",
            "audit_id",
            "service",
            "failed_documents",
            "error",
        ):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())


class Health:
    def __init__(self) -> None:
        self._consumer: AuditConsumer | None = None

    def attach(self, consumer: AuditConsumer) -> None:
        self._consumer = consumer

    @property
    def healthy(self) -> bool:
        return True

    @property
    def ready(self) -> bool:
        return bool(self._consumer and self._consumer.ready)


def build_handler(health: Health):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API.
            if self.path == "/metrics":
                body = generate_latest(REGISTRY)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", CONTENT_TYPE_LATEST)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/healthz":
                self.send_response(HTTPStatus.OK if health.healthy else HTTPStatus.SERVICE_UNAVAILABLE)
                self.end_headers()
                return
            if self.path == "/readyz":
                self.send_response(HTTPStatus.OK if health.ready else HTTPStatus.SERVICE_UNAVAILABLE)
                self.end_headers()
                return
            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()

        def log_message(self, _format: str, *_args) -> None:
            return

    return Handler


def main() -> int:
    settings = Settings()
    configure_logging(settings.log_level)
    logger = logging.getLogger(__name__)
    schema = AuditSchema(settings.schema_path)
    writer = OpenSearchWriter(settings)
    dlq = DlqPublisher(settings)
    consumer = AuditConsumer(settings, schema, writer, dlq)
    health = Health()
    health.attach(consumer)

    server = ThreadingHTTPServer(("0.0.0.0", settings.metrics_port), build_handler(health))
    server_thread = threading.Thread(target=server.serve_forever, name="metrics-http", daemon=True)
    server_thread.start()

    stop_event = threading.Event()

    def stop(signum, _frame) -> None:
        logger.info(json.dumps({"event": "shutdown_requested", "signal": signum}))
        stop_event.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    try:
        consumer.run(stop_event)
    except FatalPipelineError as exc:
        logger.error(json.dumps({"event": "consumer_fatal", "error": str(exc)}))
        return 1
    finally:
        server.shutdown()
        server.server_close()
        writer.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
