from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


@dataclass
class Candidate:
    candidate_id: str
    kind: str
    savings: int
    resources: frozenset[str]
    payload: dict[str, Any] = field(default_factory=dict)
    dependencies: frozenset[str] = field(default_factory=frozenset)
    ambiguity_penalty: float = 0.0

    @property
    def net_gain(self) -> float:
        return float(self.savings) - self.ambiguity_penalty


def select_nonconflicting(
    candidates: Iterable[Candidate], minimum_gain: float = 0.0
) -> tuple[list[Candidate], list[Candidate]]:
    ordered = sorted(
        candidates,
        key=lambda item: (
            -item.net_gain,
            -item.savings,
            item.kind,
            item.candidate_id,
        ),
    )
    selected: list[Candidate] = []
    rejected: list[Candidate] = []
    used_resources: set[str] = set()
    selected_ids: set[str] = set()

    pending = list(ordered)
    progress = True
    while pending and progress:
        progress = False
        next_pending: list[Candidate] = []
        for candidate in pending:
            if candidate.net_gain <= minimum_gain:
                rejected.append(candidate)
                continue
            if not candidate.dependencies.issubset(selected_ids):
                next_pending.append(candidate)
                continue
            if candidate.resources & used_resources:
                rejected.append(candidate)
                continue
            selected.append(candidate)
            selected_ids.add(candidate.candidate_id)
            used_resources.update(candidate.resources)
            progress = True
        pending = next_pending

    rejected.extend(pending)
    return selected, rejected

