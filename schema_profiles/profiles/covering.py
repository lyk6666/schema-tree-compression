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
from ..operators.dag import expand_schema_refs, pack_schema_dag
from ..operators.dynamic_keys import compress_covering_tree, validate_covering_tree


def build_covering_profile(
    source: dict[str, Any], exact_wrapper: dict[str, Any], config: PipelineConfig
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    canonical = canonicalize(source)
    generalized, decisions = compress_covering_tree(canonical, config)
    prepack_errors = validate_covering_tree(canonical, generalized)
    packed_root, subtree_definitions = pack_schema_dag(
        generalized, config, decisions, "covering"
    )

    wrapper: dict[str, Any] = {
        "format": "schema-compression-profiles/covering",
        "format_version": FORMAT_VERSION,
        "profile": "covering",
        "database_name": source.get("database_name"),
        "source_exact_sha256": sha256_value(exact_wrapper),
        "source_canonical_sha256": sha256_value(canonical),
        "root": packed_root,
        "definitions": {"subtrees": subtree_definitions},
        "validation": {
            "coverage_passed": not prepack_errors,
            "coverage_error_count": len(prepack_errors),
            "coverage_errors": prepack_errors[:20],
        },
    }
    selected_dynamic = [
        item
        for item in decisions
        if item.get("operator") == "dynamic_key" and item.get("status") == "selected"
    ]
    wrapper["metrics"] = {
        "source_compact_bytes": compact_size(canonical),
        "output_compact_bytes": compact_size(wrapper),
        "source_estimated_tokens": estimated_tokens(canonical),
        "output_estimated_tokens": estimated_tokens(wrapper),
        "dynamic_key_groups": len(selected_dynamic),
        "generalized_key_count": sum(
            int(item.get("generalized_key_count", 0)) for item in selected_dynamic
        ),
        "subtree_definitions": len(subtree_definitions),
        **dict(structure_counts(packed_root)),
    }
    return wrapper, decisions


def expand_covering_profile(wrapper: dict[str, Any]) -> dict[str, Any]:
    definitions = wrapper.get("definitions", {})
    subtrees = definitions.get("subtrees", {}) if isinstance(definitions, dict) else {}
    return canonicalize(
        expand_schema_refs(copy.deepcopy(wrapper.get("root", {})), subtrees)
    )


def validate_covering_profile(
    source: dict[str, Any], wrapper: dict[str, Any]
) -> list[str]:
    try:
        expanded = expand_covering_profile(wrapper)
    except (KeyError, TypeError, ValueError) as error:
        return [f"covering expansion failed: {error}"]
    canonical = canonicalize(source)
    errors = validate_covering_tree(canonical, expanded)
    if wrapper.get("source_canonical_sha256") != sha256_value(canonical):
        errors.insert(0, "covering profile source hash does not match canonical source")
    return errors

