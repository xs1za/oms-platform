import ipaddress
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
GATEWAY_DIR = ROOT / "k8s" / "gateway"
OVERLAYS_DIR = ROOT / "k8s" / "gateway-overlays"

KIND_PWA_ORIGINS = {
    "https://pwa.oms.test",
    "http://localhost:8090",
    "http://127.0.0.1:8090",
}
KIND_SWAGGER_PUBLIC_ORIGINS = {
    "http://localhost:8088",
    "http://127.0.0.1:8088",
    "http://ops.oms.test:8088",
}
KIND_SWAGGER_OPS_ORIGINS = {
    "http://localhost:8089",
    "http://127.0.0.1:8089",
    "http://api.oms.test:8089",
}
KIND_WEB_CORS_ORIGINS = (
    KIND_SWAGGER_PUBLIC_ORIGINS | KIND_SWAGGER_OPS_ORIGINS | KIND_PWA_ORIGINS
)
KIND_API_JWT_ORIGINS = KIND_SWAGGER_PUBLIC_ORIGINS | KIND_PWA_ORIGINS
ENVIRONMENT_PWA_ORIGINS = {
    "staging": "https://pwa.stg.oms.it-spectr.com",
    "production": "https://pwa.oms.it-spectr.com",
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
STAGING_ALLOWLIST_SENTINELS = [
    "__STAGING_ALLOWLIST_IPV4_CIDR__",
    "__STAGING_ALLOWLIST_IPV6_CIDR__",
]
STAGING_POLICY_NAMES = {
    "oms-api-jwt",
    "oms-web-cors",
    "oms-staging-network-allowlist",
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


def _assert_cors_policy(policy: dict, expected_origins: set[str]) -> None:
    cors = policy["spec"]["cors"]
    assert set(cors["allowOrigins"]) == expected_origins
    assert len(cors["allowOrigins"]) == len(expected_origins)
    assert "Idempotency-Key" in cors["allowHeaders"]
    assert EXPECTED_BROWSER_HEADERS.issubset(set(cors["exposeHeaders"]))
    assert cors["allowCredentials"] is True
    for field in ("allowOrigins", "allowMethods", "allowHeaders", "exposeHeaders"):
        assert "*" not in cors[field], (policy["metadata"]["name"], field)
    assert "basicAuth" not in policy["spec"]


def _allowlist_config() -> dict:
    return _resource(
        OVERLAYS_DIR / "staging" / "network-allowlist-config.yaml",
        "ConfigMap",
        "oms-staging-network-allowlist-config",
    )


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


def test_kind_cors_origins_are_exact_and_exclude_other_environments() -> None:
    anonymous = _resource(GATEWAY_DIR / "securitypolicy-cors.yaml", "SecurityPolicy", "oms-web-cors")
    protected = _resource(GATEWAY_DIR / "securitypolicy-jwt.yaml", "SecurityPolicy", "oms-api-jwt")

    _assert_cors_policy(anonymous, KIND_WEB_CORS_ORIGINS)
    _assert_cors_policy(protected, KIND_API_JWT_ORIGINS)

    other_environment_origins = set(ENVIRONMENT_PWA_ORIGINS.values())
    for policy in (anonymous, protected):
        assert not other_environment_origins & set(policy["spec"]["cors"]["allowOrigins"])


def test_overlays_replace_cors_origins_with_their_own_pwa_origin_only() -> None:
    for environment, expected_origin in ENVIRONMENT_PWA_ORIGINS.items():
        overlay_dir = OVERLAYS_DIR / environment
        kustomization = yaml.safe_load((overlay_dir / "kustomization.yaml").read_text(encoding="utf-8"))
        assert "policies-patch.yaml" in {
            patch["path"] for patch in kustomization["patches"] if isinstance(patch, dict) and "path" in patch
        }

        policy_patches = _resources(overlay_dir / "policies-patch.yaml")
        assert {policy["metadata"]["name"] for policy in policy_patches} == {
            "oms-api-jwt",
            "oms-web-cors",
        }
        for policy in policy_patches:
            origins = policy["spec"]["cors"]["allowOrigins"]
            assert origins == [expected_origin]
            assert "*" not in origins
            assert "http://localhost:8090" not in origins
            assert not set(KIND_PWA_ORIGINS) & set(origins) - {expected_origin}
            assert not (set(ENVIRONMENT_PWA_ORIGINS.values()) - {expected_origin}) & set(origins)

    all_pwa_origins = KIND_PWA_ORIGINS | set(ENVIRONMENT_PWA_ORIGINS.values())
    assert {
        "https://pwa.oms.test",
        "https://pwa.stg.oms.it-spectr.com",
        "https://pwa.oms.it-spectr.com",
        "http://localhost:8090",
    }.issubset(all_pwa_origins)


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


def test_staging_allowlist_is_single_source_fail_closed_and_isolated_from_kind() -> None:
    config = _allowlist_config()
    assert config["metadata"]["namespace"] == "oms"
    data = config["data"]
    assert set(data) == {"ipv4Cidr", "ipv6Cidr"}

    cidrs = [data["ipv4Cidr"], data["ipv6Cidr"]]
    versions = set()
    for cidr in cidrs:
        assert "*" not in cidr
        network = ipaddress.ip_network(cidr, strict=True)
        versions.add(network.version)
        assert network.prefixlen > 0
        assert not any(network.overlaps(cluster) for cluster in KIND_CLUSTER_NETWORKS)
    assert versions == {4, 6}

    policies_patch = _resources(OVERLAYS_DIR / "staging" / "policies-patch.yaml")
    assert {policy["metadata"]["name"] for policy in policies_patch} == {
        "oms-api-jwt",
        "oms-web-cors",
    }
    extra_policy = _resource(
        OVERLAYS_DIR / "staging" / "securitypolicy-staging-network-allowlist.yaml",
        "SecurityPolicy",
        "oms-staging-network-allowlist",
    )
    assert {
        (target["kind"], target["name"]) for target in extra_policy["spec"]["targetRefs"]
    } == {
        ("HTTPRoute", "performer-pwa"),
        ("HTTPRoute", "oms-ops-health"),
    }

    for policy in [*policies_patch, extra_policy]:
        authorization = policy["spec"]["authorization"]
        assert authorization["defaultAction"] == "Deny"
        rules = authorization["rules"]
        assert len(rules) == 1
        assert rules[0]["action"] == "Allow"
        assert rules[0].get("operation") is None
        assert rules[0]["principal"]["clientCIDRs"] == STAGING_ALLOWLIST_SENTINELS

    for policy_path in [
        OVERLAYS_DIR / "staging" / "policies-patch.yaml",
        OVERLAYS_DIR / "staging" / "securitypolicy-staging-network-allowlist.yaml",
    ]:
        text = policy_path.read_text(encoding="utf-8")
        for cidr in cidrs:
            assert cidr not in text, policy_path

    kustomization = yaml.safe_load(
        (OVERLAYS_DIR / "staging" / "kustomization.yaml").read_text(encoding="utf-8")
    )
    assert "network-allowlist-config.yaml" in kustomization["resources"]
    replacements = kustomization["replacements"]
    assert len(replacements) == 2
    expected_fields = {
        "data.ipv4Cidr": "spec.authorization.rules.0.principal.clientCIDRs.0",
        "data.ipv6Cidr": "spec.authorization.rules.0.principal.clientCIDRs.1",
    }
    for replacement in replacements:
        source = replacement["source"]
        assert source["kind"] == "ConfigMap"
        assert source["name"] == "oms-staging-network-allowlist-config"
        expected_path = expected_fields[source["fieldPath"]]
        targets = replacement["targets"]
        assert {target["select"]["name"] for target in targets} == STAGING_POLICY_NAMES
        for target in targets:
            assert target["select"]["kind"] == "SecurityPolicy"
            assert target["fieldPaths"] == [expected_path]


def _kustomize_binary() -> str | None:
    return shutil.which("kubectl") or shutil.which("kustomize")


def _render_overlay(environment: str) -> list[dict]:
    binary = _kustomize_binary()
    if binary is None:
        pytest.skip("kubectl/kustomize is not installed")
    overlay_dir = OVERLAYS_DIR / environment
    if Path(binary).stem == "kubectl":
        command = [binary, "kustomize", str(overlay_dir)]
    else:
        command = [binary, "build", str(overlay_dir)]
    completed = subprocess.run(command, check=True, capture_output=True, text=True)
    return [resource for resource in yaml.safe_load_all(completed.stdout) if resource]


def test_rendered_staging_overlay_uses_configmap_cidrs_and_own_origins() -> None:
    data = _allowlist_config()["data"]
    expected_cidrs = [data["ipv4Cidr"], data["ipv6Cidr"]]
    rendered = _render_overlay("staging")
    policies = {
        resource["metadata"]["name"]: resource
        for resource in rendered
        if resource.get("kind") == "SecurityPolicy"
    }
    assert set(policies) == STAGING_POLICY_NAMES
    for name, policy in policies.items():
        authorization = policy["spec"]["authorization"]
        assert authorization["defaultAction"] == "Deny"
        assert authorization["rules"][0]["principal"]["clientCIDRs"] == expected_cidrs, name
    for name in ("oms-api-jwt", "oms-web-cors"):
        assert policies[name]["spec"]["cors"]["allowOrigins"] == [
            ENVIRONMENT_PWA_ORIGINS["staging"]
        ]


def test_rendered_production_overlay_uses_own_origins_only() -> None:
    rendered = _render_overlay("production")
    policies = {
        resource["metadata"]["name"]: resource
        for resource in rendered
        if resource.get("kind") == "SecurityPolicy"
    }
    assert set(policies) == {"oms-api-jwt", "oms-web-cors"}
    for name, policy in policies.items():
        assert policy["spec"]["cors"]["allowOrigins"] == [
            ENVIRONMENT_PWA_ORIGINS["production"]
        ], name
        assert "authorization" not in policy["spec"], name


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
