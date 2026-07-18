from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


@dataclass
class NodeRef:
    path: str
    node: dict[str, Any]


def canonicalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): canonicalize(value[key])
            for key in sorted(value, key=lambda item: str(item))
        }
    if isinstance(value, list):
        return [canonicalize(item) for item in value]
    return value


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def serialized_bytes(value: Any, indent: int = 2) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=indent) + "\n").encode("utf-8")


def compact_size(value: Any) -> int:
    return len(compact_json(value).encode("utf-8"))


def estimated_tokens(value: Any) -> int:
    return estimated_text_tokens(compact_json(value))


def estimated_text_tokens(text: str) -> int:
    return len(re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|[^\w\s]", text))


def sha256_value(value: Any) -> str:
    return hashlib.sha256(compact_json(value).encode("utf-8")).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def deep_copy(value: Any) -> Any:
    return copy.deepcopy(value)


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def write_json(path: Path, value: Any, indent: int = 2) -> None:
    atomic_write(path, serialized_bytes(value, indent))


def is_schema_node(value: Any) -> bool:
    return isinstance(value, dict) and any(
        key in value
        for key in (
            "type",
            "properties",
            "items",
            "dynamic_keys",
            "exact_key_groups",
            "$schemaRef",
        )
    )


def type_set(node: dict[str, Any]) -> set[str]:
    value = node.get("type")
    if value is None and "type" in node:
        return {"null"}
    if isinstance(value, str):
        return {value}
    if isinstance(value, list):
        return {"null" if item is None else str(item) for item in value}
    return set()


def iter_schema_nodes(root: dict[str, Any]) -> Iterator[NodeRef]:
    collections = root.get("collections", {})
    if not isinstance(collections, dict):
        return
    for collection_name in sorted(collections):
        collection = collections[collection_name]
        schema = collection.get("schema", {}) if isinstance(collection, dict) else {}
        if not isinstance(schema, dict):
            continue
        for field_name in sorted(schema):
            node = schema[field_name]
            if isinstance(node, dict):
                yield from iter_node(node, f"{collection_name}.{field_name}")


def iter_node(node: dict[str, Any], path: str) -> Iterator[NodeRef]:
    yield NodeRef(path, node)
    properties = node.get("properties")
    if isinstance(properties, dict):
        for name in sorted(properties):
            child = properties[name]
            if isinstance(child, dict):
                yield from iter_node(child, f"{path}.{name}")
    items = node.get("items")
    if isinstance(items, dict):
        yield from iter_node(items, f"{path}[]")
    for index, group in enumerate(node.get("dynamic_keys", [])):
        if isinstance(group, dict) and isinstance(group.get("value_schema"), dict):
            label = group.get("key_pattern", index)
            yield from iter_node(group["value_schema"], f"{path}.<{label}>")
    for index, group in enumerate(node.get("exact_key_groups", [])):
        if isinstance(group, dict) and isinstance(group.get("value_schema"), dict):
            label = group.get("key_pattern", index)
            yield from iter_node(group["value_schema"], f"{path}.[{label}]")


def structure_counts(root: Any) -> Counter[str]:
    counts: Counter[str] = Counter()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if is_schema_node(value):
                counts["schema_nodes"] += 1
            properties = value.get("properties")
            if isinstance(properties, dict):
                counts["explicit_properties"] += len(properties)
            counts["dynamic_key_groups"] += len(
                [item for item in value.get("dynamic_keys", []) if isinstance(item, dict)]
            )
            counts["exact_key_groups"] += len(
                [item for item in value.get("exact_key_groups", []) if isinstance(item, dict)]
            )
            counts["schema_references"] += int("$schemaRef" in value)
            counts["component_references"] += len(value.get("property_components", []))
            counts["template_references"] += int("template_ref" in value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(root)
    return counts


def natural_key(value: str) -> tuple[Any, ...]:
    return tuple(
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", value)
    )


def choose_examples(values: list[str], count: int) -> list[str]:
    ordered = sorted(set(values), key=natural_key)
    if len(ordered) <= count:
        return ordered
    if count <= 1:
        return [ordered[0]]
    indexes = {
        round(index * (len(ordered) - 1) / (count - 1)) for index in range(count)
    }
    return [ordered[index] for index in sorted(indexes)]


def percentage(numerator: int, denominator: int) -> float:
    return round((numerator / denominator) * 100, 2) if denominator else 0.0
