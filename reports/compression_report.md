# Schema Compression Profiles Report

Generated: `2026-07-18T03:38:04.247924+00:00`

## Summary

- Databases processed: 11
- Source bytes: 42,262,783
- Exact bytes: 9,918,457
- Covering bytes: 1,164,989
- Aggressive bytes: 462,251
- Exact round-trip failures: 0
- Covering validation errors: 0
- Aggressive budget failures: 0

## Per Database

| Database | Source bytes | Exact ratio | Covering ratio | Aggressive ratio | Exact valid | Covering valid | Aggressive budget |
|---|---:|---:|---:|---:|:---:|:---:|:---:|
| `california_schools` | 5,065,258 | 0.1475 | 0.0926 | 0.0145 | Yes | Yes | Yes |
| `card_games` | 125,548 | 0.3622 | 0.2202 | 0.1776 | Yes | Yes | Yes |
| `codebase_community` | 1,156,500 | 0.1959 | 0.0403 | 0.0310 | Yes | Yes | Yes |
| `debit_card_specializing` | 4,957,240 | 0.1734 | 0.0143 | 0.0083 | Yes | Yes | Yes |
| `european_football_2` | 350,110 | 0.5497 | 0.1599 | 0.1250 | Yes | Yes | Yes |
| `financial` | 8,029,238 | 0.5919 | 0.0303 | 0.0059 | Yes | Yes | Yes |
| `formula_1` | 3,435,874 | 0.5736 | 0.0170 | 0.0125 | Yes | Yes | Yes |
| `student_club` | 104,708 | 0.6099 | 0.4045 | 0.3314 | Yes | Yes | Yes |
| `superhero` | 183,549 | 0.4959 | 0.2640 | 0.2125 | Yes | Yes | Yes |
| `thrombosis_prediction` | 622,873 | 0.8539 | 0.1320 | 0.1050 | Yes | Yes | Yes |
| `toxicology` | 18,231,885 | 0.0240 | 0.0011 | 0.0009 | Yes | Yes | Yes |

## Profile Totals

| Profile | Bytes | Estimated tokens | JSON output | Prompt output |
|---|---:|---:|---|---|
| `exact` | 9,918,457 | 1,061,958 | `data/output/exact` | `data/output/prompts/exact` |
| `covering` | 1,164,989 | 145,115 | `data/output/covering` | `data/output/prompts/covering` |
| `aggressive` | 462,251 | 63,568 | `data/output/aggressive` | `data/output/prompts/aggressive` |

## Notes

- Token counts use the bundled deterministic estimator, not a model-specific tokenizer.
- Exact validity means full canonical round-trip equality.
- Covering validity means every original path and type remains represented.
- Aggressive validity reports whether the configured estimated-token budget was met.
- Full accepted/skipped/removed decisions are in `compression_decisions.jsonl`.
