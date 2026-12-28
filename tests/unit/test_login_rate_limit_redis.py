import yaml
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
METRICS_SELECTOR = 'kubernetes_service="oms1-login-rate-limit-redis-metrics"'


def _resources(path: Path) -> list[dict]:
    return [resource for resource in yaml.safe_load_all(path.read_text(encoding="utf-8")) if resource]


def _prometheus_rules() -> dict[str, dict]:
    prometheus = next(
        resource
        for resource in _resources(ROOT / "k8s" / "prometheus.yaml")
        if resource.get("metadata", {}).get("name") == "prometheus-rules"
    )
    nested = yaml.safe_load(prometheus["data"]["redis-login-rate-limit.yml"])
    return {
        rule["alert"]: rule
        for group in nested["groups"]
        for rule in group["rules"]
    }


def test_login_rate_limit_redis_is_internal_authenticated_and_noeviction() -> None:
    path = ROOT / "k8s" / "redis-login-rate-limit.yaml"
    resources = _resources(path)
    by_kind = {resource["kind"]: resource for resource in resources if resource["kind"] != "Service"}
    assert set(by_kind) == {"Deployment", "NetworkPolicy"}
    assert all(resource["spec"].get("type") == "ClusterIP" for resource in resources if resource["kind"] == "Service")

    deployment = by_kind["Deployment"]
    pod_spec = deployment["spec"]["template"]["spec"]
    redis = next(container for container in pod_spec["containers"] if container["name"] == "redis")
    exporter = next(container for container in pod_spec["containers"] if container["name"] == "redis-exporter")
    script = "\n".join(redis["args"])

    assert deployment["spec"]["replicas"] == 1
    assert redis["command"] == ["sh", "-ec"]
    assert "--requirepass" not in " ".join(redis["command"] + redis["args"])
    assert "$(REDIS_PASSWORD)" not in script
    assert "umask 077" in script
    assert 'requirepass "%s"' in script
    assert "maxmemory 384mb" in script
    assert "maxmemory-policy noeviction" in script
    assert "exec redis-server /tmp/redis.conf" in script

    for container in (redis, exporter):
        env = {item["name"]: item for item in container.get("env", [])}
        secret_ref = env["REDIS_PASSWORD"]["valueFrom"]["secretKeyRef"]
        assert secret_ref == {"name": "oms1-login-rate-limit-redis", "key": "REDIS_PASSWORD"}
        assert "value" not in env["REDIS_PASSWORD"]

    assert "REDIS_PASSWORD" not in " ".join(exporter["args"])
    assert all("valueFrom" in env for container in (redis, exporter) for env in container.get("env", []))
    for probe_name in ("startupProbe", "readinessProbe", "livenessProbe"):
        probe_command = redis[probe_name]["exec"]["command"]
        assert 'REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli -h 127.0.0.1 ping | grep -q PONG' in probe_command

    assert not any(resource["kind"] == "Secret" for resource in resources)
    assert "REDIS_PASSWORD=" not in path.read_text(encoding="utf-8")

    policy = by_kind["NetworkPolicy"]["spec"]
    assert policy["podSelector"]["matchLabels"]["app"] == "oms1-login-rate-limit-redis"
    allowed = {
        item["podSelector"]["matchLabels"]["app"]: rule["ports"][0]["port"]
        for rule in policy["ingress"]
        for item in rule["from"]
    }
    assert allowed == {"oms1": 6379, "prometheus": 9121}


def test_login_rate_limit_redis_has_prometheus_alerts() -> None:
    rules = _prometheus_rules()
    assert set(rules) == {
        "Oms1LoginRateLimitRedisUnavailable",
        "Oms1LoginRateLimitRedisMemoryHigh",
        "Oms1LoginRateLimitRedisWriteRejected",
        "Oms1LoginRateLimitRedisEvictions",
    }

    unavailable = rules["Oms1LoginRateLimitRedisUnavailable"]
    assert unavailable["expr"] == (
        f"absent(up{{{METRICS_SELECTOR}}}) or up{{{METRICS_SELECTOR}}} == 0"
    )
    assert unavailable["for"] == "1m"
    assert unavailable["labels"]["severity"] == "critical"

    memory_high = rules["Oms1LoginRateLimitRedisMemoryHigh"]
    assert "redis_memory_used_bytes" in memory_high["expr"]
    assert "redis_memory_max_bytes" in memory_high["expr"]
    assert "> 0.8" in memory_high["expr"]

    write_rejected = rules["Oms1LoginRateLimitRedisWriteRejected"]
    assert 'err="OOM"' in write_rejected["expr"]
    assert "redis_commands_rejected_calls_total" in write_rejected["expr"]

    evictions = rules["Oms1LoginRateLimitRedisEvictions"]
    assert "redis_evicted_keys_total" in evictions["expr"]

    for rule in rules.values():
        payload = " ".join(
            [rule["expr"], rule.get("annotations", {}).get("summary", ""), rule.get("annotations", {}).get("description", "")]
        ).lower()
        assert "password" not in payload
        assert "secret" not in payload
        assert "username" not in payload
