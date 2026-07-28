# Groundwork Offline Query Index

This directory contains query-time artifacts derived from the complete
`../covering/` schema profiles.

For every database:

- `<database>.paths.jsonl` stores fully resolved path records, stable path IDs,
  parent relationships, BSON types, array ancestry, and dynamic-key evidence.
- `<database>.fts.sqlite3` stores the FTS5 retrieval index and offline
  document-frequency statistics.
- `manifest.json` records the format version, source profile hash and timestamp,
  path/collection counts, and artifact hashes.

Groundwork reads these files directly and read-only. It does not resolve schema
references or build FTS/token statistics while serving a query.

Regenerate the complete directory after changing a covering profile:

```powershell
cd D:\Natural_Language_Queries\text_to_mql_system
.\.venv\Scripts\python.exe scripts\preprocess_schemas.py
```
