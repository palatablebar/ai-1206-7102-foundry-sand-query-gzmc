"""Command-line interface for foundry coated sand query rewriting and dictionary rollout."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from foundry_sand_query.binder_dict_hub import (
    CanaryRequest,
    ConflictVersionError,
    PublishRequest,
    RollbackRequest,
)
from foundry_sand_query.sand_orchestrator import FoundrySandOrchestrator


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser with demo, degraded, expand, canary, and bench commands."""
    parser = argparse.ArgumentParser(
        prog="foundry_sand_query.cli",
        description="Foundry coated sand AFS query expansion and refractory dictionary CLI",
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="Optional SQLite WAL database path (defaults to temporary isolated DB for demo/degraded)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="Run clean workshop query expansion, canary rollout, and benchmark demo")
    sub.add_parser("degraded", help="Run dirty inputs, OOD rejection, stale version conflict, and export fallback")

    p_expand = sub.add_parser("expand", help="Expand a single foundry sand query")
    p_expand.add_argument("--query", required=True, help="Raw workshop query string")
    p_expand.add_argument("--alloy", default=None, help="Optional alloy hint (e.g., 高锰钢, 灰铁)")
    p_expand.add_argument("--temp-c", type=int, default=None, help="Pouring temperature in Celsius")
    p_expand.add_argument("--request-key", default=None, help="Deterministic canary routing key")
    p_expand.add_argument("--top-k", type=int, default=5, help="Maximum recommendations to return")

    p_canary = sub.add_parser("canary", help="Inspect, publish, switch, or roll back dictionary editions")
    p_canary.add_argument(
        "--action",
        choices=["status", "publish", "switch", "rollback"],
        default="status",
        help="Dictionary lifecycle action",
    )
    p_canary.add_argument("--expected-version", type=int, default=None, help="Optimistic lock expected active version")
    p_canary.add_argument("--edition-tag", default="v2026.12.cli", help="Tag when publishing an edition")
    p_canary.add_argument("--description", default="CLI dictionary publish", help="Publish description")
    p_canary.add_argument("--canary-version", type=int, default=None, help="Target canary version for switch")
    p_canary.add_argument("--ratio", type=int, default=20, help="Canary traffic percentage (0..100)")
    p_canary.add_argument("--target-version", type=int, default=1, help="Rollback target version")
    p_canary.add_argument("--activate", action="store_true", help="Promote published edition immediately")

    p_bench = sub.add_parser("bench", help="Evaluate retrieval benchmark cases")
    p_bench.add_argument("--cases", default=None, help="Path to JSON benchmark cases file")
    p_bench.add_argument("--k", type=int, default=5, help="Cutoff rank k for NDCG@k and Recall@k")
    return parser


def _create_orchestrator(db_path: str | None, isolated_temp: bool) -> tuple[FoundrySandOrchestrator, tempfile.TemporaryDirectory[str] | None]:
    if db_path:
        return FoundrySandOrchestrator(db_path=db_path), None
    if isolated_temp:
        tmp = tempfile.TemporaryDirectory(prefix="foundry_sand_cli_")
        return FoundrySandOrchestrator(db_path=Path(tmp.name) / "cli_sand.sqlite3"), tmp
    return FoundrySandOrchestrator(), None


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    use_temp = args.command in {"demo", "degraded"}
    orch, tmp_ctx = _create_orchestrator(args.db_path, isolated_temp=use_temp)

    try:
        if args.command == "demo":
            payload = orch.run_demo()
        elif args.command == "degraded":
            payload = orch.run_degraded()
        elif args.command == "expand":
            payload = orch.expand_query(
                raw_query=args.query,
                alloy_hint=args.alloy,
                pouring_temp_c=args.temp_c,
                request_key=args.request_key,
                top_k=args.top_k,
            )
        elif args.command == "canary":
            cur_state = orch.dict_hub.get_state()
            exp_ver = (
                args.expected_version
                if args.expected_version is not None
                else cur_state.active_version
            )
            if args.action == "status":
                payload = orch.get_binder_state()
            elif args.action == "publish":
                payload = orch.publish_edition(
                    PublishRequest(
                        expected_version=exp_ver,
                        edition_tag=args.edition_tag,
                        description=args.description,
                        activate_immediately=args.activate,
                        canary_ratio=args.ratio,
                    )
                )
            elif args.action == "switch":
                payload = orch.switch_canary(
                    CanaryRequest(
                        expected_version=exp_ver,
                        canary_version=args.canary_version,
                        canary_ratio=args.ratio,
                    )
                )
            else:
                payload = orch.rollback_edition(
                    RollbackRequest(
                        expected_version=exp_ver,
                        target_version=args.target_version,
                    )
                )
        elif args.command == "bench":
            raw_cases = None
            if args.cases:
                raw_cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
            payload = orch.evaluate_benchmark(raw_cases=raw_cases, k=args.k)
        else:
            parser.error(f"Unsupported command: {args.command}")
            return 2

        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except ConflictVersionError as exc:
        print(json.dumps({"error": str(exc), "code": "VERSION_CONFLICT"}, ensure_ascii=False), file=sys.stderr)
        return 1
    except Exception as exc:
        print(json.dumps({"error": str(exc), "code": "CLI_ERROR"}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
