from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .common import (
    atomic_write,
    canonicalize,
    estimated_text_tokens,
    estimated_tokens,
    serialized_bytes,
    sha256_bytes,
    write_json,
)
from .config import PipelineConfig
from .profiles.aggressive import build_aggressive_profile, validate_aggressive_profile
from .profiles.covering import build_covering_profile, validate_covering_profile
from .profiles.exact import build_exact_profile, validate_exact_profile
from .renderers.prompt import render_prompt
from .reports import markdown_report


ProgressCallback = Callable[[dict[str, Any]], None]


def _notify(callback: ProgressCallback | None, **payload: Any) -> None:
    if callback is not None:
        callback(payload)


def _profile_record(
    wrapper: dict[str, Any],
    output_bytes: bytes,
    prompt: str,
    output_path: Path,
    prompt_path: Path,
) -> dict[str, Any]:
    return {
        "bytes": len(output_bytes),
        "estimated_tokens": estimated_tokens(wrapper),
        "prompt_bytes": len(prompt.encode("utf-8")),
        "prompt_estimated_tokens": estimated_text_tokens(prompt),
        "output_path": output_path.as_posix(),
        "prompt_path": prompt_path.as_posix(),
        "metrics": wrapper.get("metrics", {}),
    }


def run_pipeline(
    input_dir: Path,
    output_dir: Path,
    report_dir: Path,
    config: PipelineConfig,
    databases: Iterable[str] | None = None,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    input_dir = input_dir.resolve()
    output_dir = output_dir.resolve()
    report_dir = report_dir.resolve()
    for profile in ("exact", "covering", "aggressive"):
        (output_dir / profile).mkdir(parents=True, exist_ok=True)
        (output_dir / "prompts" / profile).mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)

    selected_databases = set(databases or [])
    partial_run = bool(selected_databases)
    previous_files: list[dict[str, Any]] = []
    previous_provenance: dict[str, Any] = {}
    preserved_decision_lines: list[str] = []
    previous_report_path = report_dir / "compression_report.json"
    previous_provenance_path = report_dir / "provenance_map.json"
    previous_decisions_path = report_dir / "compression_decisions.jsonl"
    if partial_run and previous_report_path.exists():
        previous_report = json.loads(previous_report_path.read_text(encoding="utf-8"))
        previous_files = [
            item
            for item in previous_report.get("files", [])
            if item.get("database_name") not in selected_databases
        ]
    if partial_run and previous_provenance_path.exists():
        previous_provenance = json.loads(
            previous_provenance_path.read_text(encoding="utf-8")
        )
        previous_provenance = {
            name: value
            for name, value in previous_provenance.items()
            if name not in selected_databases
        }
    if partial_run and previous_decisions_path.exists():
        with previous_decisions_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if item.get("database_name") not in selected_databases:
                    preserved_decision_lines.append(line.rstrip("\n"))
    input_paths = sorted(input_dir.glob("schema_tree_*.json"))
    if selected_databases:
        input_paths = [
            path
            for path in input_paths
            if path.stem.removeprefix("schema_tree_") in selected_databases
        ]
    if not input_paths:
        raise ValueError(f"no schema_tree_*.json files found in {input_dir}")

    files: list[dict[str, Any]] = []
    provenance: dict[str, Any] = dict(previous_provenance)
    decisions_path = report_dir / "compression_decisions.jsonl"
    _notify(progress, status="running", stage="starting", total=len(input_paths))

    with decisions_path.open("w", encoding="utf-8", newline="\n") as decision_file:
        for line in preserved_decision_lines:
            decision_file.write(line + "\n")
        for file_index, input_path in enumerate(input_paths, start=1):
            database_hint = input_path.stem.removeprefix("schema_tree_")
            _notify(
                progress,
                status="running",
                stage="loading",
                database=database_hint,
                index=file_index,
                total=len(input_paths),
            )
            source_bytes = input_path.read_bytes()
            try:
                source = json.loads(source_bytes.decode("utf-8"))
                database_name = str(source.get("database_name", database_hint))
                canonical = canonicalize(source)

                _notify(progress, status="running", stage="exact", database=database_name)
                exact_wrapper, exact_decisions = build_exact_profile(source, config)
                exact_errors = validate_exact_profile(source, exact_wrapper)

                _notify(
                    progress, status="running", stage="covering", database=database_name
                )
                covering_wrapper, covering_decisions = build_covering_profile(
                    source, exact_wrapper, config
                )
                covering_errors = validate_covering_profile(source, covering_wrapper)

                _notify(
                    progress, status="running", stage="aggressive", database=database_name
                )
                aggressive_wrapper, aggressive_decisions = build_aggressive_profile(
                    covering_wrapper, exact_wrapper, config
                )
                aggressive_errors = validate_aggressive_profile(aggressive_wrapper)

                profile_results: dict[str, dict[str, Any]] = {}
                wrappers = {
                    "exact": exact_wrapper,
                    "covering": covering_wrapper,
                    "aggressive": aggressive_wrapper,
                }
                for profile_name, wrapper in wrappers.items():
                    output_path = output_dir / profile_name / input_path.name
                    prompt_path = (
                        output_dir
                        / "prompts"
                        / profile_name
                        / f"{input_path.stem}.txt"
                    )
                    output_bytes = serialized_bytes(wrapper, config.indent)
                    prompt = render_prompt(wrapper)
                    atomic_write(output_path, output_bytes)
                    atomic_write(prompt_path, prompt.encode("utf-8"))
                    profile_results[profile_name] = _profile_record(
                        wrapper, output_bytes, prompt, output_path, prompt_path
                    )

                profile_results["exact"].update(
                    {
                        "validation_passed": not exact_errors,
                        "validation_errors": exact_errors,
                    }
                )
                profile_results["covering"].update(
                    {
                        "validation_passed": not covering_errors,
                        "validation_errors": covering_errors,
                    }
                )
                profile_results["aggressive"].update(
                    {
                        "budget_met": not aggressive_errors,
                        "validation_errors": aggressive_errors,
                        "token_budget": config.aggressive_token_budget,
                    }
                )

                all_decisions = (
                    exact_decisions + covering_decisions + aggressive_decisions
                )
                for decision in all_decisions:
                    decision_file.write(
                        json.dumps(
                            {"database_name": database_name, **decision},
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        + "\n"
                    )

                files.append(
                    {
                        "status": "completed",
                        "file": input_path.name,
                        "database_name": database_name,
                        "source": {
                            "bytes": len(source_bytes),
                            "estimated_tokens": estimated_tokens(canonical),
                            "sha256": sha256_bytes(source_bytes),
                        },
                        **profile_results,
                        "decision_count": len(all_decisions),
                    }
                )
                provenance[database_name] = {
                    "source_file": input_path.name,
                    "source_sha256": sha256_bytes(source_bytes),
                    "canonical_sha256": exact_wrapper["source_canonical_sha256"],
                    "exact_profile_sha256": sha256_bytes(
                        serialized_bytes(exact_wrapper, config.indent)
                    ),
                    "covering_source_exact_sha256": covering_wrapper[
                        "source_exact_sha256"
                    ],
                    "aggressive_source_covering_sha256": aggressive_wrapper[
                        "source_covering_sha256"
                    ],
                }
                _notify(
                    progress,
                    status="running",
                    stage="completed_database",
                    database=database_name,
                    index=file_index,
                    total=len(input_paths),
                )
            except Exception as error:
                files.append(
                    {
                        "status": "failed",
                        "file": input_path.name,
                        "database_name": database_hint,
                        "error": f"{type(error).__name__}: {error}",
                    }
                )
                _notify(
                    progress,
                    status="running",
                    stage="failed_database",
                    database=database_hint,
                    error=str(error),
                )

    if partial_run:
        files = sorted(
            [*previous_files, *files], key=lambda item: str(item.get("database_name", ""))
        )
    completed = [item for item in files if item.get("status") == "completed"]
    summary: dict[str, Any] = {
        "database_count": len(completed),
        "failed_database_count": len(files) - len(completed),
        "source_bytes": sum(item["source"]["bytes"] for item in completed),
        "exact_bytes": sum(item["exact"]["bytes"] for item in completed),
        "covering_bytes": sum(item["covering"]["bytes"] for item in completed),
        "aggressive_bytes": sum(item["aggressive"]["bytes"] for item in completed),
        "exact_validation_errors": sum(
            len(item["exact"]["validation_errors"]) for item in completed
        ),
        "covering_validation_errors": sum(
            len(item["covering"]["validation_errors"]) for item in completed
        ),
        "aggressive_budget_failures": sum(
            not item["aggressive"]["budget_met"] for item in completed
        ),
    }
    for profile_name in ("exact", "covering", "aggressive"):
        summary[profile_name] = {
            "bytes": sum(item[profile_name]["bytes"] for item in completed),
            "estimated_tokens": sum(
                item[profile_name]["estimated_tokens"] for item in completed
            ),
            "prompt_bytes": sum(
                item[profile_name]["prompt_bytes"] for item in completed
            ),
            "prompt_estimated_tokens": sum(
                item[profile_name]["prompt_estimated_tokens"] for item in completed
            ),
        }

    report = {
        "format": "schema-compression-profiles/report",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": config.to_dict(),
        "input_directory": str(input_dir),
        "output_directory": str(output_dir),
        "files": files,
        "summary": summary,
    }
    write_json(report_dir / "compression_report.json", report, config.indent)
    atomic_write(
        report_dir / "compression_report.md",
        markdown_report(report).encode("utf-8"),
    )
    write_json(report_dir / "provenance_map.json", provenance, config.indent)
    _notify(progress, status="completed", stage="finished", summary=summary)
    return report
