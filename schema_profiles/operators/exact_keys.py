from __future__ import annotations

import copy
from collections import defaultdict
from typing import Any

from ..common import compact_size, sha256_value
from ..config import PipelineConfig
from ..patterns import classify_key, decode_exact_keys, encode_exact_keys


def factor_exact_key_groups(
    root: dict[str, Any], config: PipelineConfig, decisions: list[dict[str, Any]]
) -> int:
    group_count = 0

    def compress_node(node: Any, path: str) -> Any:
        nonlocal group_count
        if not isinstance(node, dict):
            return node

        properties = node.get("properties")
        if isinstance(properties, dict):
            node["properties"] = {
                name: compress_node(child, f"{path}.{name}")
                for name, child in properties.items()
            }
        items = node.get("items")
        if isinstance(items, dict):
            node["items"] = compress_node(items, f"{path}[]")

        properties = node.get("properties")
        if not isinstance(properties, dict) or len(properties) < config.min_dynamic_keys:
            return node

        grouped: dict[tuple[str, str], list[str]] = defaultdict(list)
        for key, child in properties.items():
            pattern = classify_key(str(key), path)
            label = pattern.label if pattern else "EXACT_KEYSET"
            grouped[(label, sha256_value(child))].append(str(key))

        descriptors: list[dict[str, Any]] = []
        for (label, _), keys in sorted(grouped.items()):
            if len(keys) < config.min_dynamic_keys:
                continue
            encoding = encode_exact_keys(keys)
            value_schema = properties[keys[0]]
            descriptor = {
                "key_pattern": label,
                "key_encoding": encoding,
                "key_count": len(keys),
                "value_schema": value_schema,
            }
            before = compact_size({key: properties[key] for key in keys})
            after = compact_size(descriptor)
            savings = before - after
            if savings < config.exact_min_savings:
                decisions.append(
                    {
                        "profile": "exact",
                        "operator": "exact_key_group",
                        "path": path,
                        "status": "skipped",
                        "key_count": len(keys),
                        "estimated_bytes_saved": savings,
                        "reason": "insufficient net savings",
                    }
                )
                continue

            descriptors.append(copy.deepcopy(descriptor))
            for key in keys:
                properties.pop(key)
            group_count += 1
            decisions.append(
                {
                    "profile": "exact",
                    "operator": "exact_key_group",
                    "path": path,
                    "status": "selected",
                    "key_pattern": label,
                    "key_count": len(keys),
                    "key_encoding": encoding.get("kind"),
                    "estimated_bytes_saved": savings,
                }
            )

        if descriptors:
            node["exact_key_groups"] = descriptors
            node["exact_key_group_format"] = 1
            if not properties:
                node.pop("properties", None)
        return node

    collections = root.get("collections", {})
    if isinstance(collections, dict):
        for collection_name, collection in collections.items():
            schema = collection.get("schema", {}) if isinstance(collection, dict) else {}
            if not isinstance(schema, dict):
                continue
            for field_name, node in list(schema.items()):
                schema[field_name] = compress_node(
                    node, f"{collection_name}.{field_name}"
                )
    return group_count


def expand_exact_key_groups(node: dict[str, Any]) -> dict[str, Any]:
    properties = node.get("properties")
    if not isinstance(properties, dict):
        properties = {}

    for group in node.get("exact_key_groups", []):
        if not isinstance(group, dict):
            continue
        value_schema = group.get("value_schema")
        encoding = group.get("key_encoding")
        if not isinstance(value_schema, dict) or not isinstance(encoding, dict):
            continue
        for key in decode_exact_keys(encoding):
            if key in properties:
                raise ValueError(f"exact key group collides with explicit property {key!r}")
            properties[key] = copy.deepcopy(value_schema)

    if properties:
        node["properties"] = properties
    node.pop("exact_key_groups", None)
    node.pop("exact_key_group_format", None)
    return node

