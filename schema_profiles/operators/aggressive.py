from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..common import estimated_tokens, type_set
from ..config import PipelineConfig


DROP_METADATA = {
    "source_key_hash",
    "pattern_coverage_percentage",
    "structural_coverage_percentage",
    "structural_similarity",
    "missingOrNullPercentageRange",
}


@dataclass
class RemovalCandidate:
    path: str
    name: str
    kind: str
    container: Any
    owner: dict[str, Any] | None
    value: Any
    importance: float
    estimated_saving: int
    protected: bool = False

    @property
    def utility_per_token(self) -> float:
        return self.importance / max(self.estimated_saving, 1)


def project_metadata(value: Any, example_limit: int) -> Any:
    if isinstance(value, dict):
        for key in list(value):
            if key in DROP_METADATA:
                value.pop(key, None)
                continue
            value[key] = project_metadata(value[key], example_limit)
        examples = value.get("example_keys")
        if isinstance(examples, list) and len(examples) > example_limit:
            value["example_keys"] = examples[:example_limit]
        if value.get("missingOrNullPercentage") == 0.0:
            value.pop("missingOrNullPercentage", None)
        if value.get("schemaPresencePercentage") == 100.0:
            value.pop("schemaPresencePercentage", None)
        return value
    if isinstance(value, list):
        return [project_metadata(item, example_limit) for item in value]
    return value


def _path_matches_workload(path: str, workload_paths: tuple[str, ...]) -> bool:
    path_lower = path.lower()
    return any(
        path_lower == target.lower()
        or path_lower.startswith(target.lower() + ".")
        or target.lower().startswith(path_lower + ".")
        for target in workload_paths
    )


def _importance(
    path: str,
    name: str,
    node: dict[str, Any],
    workload_paths: tuple[str, ...],
    top_level: bool,
) -> tuple[float, bool]:
    score = 1.0
    protected = False
    lower = name.lower()
    if top_level:
        score += 3.0
    if lower == "_id":
        score += 20.0
        protected = True
    elif lower == "id" or lower.endswith("_id") or lower.endswith("id"):
        score += 6.0
    if lower in {"name", "type", "status", "date", "timestamp"}:
        score += 2.0
    missing = node.get("missingOrNullPercentage")
    if isinstance(missing, (int, float)):
        score += max(0.0, 3.0 * (1.0 - (float(missing) / 100.0)))
    node_types = type_set(node)
    if "object" in node_types or "array" in node_types:
        score += 1.0
    if _path_matches_workload(path, workload_paths):
        score += 30.0
        protected = True
    return score, protected


def _gather_candidates(
    root: dict[str, Any], workload_paths: tuple[str, ...]
) -> list[RemovalCandidate]:
    candidates: list[RemovalCandidate] = []

    def gather_properties(
        properties: dict[str, Any],
        owner: dict[str, Any] | None,
        path: str,
        top_level: bool,
    ) -> None:
        for name, child in list(properties.items()):
            if not isinstance(child, dict):
                continue
            child_path = f"{path}.{name}" if path else name
            importance, protected = _importance(
                child_path, name, child, workload_paths, top_level
            )
            candidates.append(
                RemovalCandidate(
                    path=child_path,
                    name=name,
                    kind="property",
                    container=properties,
                    owner=owner,
                    value=child,
                    importance=importance,
                    estimated_saving=estimated_tokens({name: child}),
                    protected=protected,
                )
            )
            gather_node(child, child_path)

    def gather_node(node: dict[str, Any], path: str) -> None:
        properties = node.get("properties")
        if isinstance(properties, dict):
            gather_properties(properties, node, path, False)
        items = node.get("items")
        if isinstance(items, dict):
            gather_node(items, f"{path}[]")
        dynamic_groups = node.get("dynamic_keys")
        if isinstance(dynamic_groups, list):
            for index, group in enumerate(list(dynamic_groups)):
                if not isinstance(group, dict):
                    continue
                label = str(group.get("key_pattern", index))
                group_path = f"{path}.<{label}:{index}>"
                importance = 2.0
                protected = _path_matches_workload(group_path, workload_paths)
                if protected:
                    importance += 30.0
                candidates.append(
                    RemovalCandidate(
                        path=group_path,
                        name=label,
                        kind="dynamic_group",
                        container=dynamic_groups,
                        owner=node,
                        value=group,
                        importance=importance,
                        estimated_saving=estimated_tokens(group),
                        protected=protected,
                    )
                )
                value_schema = group.get("value_schema")
                if isinstance(value_schema, dict):
                    gather_node(value_schema, group_path)

    collections = root.get("collections", {})
    if isinstance(collections, dict):
        for collection_name, collection in collections.items():
            schema = collection.get("schema", {}) if isinstance(collection, dict) else {}
            if isinstance(schema, dict):
                gather_properties(schema, None, collection_name, True)
    return candidates


def _ancestor_removed(path: str, removed_paths: set[str]) -> bool:
    return any(
        path == removed
        or path.startswith(removed + ".")
        or path.startswith(removed + "[]")
        for removed in removed_paths
    )


def _remaining_children(candidate: RemovalCandidate) -> int:
    if candidate.kind == "property":
        count = len(candidate.container)
        if candidate.owner is not None:
            dynamic = candidate.owner.get("dynamic_keys", [])
            if isinstance(dynamic, list):
                count += len(dynamic)
        return count
    properties = candidate.owner.get("properties", {}) if candidate.owner else {}
    property_count = len(properties) if isinstance(properties, dict) else 0
    return property_count + len(candidate.container)


def _cleanup_empty_containers(value: Any) -> None:
    if isinstance(value, dict):
        for child in list(value.values()):
            _cleanup_empty_containers(child)
        if value.get("properties") == {}:
            value.pop("properties", None)
        if value.get("dynamic_keys") == []:
            value.pop("dynamic_keys", None)
            value.pop("dynamic_key", None)
            value.pop("dynamic_key_format_version", None)
    elif isinstance(value, list):
        for child in value:
            _cleanup_empty_containers(child)


def prune_to_token_budget(
    root: dict[str, Any], target_tokens: int, config: PipelineConfig
) -> tuple[list[dict[str, Any]], int]:
    current_tokens = estimated_tokens(root)
    if current_tokens <= target_tokens:
        return [], current_tokens
    candidates = _gather_candidates(root, config.workload_paths)
    candidates.sort(
        key=lambda item: (
            item.protected,
            item.utility_per_token,
            item.importance,
            -item.estimated_saving,
            item.path,
        )
    )
    removed_paths: set[str] = set()
    decisions: list[dict[str, Any]] = []

    for index, candidate in enumerate(candidates, start=1):
        if current_tokens <= target_tokens:
            break
        if candidate.protected or _ancestor_removed(candidate.path, removed_paths):
            continue
        if _remaining_children(candidate) <= 1:
            continue
        removed = False
        if candidate.kind == "property":
            if candidate.container.get(candidate.name) is candidate.value:
                candidate.container.pop(candidate.name)
                removed = True
        elif candidate.value in candidate.container:
            candidate.container.remove(candidate.value)
            removed = True
        if not removed:
            continue
        removed_paths.add(candidate.path)
        current_tokens = max(0, current_tokens - candidate.estimated_saving)
        decisions.append(
            {
                "profile": "aggressive",
                "operator": "budget_projection",
                "path": candidate.path,
                "status": "removed",
                "importance": round(candidate.importance, 3),
                "estimated_tokens_saved": candidate.estimated_saving,
                "reason": "lowest utility per token under configured budget",
            }
        )
        if index % 100 == 0:
            current_tokens = estimated_tokens(root)

    _cleanup_empty_containers(root)
    return decisions, estimated_tokens(root)

