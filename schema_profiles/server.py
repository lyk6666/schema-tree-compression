from __future__ import annotations

import json
import mimetypes
import re
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config import PipelineConfig
from .pipeline import run_pipeline


PROFILES = {"exact", "covering", "aggressive"}
SAFE_DATABASE = re.compile(r"^[A-Za-z0-9_-]+$")


class WorkbenchState:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.input_dir = self.root / "data" / "input"
        self.output_dir = self.root / "data" / "output"
        self.report_dir = self.root / "reports"
        self.ui_dir = self.root / "ui"
        self.lock = threading.Lock()
        self.job: dict[str, Any] = {"status": "idle", "stage": "ready"}
        self.cache: dict[str, tuple[int, Any]] = {}

    def report(self) -> dict[str, Any]:
        path = self.report_dir / "compression_report.json"
        if not path.exists():
            return {"files": [], "summary": {}, "config": {}}
        return self.load_json(path)

    def load_json(self, path: Path) -> Any:
        resolved = path.resolve()
        key = str(resolved)
        modified = resolved.stat().st_mtime_ns
        cached = self.cache.get(key)
        if cached and cached[0] == modified:
            return cached[1]
        value = json.loads(resolved.read_text(encoding="utf-8"))
        self.cache[key] = (modified, value)
        return value

    def output_path(self, database: str, profile: str) -> Path:
        if profile not in PROFILES:
            raise ValueError("unknown profile")
        if not SAFE_DATABASE.fullmatch(database):
            raise ValueError("invalid database name")
        path = (self.output_dir / profile / f"schema_tree_{database}.json").resolve()
        expected = (self.output_dir / profile).resolve()
        if path.parent != expected:
            raise ValueError("output path escapes profile directory")
        if not path.exists():
            raise FileNotFoundError(path)
        return path

    def start_job(self, payload: dict[str, Any]) -> bool:
        with self.lock:
            if self.job.get("status") == "running":
                return False
            self.job = {"status": "running", "stage": "queued", "payload": payload}

        def progress(event: dict[str, Any]) -> None:
            with self.lock:
                payload_copy = self.job.get("payload", payload)
                self.job = {**event, "payload": payload_copy}

        def worker() -> None:
            try:
                config = PipelineConfig(
                    aggressive_token_budget=max(
                        500, min(int(payload.get("token_budget", 12_000)), 500_000)
                    ),
                    min_dynamic_keys=max(
                        2, min(int(payload.get("min_dynamic_keys", 5)), 100)
                    ),
                    min_pattern_coverage=max(
                        0.0, min(float(payload.get("min_pattern_coverage", 0.80)), 1.0)
                    ),
                    min_structural_similarity=max(
                        0.0,
                        min(float(payload.get("min_structural_similarity", 0.80)), 1.0),
                    ),
                    min_structural_coverage=max(
                        0.0,
                        min(float(payload.get("min_structural_coverage", 0.80)), 1.0),
                    ),
                    workload_paths=tuple(
                        str(item)
                        for item in payload.get("workload_paths", [])
                        if str(item).strip()
                    ),
                )
                database = str(payload.get("database", "all"))
                databases = [] if database == "all" else [database]
                report = run_pipeline(
                    self.input_dir,
                    self.output_dir,
                    self.report_dir,
                    config,
                    databases=databases,
                    progress=progress,
                )
                self.cache.clear()
                with self.lock:
                    self.job = {
                        "status": "completed",
                        "stage": "finished",
                        "summary": report.get("summary", {}),
                        "payload": payload,
                    }
            except Exception as error:
                with self.lock:
                    self.job = {
                        "status": "failed",
                        "stage": "failed",
                        "error": f"{type(error).__name__}: {error}",
                        "payload": payload,
                    }

        threading.Thread(target=worker, daemon=True, name="schema-compression-run").start()
        return True


def _truncate(value: Any, depth: int, max_children: int) -> Any:
    if depth <= 0:
        if isinstance(value, dict):
            return {"__truncated__": f"{len(value)} keys"}
        if isinstance(value, list):
            return [f"__truncated__: {len(value)} items"]
        return value
    if isinstance(value, dict):
        items = list(value.items())
        result = {
            key: _truncate(child, depth - 1, max_children)
            for key, child in items[:max_children]
        }
        if len(items) > max_children:
            result["__truncated__"] = f"{len(items) - max_children} more keys"
        return result
    if isinstance(value, list):
        result = [
            _truncate(child, depth - 1, max_children)
            for child in value[:max_children]
        ]
        if len(value) > max_children:
            result.append(f"__truncated__: {len(value) - max_children} more items")
        return result
    return value


def _search(value: Any, query: str, limit: int = 100) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    query = query.lower()

    def walk(node: Any, path: str) -> None:
        if len(results) >= limit:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                child_path = f"{path}.{key}" if path else str(key)
                if query in str(key).lower() or query in child_path.lower():
                    node_type = child.get("type") if isinstance(child, dict) else None
                    results.append(
                        {
                            "path": child_path,
                            "key": str(key),
                            "type": node_type,
                        }
                    )
                    if len(results) >= limit:
                        return
                walk(child, child_path)
        elif isinstance(node, list):
            for index, child in enumerate(node):
                walk(child, f"{path}[{index}]")

    walk(value, "")
    return results


class WorkbenchHandler(BaseHTTPRequestHandler):
    server_version = "SchemaCompressionWorkbench/1.0"

    @property
    def state(self) -> WorkbenchState:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, value: Any, status: int = HTTPStatus.OK) -> None:
        data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_error_json(self, message: str, status: int) -> None:
        self._send_json({"error": message}, status)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/api/status":
                with self.state.lock:
                    self._send_json(dict(self.state.job))
                return
            if parsed.path == "/api/report":
                self._send_json(self.state.report())
                return
            if parsed.path in {"/api/schema", "/api/download", "/api/search"}:
                database = query.get("database", [""])[0]
                profile = query.get("profile", ["covering"])[0]
                path = self.state.output_path(database, profile)
                if parsed.path == "/api/download":
                    data = path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header(
                        "Content-Disposition", f'inline; filename="{path.name}"'
                    )
                    self.end_headers()
                    self.wfile.write(data)
                    return
                schema = self.state.load_json(path)
                if parsed.path == "/api/search":
                    search_query = query.get("q", [""])[0].strip()
                    results = _search(schema, search_query) if search_query else []
                    self._send_json({"results": results})
                    return
                depth = max(2, min(int(query.get("depth", ["7"])[0]), 14))
                children = max(10, min(int(query.get("children", ["80"])[0]), 300))
                self._send_json(
                    {
                        "database": database,
                        "profile": profile,
                        "data": _truncate(schema, depth, children),
                    }
                )
                return
            if parsed.path == "/api/decisions":
                database = query.get("database", [""])[0]
                profile = query.get("profile", ["covering"])[0]
                limit = max(10, min(int(query.get("limit", ["200"])[0]), 1000))
                path = self.state.report_dir / "compression_decisions.jsonl"
                results = []
                if path.exists():
                    with path.open("r", encoding="utf-8") as handle:
                        for line in handle:
                            item = json.loads(line)
                            if database and item.get("database_name") != database:
                                continue
                            if profile and item.get("profile") != profile:
                                continue
                            results.append(item)
                            if len(results) >= limit:
                                break
                self._send_json({"decisions": results})
                return
            self._serve_static(parsed.path)
        except FileNotFoundError:
            self._send_error_json("requested output has not been generated", HTTPStatus.NOT_FOUND)
        except (KeyError, TypeError, ValueError) as error:
            self._send_error_json(str(error), HTTPStatus.BAD_REQUEST)
        except Exception as error:
            self._send_error_json(
                f"{type(error).__name__}: {error}", HTTPStatus.INTERNAL_SERVER_ERROR
            )

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/run":
            self._send_error_json("unknown endpoint", HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 1_000_000:
                self._send_error_json("request body is too large", HTTPStatus.BAD_REQUEST)
                return
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")
            if not self.state.start_job(payload):
                self._send_error_json(
                    "a compression run is already active", HTTPStatus.CONFLICT
                )
                return
            self._send_json({"status": "accepted"}, HTTPStatus.ACCEPTED)
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            self._send_error_json(str(error), HTTPStatus.BAD_REQUEST)

    def _serve_static(self, request_path: str) -> None:
        relative = "index.html" if request_path in {"", "/"} else request_path.lstrip("/")
        if relative not in {"index.html", "styles.css", "app.js"}:
            self._send_error_json("not found", HTTPStatus.NOT_FOUND)
            return
        path = (self.state.ui_dir / relative).resolve()
        if path.parent != self.state.ui_dir.resolve() or not path.exists():
            self._send_error_json("not found", HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


class WorkbenchServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], state: WorkbenchState):
        super().__init__(address, WorkbenchHandler)
        self.state = state


def serve(root: Path, host: str = "127.0.0.1", port: int = 8765) -> None:
    server = WorkbenchServer((host, port), WorkbenchState(root))
    print(f"Schema Compression Workbench: http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

