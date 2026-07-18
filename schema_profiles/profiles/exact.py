from __future__ import annotations

import copy
from typing import Any

from ..common import (
    canonicalize,
    compact_size,
    estimated_tokens,
    sha256_value,
    structure_counts,
)
from ..config import FORMAT_VERSION, PipelineConfig
from ..operators.components import expand_components, factor_components
from ..operators.dag import expand_schema_refs, pack_schema_dag
from ..operators.exact_keys import expand_exact_key_groups, factor_exact_key_groups
from ..operators.templates import expand_template, factor_templates


def build_exact_profile(
    source: dict[str, Any], config: PipelineConfig
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    canonical = canonicalize(source)
    working = copy.deepcopy(canonical)
    decisions: list[dict[str, Any]] = []

    exact_key_groups = factor_exact_key_groups(working, config, decisions)
    templates = factor_templates(working, config, decisions)
    components = factor_components(working, config, decisions)
    packed_root, subtree_definitions = pack_schema_dag(
        working, config, decisions, "exact"
    )

    wrapper: dict[str, Any] = {
        "format": "schema-compression-profiles/exact",
        "format_version": FORMAT_VERSION,
        "profile": "exact",
        "database_name": source.get("database_name"),
        "source_canonical_sha256": sha256_value(canonical),
        "root": packed_root,
        "definitions": {
            "subtrees": subtree_definitions,
            "templates": templates,
            "components": components,
        },
    }
    wrapper["metrics"] = {
        "source_compact_bytes": compact_size(canonical),
        "output_compact_bytes": compact_size(wrapper),
        "source_estimated_tokens": estimated_tokens(canonical),
        "output_estimated_tokens": estimated_tokens(wrapper),
        "exact_key_groups": exact_key_groups,
        "subtree_definitions": len(subtree_definitions),
        "template_definitions": len(templates),
        "component_definitions": len(components),
        **dict(structure_counts(packed_root)),
    }
    return wrapper, decisions


def expand_exact_profile(wrapper: dict[str, Any]) -> dict[str, Any]:
    definitions = wrapper.get("definitions", {})
    subtrees = definitions.get("subtrees", {}) if isinstance(definitions, dict) else {}
    templates = definitions.get("templates", {}) if isinstance(definitions, dict) else {}
    components = definitions.get("components", {}) if isinstance(definitions, dict) else {}
    root = expand_schema_refs(copy.deepcopy(wrapper.get("root", {})), subtrees)

    def expand_node(node: Any) -> Any:
        if not isinstance(node, dict):
            return node
        node = expand_template(node, templates)
        node = expand_components(node, components)
        node = expand_exact_key_groups(node)

        properties = node.get("properties")
        if isinstance(properties, dict):
            node["properties"] = {
                name: expand_node(child) for name, child in properties.items()
            }
        items = node.get("items")
        if isinstance(items, dict):
            node["items"] = expand_node(items)
        for key in ("dynamic_keys", "exact_key_groups"):
            for group in node.get(key, []):
                if isinstance(group, dict) and isinstance(group.get("value_schema"), dict):
                    group["value_schema"] = expand_node(group["value_schema"])
        return node

    collections = root.get("collections", {})
    if isinstance(collections, dict):
        for collection in collections.values():
            schema = collection.get("schema", {}) if isinstance(collection, dict) else {}
            if isinstance(schema, dict):
                for field_name, node in list(schema.items()):
                    schema[field_name] = expand_node(node)
    return canonicalize(root)


def validate_exact_profile(
    source: dict[str, Any], wrapper: dict[str, Any]
) -> list[str]:
    try:
        expanded = expand_exact_profile(wrapper)
    except (KeyError, TypeError, ValueError) as error:
        return [f"exact expansion failed: {error}"]
    canonical = canonicalize(source)
    if expanded != canonical:
        return [
            "expanded exact profile differs from the canonical source",
            f"expected_sha256={sha256_value(canonical)}",
            f"actual_sha256={sha256_value(expanded)}",
        ]
    expected_hash = wrapper.get("source_canonical_sha256")
    actual_hash = sha256_value(canonical)
    if expected_hash != actual_hash:
        return ["exact profile source hash does not match the canonical source"]
    return []

