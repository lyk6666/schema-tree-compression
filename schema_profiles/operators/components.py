from __future__ import annotations

import copy
from collections import defaultdict
from typing import Any

from ..candidates import Candidate, select_nonconflicting
from ..common import compact_size, iter_schema_nodes, sha256_value
from ..config import PipelineConfig


def factor_components(
    root: dict[str, Any], config: PipelineConfig, decisions: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    refs = [
        ref
        for ref in iter_schema_nodes(root)
        if isinstance(ref.node.get("properties"), dict)
        and 2 <= len(ref.node["properties"]) <= 100
        and "template_ref" not in ref.node
    ]
    supports: dict[str, list[int]] = defaultdict(list)
    payloads: dict[str, tuple[str, dict[str, Any]]] = {}
    for index, ref in enumerate(refs):
        for name, child in ref.node["properties"].items():
            signature = sha256_value({"name": name, "schema": child})
            supports[signature].append(index)
            payloads[signature] = (name, child)

    grouped: dict[tuple[int, ...], list[str]] = defaultdict(list)
    for signature, indexes in supports.items():
        support = tuple(sorted(set(indexes)))
        if 2 <= len(support) <= 500:
            grouped[support].append(signature)

    candidates: list[Candidate] = []
    for support, signatures in grouped.items():
        if len(signatures) < 2:
            continue
        fields = {
            payloads[signature][0]: copy.deepcopy(payloads[signature][1])
            for signature in signatures
        }
        if all(
            set(fields) == set(refs[index].node["properties"])
            for index in support
        ):
            continue
        component_id = "cmp_" + sha256_value({"properties": fields})[:12]
        before = sum(compact_size(fields) for _ in support)
        after = compact_size({component_id: {"properties": fields}})
        after += sum(
            compact_size({"property_components": [component_id]}) for _ in support
        )
        savings = before - after
        if savings < config.exact_min_savings:
            continue
        resources = frozenset(
            f"field:{refs[index].path}:{name}"
            for index in support
            for name in fields
        )
        candidates.append(
            Candidate(
                candidate_id=component_id,
                kind="component",
                savings=savings,
                resources=resources,
                payload={
                    "member_indexes": list(support),
                    "fields": fields,
                },
            )
        )

    selected, rejected = select_nonconflicting(candidates)
    definitions: dict[str, dict[str, Any]] = {}
    for candidate in selected:
        fields = candidate.payload["fields"]
        definitions[candidate.candidate_id] = {"properties": copy.deepcopy(fields)}
        for index in candidate.payload["member_indexes"]:
            node = refs[index].node
            properties = node.get("properties", {})
            for name in fields:
                properties.pop(name, None)
            if not properties:
                node.pop("properties", None)
            node.setdefault("property_components", []).append(candidate.candidate_id)
        decisions.append(
            {
                "profile": "exact",
                "operator": "component",
                "candidate_id": candidate.candidate_id,
                "status": "selected",
                "member_count": len(candidate.payload["member_indexes"]),
                "field_count": len(fields),
                "estimated_bytes_saved": candidate.savings,
            }
        )
    for candidate in rejected:
        decisions.append(
            {
                "profile": "exact",
                "operator": "component",
                "candidate_id": candidate.candidate_id,
                "status": "skipped",
                "reason": "overlapping higher-gain component",
                "estimated_bytes_saved": candidate.savings,
            }
        )
    return definitions


def expand_components(
    node: dict[str, Any], components: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    component_ids = node.get("property_components", [])
    if not component_ids:
        return node
    merged: dict[str, Any] = {}
    for component_id in component_ids:
        component = components.get(str(component_id))
        if not isinstance(component, dict):
            raise ValueError(f"unresolved component reference {component_id!r}")
        fields = component.get("properties", {})
        if not isinstance(fields, dict):
            raise ValueError(f"invalid component definition {component_id!r}")
        for name, child in fields.items():
            if name in merged:
                raise ValueError(f"component property collision at {name!r}")
            merged[name] = copy.deepcopy(child)
    properties = node.get("properties", {})
    if isinstance(properties, dict):
        for name, child in properties.items():
            if name in merged:
                raise ValueError(f"component/explicit property collision at {name!r}")
            merged[name] = child
    if merged:
        node["properties"] = merged
    node.pop("property_components", None)
    return node

