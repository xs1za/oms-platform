import ipaddress
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
GATEWAY_DIR = ROOT / "k8s" / "gateway"
OVERLAYS_DIR = ROOT / "k8s" / "gateway-overlays"

EXPECTED_PWA_ORIGINS = {
    "https://pwa.oms.test",
    "https://pwa.stg.oms.it-spectr.com",
    "https://pwa.oms.it-spectr.com",
    "http://localhost:8090",
}
EXPECTED_BROWSER_HEADERS = {
    "X-Next-Cursor",
    "Location",
    "Retry-After",
}
KIND_CLUSTER_NETWORKS = {
    ipaddress.ip_network("10.96.0.0/12"),
    ipaddress.ip_network("10.244.0.0/16"),
    ipaddress.ip_network("172.18.0.0/16"),
}
PWA_SECURITY_HEADERS = {
    "Content-Security-Policy",
    "Strict-Transport-Security",
    "X-Content-Type-Options",
}


def _resources(path: Path) -> list[dict]:
    return [resource for resource in yaml.safe_load_all(path.read_text(encoding="utf-8")) if resource]


def _resource(path: Path, kind: str, name: str) -> dict:
    return next(
        resource
        for resource in _resources(path)
        if resource.get("kind") == kind and resource.get("metadata", {}).get("name") == name
    )


def _all_keys(value: object) -> set[str]:
    if isinstance(value, dict):
        keys = set(value)
        for item in value.values():
            keys.update(_all_keys(item))
        return keys
    if isinstance(value, list):
        keys: set[str] = set()
        for item in value:
            keys.update(_all_keys(item))
        return keys
    return set()


def _listener_replace_value(patch_path: Path) -> dict:
    operations = yaml.safe_load(patch_path.read_text(encoding="utf-8"))
    replace = next(
        operation
        for operation in operations
        if operation.get("op") == "replace" and operation.get("path") == "/spec/listeners"
    )
    listeners = replace["value"]
    assert len(listeners) == 1
    return listeners[0]


def _pwa_headers(route: dict) -> dict[str, list[str]]:
    filters = route["spec"]["rules"][0]["filters"]
    header_filter = next(item for item in filters if item["type"] == "ResponseHeaderModifier")
    modifier = header_filter["responseHeaderModifier"]
    assert set(modifier) == {"set"}
    headers: dict[str, list[str]] = {}
    for header in modifier["set"]:
        headers.setdefault(header["name"], []).append(header["value"])
    return headers


def test_gateway_keeps_http_and_adds_tls_listener_for_kind() -> None:
    resources = _resources(GATEWAY_DIR / "gateway.yaml")
    gateway = next(resource for resource in resources if resource.get("kind") == "Gateway")
    listeners = {listener["name"]: listener for listener in gateway["spec"]["listeners"]}

    assert listeners["http"]["protocol"] == "HTTP"
    assert listeners["http"]["port"] == 80
    assert listeners["https"]["protocol"] == "HTTPS"
    assert listeners["https"]["port"] == 443
    assert listeners["https"]["hostname"] == "*.oms.test"
    assert listeners["https"]["tls"]["certificateRefs"][0]["name"] == "oms-gateway-tls"
    assert listeners["https"]["allowedRoutes"]["namespaces"]["from"] == "Same"

    proxy = next(resource for resource in resources if resource.get("kind") == "EnvoyProxy")
    ports = proxy["spec"]["provider"]["kubernetes"]["envoyService"]["patch"]["value"]["spec"]["ports"]
    assert {port["port"]: port["nodePort"] for port in ports} == {80: 30080, 443: 30443}


def test_kind_api_routes_keep_http_without_redirect_and_attach_to_https() -> None:
    routes = _resources(GATEWAY_DIR / "httproutes.yaml")
    for name in ("oms-api", "oms-api-anonymous"):
        route = next(resource for resource in routes if resource["metadata"]["name"] == name)
        assert "api.oms.test" in route["spec"]["hostnames"]
        assert route["spec"]["parentRefs"] == [{"name": "oms-gateway"}]

    def filter_types(value: object) -> set[str]:
        types: set[str] = set()
        if isinstance(value, dict):
            if isinstance(value.get("type"), str):
                types.add(value["type"])
            for item in value.values():
                types.update(filter_types(item))
        elif isinstance(value, list):
            for item in value:
                types.update(filter_types(item))
        return types

    assert "RequestRedirect" not in filter_types(routes)


def test_performer_pwa_route_is_https_only_and_sets_security_headers_once() -> None:
    route = _resource(GATEWAY_DIR / "httproutes.yaml", "HTTPRoute", "performer-pwa")

    assert route["spec"]["hostnames"] == ["pwa.oms.test"]
    assert route["spec"]["parentRefs"] == [{"name": "oms-gateway", "sectionName": "https"}]
    assert route["spec"]["rules"][0]["backendRefs"] == [{"name": "pwa", "port": 80}]

    headers = _pwa_headers(route)
    assert set(headers) == PWA_SECURITY_HEADERS
    assert all(len(values) == 1 for values in headers.values())
    content_security_policy = headers["Content-Security-Policy"][0]
    assert "frame-ancestors 'none'" in content_security_policy
    assert "connect-src 'self' https://api.oms.test;" in content_security_policy
    assert headers["Strict-Transport-Security"] == ["max-age=31536000"]
    assert headers["X-Content-Type-Options"] == ["nosniff"]


def test_performer_pwa_origins_and_browser_headers_are_allowed_without_wildcards() -> None:
    anonymous = _resource(GATEWAY_DIR / "securitypolicy-cors.yaml", "SecurityPolicy", "oms-web-cors")
    protected = _resource(GATEWAY_DIR / "securitypolicy-jwt.yaml", "SecurityPolicy", "oms-api-jwt")

    for policy in (anonymous, protected):
        cors = policy["spec"]["cors"]
        assert EXPECTED_PWA_ORIGINS.issubset(set(cors["allowOrigins"]))
        assert "Idempotency-Key" in cors["allowHeaders"]
        assert EXPECTED_BROWSER_HEADERS.issubset(set(cors["exposeHeaders"]))
        assert cors["allowCredentials"] is True
        for field in ("allowOrigins", "allowMethods", "allowHeaders", "exposeHeaders"):
            assert "*" not in cors[field], (policy["metadata"]["name"], field)
        assert "basicAuth" not in policy["spec"]


def test_staging_and_production_overlays_use_exclusive_https_hosts_and_tls() -> None:
    base_kustomization = yaml.safe_load((GATEWAY_DIR / "Kustomization").read_text(encoding="utf-8"))
    assert set(base_kustomization["resources"]) == {
        "gateway.yaml",
        "httproutes.yaml",
        "securitypolicy-cors.yaml",
        "securitypolicy-jwt.yaml",
    }

    environments = {
        "staging": {
            "zone": "stg.oms.it-spectr.com",
            "api_host": "api.stg.oms.it-spectr.com",
            "ops_host": "ops.stg.oms.it-spectr.com",
            "pwa_host": "pwa.stg.oms.it-spectr.com",
            "tls_secret": "oms-gateway-staging-tls",
        },
        "production": {
            "zone": "oms.it-spectr.com",
            "api_host": "api.oms.it-spectr.com",
            "ops_host": "ops.oms.it-spectr.com",
            "pwa_host": "pwa.oms.it-spectr.com",
            "tls_secret": "oms-gateway-production-tls",
        },
    }

    for environment, values in environments.items():
        overlay_dir = OVERLAYS_DIR / environment
        kustomization = yaml.safe_load((overlay_dir / "kustomization.yaml").read_text(encoding="utf-8"))
        assert "../../gateway" in kustomization["resources"]

        listener = _listener_replace_value(overlay_dir / "gateway-patch.yaml")
        assert listener["name"] == "https"
        assert listener["protocol"] == "HTTPS"
        assert listener["port"] == 443
        assert listener["hostname"] == f"*.{values['zone']}"
        assert listener["tls"]["mode"] == "Terminate"
        assert listener["tls"]["certificateRefs"][0]["name"] == values["tls_secret"]
        assert listener["allowedRoutes"]["namespaces"]["from"] == "Same"

        gateway_operations = yaml.safe_load((overlay_dir / "gateway-patch.yaml").read_text(encoding="utf-8"))
        assert {"op": "remove", "path": "/spec/infrastructure"} in gateway_operations

        route_patches = _resources(overlay_dir / "routes-patch.yaml")
        deleted_routes = {
            route["metadata"]["name"] for route in route_patches if route.get("$patch") == "delete"
        }
        assert deleted_routes == {"prometheus", "kafka-ui", "rabbitmq", "mailhog"}
        hosts = {
            route["metadata"]["name"]: route["spec"]["hostnames"]
            for route in route_patches
            if route.get("$patch") != "delete"
        }
        assert hosts == {
            "oms-api": [values["api_host"]],
            "oms-api-anonymous": [values["api_host"]],
            "oms-ops": [values["ops_host"]],
            "oms-ops-health": [values["ops_host"]],
            "performer-pwa": [values["pwa_host"]],
        }

        pwa_patch = next(
            route
            for route in route_patches
            if route["metadata"]["name"] == "performer-pwa" and route.get("$patch") != "delete"
        )
        headers = _pwa_headers(pwa_patch)
        assert set(headers) == PWA_SECURITY_HEADERS
        assert all(len(header_values) == 1 for header_values in headers.values())
        assert (
            f"connect-src 'self' https://{values['api_host']};"
            in headers["Content-Security-Policy"][0]
        )
        assert pwa_patch["spec"]["rules"][0]["backendRefs"] == [{"name": "pwa", "port": 80}]


def test_staging_allowlist_is_route_level_deny_with_safe_explicit_cidrs() -> None:
    overlay_dir = OVERLAYS_DIR / "staging"
    policy_patches = _resources(overlay_dir / "policies-patch.yaml")
    assert {policy["metadata"]["name"] for policy in policy_patches} == {
        "oms-api-jwt",
        "oms-web-cors",
    }

    extra_policy = _resource(
        overlay_dir / "securitypolicy-staging-network-allowlist.yaml",
        "SecurityPolicy",
        "oms-staging-network-allowlist",
    )
    assert {
        (target["kind"], target["name"]) for target in extra_policy["spec"]["targetRefs"]
    } == {
        ("HTTPRoute", "performer-pwa"),
        ("HTTPRoute", "oms-ops-health"),
    }

    authorization_policies = [
        *[policy["spec"]["authorization"] for policy in policy_patches],
        extra_policy["spec"]["authorization"],
    ]
    cidr_sets = []
    for authorization in authorization_policies:
        assert authorization["defaultAction"] == "Deny"
        rules = authorization["rules"]
        assert len(rules) == 1
        assert rules[0]["action"] == "Allow"
        assert rules[0].get("operation") is None
        cidrs = rules[0]["principal"]["clientCIDRs"]
        assert cidrs
        cidr_sets.append(cidrs)
        for cidr in cidrs:
            assert "*" not in cidr
            network = ipaddress.ip_network(cidr, strict=True)
            assert network.prefixlen > 0
            assert not any(network.overlaps(cluster) for cluster in KIND_CLUSTER_NETWORKS)

    assert cidr_sets[0] == cidr_sets[1] == cidr_sets[2]


def test_gateway_resources_never_use_basic_auth_or_wildcard_origins() -> None:
    paths = [
        *GATEWAY_DIR.glob("*.yaml"),
        *OVERLAYS_DIR.glob("*/*.yaml"),
    ]
    for path in paths:
        for resource in _resources(path):
            if not isinstance(resource, dict):
                continue
            assert "basicAuth" not in _all_keys(resource), path
            cors = resource.get("spec", {}).get("cors") if resource.get("kind") == "SecurityPolicy" else None
            if cors:
                assert "*" not in cors.get("allowOrigins", []), path
