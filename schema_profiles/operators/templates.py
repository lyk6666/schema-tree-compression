from __future__ import annotations

import copy
from collections import defaultdict
from typing import Any

from ..candidates import Candidate, select_nonconflicting
from ..common import compact_size, iter_schema_nodes, sha256_value
from ..config import PipelineConfig


def _delta(
    base: dict[str, Any], target: dict[str, Any]
) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    additions = {
        name: copy.deepcopy(target[name]) for name in target.keys() - base.keys()
    }
    removals = sorted(base.keys() - target.keys())
    overrides = {
        name: copy.deepcopy(target[name])
        for name in base.keys() & target.keys()
        if sha256_value(base[name]) != sha256_value(target[name])
    }
    return additions, removals, overrides


def factor_templates(
    root: dict[str, Any], config: PipelineConfig, decisions: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    refs = [
        ref
        for ref in iter_schema_nodes(root)
        if isinstance(ref.node.get("properties"), dict)
        and 3 <= len(ref.node["properties"]) <= config.max_template_fields
        and "template_ref" not in ref.node
    ]
    support: dict[tuple[str, ...], set[int]] = defaultdict(set)
    for index, ref in enumerate(refs):
        names = tuple(sorted(ref.node["properties"]))
        support[names].add(index)
        if len(names) <= config.max_template_fields:
            for omitted in range(len(names)):
                support[names[:omitted] + names[omitted + 1 :]].add(index)

    support_groups: dict[tuple[int, ...], tuple[str, ...]] = {}
    for signature, indexes in support.items():
        if 2 <= len(indexes) <= config.max_template_members and len(signature) >= 2:
            key = tuple(sorted(indexes))
            previous = support_groups.get(key)
            if previous is None or len(signature) > len(previous):
                support_groups[key] = signature

    candidates: list[Candidate] = []
    for indexes in support_groups:
        members = [refs[index] for index in indexes]
        property_sets = [member.node["properties"] for member in members]
        if len({sha256_value(value) for value in property_sets}) == 1:
            continue

        base_choices = property_sets if len(property_sets) <= 20 else property_sets[:20]
        best: tuple[int, dict[str, Any], list[dict[str, Any]]] | None = None
        for base in base_choices:
            deltas = []
            delta_cost = 0
            for target in property_sets:
                additions, removals, overrides = _delta(base, target)
                record: dict[str, Any] = {}
                if additions:
                    record["properties"] = additions
                if removals:
                    record["template_remove"] = removals
                if overrides:
                    record["template_overrides"] = overrides
                deltas.append(record)
                delta_cost += compact_size(record)
            if best is None or delta_cost < best[0]:
                best = (delta_cost, base, deltas)

        if best is None:
            continue
        _, base, deltas = best
        template_id = "tpl_" + sha256_value({"properties": base})[:12]
        before = sum(compact_size({"properties": value}) for value in property_sets)
        after = compact_size({template_id: {"properties": base}})
        after += sum(
            compact_size({"template_ref": template_id, **delta}) for delta in deltas
        )
        savings = before - after
        if savings < config.exact_min_savings:
            continue
        candidates.append(
            Candidate(
                candidate_id=template_id,
                kind="template_delta",
                savings=savings,
                resources=frozenset(f"properties:{member.path}" for member in members),
                payload={
                    "member_indexes": list(indexes),
                    "base": copy.deepcopy(base),
                    "deltas": deltas,
                },
            )
        )

    selected, rejected = select_nonconflicting(candidates)
    definitions: dict[str, dict[str, Any]] = {}
    for candidate in selected:
        definitions[candidate.candidate_id] = {
            "properties": copy.deepcopy(candidate.payload["base"])
        }
        for index, delta in zip(
            candidate.payload["member_indexes"], candidate.payload["deltas"]
        ):
            node = refs[index].node
            node.pop("properties", None)
            node["template_ref"] = candidate.candidate_id
            node.update(copy.deepcopy(delta))
        decisions.append(
            {
                "profile": "exact",
                "operator": "template_delta",
                "candidate_id": candidate.candidate_id,
                "status": "selected",
                "member_count": len(candidate.payload["member_indexes"]),
                "base_field_count": len(candidate.payload["base"]),
                "estimated_bytes_saved": candidate.savings,
            }
        )
    for candidate in rejected:
        decisions.append(
            {
                "profile": "exact",
                "operator": "template_delta",
                "candidate_id": candidate.candidate_id,
                "status": "skipped",
                "reason": "conflict or non-positive gain",
                "estimated_bytes_saved": candidate.savings,
            }
        )
    return definitions


def expand_template(
    node: dict[str, Any], templates: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    template_id = node.get("template_ref")
    if not isinstance(template_id, str):
        return node
    template = templates.get(template_id)
    if not isinstance(template, dict):
        raise ValueError(f"unresolved template reference {template_id!r}")
    base = copy.deepcopy(template.get("properties", {}))
    for name in node.get("template_remove", []):
        base.pop(str(name), None)
    overrides = node.get("template_overrides", {})
    if isinstance(overrides, dict):
        base.update(copy.deepcopy(overrides))
    additions = node.get("properties", {})
    if isinstance(additions, dict):
        base.update(copy.deepcopy(additions))
    if base:
        node["properties"] = base
    else:
        node.pop("properties", None)
    node.pop("template_ref", None)
    node.pop("template_remove", None)
    node.pop("template_overrides", None)
    return node

