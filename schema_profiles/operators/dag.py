from __future__ import annotations

import copy
from collections import Counter
from typing import Any

from ..common import compact_size, iter_schema_nodes, sha256_value
from ..config import PipelineConfig


def pack_schema_dag(
    root: dict[str, Any], config: PipelineConfig, decisions: list[dict[str, Any]], profile: str
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    frequencies: Counter[str] = Counter()
    samples: dict[str, dict[str, Any]] = {}
    for ref in iter_schema_nodes(root):
        fingerprint = sha256_value(ref.node)
        frequencies[fingerprint] += 1
        samples.setdefault(fingerprint, ref.node)

    selected: dict[str, str] = {}
    for fingerprint, count in frequencies.items():
        if count < 2:
            continue
        sample = samples[fingerprint]
        size = compact_size(sample)
        definition_id = "sch_" + fingerprint[:12]
        ref_size = compact_size({"$schemaRef": definition_id})
        savings = (count * size) - size - (count * ref_size) - 24
        if savings >= config.exact_min_savings:
            selected[fingerprint] = definition_id
            decisions.append(
                {
                    "profile": profile,
                    "operator": "subtree_dag",
                    "candidate_id": definition_id,
                    "status": "selected",
                    "occurrences": count,
                    "estimated_bytes_saved": savings,
                }
            )

    definitions: dict[str, dict[str, Any]] = {}
    building: set[str] = set()

    def encode_schema(node: dict[str, Any], allow_reference: bool = True) -> dict[str, Any]:
        fingerprint = sha256_value(node)
        definition_id = selected.get(fingerprint)
        if allow_reference and definition_id is not None:
            if definition_id not in definitions:
                if fingerprint in building:
                    raise ValueError("cycle encountered while constructing schema DAG")
                building.add(fingerprint)
                definitions[definition_id] = encode_contents(node)
                building.remove(fingerprint)
            return {"$schemaRef": definition_id}
        return encode_contents(node)

    def encode_contents(node: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                result[key] = {
                    name: encode_schema(child)
                    for name, child in value.items()
                    if isinstance(child, dict)
                }
            elif key == "items" and isinstance(value, dict):
                result[key] = encode_schema(value)
            elif key in {"dynamic_keys", "exact_key_groups"} and isinstance(value, list):
                groups = []
                for group in value:
                    if not isinstance(group, dict):
                        groups.append(copy.deepcopy(group))
                        continue
                    encoded_group = copy.deepcopy(group)
                    if isinstance(group.get("value_schema"), dict):
                        encoded_group["value_schema"] = encode_schema(group["value_schema"])
                    groups.append(encoded_group)
                result[key] = groups
            else:
                result[key] = copy.deepcopy(value)
        return result

    packed = copy.deepcopy(root)
    collections = packed.get("collections", {})
    source_collections = root.get("collections", {})
    if isinstance(collections, dict) and isinstance(source_collections, dict):
        for collection_name, collection in collections.items():
            source_collection = source_collections.get(collection_name, {})
            schema = collection.get("schema", {}) if isinstance(collection, dict) else {}
            source_schema = (
                source_collection.get("schema", {})
                if isinstance(source_collection, dict)
                else {}
            )
            if not isinstance(schema, dict) or not isinstance(source_schema, dict):
                continue
            collection["schema"] = {
                name: encode_schema(source_schema[name])
                for name in schema
                if isinstance(source_schema.get(name), dict)
            }
    return packed, definitions


def expand_schema_refs(
    value: Any, definitions: dict[str, dict[str, Any]], stack: tuple[str, ...] = ()
) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$schemaRef"}:
            definition_id = str(value["$schemaRef"])
            if definition_id in stack:
                raise ValueError(f"cyclic schema reference {definition_id!r}")
            definition = definitions.get(definition_id)
            if definition is None:
                raise ValueError(f"unresolved schema reference {definition_id!r}")
            return expand_schema_refs(
                copy.deepcopy(definition), definitions, (*stack, definition_id)
            )
        return {
            key: expand_schema_refs(child, definitions, stack)
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [expand_schema_refs(child, definitions, stack) for child in value]
    return value

