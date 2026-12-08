"""End-to-end orchestrator composing the eight foundry sand query services."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from foundry_sand_query.afs_grain_norm import AfsGrainNormService, GrainNormRequest
from foundry_sand_query.binder_dict_hub import (
    BinderDictHubService,
    CanaryRequest,
    ConflictVersionError,
    PublishRequest,
    RollbackRequest,
)
from foundry_sand_query.foundry_bench_eval import FoundryBenchEvalService
from foundry_sand_query.refractory_policy import RefractoryPolicyService, SandCandidateSpec
from foundry_sand_query.resin_syngraph import ResinSyngraphService
from foundry_sand_query.sand_rewrite_ledger import LedgerQueryFilter, SandRewriteLedgerService
from foundry_sand_query.sand_score_cal import CalibrationConfig, SandScoreCalService, ScoreCandidate
from foundry_sand_query.sand_sqlite_hub import SandSqliteHub
from foundry_sand_query.sand_term_scanner import SandTermScannerService, TokenKind

_DOMAIN_TOKEN_KINDS = {
    TokenKind.MESH_SPEC,
    TokenKind.AFS_SPEC,
    TokenKind.LOI_SPEC,
    TokenKind.STRENGTH_SPEC,
    TokenKind.TEMP_C,
    TokenKind.BASE_SAND,
    TokenKind.RESIN_BINDER,
    TokenKind.ALLOY_GRADE,
    TokenKind.PROCESS_INTENT,
}


def resolve_project_root() -> Path:
    """Locate the project root containing configs/ and sample_data/."""
    return Path(__file__).resolve().parents[2]


class FoundrySandOrchestrator:
    """Coordinates query scanning, AFS normalization, DAG expansion, policy, calibration, and audit."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        rules_path: str | Path | None = None,
        catalog_path: str | Path | None = None,
        fallback_dir: str | Path | None = None,
    ) -> None:
        root = resolve_project_root()
        self.root = root
        self.rules_path = Path(
            rules_path or os.environ.get("FOUNDRY_SAND_RULES") or (root / "configs" / "foundry_rules.json")
        )
        self.catalog_path = Path(
            catalog_path or os.environ.get("FOUNDRY_SAND_CATALOG") or (root / "configs" / "sand_catalog_seed.json")
        )
        resolved_db = db_path or os.environ.get("FOUNDRY_SAND_DB") or (root / "data" / "foundry_sand.sqlite3")
        self.fallback_dir = Path(fallback_dir) if fallback_dir else Path(tempfile.gettempdir()) / "foundry_sand_fallback"

        self.seed_rules = json.loads(self.rules_path.read_text(encoding="utf-8"))
        catalog_data = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        self.catalog: tuple[SandCandidateSpec, ...] = tuple(
            SandCandidateSpec(
                sku=str(item["sku"]),
                name=str(item["name"]),
                sand_base=str(item["sand_base"]),
                refractoriness_c=int(item["refractoriness_c"]),
                resin_traits=tuple(str(t) for t in item.get("resin_traits", ())),
                thermal_expansion_pct=float(item.get("thermal_expansion_pct", 0.5)),
                suitable_alloys=tuple(str(a) for a in item.get("suitable_alloys", ())),
                pouring_min_c=int(item.get("pouring_min_c", 1250)),
                pouring_max_c=int(item.get("pouring_max_c", 1550)),
                base_logit=float(item.get("base_logit", 1.5)),
            )
            for item in catalog_data.get("sands", [])
        )
        self._catalog_by_sku = {c.sku: c for c in self.catalog}
        self._catalog_meta_by_sku: dict[str, dict[str, str]] = {
            str(item["sku"]): {
                "mesh_spec": str(item.get("mesh_spec", "")),
                "sand_base_cn": str(item.get("sand_base_cn", "")),
            }
            for item in catalog_data.get("sands", [])
        }

        self.sqlite_hub = SandSqliteHub(resolved_db)
        self.scanner = SandTermScannerService()
        self.grain_norm = AfsGrainNormService()
        self.dict_hub = BinderDictHubService(self.sqlite_hub, self.seed_rules)

        state = self.dict_hub.get_state()
        active_payload = self.dict_hub.get_edition(state.active_version).payload
        cal_cfg = active_payload.get("calibration", {})
        self.syngraph = ResinSyngraphService.from_raw_rules(
            raw_edges=list(active_payload.get("synonym_edges", [])),
            config_hash=state.config_hash,
            canary_overrides=dict(active_payload.get("canary_edge_overrides", {})),
            beam_width=int(cal_cfg.get("max_beam_width", 6)),
            max_depth=int(cal_cfg.get("max_beam_depth", 4)),
            length_penalty=float(cal_cfg.get("length_penalty", 0.12)),
        )
        self.policy = RefractoryPolicyService.from_raw_rules(
            raw_rules=list(active_payload.get("policy_rules", [])),
            config_hash=state.config_hash,
        )
        self.score_cal = SandScoreCalService(
            CalibrationConfig(
                temperature=float(cal_cfg.get("temperature", 1.25)),
                energy_threshold=float(cal_cfg.get("energy_threshold", -1.35)),
                min_top_prob=float(cal_cfg.get("min_top_prob", 0.28)),
            )
        )
        self.ledger = SandRewriteLedgerService(
            self.sqlite_hub,
            config_hash=state.config_hash,
            fallback_dir=self.fallback_dir,
        )
        self.bench_eval = FoundryBenchEvalService()
        self.dict_hub.bind_downstream(self.syngraph, self.policy, self.ledger)

    def _compute_domain_coverage(self, scan_tokens: tuple[Any, ...]) -> float:
        if not scan_tokens:
            return 0.0
        hits = sum(1 for tok in scan_tokens if tok.kind in _DOMAIN_TOKEN_KINDS)
        return hits / len(scan_tokens)

    def expand_query(
        self,
        raw_query: str,
        alloy_hint: str | None = None,
        pouring_temp_c: int | None = None,
        request_key: str | None = None,
        top_k: int = 5,
    ) -> dict[str, object]:
        """Execute full query scan -> AFS norm -> DAG rewrite -> policy -> calibration -> ledger."""
        scan_res = self.scanner.scan(raw_query)
        grain_res = self.grain_norm.normalize(
            GrainNormRequest(
                query_text=scan_res.normalized_text,
                alloy_hint=alloy_hint,
                pouring_temp_c=pouring_temp_c,
            )
        )
        route = self.dict_hub.route_request(request_key or scan_res.normalized_text or "default")

        seed_terms = [
            tok.text
            for tok in scan_res.tokens
            if tok.kind in {
                TokenKind.BASE_SAND,
                TokenKind.RESIN_BINDER,
                TokenKind.ALLOY_GRADE,
                TokenKind.PROCESS_INTENT,
                TokenKind.GENERAL,
            }
        ]
        if alloy_hint:
            seed_terms.append(alloy_hint)

        rewrite_res = self.syngraph.expand_terms(
            seed_terms,
            canary_active=route.is_canary,
            top_k=max(4, top_k * 2),
        )

        eff_temp = (
            pouring_temp_c
            or grain_res.pouring_band.requested_temp_c
            or (grain_res.pouring_band.min_temp_c + grain_res.pouring_band.max_temp_c) // 2
        )
        eff_alloy = f"{alloy_hint or ''} {grain_res.pouring_band.alloy_family} {scan_res.normalized_text}".strip()
        policy_report = self.policy.evaluate_catalog(
            self.catalog,
            alloy_context=eff_alloy,
            pouring_temp_c=eff_temp,
        )

        domain_cov = self._compute_domain_coverage(scan_res.tokens)
        rewritten_terms = {c.rewritten_term: c.score for c in rewrite_res.candidates}
        cal_inputs: list[ScoreCandidate] = []
        for rec in policy_report.approved:
            spec = self._catalog_by_sku[rec.sku]
            meta = self._catalog_meta_by_sku[rec.sku]
            mesh_bonus = 0.65 if meta["mesh_spec"] == grain_res.sieve.mesh_spec else 0.0
            trait_bonus = 0.85 if ("低氮" in scan_res.normalized_text and "low_nitrogen" in spec.resin_traits) else 0.0
            alloy_bonus = 0.55 if any(a in eff_alloy for a in spec.suitable_alloys) else 0.0
            rewrite_bonus = 0.0
            for term, w in rewritten_terms.items():
                if term in spec.name or term in meta["sand_base_cn"]:
                    rewrite_bonus = max(rewrite_bonus, 0.75 * w)
            logit = rec.adjusted_logit + mesh_bonus + trait_bonus + alloy_bonus + rewrite_bonus
            if domain_cov < 0.15:
                logit -= 4.5
            cal_inputs.append(ScoreCandidate(item_id=rec.sku, label=rec.name, raw_logit=logit))

        cal_res = self.score_cal.calibrate(cal_inputs, domain_coverage=domain_cov)
        recommended = (
            []
            if cal_res.ood_rejected
            else [c.to_dict() for c in cal_res.candidates[: max(1, top_k)]]
        )

        ledger_entry = self.ledger.append_entry(
            action="EXPAND_QUERY",
            raw_query=raw_query,
            config_hash=route.config_hash,
            payload={
                "normalized_text": scan_res.normalized_text,
                "routed_version": route.routed_version,
                "is_canary": route.is_canary,
                "ood_rejected": cal_res.ood_rejected,
                "blocked_skus": [b.sku for b in policy_report.blocked],
                "recommended_skus": [item["item_id"] for item in recommended],
            },
        )

        return {
            "query": raw_query,
            "config_hash": route.config_hash,
            "routing": {
                "request_key": route.request_key,
                "bucket": route.bucket,
                "is_canary": route.is_canary,
                "routed_version": route.routed_version,
            },
            "scan": scan_res.to_dict(),
            "grain_norm": grain_res.to_dict(),
            "rewrites": rewrite_res.to_dict(),
            "policy": policy_report.to_dict(),
            "calibration": cal_res.to_dict(),
            "recommended": recommended,
            "ledger_entry": ledger_entry.to_dict(),
        }

    def normalize_grain(
        self,
        query_text: str,
        alloy_hint: str | None = None,
        pouring_temp_c: int | None = None,
    ) -> dict[str, object]:
        """Run standalone scanner + AFS grain normalization."""
        scan_res = self.scanner.scan(query_text)
        norm_res = self.grain_norm.normalize(
            GrainNormRequest(
                query_text=scan_res.normalized_text,
                alloy_hint=alloy_hint,
                pouring_temp_c=pouring_temp_c,
            )
        )
        return {
            "scan": scan_res.to_dict(),
            "grain_norm": norm_res.to_dict(),
        }

    def check_policy(
        self,
        alloy_context: str,
        pouring_temp_c: int,
    ) -> dict[str, object]:
        """Run refractory safety policy check across the seed sand catalog."""
        report = self.policy.evaluate_catalog(
            self.catalog,
            alloy_context=alloy_context,
            pouring_temp_c=pouring_temp_c,
        )
        return report.to_dict()

    def get_binder_state(self) -> dict[str, object]:
        """Return current dictionary rollout state, editions, and invalidation events."""
        state = self.dict_hub.get_state()
        editions = [ed.to_dict() for ed in self.dict_hub.list_editions()]
        events = [ev.to_dict() for ev in self.dict_hub.list_invalidation_events()]
        return {
            "state": state.to_dict(),
            "editions": editions,
            "invalidation_events": events,
            "downstream_invalidations": {
                "resin_syngraph": self.syngraph.invalidation_count,
                "refractory_policy": self.policy.invalidation_count,
                "sand_rewrite_ledger": self.ledger.invalidation_count,
            },
        }

    def publish_edition(self, request: PublishRequest) -> dict[str, object]:
        """Publish new dictionary edition and record ledger event."""
        state, event = self.dict_hub.publish_edition(request)
        self.ledger.append_entry(
            action="PUBLISH_EDITION",
            raw_query=request.edition_tag,
            config_hash=state.config_hash,
            payload={"version": event.version, "notified": list(event.notified_modules)},
        )
        return {"state": state.to_dict(), "event": event.to_dict()}

    def switch_canary(self, request: CanaryRequest) -> dict[str, object]:
        """Switch canary percentage and record ledger event."""
        state, event = self.dict_hub.switch_canary(request)
        self.ledger.append_entry(
            action="SWITCH_CANARY",
            raw_query=f"canary_v{request.canary_version}:{request.canary_ratio}%",
            config_hash=state.config_hash,
            payload={"canary_ratio": state.canary_ratio, "notified": list(event.notified_modules)},
        )
        return {"state": state.to_dict(), "event": event.to_dict()}

    def rollback_edition(self, request: RollbackRequest) -> dict[str, object]:
        """Roll back to a prior edition and record ledger event."""
        state, event = self.dict_hub.rollback_edition(request)
        self.ledger.append_entry(
            action="ROLLBACK_EDITION",
            raw_query=f"rollback_to_v{request.target_version}",
            config_hash=state.config_hash,
            payload={"active_version": state.active_version, "notified": list(event.notified_modules)},
        )
        return {"state": state.to_dict(), "event": event.to_dict()}

    def evaluate_benchmark(
        self,
        raw_cases: list[dict[str, object]] | None = None,
        k: int = 5,
    ) -> dict[str, object]:
        """Evaluate retrieval benchmark cases using sample data when none supplied."""
        if raw_cases is None:
            sample_path = self.root / "sample_data" / "sand_eval_cases.json"
            raw_cases = json.loads(sample_path.read_text(encoding="utf-8"))
        cases = self.bench_eval.parse_cases(raw_cases)
        summary = self.bench_eval.evaluate_batch(cases, k=k)
        return summary.to_dict()

    def get_ledger_entries(self, limit: int = 50) -> dict[str, object]:
        """List recent ledger entries together with SHA-256 chain verification."""
        entries = self.ledger.list_entries(LedgerQueryFilter(limit=limit))
        verification = self.ledger.verify_chain()
        return {
            "active_config_hash": self.ledger.config_hash,
            "verification": verification.to_dict(),
            "entries": [e.to_dict() for e in entries],
        }

    def run_demo(self) -> dict[str, object]:
        """Run standard clean foundry workshop query workflow, canary switch, and benchmark."""
        q1 = self.expand_query("50/100目宝珠砂 高锰钢 1560℃", alloy_hint="高锰钢", pouring_temp_c=1560, request_key="demo-1")
        q2 = self.expand_query("70/140目 低氮酚醛树脂砂 灰铁 HT250 1380℃", alloy_hint="灰铁", pouring_temp_c=1380, request_key="demo-2")

        cur_ver = self.dict_hub.get_state().active_version
        pub = self.publish_edition(
            PublishRequest(
                expected_version=cur_ver,
                edition_tag="v2026.12.02-demo-canary",
                description="Demo canary expansion weights",
                synonym_patches=(
                    {"source": "耐磨衬板砂", "target": "铬铁矿砂", "weight": 0.94, "edge_type": "alloy_intent", "min_refractory_c": 1820},
                ),
                canary_ratio=30,
            )
        )
        bench = self.evaluate_benchmark(k=3)
        chain = self.ledger.verify_chain()
        return {
            "mode": "demo",
            "steel_query": {
                "recommended": q1["recommended"],
                "blocked_skus": [b["sku"] for b in q1["policy"]["blocked"]],
            },
            "iron_query": {
                "recommended": q2["recommended"],
                "afs_gfn": q2["grain_norm"]["sieve"]["afs_gfn"],
            },
            "canary_publish": pub,
            "benchmark": bench,
            "ledger_verification": chain.to_dict(),
        }

    def run_degraded(self) -> dict[str, object]:
        """Exercise dirty workshop inputs, OOD rejection, stale lock rejection, and export fallback."""
        dirty_path = self.root / "sample_data" / "molder_queries_dirty.json"
        dirty_cases = json.loads(dirty_path.read_text(encoding="utf-8"))
        dirty_outputs = [
            self.expand_query(
                case["raw_query"],
                alloy_hint=case.get("alloy_hint"),
                pouring_temp_c=case.get("pouring_temp_c"),
                request_key=case.get("request_key"),
            )
            for case in dirty_cases
        ]

        # Exercise stale optimistic lock error
        stale_error = None
        try:
            self.publish_edition(
                PublishRequest(
                    expected_version=0,
                    edition_tag="stale-attempt",
                    description="Should be rejected by optimistic lock",
                )
            )
        except ConflictVersionError as exc:
            stale_error = str(exc)

        # Exercise non-writable export target fallback (regular file acting as parent directory)
        with tempfile.TemporaryDirectory() as tmp_dir:
            blocker = Path(tmp_dir) / "not_a_directory"
            blocker.write_text("file-blocker", encoding="utf-8")
            bad_target = blocker / "ledger_export.json"
            fb_dir = Path(tmp_dir) / "fallback"
            self.ledger.fallback_dir = fb_dir
            export_res = self.ledger.export_atomic_json(bad_target)

        bench = self.evaluate_benchmark(k=5)
        return {
            "mode": "degraded",
            "dirty_case_count": len(dirty_outputs),
            "dirty_summaries": [
                {
                    "normalized_text": out["scan"]["normalized_text"],
                    "bom_count": out["scan"]["diagnostics"]["bom_count"],
                    "stripped_cf_count": out["scan"]["diagnostics"]["stripped_cf_count"],
                    "ood_rejected": out["calibration"]["ood_rejected"],
                    "ood_reason": out["calibration"]["rejection_reason"],
                    "blocked_count": len(out["policy"]["blocked"]),
                }
                for out in dirty_outputs
            ],
            "stale_version_conflict": stale_error,
            "atomic_export_degraded": export_res.to_dict(),
            "benchmark_buckets": bench["bucket_counts"],
        }
