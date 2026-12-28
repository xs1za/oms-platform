import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer

BOOKING_STATE_PATH = re.compile(r"^/api/v1/internal/people/(\d+)/booking-state$")


class Handler(BaseHTTPRequestHandler):
    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"status": "ok"})
            return
        match = BOOKING_STATE_PATH.match(self.path.split("?", 1)[0])
        if match is not None:
            authorization = self.headers.get("Authorization", "")
            if not authorization.startswith("Bearer ") or not authorization[7:].strip():
                self._json(401, {"detail": {"code": "unauthorized"}})
                return
            self._json(
                200,
                {
                    "person_id": match.group(1),
                    "rating": 4.0,
                    "booking_blocked": False,
                    "block_reason": None,
                    "rating_updated_at": None,
                },
            )
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()
