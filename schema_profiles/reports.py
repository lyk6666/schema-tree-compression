from __future__ import annotations

from typing import Any


def _ratio(output: int, source: int) -> str:
    return f"{(output / source):.4f}" if source else "0.0000"


def markdown_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Schema Compression Profiles Report",
        "",
        f"Generated: `{report['generated_at']}`",
        "",
        "## Summary",
        "",
        f"- Databases processed: {summary['database_count']}",
        f"- Source bytes: {summary['source_bytes']:,}",
        f"- Exact bytes: {summary['exact_bytes']:,}",
        f"- Covering bytes: {summary['covering_bytes']:,}",
        f"- Aggressive bytes: {summary['aggressive_bytes']:,}",
        f"- Exact round-trip failures: {summary['exact_validation_errors']}",
        f"- Covering validation errors: {summary['covering_validation_errors']}",
        f"- Aggressive budget failures: {summary['aggressive_budget_failures']}",
        "",
        "## Per Database",
        "",
        "| Database | Source bytes | Exact ratio | Covering ratio | Aggressive ratio | Exact valid | Covering valid | Aggressive budget |",
        "|---|---:|---:|---:|---:|:---:|:---:|:---:|",
    ]
    for item in report["files"]:
        if item.get("status") != "completed":
            lines.append(
                f"| `{item.get('database_name', item.get('file'))}` | - | - | - | - | No | No | No |"
            )
            continue
        source = item["source"]["bytes"]
        lines.append(
            "| "
            f"`{item['database_name']}` | {source:,} | "
            f"{_ratio(item['exact']['bytes'], source)} | "
            f"{_ratio(item['covering']['bytes'], source)} | "
            f"{_ratio(item['aggressive']['bytes'], source)} | "
            f"{'Yes' if item['exact']['validation_passed'] else 'No'} | "
            f"{'Yes' if item['covering']['validation_passed'] else 'No'} | "
            f"{'Yes' if item['aggressive']['budget_met'] else 'No'} |"
        )
    lines.extend(
        [
            "",
            "## Profile Totals",
            "",
            "| Profile | Bytes | Estimated tokens | JSON output | Prompt output |",
            "|---|---:|---:|---|---|",
        ]
    )
    for profile in ("exact", "covering", "aggressive"):
        profile_summary = summary[profile]
        lines.append(
            f"| `{profile}` | {profile_summary['bytes']:,} | "
            f"{profile_summary['estimated_tokens']:,} | "
            f"`data/output/{profile}` | `data/output/prompts/{profile}` |"
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- Token counts use the bundled deterministic estimator, not a model-specific tokenizer.",
            "- Exact validity means full canonical round-trip equality.",
            "- Covering validity means every original path and type remains represented.",
            "- Aggressive validity reports whether the configured estimated-token budget was met.",
            "- Full accepted/skipped/removed decisions are in `compression_decisions.jsonl`.",
            "",
        ]
    )
    return "\n".join(lines)

