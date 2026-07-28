# Schema Tree Compression

An isolated offline schema-tree compression system with exact, covering, and aggressive outputs plus a local inspection workbench.

## Profile Contracts

| Profile | Contract | Main operators |
|---|---|---|
| Exact | Expands to the canonical source exactly. | Reversible key sets, templates/deltas, property components, subtree DAG references. |
| Covering | Every observed source path and type remains represented. | Dynamic-key patterns, structural clusters, optional fields, type unions, exact DAG references. |
| Aggressive | Meets a configured estimated-token budget when structurally possible. | Metadata projection, utility-per-token path selection, workload protection, exact DAG references. |

The profiles share one authoritative source. Exact and Covering are built from
the canonical source, while Aggressive projects the Covering result into a
configured token budget:

```text
canonical source -> exact profile
                \-> covering profile -> aggressive profile
```

Covering and aggressive outputs include hashes that trace them back to the exact and source representations.

## Folder Layout

```text
Schema Compression Profiles/
  run.py
  schema_profiles/         Python implementation
  ui/                      Local workbench
  tests/                   Automated tests
  data/input/              Bundled copy of the 11 source schemas
  data/output/exact/       Reconstructable profile JSON
  data/output/covering/    Complete generalized profile JSON
  data/output/aggressive/  Budgeted profile JSON
  data/output/prompts/     Compact text renderings
  data/output/query_index/ Groundwork-ready offline retrieval artifacts
  reports/                 Reports, decisions, and provenance
```

No implementation artifact is written outside this folder.

## Run All Profiles

From this directory:

```powershell
python run.py compress --token-budget 12000
```

Run one database:

```powershell
python run.py compress `
  --database card_games `
  --token-budget 12000
```

Protect workload paths in aggressive mode:

```powershell
python run.py compress `
  --workload-path orders.customer_id `
  --workload-path orders.total_amount
```

## Start the Server and UI

The backend server also serves the browser UI, so only one process needs to be
started. In PowerShell, run:

```powershell
.\start_ui.ps1
```

Alternatively, start the server directly:

```powershell
python run.py serve --port 8765
```

After the terminal reports that the server is running, open the UI at
`http://127.0.0.1:8765`.

Keep that terminal open while using the UI. Press `Ctrl+C` in the terminal to
stop both the server and UI. If port `8765` is already occupied, choose another
port in the direct command and open the matching URL.

The workbench supports:

- database and profile selection;
- byte/token/ratio comparison;
- schema-tree preview with configurable depth;
- path and field search;
- compression-decision inspection;
- dynamic threshold and budget controls;
- background compression runs;
- direct JSON output viewing.

## Output Artifacts

| Artifact | Purpose |
|---|---|
| `data/output/<profile>/schema_tree_<db>.json` | Compressed profile wrapper and definitions. |
| `data/output/prompts/<profile>/schema_tree_<db>.txt` | Compact LLM-facing rendering. |
| `data/output/query_index/manifest.json` | Versioned inventory, profile hashes, and artifact metadata for Groundwork. |
| `data/output/query_index/<db>.paths.jsonl` | Fully resolved, stable-ID path records with parents, arrays, types, and dynamic-key evidence. |
| `data/output/query_index/<db>.fts.sqlite3` | Read-only FTS5 retrieval index with precomputed token document frequencies. |
| `reports/compression_report.json` | Complete machine-readable metrics. |
| `reports/compression_report.md` | Human-readable aggregate comparison. |
| `reports/compression_decisions.jsonl` | Accepted, skipped, and removed candidates. |
| `reports/provenance_map.json` | Source and profile hash chain. |

## Validation

Exact:

```text
expand(exact_profile) == canonicalize(source)
```

Covering:

```text
every original field path and observed type is represented
```

Aggressive:

```text
all references resolve and estimated output tokens <= configured budget
```

Run tests:

```powershell
python -m unittest discover -s tests -v
```

## Groundwork Offline Query Index

Groundwork does not resolve covering profiles or build retrieval indexes when a
query starts. Generate all query-time artifacts once from the Groundwork
project:

```powershell
cd D:\Natural_Language_Queries\text_to_mql_system
.\.venv\Scripts\python.exe scripts\preprocess_schemas.py
```

This processes all 11 covering profiles and writes the application-local
package to
`D:\Natural_Language_Queries\text_to_mql_system\data\schema\query_index\`.
The older `data/output/query_index/` copy is retained as a source-side snapshot
but is no longer used by the application. To rebuild only selected databases
during development, repeat `--database`:

```powershell
.\.venv\Scripts\python.exe scripts\preprocess_schemas.py `
  --database student_club `
  --database financial
```

At startup and query time, Groundwork opens the packaged indexes read-only and
discovers databases from their manifest. It validates the manifest format, path
count, profile hash metadata, and FTS index version. Source profiles are not a
runtime dependency, but when they are available their hashes are checked for
staleness. Missing, incomplete, or stale artifacts produce a clear
preprocessing error; they are never silently regenerated by the running
service.

The implementation uses only the Python standard library and requires Python
3.10 or newer. The PowerShell launchers use `.venv\Scripts\python.exe` when a
local virtual environment exists and otherwise use `python` from `PATH`.

## Token Metric

The project uses a deterministic tokenizer-independent estimator based on identifiers, numbers, and punctuation. It is suitable for consistent profile comparison and budget control, but it is not identical to any specific LLM tokenizer. A deployment integration should add the exact target tokenizer as another metric without changing the profile contracts.

## License

The implementation is available under the [MIT License](LICENSE). Bundled input
schemas remain subject to the terms of their underlying source datasets; the
software license does not relicense third-party data.
