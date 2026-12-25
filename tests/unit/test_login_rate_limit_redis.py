from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]


def _resources(path: Path) -> list[dict]:
    return [resource for resource in yaml.safe_load_all(path.read_text(encoding="utf-8")) if resource]


def test_login_rate_limit_redis_is_internal_authenticated_and_noeviction() -> None:
    resources = _resources(ROOT / "k8s" / "redis-login-rate-limit.yaml")
    by_kind = {resource["kind"]: resource for resource in resources if resource["kind"] != "Service"}
    deployment = by_kind["Deployment"]
    pod_spec = deployment["spec"]["template"]["spec"]
    redis = next(container for container in pod_spec["containers"] if container["name"] == "redis")
    args = redis["args"]

    assert deployment["spec"]["replicas"] == 1
    assert "--maxmemory-policy" in args
    assert args[args.index("--maxmemory-policy") + 1] == "noeviction"
    assert "--requirepass" in args
    assert redis["env"][0]["valueFrom"]["secretKeyRef"]["name"] == "oms1-login-rate-limit-redis"
    assert all(resource["spec"].get("type") == "ClusterIP" for resource in resources if resource["kind"] == "Service")

    policy = by_kind["NetworkPolicy"]["spec"]
    assert policy["podSelector"]["matchLabels"]["app"] == "oms1-login-rate-limit-redis"
    allowed = {
        item["podSelector"]["matchLabels"]["app"]: rule["ports"][0]["port"]
        for rule in policy["ingress"]
        for item in rule["from"]
    }
    assert allowed == {"oms1": 6379, "prometheus": 9121}


def test_login_rate_limit_redis_has_prometheus_alerts() -> None:
    prometheus = next(
        resource
        for resource in _resources(ROOT / "k8s" / "prometheus.yaml")
        if resource.get("metadata", {}).get("name") == "prometheus-rules"
    )
    nested = yaml.safe_load(prometheus["data"]["redis-login-rate-limit.yml"])
    names = {rule["alert"] for group in nested["groups"] for rule in group["rules"]}

    assert names == {
        "Oms1LoginRateLimitRedisUnavailable",
        "Oms1LoginRateLimitRedisMemoryHigh",
        "Oms1LoginRateLimitRedisWriteRejected",
        "Oms1LoginRateLimitRedisEvictions",
    }
