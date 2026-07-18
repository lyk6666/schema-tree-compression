from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from schema_profiles.candidates import Candidate, select_nonconflicting
from schema_profiles.config import PipelineConfig
from schema_profiles.patterns import decode_exact_keys, encode_exact_keys
from schema_profiles.pipeline import run_pipeline
from schema_profiles.profiles.aggressive import (
    build_aggressive_profile,
    validate_aggressive_profile,
)
from schema_profiles.profiles.covering import (
    build_covering_profile,
    validate_covering_profile,
)
from schema_profiles.profiles.exact import (
    build_exact_profile,
    expand_exact_profile,
    validate_exact_profile,
)
from schema_profiles.renderers.prompt import render_prompt


def fixture_schema() -> dict:
    address = {
        "type": "object",
        "properties": {
            "street": {"type": "string", "missingOrNullPercentage": 0.0},
            "city": {"type": "string", "missingOrNullPercentage": 0.0},
            "postcode": {"type": "string", "missingOrNullPercentage": 0.0},
        },
    }
    years = {
        str(year): {
            "type": "object",
            "properties": {
                "revenue": {"type": "number", "missingOrNullPercentage": 0.0},
                "tax": {"type": "number", "missingOrNullPercentage": 0.0},
                **(
                    {"subsidy": {"type": "number", "missingOrNullPercentage": 0.0}}
                    if year == 2024
                    else {}
                ),
            },
        }
        for year in range(2015, 2025)
    }
    extras = {
        f"optional_{index}": {
            "type": "string",
            "missingOrNullPercentage": float(60 + index),
        }
        for index in range(20)
    }
    return {
        "database_name": "fixture",
        "total_collections": 2,
        "collections": {
            "customers": {
                "schema": {
                    "_id": {"type": "string", "missingOrNullPercentage": 0.0},
                    "billing_address": address,
                    "metrics_by_year": {"type": "object", "properties": years},
                    **extras,
                }
            },
            "orders": {
                "schema": {
                    "_id": {"type": "string", "missingOrNullPercentage": 0.0},
                    "shipping_address": address,
                    "customer_id": {"type": "string", "missingOrNullPercentage": 0.0},
                }
            },
        },
    }


class ProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = fixture_schema()
        self.config = PipelineConfig(
            exact_min_savings=1,
            aggressive_token_budget=1_000,
        )

    def test_exact_profile_round_trip(self) -> None:
        wrapper, decisions = build_exact_profile(self.source, self.config)
        self.assertEqual(validate_exact_profile(self.source, wrapper), [])
        self.assertEqual(expand_exact_profile(wrapper)["database_name"], "fixture")
        self.assertTrue(any(item["status"] == "selected" for item in decisions))

    def test_covering_profile_preserves_coverage(self) -> None:
        exact, _ = build_exact_profile(self.source, self.config)
        covering, decisions = build_covering_profile(self.source, exact, self.config)
        self.assertEqual(validate_covering_profile(self.source, covering), [])
        dynamic = [
            item
            for item in decisions
            if item.get("operator") == "dynamic_key" and item.get("status") == "selected"
        ]
        self.assertTrue(dynamic)

    def test_aggressive_profile_respects_budget(self) -> None:
        exact, _ = build_exact_profile(self.source, self.config)
        covering, _ = build_covering_profile(self.source, exact, self.config)
        aggressive, decisions = build_aggressive_profile(
            covering, exact, self.config
        )
        self.assertEqual(validate_aggressive_profile(aggressive), [])
        self.assertTrue(aggressive["validation"]["budget_met"])
        self.assertTrue(
            any(item.get("operator") == "budget_projection" for item in decisions)
        )

    def test_exact_key_range_is_reversible(self) -> None:
        keys = [str(year) for year in range(2010, 2025)]
        encoding = encode_exact_keys(keys)
        self.assertEqual(encoding["kind"], "integer_range")
        self.assertEqual(decode_exact_keys(encoding), keys)

    def test_candidate_selector_rejects_resource_conflict(self) -> None:
        first = Candidate("a", "component", 100, frozenset({"node:x"}))
        second = Candidate("b", "template", 90, frozenset({"node:x"}))
        selected, rejected = select_nonconflicting([second, first])
        self.assertEqual([item.candidate_id for item in selected], ["a"])
        self.assertEqual([item.candidate_id for item in rejected], ["b"])

    def test_prompt_renderer_exposes_profile_and_database(self) -> None:
        exact, _ = build_exact_profile(self.source, self.config)
        prompt = render_prompt(exact)
        self.assertIn("database fixture", prompt)
        self.assertIn("profile exact", prompt)
        self.assertIn("collection customers", prompt)

    def test_pipeline_writes_all_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_dir = root / "input"
            output_dir = root / "output"
            report_dir = root / "reports"
            input_dir.mkdir()
            (input_dir / "schema_tree_fixture.json").write_text(
                json.dumps(self.source), encoding="utf-8"
            )
            report = run_pipeline(
                input_dir, output_dir, report_dir, self.config
            )
            self.assertEqual(report["summary"]["database_count"], 1)
            self.assertEqual(report["summary"]["exact_validation_errors"], 0)
            self.assertEqual(report["summary"]["covering_validation_errors"], 0)
            for profile in ("exact", "covering", "aggressive"):
                self.assertTrue(
                    (output_dir / profile / "schema_tree_fixture.json").exists()
                )
                self.assertTrue(
                    (output_dir / "prompts" / profile / "schema_tree_fixture.txt").exists()
                )
            self.assertTrue((report_dir / "compression_report.json").exists())
            self.assertTrue((report_dir / "compression_report.md").exists())
            self.assertTrue((report_dir / "compression_decisions.jsonl").exists())
            self.assertTrue((report_dir / "provenance_map.json").exists())

    def test_partial_pipeline_run_preserves_other_database_reports(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_dir = root / "input"
            output_dir = root / "output"
            report_dir = root / "reports"
            input_dir.mkdir()
            first = fixture_schema()
            second = fixture_schema()
            second["database_name"] = "fixture_two"
            (input_dir / "schema_tree_fixture.json").write_text(
                json.dumps(first), encoding="utf-8"
            )
            (input_dir / "schema_tree_fixture_two.json").write_text(
                json.dumps(second), encoding="utf-8"
            )
            initial = run_pipeline(input_dir, output_dir, report_dir, self.config)
            self.assertEqual(initial["summary"]["database_count"], 2)
            updated = run_pipeline(
                input_dir,
                output_dir,
                report_dir,
                self.config,
                databases=["fixture"],
            )
            self.assertEqual(updated["summary"]["database_count"], 2)
            self.assertEqual(
                {item["database_name"] for item in updated["files"]},
                {"fixture", "fixture_two"},
            )


if __name__ == "__main__":
    unittest.main()
