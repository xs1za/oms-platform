#!/usr/bin/env python3
"""Validate the public API resource registry."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

import yaml


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "contracts" / "api_resource_registry.yaml"
OWNERS = {"OMS1", "OMS2", "OMS3", "OMS4", "OMS5"}
PLANES = {"public", "ops", "internal"}
AUTH_MODES = {
    "anonymous",
    "user_jwt",
    "user_jwt_and_service_token",
    "operator_jwt",
    "capability_token",
    "service_only",
}
PATH_PATTERN = re.compile(r"^/v[0-9]+/[a-z0-9-]+(?:/[a-z0-9{}-]+)*$")


def load_registry(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def validate_registry(registry: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if registry.get("version") != 1:
        errors.append("version must be 1")
    if not isinstance(registry.get("planes"), list) or set(registry["planes"]) != PLANES:
        errors.append("planes must contain public, ops and internal")
    families = registry.get("families")
    if not isinstance(families, dict) or not families:
        return errors + ["families must be a non-empty mapping"]

    path_owners: dict[str, str] = {}
    for family_name, family in families.items():
        prefix = f"families.{family_name}"
        if family.get("owner") not in OWNERS:
            errors.append(f"{prefix}.owner is invalid")
        if family.get("major") != 1:
            errors.append(f"{prefix}.major must be 1")
        if family.get("plane") not in PLANES:
            errors.append(f"{prefix}.plane is invalid")
        if family.get("auth_mode") not in AUTH_MODES:
            errors.append(f"{prefix}.auth_mode is invalid")
        if not family.get("spec_source"):
            errors.append(f"{prefix}.spec_source is required")
        prefixes = family.get("public_prefixes")
        if not isinstance(prefixes, list) or not prefixes:
            errors.append(f"{prefix}.public_prefixes must be non-empty")
            continue
        for value in prefixes:
            if not isinstance(value, str) or not value.startswith("/v1/"):
                errors.append(f"{prefix}.public_prefixes contains invalid path: {value}")
                continue
            if not PATH_PATTERN.match(value):
                errors.append(f"{prefix}.public_prefixes is not versioned: {value}")
            if re.search(r"/oms[1-5](?:/|$)", value):
                errors.append(f"{prefix}.public_prefixes contains service name: {value}")
            owner = path_owners.get(value)
            if owner is not None and owner != family_name:
                errors.append(f"prefix {value} belongs to both {owner} and {family_name}")
            path_owners[value] = family_name

    internal = registry.get("internal_prefixes", [])
    if not isinstance(internal, list):
        errors.append("internal_prefixes must be a list")
    else:
        for value in internal:
            if value in path_owners:
                errors.append(f"internal prefix is also public: {value}")

    for value, family_name in path_owners.items():
        for other, other_family in path_owners.items():
            if value != other and other.startswith(value + "/"):
                if families[family_name]["owner"] != families[other_family]["owner"]:
                    errors.append(
                        f"prefix {value} overlaps {other} across owners "
                        f"{families[family_name]['owner']} and {families[other_family]['owner']}"
                    )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("registry", nargs="?", type=Path, default=DEFAULT_REGISTRY)
    args = parser.parse_args()
    errors = validate_registry(load_registry(args.registry))
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print(f"registry OK: {args.registry}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
