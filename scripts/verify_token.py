#!/usr/bin/env python3
"""Verify an OMS1 access token against the JWKS endpoint or the /auth/verify API.

OMS1 issues RS256 tokens. A shared secret (JWT_SECRET_KEY) cannot verify them,
so signature checks need the public key published at
``/.well-known/jwks.json``.

Examples:
    # Offline check without a cluster: derive the public key from the local env file
    python platform/scripts/verify_token.py --token token.txt --env-file .env.k8s.oms1

    # Offline check against JWKS fetched through a port-forward
    kubectl -n oms port-forward svc/oms1 8001:80
    python platform/scripts/verify_token.py --token token.txt

    # Live check: ask OMS1 whether the token is still accepted (user active,
    # auth_version matches, roles not revoked)
    python platform/scripts/verify_token.py --token token.txt \\
        --verify-url http://127.0.0.1:8001/auth/verify

The script exits with 0 when the token is valid and 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TOKEN = ROOT / "token.txt"
DEFAULT_JWKS_URL = "http://127.0.0.1:8001/.well-known/jwks.json"
DEFAULT_ISSUER = "urn:it-spectr:oms1"


def read_token(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise SystemExit(f"cannot read token file {path}: {exc}") from exc


def fetch_json(url: str, token: str | None = None) -> tuple[int, Any]:
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = body
        return exc.code, payload
    except urllib.error.URLError as exc:
        raise SystemExit(f"cannot reach {url}: {exc.reason}") from exc


def select_key(token: str, jwks: dict[str, Any]) -> dict[str, Any]:
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    if not kid:
        raise SystemExit("token header has no kid, cannot pick a JWKS key")
    for key in jwks.get("keys", []):
        if key.get("kid") == kid:
            return key
    available = ", ".join(key.get("kid", "?") for key in jwks.get("keys", []))
    raise SystemExit(f"kid {kid} is not present in JWKS. Available: {available or 'none'}")


def load_env_value(path: Path, name: str) -> str | None:
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return None


def public_key_from_env(env_path: Path) -> Any:
    """Derive the RSA public key from JWT_PRIVATE_KEY in a local env file."""

    pem = load_env_value(env_path, "JWT_PRIVATE_KEY")
    if not pem and (pem_path := load_env_value(env_path, "JWT_PRIVATE_KEY_PATH")):
        try:
            pem = Path(pem_path).read_text(encoding="utf-8")
        except OSError as exc:
            raise SystemExit(f"cannot read JWT_PRIVATE_KEY_PATH {pem_path}: {exc}") from exc
    if not pem:
        raise SystemExit(f"{env_path} has no JWT_PRIVATE_KEY or JWT_PRIVATE_KEY_PATH")
    # Env files keep newlines escaped as the two characters "\n".
    pem = pem.replace("\\n", "\n")
    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except ValueError as exc:
        raise SystemExit(f"JWT_PRIVATE_KEY in {env_path} is not a valid PEM private key: {exc}") from exc
    return key.public_key()


def print_claims(claims: dict[str, Any]) -> None:
    print("claims:")
    print(json.dumps(claims, indent=2, ensure_ascii=False, sort_keys=True))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--token", type=Path, default=DEFAULT_TOKEN, help="file containing the JWT")
    parser.add_argument(
        "--jwks",
        default=DEFAULT_JWKS_URL,
        help=f"JWKS URL (default: {DEFAULT_JWKS_URL})",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="local env file with JWT_PRIVATE_KEY; verify offline without a JWKS request",
    )
    parser.add_argument("--issuer", default=DEFAULT_ISSUER, help="expected iss claim")
    parser.add_argument(
        "--audience",
        default=None,
        help="expected aud claim, checked only when this option is given",
    )
    parser.add_argument(
        "--verify-url",
        default=None,
        help="OMS1 /auth/verify URL for a live check (e.g. http://127.0.0.1:8001/auth/verify)",
    )
    parser.add_argument("--no-exp-check", action="store_true", help="skip exp verification")
    args = parser.parse_args()

    token = read_token(args.token)
    if not token:
        raise SystemExit(f"token file {args.token} is empty")

    header = jwt.get_unverified_header(token)
    print(f"alg: {header.get('alg')}  kid: {header.get('kid')}  typ: {header.get('typ')}")

    if header.get("alg") != "RS256":
        raise SystemExit(
            f"token uses {header.get('alg')}, OMS1 signs tokens with RS256; "
            "a shared secret cannot verify this token"
        )

    if args.env_file:
        public_key = public_key_from_env(args.env_file)
        print(f"key source: {args.env_file}")
    else:
        status, jwks = fetch_json(args.jwks)
        if status != 200 or not isinstance(jwks, dict):
            raise SystemExit(f"JWKS request failed with status {status}: {jwks}")
        jwk = select_key(token, jwks)
        public_key = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        print(f"key source: {args.jwks}")

    options = {"verify_aud": args.audience is not None}
    if args.no_exp_check:
        options["verify_exp"] = False

    try:
        claims = jwt.decode(
            token,
            public_key,
            algorithms=["RS256"],
            issuer=args.issuer,
            audience=args.audience,
            options=options,
        )
    except jwt.ExpiredSignatureError as exc:
        print(f"INVALID: token expired ({exc})")
        return 1
    except jwt.InvalidTokenError as exc:
        print(f"INVALID: {exc}")
        return 1

    print("signature: valid")
    print_claims(claims)

    if not args.verify_url:
        return 0

    status, payload = fetch_json(args.verify_url, token)
    print(f"GET {args.verify_url} -> {status}")
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
