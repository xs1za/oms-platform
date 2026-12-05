#!/usr/bin/env python3
"""Build public and ops OpenAPI bundles and Postman collections from service specs."""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[2]
PLATFORM = ROOT / "platform"
DEFAULT_REGISTRY = PLATFORM / "contracts" / "api_resource_registry.yaml"
DEFAULT_SOURCES = PLATFORM / "contracts" / "spec-sources.yaml"
DEFAULT_OUTPUT = PLATFORM / "contracts"
METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}
PLANE_SERVERS = {
    "public": "https://api.oms.it-spectr.com",
    "ops": "https://ops.oms.it-spectr.com",
}
LOCAL_SERVERS = {
    "public": "http://api.oms.test",
    "ops": "http://ops.oms.test",
}


def load_structured(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    return yaml.safe_load(text)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def longest_prefix(path: str, prefixes: list[str]) -> str | None:
    matches = [prefix for prefix in prefixes if path == prefix or path.startswith(prefix + "/")]
    return max(matches, key=len) if matches else None


def refs(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        if isinstance(value.get("$ref"), str):
            found.append(value["$ref"])
        for child in value.values():
            found.extend(refs(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(refs(child))
    return found


def comparable(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: comparable(child)
            for key, child in value.items()
            if key not in {"description", "title", "example", "examples"}
        }
    if isinstance(value, list):
        return [comparable(child) for child in value]
    return value


def rewrite_refs(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            if key == "$ref" and isinstance(child, str) and child in mapping:
                result[key] = mapping[child]
            else:
                result[key] = rewrite_refs(child, mapping)
        return result
    if isinstance(value, list):
        return [rewrite_refs(child, mapping) for child in value]
    return value


def merge_components(target: dict[str, Any], source: dict[str, Any], source_name: str) -> dict[str, str]:
    target_components = target.setdefault("components", {})
    mapping: dict[str, str] = {}
    for section, values in source.get("components", {}).items():
        bucket = target_components.setdefault(section, {})
        for name, value in values.items():
            if name in bucket and comparable(bucket[name]) != comparable(value):
                new_name = f"{source_name}{name}"
                mapping[f"#/components/{section}/{name}"] = f"#/components/{section}/{new_name}"
    for section, values in source.get("components", {}).items():
        bucket = target_components.setdefault(section, {})
        for name, value in values.items():
            target_name = mapping.get(
                f"#/components/{section}/{name}", f"#/components/{section}/{name}"
            ).rsplit("/", 1)[-1]
            if target_name in bucket and bucket[target_name] != value:
                if comparable(bucket[target_name]) == comparable(value):
                    continue
                raise ValueError(f"component conflict {section}.{target_name} from {source_name}")
            bucket[target_name] = rewrite_refs(copy.deepcopy(value), mapping)
    return mapping


def build_bundle(
    registry: dict[str, Any],
    sources: dict[str, Path],
    plane: str,
    *,
    local: bool = False,
) -> tuple[dict[str, Any], dict[str, str]]:
    families = registry["families"]
    all_prefixes = [
        (prefix, name, family)
        for name, family in families.items()
        for prefix in family["public_prefixes"]
    ]
    bundle: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": {
            "title": f"OMS {plane.title()} API",
            "version": "1.0.0",
            "description": f"Generated {plane} contract from service-owned OpenAPI fragments.",
        },
        "servers": [{"url": LOCAL_SERVERS[plane] if local else PLANE_SERVERS[plane]}],
        "paths": {},
        "components": {},
        "tags": [],
    }
    owners: dict[str, str] = {}
    operation_ids: dict[str, str] = {}
    seen_paths: dict[tuple[str, str], str] = {}
    spec_cache: dict[Path, dict[str, Any]] = {}
    families_in_bundle: set[str] = set()

    for source_name, source_path in sources.items():
        if not source_path.exists():
            raise FileNotFoundError(f"source spec not found: {source_path}")
        spec = spec_cache.setdefault(source_path, load_structured(source_path))
        component_refs = merge_components(bundle, spec, source_name)
        for path, path_item in spec.get("paths", {}).items():
            if any(
                path == prefix or path.startswith(prefix + "/")
                for prefix in registry.get("internal_prefixes", [])
            ):
                continue
            path_item = rewrite_refs(path_item, component_refs)
            family_name = None
            family = None
            best = -1
            for prefix, candidate_name, candidate_family in all_prefixes:
                if longest_prefix(path, [prefix]) == prefix and len(prefix) > best:
                    best = len(prefix)
                    family_name = candidate_name
                    family = candidate_family
            if family is None or family["plane"] != plane:
                continue
            families_in_bundle.add(family_name)
            for method, operation in path_item.items():
                if method.lower() not in METHODS or not isinstance(operation, dict):
                    continue
                if operation.get("x-oms-plane") == "internal":
                    continue
                key = (method.upper(), path)
                if key in seen_paths:
                    raise ValueError(f"duplicate {key} in {source_name} and {seen_paths[key]}")
                seen_paths[key] = source_name
                operation_id = str(operation.get("operationId", ""))
                if not operation_id:
                    raise ValueError(f"missing operationId for {key} in {source_name}")
                if operation_id in operation_ids:
                    raise ValueError(f"duplicate operationId {operation_id} in {source_name}")
                operation_ids[operation_id] = source_name
                operation = copy.deepcopy(operation)
                operation.setdefault("x-oms-owner", family["owner"])
                operation.setdefault("x-oms-api-family", family_name)
                operation.setdefault("x-oms-plane", plane)
                for ref in refs(operation):
                    if not ref.startswith("#/"):
                        raise ValueError(f"external $ref {ref} in {source_name}")
                bundle["paths"].setdefault(path, {})[method] = operation
            if path in bundle["paths"] and not bundle["paths"][path]:
                del bundle["paths"][path]
        for tag in spec.get("tags", []):
            if tag not in bundle["tags"]:
                bundle["tags"].append(copy.deepcopy(tag))

    if not bundle["paths"]:
        raise ValueError(f"no paths selected for plane {plane}")
    for family_name in sorted(families_in_bundle):
        family = families[family_name]
        bundle["tags"].append(
            {
                "name": family_name,
                "description": f"{family['owner']} API family",
                "x-oms-owner": family["owner"],
            }
        )
    return bundle, owners


def postman_collection(bundle: dict[str, Any], plane: str) -> dict[str, Any]:
    base = "{{api_base_url}}" if plane == "public" else "{{ops_base_url}}"
    folders: dict[str, list[dict[str, Any]]] = {}
    for path, path_item in bundle["paths"].items():
        for method, operation in path_item.items():
            if method.lower() not in METHODS:
                continue
            family = operation.get("x-oms-api-family", "other")
            headers = [{"key": "Accept", "value": "application/json"}]
            security = operation.get("security") or [{}]
            requirements = security[0] if security and isinstance(security[0], dict) else {}
            if "bearerAuth" in requirements:
                headers.append({"key": "Authorization", "value": "Bearer {{access_token}}"})
            if "serviceTokenAuth" in requirements:
                headers.append({"key": "X-Service-Token", "value": "{{service_token}}"})
            if "internalServiceTokenAuth" in requirements:
                headers.append({"key": "X-Service-Token", "value": "{{internal_service_token}}"})
            request = {
                "name": f"{operation.get('operationId', path)}",
                "request": {
                    "method": method.upper(),
                    "header": headers,
                    "url": base + path,
                    "description": operation.get("summary", ""),
                },
            }
            folders.setdefault(family, []).append(request)
    return {
        "info": {
            "name": f"OMS {plane.title()} API",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": [
            {"name": family, "item": items}
            for family, items in sorted(folders.items())
        ],
        "variable": [
            {"key": "api_base_url", "value": "http://api.oms.test"},
            {"key": "ops_base_url", "value": "http://ops.oms.test"},
            {"key": "access_token", "value": ""},
            {"key": "service_token", "value": ""},
            {"key": "internal_service_token", "value": ""},
        ],
    }


def build_all(
    registry_path: Path,
    sources_path: Path,
    output_dir: Path,
    *,
    local: bool = False,
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    registry = load_structured(registry_path)
    source_config = load_structured(sources_path)
    sources = {
        name: (ROOT / entry["path"])
        for name, entry in source_config["sources"].items()
    }
    written: list[Path] = []
    for plane in ("public", "ops"):
        bundle, _ = build_bundle(registry, sources, plane, local=local)
        openapi_path = output_dir / f"openapi_oms_{plane}.json"
        postman_path = output_dir / f"postman_oms_{plane}_collection.json"
        write_json(openapi_path, bundle)
        write_json(postman_path, postman_collection(bundle, plane))
        written.extend([openapi_path, postman_path])
    return written


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--local", action="store_true", help="Use api.oms.test and ops.oms.test servers")
    args = parser.parse_args()
    try:
        written = build_all(args.registry, args.sources, args.output_dir, local=args.local)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
