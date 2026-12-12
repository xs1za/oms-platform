import json
import os
import subprocess
import time
import urllib.error
import urllib.request

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("OMS_API_E2E_KIND") != "1",
    reason="set OMS_API_E2E_KIND=1 to run public/ops Kind checks",
)


def request(
    host: str,
    path: str,
    method: str = "GET",
    headers: dict | None = None,
    body: str | None = None,
):
    base = os.getenv("OMS_API_E2E_BASE_URL", "http://127.0.0.1")
    request_headers = {"Host": host, "Accept": "application/json"}
    request_headers.update(headers or {})
    data = body.encode("utf-8") if body is not None else None
    req = urllib.request.Request(base + path, method=method, headers=request_headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            response_body = response.read().decode("utf-8") or "{}"
            return response.status, json.loads(response_body)
    except urllib.error.HTTPError as exc:
        response_body = exc.read().decode("utf-8") or "{}"
        try:
            payload = json.loads(response_body)
        except json.JSONDecodeError:
            payload = {"raw": response_body}
        return exc.code, payload


def preflight(host: str, path: str, origin: str, requested_headers: str):
    base = os.getenv("OMS_API_E2E_BASE_URL", "http://127.0.0.1")
    req = urllib.request.Request(
        base + path,
        method="OPTIONS",
        headers={
            "Host": host,
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": requested_headers,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, response.headers
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers


def access_token() -> str:
    username = os.getenv("OMS_API_E2E_USERNAME")
    password = os.getenv("OMS_API_E2E_PASSWORD")
    if not username or not password:
        pytest.skip("set OMS_API_E2E_USERNAME and OMS_API_E2E_PASSWORD")
    return token_for(username, password)


def token_for(username: str, password: str) -> str:
    status, payload = request(
        "api.oms.test",
        "/v1/auth/token",
        method="POST",
        headers={"Content-Type": "application/json"},
        body=json.dumps({"username": username, "password": password}),
    )
    assert status == 200, payload
    token = payload.get("access_token")
    assert token
    return token


def test_public_health_is_not_gateway_404():
    status, _ = request("api.oms.test", "/health")
    assert status == 200


def test_public_and_ops_hosts_are_separated():
    ops_status, _ = request("api.oms.test", "/v1/reports/problem-events")
    api_status, _ = request("ops.oms.test", "/v1/people")
    assert ops_status == 404
    assert api_status == 404


def test_internal_routes_are_not_public():
    for path in (
        "/v1/internal/performers/sync",
        "/v1/internal/shifts",
        "/v1/external/assignment-stats",
        "/v1/auth/verify",
        "/oms2/health",
    ):
        status, _ = request("api.oms.test", path)
        assert status == 404, path


def test_anonymous_public_routes_reach_backend():
    status, _ = request(
        "api.oms.test",
        "/v1/auth/token",
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    assert status in {400, 401, 422}


def test_ops_problem_events_require_jwt():
    oms3_status, _ = request("ops.oms.test", "/v1/reports/problem-events")
    oms4_status, _ = request("ops.oms.test", "/v1/notifications/problem-events")
    assert oms3_status == 401
    assert oms4_status == 401


def test_ops_problem_events_accept_operator_jwt():
    token = access_token()
    headers = {"Authorization": f"Bearer {token}"}
    oms3_status, oms3_payload = request("ops.oms.test", "/v1/reports/problem-events", headers=headers)
    oms4_status, oms4_payload = request("ops.oms.test", "/v1/notifications/problem-events", headers=headers)
    assert oms3_status == 200, oms3_payload
    assert oms4_status == 200, oms4_payload


def test_ops_problem_events_reject_user_without_operator_role():
    username = os.getenv("OMS_API_E2E_NON_OPERATOR_USERNAME")
    password = os.getenv("OMS_API_E2E_NON_OPERATOR_PASSWORD")
    if not username or not password:
        pytest.skip("set OMS_API_E2E_NON_OPERATOR_USERNAME and OMS_API_E2E_NON_OPERATOR_PASSWORD")
    token = token_for(username, password)
    headers = {"Authorization": f"Bearer {token}"}
    oms3_status, _ = request("ops.oms.test", "/v1/reports/problem-events", headers=headers)
    oms4_status, _ = request("ops.oms.test", "/v1/notifications/problem-events", headers=headers)
    assert oms3_status == 403
    assert oms4_status == 403


def test_local_header_is_not_accepted_in_jwt_mode():
    status, _ = request(
        "ops.oms.test",
        "/v1/reports/problem-events",
        headers={"X-Operational-Role": "operations"},
    )
    assert status == 401


def test_protected_public_route_rejects_missing_jwt():
    status, payload = request("api.oms.test", "/v1/people")
    assert status == 401
    assert payload


def test_invalid_jwt_is_rejected():
    status, payload = request(
        "api.oms.test",
        "/v1/people",
        headers={"Authorization": "Bearer not-a-jwt"},
    )
    assert status == 401
    assert payload


def test_public_routes_reach_assigned_backends_with_user_jwt():
    token = access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    cases = [
        ("/v1/people", "GET", None, {200, 422}),
        ("/v1/people/1/performer-profile", "GET", None, {200, 404}),
        ("/v1/people/1/work-periods", "POST", "{}", {422}),
        ("/v1/work-periods", "GET", None, {404, 405}),
        ("/v1/report-tasks/not-a-real-task", "GET", None, {404}),
        ("/v1/notifications/email", "POST", "{}", {422}),
        ("/v1/performers/1", "GET", None, {404}),
        ("/v1/shifts", "POST", "{}", {422}),
        ("/v1/clients", "POST", "{}", {422}),
        ("/v1/timesheets", "POST", "{}", {422}),
    ]
    for path, method, body, expected in cases:
        status, payload = request(
            "api.oms.test",
            path,
            method=method,
            headers=headers,
            body=body,
        )
        assert status in expected, (path, status, payload)


def test_preflight_allows_service_token_header():
    status, headers = preflight(
        "api.oms.test",
        "/v1/shifts",
        "http://ops.oms.test:8088",
        "authorization,x-service-token",
    )
    assert status == 200
    assert headers.get("Access-Control-Allow-Origin") == "http://ops.oms.test:8088"
    allowed = {
        item.strip().lower()
        for item in (headers.get("Access-Control-Allow-Headers") or "").split(",")
    }
    assert "x-service-token" in allowed, headers.get("Access-Control-Allow-Headers")


def test_public_performer_route_is_not_reachable():
    token = access_token()
    status, payload = request(
        "api.oms.test",
        "/v1/performers/00000000-0000-0000-0000-000000000000",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert status == 404, payload

    anonymous_status, anonymous_payload = request(
        "api.oms.test",
        "/v1/performers/00000000-0000-0000-0000-000000000000",
    )
    assert anonymous_status == 404, anonymous_payload


def test_internal_performer_routes_are_not_reachable_on_api_host():
    token = access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    sync_status, sync_payload = request(
        "api.oms.test",
        "/v1/performers/sync",
        method="POST",
        headers=headers,
        body="{}",
    )
    by_person_status, by_person_payload = request(
        "api.oms.test",
        "/v1/performers/by-person/1",
        headers=headers,
    )
    assert sync_status in {404, 405}, (sync_status, sync_payload)
    assert by_person_status == 404, (by_person_status, by_person_payload)


@pytest.mark.skipif(
    not os.getenv("OMS_API_E2E_SERVICE_TOKEN"),
    reason="set OMS_API_E2E_SERVICE_TOKEN to check the public performer route is gone",
)
def test_public_performer_route_is_not_reachable_with_service_token():
    token = access_token()
    status, payload = request(
        "api.oms.test",
        "/v1/performers/00000000-0000-0000-0000-000000000000",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Service-Token": os.environ["OMS_API_E2E_SERVICE_TOKEN"],
        },
    )
    assert status == 404, payload


def test_shift_offer_route_is_anonymous():
    status, payload = request("api.oms.test", "/v1/shift-offers/not-a-real-token")
    assert status == 404, payload
    assert payload["detail"]["code"] == "offer_token_not_found", payload


@pytest.mark.skipif(
    os.getenv("OMS_API_E2E_DISRUPTIVE") != "1",
    reason="set OMS_API_E2E_DISRUPTIVE=1 to stop OMS1 during the check",
)
def test_cached_jwks_survives_oms1_outage():
    token = access_token()
    headers = {"Authorization": f"Bearer {token}"}
    warm_status, warm_payload = request("api.oms.test", "/v1/people", headers=headers)
    assert warm_status in {200, 422}, warm_payload

    subprocess.run(
        ["kubectl", "-n", "oms", "scale", "deploy/oms1", "--replicas=0"],
        check=True,
        capture_output=True,
    )
    try:
        time.sleep(5)
        status, payload = request("api.oms.test", "/v1/people", headers=headers)
        assert status == warm_status, payload
        assert status in {200, 422}, payload
    finally:
        subprocess.run(
            ["kubectl", "-n", "oms", "scale", "deploy/oms1", "--replicas=1"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            [
                "kubectl",
                "-n",
                "oms",
                "rollout",
                "status",
                "deploy/oms1",
                "--timeout=180s",
            ],
            check=True,
            capture_output=True,
        )
