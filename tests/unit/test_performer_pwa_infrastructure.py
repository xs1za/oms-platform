from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
GATEWAY_DIR = ROOT / "k8s" / "gateway"


def _resources(path: Path) -> list[dict]:
    return [resource for resource in yaml.safe_load_all(path.read_text(encoding="utf-8")) if resource]


def test_gateway_keeps_http_and_adds_tls_listener_for_kind() -> None:
    resources = _resources(GATEWAY_DIR / "gateway.yaml")
    gateway = next(resource for resource in resources if resource.get("kind") == "Gateway")
    listeners = {listener["name"]: listener for listener in gateway["spec"]["listeners"]}

    assert listeners["http"]["protocol"] == "HTTP"
    assert listeners["http"]["port"] == 80
    assert listeners["https"]["protocol"] == "HTTPS"
    assert listeners["https"]["port"] == 443
    assert listeners["https"]["tls"]["certificateRefs"][0]["name"] == "oms-gateway-tls"

    proxy = next(resource for resource in resources if resource.get("kind") == "EnvoyProxy")
    ports = proxy["spec"]["provider"]["kubernetes"]["envoyService"]["patch"]["value"]["spec"]["ports"]
    assert {port["port"]: port["nodePort"] for port in ports} == {80: 30080, 443: 30443}


def test_performer_pwa_route_is_https_only_and_sets_security_headers() -> None:
    routes = _resources(GATEWAY_DIR / "httproutes.yaml")
    route = next(resource for resource in routes if resource.get("metadata", {}).get("name") == "performer-pwa")

    assert route["spec"]["hostnames"] == ["pwa.oms.test"]
    assert route["spec"]["parentRefs"] == [{"name": "oms-gateway", "sectionName": "https"}]
    assert route["spec"]["rules"][0]["backendRefs"] == [{"name": "pwa", "port": 80}]

    headers = route["spec"]["rules"][0]["filters"][0]["responseHeaderModifier"]["set"]
    values = {header["name"]: header["value"] for header in headers}
    assert "frame-ancestors 'none'" in values["Content-Security-Policy"]
    assert "https://api.oms.test" in values["Content-Security-Policy"]
    assert values["Strict-Transport-Security"] == "max-age=31536000"
    assert values["X-Content-Type-Options"] == "nosniff"


def test_performer_pwa_origins_and_browser_headers_are_allowed() -> None:
    expected_origins = {
        "https://pwa.oms.test",
        "https://pwa.stg.oms.it-spectr.com",
        "https://pwa.oms.it-spectr.com",
        "http://localhost:8090",
    }
    anonymous = _resources(GATEWAY_DIR / "securitypolicy-cors.yaml")[0]["spec"]["cors"]
    protected = _resources(GATEWAY_DIR / "securitypolicy-jwt.yaml")[0]["spec"]["cors"]

    assert expected_origins.issubset(set(anonymous["allowOrigins"]))
    assert expected_origins.issubset(set(protected["allowOrigins"]))
    assert {"X-Next-Cursor", "Location", "Retry-After"}.issubset(set(protected["exposeHeaders"]))
    assert "*" not in anonymous["allowOrigins"]
    assert "*" not in protected["allowOrigins"]


