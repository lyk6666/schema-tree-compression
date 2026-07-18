from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class PipelineConfig:
    min_dynamic_keys: int = 5
    min_pattern_coverage: float = 0.80
    min_structural_similarity: float = 0.80
    min_structural_coverage: float = 0.80
    exact_min_savings: int = 48
    max_template_fields: int = 20
    max_template_members: int = 100
    aggressive_token_budget: int = 12_000
    aggressive_example_limit: int = 1
    indent: int = 2
    workload_paths: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


FORMAT_VERSION = 1

