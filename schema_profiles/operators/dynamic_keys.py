from __future__ import annotations

import copy
import re
from collections import defaultdict
from typing import Any

from ..common import (
    choose_examples,
    compact_size,
    percentage,
    sha256_value,
    type_set,
)
from ..config import PipelineConfig
from ..patterns import KEY_PATTERNS, KeyPattern, classify_key, path_has_map_hint


GENERIC_PATTERN = KeyPattern("arbitrary", "ARBITRARY_KEY", r"^.+$")


def structural_paths(
    node: Any, path: str = "$", result: set[tuple[str, str]] | None = None
) -> set[tuple[str, str]]:
    if result is None:
        result = set()
    if not isinstance(node, dict):
        return result
    node_types = type_set(node) or {"unknown"}
    for node_type in node_types:
        result.add((path, node_type))
    properties = node.get("properties")
    if isinstance(properties, dict):
        for name, child in properties.items():
            structural_paths(child, f"{path}.{name}", result)
    items = node.get("items")
    if isinstance(items, dict):
        structural_paths(items, f"{path}[]", result)
    for group in node.get("dynamic_keys", []):
        if isinstance(group, dict) and isinstance(group.get("value_schema"), dict):
            label = group.get("key_pattern", "DYNAMIC")
            structural_paths(group["value_schema"], f"{path}.<{label}>", result)
    return result


def structural_similarity(left: dict[str, Any], right: dict[str, Any]) -> float:
    left_paths = structural_paths(left)
    right_paths = structural_paths(right)
    if not left_paths and not right_paths:
        return 1.0
    if not left_paths or not right_paths:
        return 0.0
    intersection = len(left_paths & right_paths)
    union = len(left_paths | right_paths)
    smaller = min(len(left_paths), len(right_paths))
    return (0.30 * (intersection / union)) + (0.70 * (intersection / smaller))


def _merged_type(nodes: list[dict[str, Any]]) -> str | list[str] | None:
    types: set[str] = set()
    for node in nodes:
        types.update(type_set(node))
    if "integer" in types and "number" in types:
        types.discard("integer")
    if not types:
        return None
    if len(types) == 1:
        return next(iter(types))
    return sorted(types)


def _average(values: list[float]) -> float:
    return round(sum(values) / len(values), 2)


def merge_nodes(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    if not nodes:
        return {}
    result: dict[str, Any] = {}
    merged_type = _merged_type(nodes)
    if merged_type is not None:
        result["type"] = merged_type

    property_names = sorted(
        {
            name
            for node in nodes
            for name in (
                node.get("properties", {}).keys()
                if isinstance(node.get("properties"), dict)
                else []
            )
        }
    )
    if property_names:
        merged_properties: dict[str, Any] = {}
        for name in property_names:
            present = [
                node["properties"][name]
                for node in nodes
                if isinstance(node.get("properties"), dict)
                and name in node["properties"]
            ]
            child = merge_nodes(present)
            if len(present) != len(nodes):
                child["schemaPresencePercentage"] = percentage(len(present), len(nodes))
            merged_properties[name] = child
        result["properties"] = merged_properties

    item_nodes = [node["items"] for node in nodes if isinstance(node.get("items"), dict)]
    if item_nodes:
        result["items"] = merge_nodes(item_nodes)
        if len(item_nodes) != len(nodes):
            result["items"]["schemaPresencePercentage"] = percentage(
                len(item_nodes), len(nodes)
            )

    dynamic_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for node in nodes:
        for group in node.get("dynamic_keys", []):
            if isinstance(group, dict):
                key = (
                    str(group.get("key_pattern")),
                    str(group.get("key_regex")),
                    str(group.get("variant_id", "default")),
                )
                dynamic_groups[key].append(group)
    if dynamic_groups:
        result["dynamic_key"] = True
        result["dynamic_keys"] = []
        for key, groups in sorted(dynamic_groups.items()):
            examples = [
                str(example)
                for group in groups
                for example in group.get("example_keys", [])
            ]
            values = [
                group["value_schema"]
                for group in groups
                if isinstance(group.get("value_schema"), dict)
            ]
            result["dynamic_keys"].append(
                {
                    "key_pattern": key[0],
                    "key_regex": key[1],
                    "variant_id": key[2],
                    "example_keys": choose_examples(examples, 3),
                    "value_schema": merge_nodes(values),
                }
            )

    missing_values = [
        float(node["missingOrNullPercentage"])
        for node in nodes
        if isinstance(node.get("missingOrNullPercentage"), (int, float))
    ]
    if missing_values:
        result["missingOrNullPercentage"] = _average(missing_values)
        if min(missing_values) != max(missing_values):
            result["missingOrNullPercentageRange"] = [
                round(min(missing_values), 2),
                round(max(missing_values), 2),
            ]

    handled = {
        "type",
        "properties",
        "items",
        "dynamic_key",
        "dynamic_keys",
        "missingOrNullPercentage",
        "missingOrNullPercentageRange",
        "schemaPresencePercentage",
    }
    all_keys = {key for node in nodes for key in node}
    for key in sorted(all_keys - handled):
        values = [node[key] for node in nodes if key in node]
        if len(values) == len(nodes) and all(value == values[0] for value in values[1:]):
            result[key] = copy.deepcopy(values[0])
    return result


def _cluster_keys(
    keys: list[str], properties: dict[str, dict[str, Any]], config: PipelineConfig
) -> list[tuple[list[str], float]]:
    remaining = set(keys)
    clusters: list[tuple[list[str], float]] = []
    while remaining:
        exact_groups: dict[str, list[str]] = defaultdict(list)
        for key in remaining:
            exact_groups[sha256_value(properties[key])].append(key)
        seed = max(exact_groups.values(), key=lambda group: (len(group), sorted(group)))
        representative = max(seed, key=lambda key: len(structural_paths(properties[key])))
        accepted: list[str] = []
        similarities: list[float] = []
        for key in sorted(remaining):
            similarity = structural_similarity(properties[representative], properties[key])
            if similarity >= config.min_structural_similarity:
                accepted.append(key)
                similarities.append(similarity)
        if not accepted:
            accepted = [representative]
            similarities = [1.0]
        remaining.difference_update(accepted)
        clusters.append((accepted, sum(similarities) / len(similarities)))
    return sorted(clusters, key=lambda item: (-len(item[0]), sorted(item[0])))


def _is_generic_map(
    path: str, properties: dict[str, dict[str, Any]], config: PipelineConfig
) -> bool:
    if len(properties) < max(8, config.min_dynamic_keys):
        return False
    object_values = sum("object" in type_set(child) for child in properties.values())
    object_ratio = object_values / len(properties)
    if path_has_map_hint(path):
        return object_ratio >= 0.50
    if object_ratio < 0.80:
        return False
    clusters = _cluster_keys(list(properties), properties, config)
    return bool(clusters and len(clusters[0][0]) / len(properties) >= 0.80)


def compress_covering_tree(
    source: dict[str, Any], config: PipelineConfig
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    root = copy.deepcopy(source)
    decisions: list[dict[str, Any]] = []

    def compress_node(node: Any, path: str) -> Any:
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
        original_count = len(properties)
        classified: dict[str, tuple[KeyPattern, list[str]]] = {}
        for key in properties:
            pattern = classify_key(str(key), path)
            if pattern is not None:
                classified.setdefault(pattern.name, (pattern, []))[1].append(str(key))

        candidate_patterns = [
            classified[pattern.name]
            for pattern in KEY_PATTERNS
            if pattern.name in classified
        ]
        if not candidate_patterns and _is_generic_map(path, properties, config):
            candidate_patterns = [(GENERIC_PATTERN, list(properties))]

        descriptors: list[dict[str, Any]] = []
        for pattern, matching_keys in candidate_patterns:
            pattern_coverage = len(matching_keys) / original_count
            if len(matching_keys) < config.min_dynamic_keys:
                continue
            if pattern_coverage < config.min_pattern_coverage:
                decisions.append(
                    {
                        "profile": "covering",
                        "operator": "dynamic_key",
                        "path": path,
                        "pattern": pattern.label,
                        "status": "skipped",
                        "reason": "pattern coverage below threshold",
                        "pattern_coverage": round(pattern_coverage, 4),
                    }
                )
                continue

            clusters = _cluster_keys(matching_keys, properties, config)
            accepted_clusters = [
                cluster for cluster in clusters if len(cluster[0]) >= config.min_dynamic_keys
            ]
            accepted_count = sum(len(cluster[0]) for cluster in accepted_clusters)
            structural_coverage = accepted_count / len(matching_keys)
            if structural_coverage < config.min_structural_coverage:
                decisions.append(
                    {
                        "profile": "covering",
                        "operator": "dynamic_key",
                        "path": path,
                        "pattern": pattern.label,
                        "status": "skipped",
                        "reason": "combined structural coverage below threshold",
                        "structural_coverage": round(structural_coverage, 4),
                    }
                )
                continue

            for index, (cluster_keys, similarity) in enumerate(accepted_clusters, start=1):
                merged = merge_nodes([properties[key] for key in cluster_keys])
                if not all(schema_covers(properties[key], merged) for key in cluster_keys):
                    continue
                descriptor = {
                    "key_pattern": pattern.label,
                    "key_regex": pattern.regex,
                    "variant_id": f"v{index}",
                    "example_keys": choose_examples(cluster_keys, 3),
                    "observed_key_count": len(cluster_keys),
                    "pattern_coverage_percentage": percentage(
                        len(matching_keys), original_count
                    ),
                    "structural_coverage_percentage": percentage(
                        len(cluster_keys), len(matching_keys)
                    ),
                    "structural_similarity": round(similarity, 4),
                    "source_key_hash": sha256_value(sorted(cluster_keys)),
                    "value_schema": merged,
                }
                before = compact_size({key: properties[key] for key in cluster_keys})
                after = compact_size(descriptor)
                if before <= after:
                    continue
                descriptors.append(descriptor)
                for key in cluster_keys:
                    properties.pop(key)
                decisions.append(
                    {
                        "profile": "covering",
                        "operator": "dynamic_key",
                        "path": path,
                        "pattern": pattern.label,
                        "variant_id": descriptor["variant_id"],
                        "status": "selected",
                        "generalized_key_count": len(cluster_keys),
                        "exception_count": len(matching_keys) - accepted_count,
                        "estimated_bytes_saved": before - after,
                        "structural_similarity": round(similarity, 4),
                    }
                )

        if descriptors:
            node["dynamic_key"] = True
            node["dynamic_key_format_version"] = 1
            node["dynamic_keys"] = descriptors
            if not properties:
                node.pop("properties", None)
        return node

    collections = root.get("collections", {})
    if isinstance(collections, dict):
        for collection_name, collection in collections.items():
            schema = collection.get("schema", {}) if isinstance(collection, dict) else {}
            if isinstance(schema, dict):
                for field_name, node in list(schema.items()):
                    schema[field_name] = compress_node(
                        node, f"{collection_name}.{field_name}"
                    )
    return root, decisions


def _compatible_types(original: set[str], generalized: set[str]) -> bool:
    for value in original:
        if value in generalized:
            continue
        if value == "integer" and "number" in generalized:
            continue
        return False
    return True


def coverage_error(
    original: dict[str, Any], generalized: dict[str, Any], path: str = "$"
) -> str | None:
    if not _compatible_types(type_set(original), type_set(generalized)):
        return (
            f"{path}: type {sorted(type_set(original))} is not covered by "
            f"{sorted(type_set(generalized))}"
        )
    original_properties = original.get("properties")
    generalized_properties = generalized.get("properties", {})
    if isinstance(original_properties, dict):
        if not isinstance(generalized_properties, dict):
            generalized_properties = {}
        for name, original_child in original_properties.items():
            candidates: list[dict[str, Any]] = []
            explicit = generalized_properties.get(name)
            if isinstance(explicit, dict):
                candidates.append(explicit)
            for group in generalized.get("dynamic_keys", []):
                if (
                    isinstance(group, dict)
                    and isinstance(group.get("key_regex"), str)
                    and re.fullmatch(group["key_regex"], name)
                    and isinstance(group.get("value_schema"), dict)
                ):
                    candidates.append(group["value_schema"])
            if not candidates:
                return f"{path}.{name}: property is not represented"
            candidate_errors = [
                coverage_error(original_child, candidate, f"{path}.{name}")
                for candidate in candidates
            ]
            if all(candidate_errors):
                return candidate_errors[0]

    original_items = original.get("items")
    if isinstance(original_items, dict):
        generalized_items = generalized.get("items")
        if not isinstance(generalized_items, dict):
            return f"{path}[]: array item schema is not represented"
        error = coverage_error(original_items, generalized_items, f"{path}[]")
        if error:
            return error
    return None


def schema_covers(original: dict[str, Any], generalized: dict[str, Any]) -> bool:
    return coverage_error(original, generalized) is None


def validate_covering_tree(
    original: dict[str, Any], generalized: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    if original.get("database_name") != generalized.get("database_name"):
        errors.append("database_name changed")
    original_collections = original.get("collections", {})
    generalized_collections = generalized.get("collections", {})
    if set(original_collections) != set(generalized_collections):
        return ["collection names changed"]
    for collection_name, original_collection in original_collections.items():
        generalized_collection = generalized_collections[collection_name]
        original_schema = original_collection.get("schema", {})
        generalized_schema = generalized_collection.get("schema", {})
        if set(original_schema) != set(generalized_schema):
            errors.append(f"{collection_name}: top-level schema fields changed")
            continue
        for field_name, original_node in original_schema.items():
            error = coverage_error(
                original_node,
                generalized_schema[field_name],
                f"{collection_name}.{field_name}",
            )
            if error:
                errors.append(error)
                if len(errors) >= 100:
                    return errors
    return errors

