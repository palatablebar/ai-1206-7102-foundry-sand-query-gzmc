"""Standard-library ThreadingHTTPServer JSON API for foundry sand query expansion."""

from __future__ import annotations

import argparse
import json
import os
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from foundry_sand_query.binder_dict_hub import (
    CanaryRequest,
    ConflictVersionError,
    PublishRequest,
    RollbackRequest,
)
from foundry_sand_query.sand_orchestrator import FoundrySandOrchestrator

ROUTE_MANIFEST: tuple[dict[str, str], ...] = (
    {"method": "GET", "path": "/healthz", "summary": "Service liveness and SQLite WAL status"},
    {"method": "GET", "path": "/routes", "summary": "Available HTTP JSON route inventory"},
    {"method": "POST", "path": "/api/sand/expand", "summary": "Scan, normalize, rewrite, policy-gate, and calibrate query"},
    {"method": "POST", "path": "/api/sand/grain-norm", "summary": "Normalize AFS fineness, sieve weights, LOI, and pouring band"},
    {"method": "POST", "path": "/api/sand/policy-check", "summary": "Evaluate refractory safety rules for alloy and temperature"},
    {"method": "GET", "path": "/api/binder/state", "summary": "Inspect dictionary editions, canary state, and cache invalidations"},
    {"method": "POST", "path": "/api/binder/publish", "summary": "Publish monotonic dictionary edition with optimistic lock"},
    {"method": "POST", "path": "/api/binder/canary", "summary": "Update canary traffic ratio or promote canary edition"},
    {"method": "POST", "path": "/api/binder/rollback", "summary": "Roll back active dictionary state to a historical version"},
    {"method": "POST", "path": "/api/bench/evaluate", "summary": "Run MRR, NDCG@k, and Recall@k benchmark evaluation"},
    {"method": "GET", "path": "/api/ledger/entries", "summary": "Read SHA-256 hash-chained rewrite audit ledger"},
)


class SandRequestHandler(BaseHTTPRequestHandler):
    """JSON HTTP handler bound to a shared FoundrySandOrchestrator instance."""

    orchestrator: FoundrySandOrchestrator

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, body: dict[str, object]) -> None:
        raw = (json.dumps(body, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_object(self) -> dict[str, object] | None:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing Content-Length header", "code": "BAD_REQUEST"})
            return None
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length header", "code": "BAD_REQUEST"})
            return None
        if length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty JSON request body", "code": "BAD_REQUEST"})
            return None
        raw_bytes = self.rfile.read(length)
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Malformed JSON: {exc}", "code": "BAD_REQUEST"})
            return None
        if not isinstance(parsed, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Request body must be a JSON object", "code": "BAD_REQUEST"})
            return None
        return parsed

    def _require_fields(self, body: dict[str, object], fields: tuple[str, ...]) -> bool:
        missing = [f for f in fields if f not in body or body[f] is None]
        if missing:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": f"Missing required fields: {', '.join(missing)}", "code": "BAD_REQUEST"},
            )
            return False
        return True

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query_params = parse_qs(parsed.query)

        if path == "/healthz":
            state = self.orchestrator.dict_hub.get_state()
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "service": "foundry_sand_query",
                    "active_version": state.active_version,
                    "config_hash": state.config_hash,
                },
            )
            return

        if path == "/routes":
            self._send_json(HTTPStatus.OK, {"routes": list(ROUTE_MANIFEST)})
            return

        if path == "/api/binder/state":
            self._send_json(HTTPStatus.OK, self.orchestrator.get_binder_state())
            return

        if path == "/api/ledger/entries":
            limit_raw = query_params.get("limit", ["50"])[0]
            try:
                limit = max(1, min(500, int(limit_raw)))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "limit must be an integer", "code": "BAD_REQUEST"})
                return
            self._send_json(HTTPStatus.OK, self.orchestrator.get_ledger_entries(limit=limit))
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}", "code": "NOT_FOUND"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        body = self._read_json_object()
        if body is None:
            return

        try:
            if path == "/api/sand/expand":
                if not self._require_fields(body, ("query",)):
                    return
                if not isinstance(body["query"], str):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "query must be a string", "code": "BAD_REQUEST"})
                    return
                temp_val = int(body["pouring_temp_c"]) if body.get("pouring_temp_c") is not None else None
                top_k = int(body.get("top_k", 5))
                res = self.orchestrator.expand_query(
                    raw_query=body["query"],
                    alloy_hint=str(body["alloy_hint"]) if body.get("alloy_hint") is not None else None,
                    pouring_temp_c=temp_val,
                    request_key=str(body["request_key"]) if body.get("request_key") is not None else None,
                    top_k=top_k,
                )
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/sand/grain-norm":
                if not self._require_fields(body, ("query",)):
                    return
                if not isinstance(body["query"], str):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "query must be a string", "code": "BAD_REQUEST"})
                    return
                temp_val = int(body["pouring_temp_c"]) if body.get("pouring_temp_c") is not None else None
                res = self.orchestrator.normalize_grain(
                    query_text=body["query"],
                    alloy_hint=str(body["alloy_hint"]) if body.get("alloy_hint") is not None else None,
                    pouring_temp_c=temp_val,
                )
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/sand/policy-check":
                if not self._require_fields(body, ("alloy_context", "pouring_temp_c")):
                    return
                res = self.orchestrator.check_policy(
                    alloy_context=str(body["alloy_context"]),
                    pouring_temp_c=int(body["pouring_temp_c"]),
                )
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/binder/publish":
                if not self._require_fields(body, ("expected_version", "edition_tag")):
                    return
                patches = tuple(body.get("synonym_patches", ()))
                overrides = {
                    str(k): float(v)
                    for k, v in dict(body.get("canary_edge_overrides", {})).items()
                }
                req = PublishRequest(
                    expected_version=int(body["expected_version"]),
                    edition_tag=str(body["edition_tag"]),
                    description=str(body.get("description", "")),
                    synonym_patches=patches,
                    canary_edge_overrides=overrides,
                    activate_immediately=bool(body.get("activate_immediately", False)),
                    canary_ratio=int(body.get("canary_ratio", 0)),
                )
                self._send_json(HTTPStatus.OK, self.orchestrator.publish_edition(req))
                return

            if path == "/api/binder/canary":
                if not self._require_fields(body, ("expected_version", "canary_ratio")):
                    return
                canary_ver = int(body["canary_version"]) if body.get("canary_version") is not None else None
                req = CanaryRequest(
                    expected_version=int(body["expected_version"]),
                    canary_version=canary_ver,
                    canary_ratio=int(body["canary_ratio"]),
                )
                self._send_json(HTTPStatus.OK, self.orchestrator.switch_canary(req))
                return

            if path == "/api/binder/rollback":
                if not self._require_fields(body, ("expected_version", "target_version")):
                    return
                req = RollbackRequest(
                    expected_version=int(body["expected_version"]),
                    target_version=int(body["target_version"]),
                    reason=str(body.get("reason", "api_rollback")),
                )
                self._send_json(HTTPStatus.OK, self.orchestrator.rollback_edition(req))
                return

            if path == "/api/bench/evaluate":
                raw_cases = body.get("cases")
                if raw_cases is not None and not isinstance(raw_cases, list):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "cases must be a JSON array", "code": "BAD_REQUEST"})
                    return
                k_val = int(body.get("k", 5))
                self._send_json(HTTPStatus.OK, self.orchestrator.evaluate_benchmark(raw_cases=raw_cases, k=k_val))
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {path}", "code": "NOT_FOUND"})
        except ConflictVersionError as exc:
            self._send_json(HTTPStatus.CONFLICT, {"error": str(exc), "code": "VERSION_CONFLICT"})
        except (ValueError, TypeError, KeyError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "BAD_REQUEST"})


def create_http_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    orchestrator: FoundrySandOrchestrator | None = None,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer bound to the foundry sand orchestrator."""
    orch = orchestrator or FoundrySandOrchestrator()

    class BoundHandler(SandRequestHandler):
        orchestrator = orch

    return ThreadingHTTPServer((host, port), BoundHandler)


def main() -> int:
    """Run the standard-library HTTP API server."""
    parser = argparse.ArgumentParser(description="Foundry coated sand HTTP JSON server")
    parser.add_argument("--host", default=os.environ.get("FOUNDRY_SAND_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("FOUNDRY_SAND_PORT", "8000")))
    parser.add_argument("--db-path", default=os.environ.get("FOUNDRY_SAND_DB"))
    args = parser.parse_args()

    orch = FoundrySandOrchestrator(db_path=args.db_path)
    server = create_http_server(host=args.host, port=args.port, orchestrator=orch)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
