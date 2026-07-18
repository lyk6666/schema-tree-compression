from __future__ import annotations

import copy
from collections import Counter
from typing import Any

from ..common import compact_size, estimated_tokens, sha256_value, structure_counts
from ..config import FORMAT_VERSION, PipelineConfig
from ..operators.aggressive import project_metadata, prune_to_token_budget
from ..operators.dag import expand_schema_refs, pack_schema_dag
from .covering import expand_covering_profile


def build_aggressive_profile(
    covering_wrapper: dict[str, Any],
    exact_wrapper: dict[str, Any],
    config: PipelineConfig,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    working = expand_covering_profile(covering_wrapper)
    source_tokens = estimated_tokens(working)
    project_metadata(working, config.aggressive_example_limit)
    metadata_tokens = estimated_tokens(working)
    decisions: list[dict[str, Any]] = []
    if metadata_tokens < source_tokens:
        decisions.append(
            {
                "profile": "aggressive",
                "operator": "metadata_projection",
                "status": "selected",
                "estimated_tokens_saved": source_tokens - metadata_tokens,
            }
        )

    root_target = max(50, config.aggressive_token_budget - 450)
    removal_decisions, root_tokens = prune_to_token_budget(working, root_target, config)
    all_removals = list(removal_decisions)
    wrapper: dict[str, Any] = {}
    final_dag_decisions: list[dict[str, Any]] = []

    for _ in range(4):
        dag_decisions: list[dict[str, Any]] = []
        packed_root, subtree_definitions = pack_schema_dag(
            working, config, dag_decisions, "aggressive"
        )
        omission_counts = Counter(
            item["path"].split(".", 1)[0]
            for item in all_removals
            if isinstance(item.get("path"), str)
        )
        wrapper = {
            "format": "schema-compression-profiles/aggressive",
            "format_version": FORMAT_VERSION,
            "profile": "aggressive",
            "database_name": covering_wrapper.get("database_name"),
            "source_exact_sha256": sha256_value(exact_wrapper),
            "source_covering_sha256": sha256_value(covering_wrapper),
            "token_budget": config.aggressive_token_budget,
            "root": packed_root,
            "definitions": {"subtrees": subtree_definitions},
            "omissions": {
                "count": len(all_removals),
                "by_collection": dict(sorted(omission_counts.items())),
            },
            "validation": {
                "budget_met": False,
                "output_estimated_tokens": 0,
                "token_budget": config.aggressive_token_budget,
            },
            "metrics": {
                "source_covering_compact_bytes": compact_size(covering_wrapper),
                "output_compact_bytes": 0,
                "source_covering_estimated_tokens": estimated_tokens(covering_wrapper),
                "expanded_covering_estimated_tokens": source_tokens,
                "root_estimated_tokens_after_projection": root_tokens,
                "output_estimated_tokens": 0,
                "omitted_paths": len(all_removals),
                "subtree_definitions": len(subtree_definitions),
                **dict(structure_counts(packed_root)),
            },
        }
        for _ in range(3):
            output_tokens = estimated_tokens(wrapper)
            wrapper["metrics"]["output_estimated_tokens"] = output_tokens
            wrapper["validation"]["output_estimated_tokens"] = output_tokens
            wrapper["validation"]["budget_met"] = (
                output_tokens <= config.aggressive_token_budget
            )
            wrapper["metrics"]["output_compact_bytes"] = compact_size(wrapper)
        final_dag_decisions = dag_decisions
        if wrapper["validation"]["budget_met"]:
            break
        overage = wrapper["metrics"]["output_estimated_tokens"] - config.aggressive_token_budget
        next_target = max(20, root_tokens - overage - 50)
        if next_target >= root_tokens:
            break
        more_removals, next_root_tokens = prune_to_token_budget(
            working, next_target, config
        )
        if not more_removals:
            break
        all_removals.extend(more_removals)
        root_tokens = next_root_tokens

    decisions.extend(all_removals)
    decisions.extend(final_dag_decisions)
    return wrapper, decisions


def expand_aggressive_profile(wrapper: dict[str, Any]) -> dict[str, Any]:
    definitions = wrapper.get("definitions", {})
    subtrees = definitions.get("subtrees", {}) if isinstance(definitions, dict) else {}
    return expand_schema_refs(copy.deepcopy(wrapper.get("root", {})), subtrees)


def validate_aggressive_profile(wrapper: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    try:
        expand_aggressive_profile(wrapper)
    except (KeyError, TypeError, ValueError) as error:
        errors.append(f"aggressive expansion failed: {error}")
    output_tokens = estimated_tokens(wrapper)
    budget = int(wrapper.get("token_budget", 0))
    if budget > 0 and output_tokens > budget:
        errors.append(
            f"estimated token budget exceeded: output={output_tokens}, budget={budget}"
        )
    return errors
