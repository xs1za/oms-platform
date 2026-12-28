import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

PERSON_ID = int(os.environ.get("E2E_OPERATOR_PERSON_ID", "424242"))
KID = "e2e-oms1-key"
ISSUER = "urn:it-spectr:oms1"
AUDIENCE = "oms-api"

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC_JWK = json.loads(RSAAlgorithm.to_jwk(PRIVATE_KEY.public_key()))
PUBLIC_JWK.update({"kid": KID, "use": "sig", "alg": "RS256"})

PRINCIPAL = {
    "active": True,
    "type": "user",
    "subject": "e2e.operator",
    "user_id": "00000000-0000-4000-8000-000000000001",
    "person_id": PERSON_ID,
    "display_name": "E2E Operator",
    "roles": ["manager"],
    "scopes": ["operations"],
    "organization_id": None,
    "auth_version": 1,
}


def access_token() -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": PRINCIPAL["subject"],
        "uid": PRINCIPAL["user_id"],
        "typ": "user",
        "person_id": PERSON_ID,
        "display_name": PRINCIPAL["display_name"],
        "roles": PRINCIPAL["roles"],
        "scopes": PRINCIPAL["scopes"],
        "organization_id": None,
        "auth_version": 1,
        "iat": now,
        "exp": now + 3600,
    }
    return jwt.encode(claims, PRIVATE_KEY, algorithm="RS256", headers={"kid": KID})


def service_access_token() -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": "OMS5",
        "sub": "OMS5",
        "typ": "service",
        "roles": [],
        "scopes": ["employees:blocking:read"],
        "iat": now,
        "exp": now + 3600,
    }
    return jwt.encode(claims, PRIVATE_KEY, algorithm="RS256", headers={"kid": KID})


class Handler(BaseHTTPRequestHandler):
    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/auth/verify"):
            self._json(200, PRINCIPAL)
            return
        if self.path.startswith("/.well-known/jwks.json"):
            self._json(200, {"keys": [PUBLIC_JWK]})
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length:
            self.rfile.read(length)
        if self.path.startswith("/auth/token"):
            self._json(
                200,
                {
                    "access_token": access_token(),
                    "token_type": "bearer",
                    "expires_at": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600)
                    ),
                },
            )
            return
        if self.path.startswith("/auth/service-token"):
            self._json(
                200,
                {
                    "access_token": service_access_token(),
                    "token_type": "bearer",
                    "expires_at": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600)
                    ),
                },
            )
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
