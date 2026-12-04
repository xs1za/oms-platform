import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

PERSON_ID = os.environ.get("E2E_OPERATOR_PERSON_ID", "424242")
PRINCIPAL = {
    "active": True,
    "type": "user",
    "user_id": "00000000-0000-4000-8000-000000000001",
    "person_id": PERSON_ID,
    "display_name": "E2E Operator",
    "roles": ["manager"],
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/auth/verify"):
            body = json.dumps(PRINCIPAL).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
