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


class SpecLoader(yaml.SafeLoader):
    """SafeLoader that keeps ISO timestamps as strings instead of datetime objects."""


SpecLoader.yaml_implicit_resolvers = {
    key: [
        (tag, regexp)
        for tag, regexp in resolvers
        if tag != "tag:yaml.org,2002:timestamp"
    ]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def load_structured(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    return yaml.load(text, Loader=SpecLoader)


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
    local: bool = True,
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


def resolve_pointer(document: Any, pointer: str) -> Any:
    current = document
    for raw_part in pointer[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
        if current is None:
            return None
    return current


def resolve_top_ref(document: Any, value: Any) -> Any:
    """Follow a chain of local $ref pointers without expanding nested schemas."""
    seen: set[str] = set()
    while isinstance(value, dict):
        ref = value.get("$ref")
        if not (isinstance(ref, str) and ref.startswith("#/")):
            return value
        if ref in seen:
            return {}
        seen.add(ref)
        value = resolve_pointer(document, ref)
    return value


def example_from_schema(
    document: Any,
    schema: Any,
    seen: frozenset[str] = frozenset(),
) -> Any:
    if not isinstance(schema, dict):
        return None
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        if ref in seen:
            return None
        return example_from_schema(document, resolve_pointer(document, ref), seen | {ref})
    if "example" in schema:
        return schema["example"]
    examples = schema.get("examples")
    if isinstance(examples, list) and examples:
        return examples[0]
    if "default" in schema:
        return schema["default"]
    if "const" in schema:
        return schema["const"]
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return schema["enum"][0]
    for key in ("oneOf", "anyOf"):
        variants = [
            item
            for item in schema.get(key, []) or []
            if not (isinstance(item, dict) and item.get("type") == "null")
        ]
        if variants:
            return example_from_schema(document, variants[0], seen)
    if isinstance(schema.get("allOf"), list):
        merged: dict[str, Any] = {}
        for part in schema["allOf"]:
            value = example_from_schema(document, part, seen)
            if isinstance(value, dict):
                merged.update(value)
        if merged:
            return merged
    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        schema_type = next((item for item in schema_type if item != "null"), None)
        if schema_type is None:
            return None
    if schema_type == "object" or "properties" in schema:
        properties = schema.get("properties")
        if not isinstance(properties, dict):
            return {}
        result = {}
        for name, property_schema in properties.items():
            value = example_from_schema(document, property_schema, seen)
            if value is not None:
                result[name] = value
        return result
    if schema_type == "array":
        item = example_from_schema(document, schema.get("items", {}), seen)
        return [] if item is None else [item]
    if schema_type == "integer":
        return 1
    if schema_type == "number":
        return 1
    if schema_type == "boolean":
        return True
    return {
        "date-time": "2026-01-01T00:00:00Z",
        "date": "2026-01-01",
        "uuid": "00000000-0000-4000-8000-000000000000",
        "email": "user@example.test",
        "uri": "https://example.test/resource",
        "uri-reference": "/v1/resource",
    }.get(str(schema.get("format")), "string")


def json_media(content: Any) -> tuple[str | None, dict[str, Any] | None]:
    if not isinstance(content, dict):
        return None, None
    exact = content.get("application/json")
    if isinstance(exact, dict):
        return "application/json", exact
    for media_type, media in content.items():
        if "json" in str(media_type).lower() and isinstance(media, dict):
            return str(media_type), media
    return None, None


def example_from_media(document: Any, media: dict[str, Any]) -> Any:
    if "example" in media:
        return media["example"]
    examples = media.get("examples")
    if isinstance(examples, dict):
        for entry in examples.values():
            resolved = resolve_top_ref(document, entry)
            if isinstance(resolved, dict) and "value" in resolved:
                return resolved["value"]
    schema = media.get("schema")
    if isinstance(schema, dict):
        return example_from_schema(document, schema)
    return None


def request_body_from_operation(document: Any, operation: dict[str, Any]) -> dict[str, Any] | None:
    request_body = resolve_top_ref(document, operation.get("requestBody"))
    if not isinstance(request_body, dict):
        return None
    _, media = json_media(request_body.get("content"))
    if media is None:
        return None
    example = example_from_media(document, media)
    if example is None:
        return None
    return {
        "mode": "raw",
        "raw": json.dumps(example, ensure_ascii=False, indent=2),
        "options": {"raw": {"language": "json"}},
    }


def parameter_value(document: Any, parameter: dict[str, Any]) -> str:
    if "example" in parameter:
        return str(parameter["example"])
    schema = resolve_top_ref(document, parameter.get("schema") or {})
    if isinstance(schema, dict):
        if "example" in schema:
            return str(schema["example"])
        if "default" in schema:
            return str(schema["default"])
        value = example_from_schema(document, schema)
        if value is not None:
            return str(value)
    return ""


def query_string(document: Any, parameters: Any) -> str:
    parts: list[str] = []
    for parameter in parameters or []:
        resolved = resolve_top_ref(document, parameter)
        if not isinstance(resolved, dict):
            continue
        if resolved.get("in") != "query" or not resolved.get("required"):
            continue
        name = resolved.get("name")
        if not isinstance(name, str) or not name:
            continue
        parts.append(f"{name}={parameter_value(document, resolved)}")
    return "&".join(parts)


def header_parameters(document: Any, parameters: Any) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    for parameter in parameters or []:
        resolved = resolve_top_ref(document, parameter)
        if not isinstance(resolved, dict):
            continue
        if resolved.get("in") != "header" or not resolved.get("required"):
            continue
        name = resolved.get("name")
        if not isinstance(name, str) or not name:
            continue
        value = "{{$guid}}" if name == "Idempotency-Key" else parameter_value(document, resolved)
        result.append({"key": name, "value": value})
    return result


def token_capture_event(variable: str) -> dict[str, Any]:
    return {
        "listen": "test",
        "script": {
            "type": "text/javascript",
            "exec": [
                "if (pm.response.code === 200) {",
                "  const body = pm.response.json();",
                "  if (body.access_token) {",
                f'    pm.collectionVariables.set("{variable}", body.access_token);',
                "    if (pm.environment.name) {",
                f'      pm.environment.set("{variable}", body.access_token);',
                "    }",
                "  }",
                "}",
            ],
        },
    }


# oms1ServiceToken намеренно отсутствует: public/ops collection использует
# service_token как сырой OMS2_SERVICE_SECRET для X-Service-Token, а OMS1
# выдаёт service JWT, который OMS5 в этом заголовке не принимает.
SCRIPT_EVENTS_BY_OPERATION: dict[str, list[dict[str, Any]]] = {
    "oms1UserToken": [token_capture_event("access_token")],
}


def saved_responses(
    document: Any,
    operation: dict[str, Any],
    request: dict[str, Any],
) -> list[dict[str, Any]]:
    responses: list[dict[str, Any]] = []
    for code, response in (operation.get("responses") or {}).items():
        resolved = resolve_top_ref(document, response)
        if not isinstance(resolved, dict):
            continue
        description = resolved.get("description")
        description = description if isinstance(description, str) else ""
        status_text = description.strip().splitlines()[0] if description.strip() else ""
        media_type, media = json_media(resolved.get("content"))
        body = ""
        headers: list[dict[str, Any]] = []
        if media is not None:
            example = example_from_media(document, media)
            if example is not None:
                body = json.dumps(example, ensure_ascii=False, indent=2)
                headers = [{"key": "Content-Type", "value": media_type}]
        responses.append(
            {
                "name": f"{code} {status_text}".strip(),
                "originalRequest": copy.deepcopy(request),
                "status": status_text or str(code),
                "code": int(code) if str(code).isdigit() else 0,
                "header": headers,
                "body": body,
            }
        )
    return responses


def postman_collection(bundle: dict[str, Any], plane: str) -> dict[str, Any]:
    base = "{{api_base_url}}" if plane == "public" else "{{ops_base_url}}"
    folders: dict[str, list[dict[str, Any]]] = {}
    path_variables: list[str] = []
    for path, path_item in bundle["paths"].items():
        postman_path = path.replace("{", "{{").replace("}", "}}")
        for parameter_name in re.findall(r"\{([^{}]+)\}", path):
            if parameter_name not in path_variables:
                path_variables.append(parameter_name)
        path_parameters = path_item.get("parameters") or []
        for method, operation in path_item.items():
            if method.lower() not in METHODS:
                continue
            family = operation.get("x-oms-api-family", "other")
            parameters = [*path_parameters, *(operation.get("parameters") or [])]
            headers = [{"key": "Accept", "value": "application/json"}]
            security = operation.get("security") or [{}]
            requirements = security[0] if security and isinstance(security[0], dict) else {}
            if "bearerAuth" in requirements:
                headers.append({"key": "Authorization", "value": "Bearer {{access_token}}"})
            if "serviceTokenAuth" in requirements:
                headers.append({"key": "X-Service-Token", "value": "{{service_token}}"})
            if "internalServiceTokenAuth" in requirements:
                headers.append({"key": "X-Service-Token", "value": "{{internal_service_token}}"})
            known_headers = {header["key"].lower() for header in headers}
            for header in header_parameters(bundle, parameters):
                if header["key"].lower() in known_headers:
                    continue
                headers.append(header)
                known_headers.add(header["key"].lower())
            query = query_string(bundle, parameters)
            url = base + postman_path + (f"?{query}" if query else "")
            request: dict[str, Any] = {
                "method": method.upper(),
                "header": headers,
                "url": url,
                "description": operation.get("summary", ""),
            }
            body = request_body_from_operation(bundle, operation)
            if body is not None:
                request["body"] = body
            item: dict[str, Any] = {
                "name": f"{operation.get('operationId', path)}",
                "request": request,
            }
            events = SCRIPT_EVENTS_BY_OPERATION.get(str(operation.get("operationId", "")))
            if events:
                item["event"] = copy.deepcopy(events)
            responses = saved_responses(bundle, operation, request)
            if responses:
                item["response"] = responses
            folders.setdefault(family, []).append(item)
    variables = [
        {
            "key": "api_base_url",
            "value": "http://api.oms.test",
            "description": "Base URL публичного API через gateway.",
        },
        {
            "key": "ops_base_url",
            "value": "http://ops.oms.test",
            "description": "Base URL ops API через gateway.",
        },
        {
            "key": "access_token",
            "value": "",
            "description": "Пользовательский JWT OMS1. Заполняется запросом oms1UserToken.",
        },
        {
            "key": "service_token",
            "value": "",
            "description": "Сырой OMS2_SERVICE_SECRET для заголовка X-Service-Token. Это не JWT из /v1/auth/service-token.",
        },
        {
            "key": "internal_service_token",
            "value": "",
            "description": "Сырой OMS5_INTERNAL_SERVICE_SECRET для внутренних вызовов.",
        },
    ]
    known_variables = {variable["key"] for variable in variables}
    for parameter_name in path_variables:
        if parameter_name not in known_variables:
            variables.append({"key": parameter_name, "value": ""})
            known_variables.add(parameter_name)
    return {
        "info": {
            "name": f"OMS {plane.title()} API",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": [
            {"name": family, "item": items}
            for family, items in sorted(folders.items())
        ],
        "variable": variables,
    }


def build_all(
    registry_path: Path,
    sources_path: Path,
    output_dir: Path,
    *,
    local: bool = True,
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
    parser = argparse.ArgumentParser(
        description=(
            "Build public/ops bundles. Local servers are the default; "
            "production servers require the explicit --production flag."
        )
    )
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    servers = parser.add_mutually_exclusive_group()
    servers.add_argument(
        "--local",
        dest="local",
        action="store_true",
        default=True,
        help="Use http://api.oms.test and http://ops.oms.test servers (default)",
    )
    servers.add_argument(
        "--production",
        dest="local",
        action="store_false",
        help="Use https://api.oms.it-spectr.com and https://ops.oms.it-spectr.com servers",
    )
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
