from __future__ import annotations

import argparse
from pathlib import Path

from schema_profiles.config import PipelineConfig
from schema_profiles.pipeline import run_pipeline


ROOT = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build exact, covering, and aggressive schema compression profiles."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    compress = subparsers.add_parser("compress", help="run all compression profiles")
    compress.add_argument("--input", type=Path, default=ROOT / "data" / "input")
    compress.add_argument("--output", type=Path, default=ROOT / "data" / "output")
    compress.add_argument("--reports", type=Path, default=ROOT / "reports")
    compress.add_argument("--database", action="append", default=[])
    compress.add_argument("--token-budget", type=int, default=12_000)
    compress.add_argument("--min-dynamic-keys", type=int, default=5)
    compress.add_argument("--min-pattern-coverage", type=float, default=0.80)
    compress.add_argument("--min-structural-similarity", type=float, default=0.80)
    compress.add_argument("--min-structural-coverage", type=float, default=0.80)
    compress.add_argument("--workload-path", action="append", default=[])

    serve = subparsers.add_parser("serve", help="start the local workbench UI")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.command == "serve":
        from schema_profiles.server import serve

        serve(ROOT, args.host, args.port)
        return 0

    config = PipelineConfig(
        min_dynamic_keys=args.min_dynamic_keys,
        min_pattern_coverage=args.min_pattern_coverage,
        min_structural_similarity=args.min_structural_similarity,
        min_structural_coverage=args.min_structural_coverage,
        aggressive_token_budget=args.token_budget,
        workload_paths=tuple(args.workload_path),
    )

    def progress(event: dict[str, object]) -> None:
        stage = event.get("stage", "")
        database = event.get("database")
        suffix = f" [{database}]" if database else ""
        print(f"{stage}{suffix}", flush=True)

    report = run_pipeline(
        args.input,
        args.output,
        args.reports,
        config,
        databases=args.database,
        progress=progress,
    )
    summary = report["summary"]
    print(
        f"Completed {summary['database_count']} database(s); "
        f"failed={summary['failed_database_count']}; "
        f"exact_errors={summary['exact_validation_errors']}; "
        f"covering_errors={summary['covering_validation_errors']}; "
        f"budget_failures={summary['aggressive_budget_failures']}"
    )
    return 0 if summary["failed_database_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

