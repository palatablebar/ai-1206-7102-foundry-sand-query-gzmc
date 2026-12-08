"""Order-independent priority arbitration blocking low-refractory sand substitution."""

from __future__ import annotations

from foundry_sand_query.refractory_policy.contracts import (
    PolicyBatchReport,
    PolicyDecisionRecord,
    PolicyRule,
    PolicyVerdict,
    RuleTier,
    SandCandidateSpec,
)


class RefractoryPolicyService:
    """Enforces SAFETY_OVERRIDE > ALLOY_GRADE > THERMAL_EXPANSION > COST_FALLBACK."""

    def __init__(
        self,
        rules: list[PolicyRule] | tuple[PolicyRule, ...],
        config_hash: str = "seed-init",
    ) -> None:
        self.config_hash = config_hash
        self._rules: tuple[PolicyRule, ...] = ()
        self._cache: dict[tuple[str, str, int, tuple[str, ...]], PolicyBatchReport] = {}
        self.invalidation_count: int = 0
        self._load_sorted_rules(rules)

    @classmethod
    def from_raw_rules(
        cls,
        raw_rules: list[dict[str, object]],
        config_hash: str,
    ) -> RefractoryPolicyService:
        """Instantiate policy engine from JSON dictionary rule definitions."""
        parsed = [cls._parse_rule_dict(item) for item in raw_rules]
        return cls(rules=parsed, config_hash=config_hash)

    @staticmethod
    def _parse_rule_dict(item: dict[str, object]) -> PolicyRule:
        return PolicyRule(
            rule_id=str(item["rule_id"]),
            tier=RuleTier.from_name(str(item["tier"])),
            sub_priority=int(item.get("sub_priority", 0)),
            title=str(item.get("title", "")),
            action=str(item["action"]),
            score_delta=float(item.get("score_delta", 0.0)),
            reason_code=str(item.get("reason_code", "POLICY_MATCHED")),
            alloy_patterns=tuple(str(x) for x in item.get("alloy_patterns", ())),
            target_bases=tuple(str(x) for x in item.get("target_bases", ())),
            blocked_bases=tuple(str(x) for x in item.get("blocked_bases", ())),
            required_resin_traits=tuple(str(x) for x in item.get("required_resin_traits", ())),
            min_temp_c=int(item["min_temp_c"]) if item.get("min_temp_c") is not None else None,
            max_temp_c=int(item["max_temp_c"]) if item.get("max_temp_c") is not None else None,
            temp_gt_c=int(item["temp_gt_c"]) if item.get("temp_gt_c") is not None else None,
            blocked_max_refractory_c=(
                int(item["blocked_max_refractory_c"])
                if item.get("blocked_max_refractory_c") is not None
                else None
            ),
            safety_margin_c=(
                int(item["safety_margin_c"])
                if item.get("safety_margin_c") is not None
                else None
            ),
        )

    def _load_sorted_rules(self, rules: list[PolicyRule] | tuple[PolicyRule, ...]) -> None:
        # Canonical deterministic sort guarantees arbitration never depends on input order.
        self._rules = tuple(sorted(rules, key=lambda r: r.arbitration_key()))

    def invalidate_cache(
        self,
        new_config_hash: str,
        raw_rules: list[dict[str, object]] | None = None,
    ) -> int:
        """Clear policy verdict cache and optionally reload rules under a new config_hash."""
        cleared = len(self._cache)
        self._cache.clear()
        self.config_hash = new_config_hash
        self.invalidation_count += 1
        if raw_rules is not None:
            self._load_sorted_rules([self._parse_rule_dict(item) for item in raw_rules])
        return cleared

    @staticmethod
    def _matches_alloy(patterns: tuple[str, ...], alloy_context: str) -> bool:
        if not patterns:
            return True
        ctx_lower = alloy_context.lower()
        return any(pat.lower() in ctx_lower for pat in patterns)

    def _rule_applies(
        self,
        rule: PolicyRule,
        cand: SandCandidateSpec,
        alloy_context: str,
        pouring_temp_c: int,
    ) -> bool:
        if not self._matches_alloy(rule.alloy_patterns, alloy_context):
            return False
        if rule.min_temp_c is not None and pouring_temp_c < rule.min_temp_c:
            return False
        if rule.max_temp_c is not None and pouring_temp_c > rule.max_temp_c:
            return False
        if rule.temp_gt_c is not None and pouring_temp_c <= rule.temp_gt_c:
            return False

        if rule.action == "BLOCK":
            base_blocked = cand.sand_base in rule.blocked_bases
            ref_blocked = (
                rule.blocked_max_refractory_c is not None
                and cand.refractoriness_c <= rule.blocked_max_refractory_c
            )
            return base_blocked or ref_blocked

        if rule.action == "BLOCK_UNDER_REFRACTORY":
            margin = rule.safety_margin_c if rule.safety_margin_c is not None else 80
            return cand.refractoriness_c < (pouring_temp_c + margin)

        if rule.action == "BOOST":
            return not rule.target_bases or cand.sand_base in rule.target_bases

        if rule.action == "PENALIZE_MISSING_TRAIT":
            return any(t not in cand.resin_traits for t in rule.required_resin_traits)

        return False

    def evaluate_candidate(
        self,
        cand: SandCandidateSpec,
        alloy_context: str,
        pouring_temp_c: int,
    ) -> PolicyDecisionRecord:
        """Evaluate one coated sand candidate with tier-based conflict arbitration."""
        matched: list[PolicyRule] = [
            rule
            for rule in self._rules
            if self._rule_applies(rule, cand, alloy_context, pouring_temp_c)
        ]

        if not matched:
            return PolicyDecisionRecord(
                sku=cand.sku,
                name=cand.name,
                sand_base=cand.sand_base,
                verdict=PolicyVerdict.APPROVED,
                winning_tier=None,
                winning_rule_id=None,
                adjusted_logit=cand.base_logit,
                reason_codes=("DEFAULT_ELIGIBLE",),
                matched_rules=(),
            )

        # Matched list is already sorted descending by (tier, sub_priority, rule_id).
        winner = matched[0]
        has_safety_block = any(
            r.tier == RuleTier.SAFETY_OVERRIDE and r.action.startswith("BLOCK")
            for r in matched
        )

        if has_safety_block:
            # Safety override voids lower-tier cost/expansion boosts completely.
            block_reasons = tuple(
                r.reason_code
                for r in matched
                if r.tier == RuleTier.SAFETY_OVERRIDE and r.action.startswith("BLOCK")
            )
            return PolicyDecisionRecord(
                sku=cand.sku,
                name=cand.name,
                sand_base=cand.sand_base,
                verdict=PolicyVerdict.BLOCKED,
                winning_tier=winner.tier,
                winning_rule_id=winner.rule_id,
                adjusted_logit=cand.base_logit + winner.score_delta,
                reason_codes=block_reasons,
                matched_rules=tuple(r.rule_id for r in matched),
            )

        # Resolve non-blocking conflicts: higher tier overrides contradicting lower tiers.
        highest_tier = winner.tier
        effective_delta = 0.0
        if winner.action == "PENALIZE_MISSING_TRAIT":
            # Only non-conflicting same/higher tier penalties + strictly non-cost boosts apply.
            for rule in matched:
                if rule.tier == RuleTier.COST_FALLBACK and highest_tier > RuleTier.COST_FALLBACK:
                    continue
                effective_delta += rule.score_delta
            verdict = PolicyVerdict.PENALIZED
        else:
            for rule in matched:
                if rule.tier == RuleTier.COST_FALLBACK and highest_tier > RuleTier.COST_FALLBACK:
                    continue
                effective_delta += rule.score_delta
            verdict = PolicyVerdict.PENALIZED if effective_delta < 0 else PolicyVerdict.APPROVED

        return PolicyDecisionRecord(
            sku=cand.sku,
            name=cand.name,
            sand_base=cand.sand_base,
            verdict=verdict,
            winning_tier=winner.tier,
            winning_rule_id=winner.rule_id,
            adjusted_logit=cand.base_logit + effective_delta,
            reason_codes=tuple(r.reason_code for r in matched),
            matched_rules=tuple(r.rule_id for r in matched),
        )

    def evaluate_catalog(
        self,
        candidates: list[SandCandidateSpec] | tuple[SandCandidateSpec, ...],
        alloy_context: str,
        pouring_temp_c: int,
    ) -> PolicyBatchReport:
        """Evaluate all candidate sands, separating approved from blocked SKUs."""
        sku_sig = tuple(c.sku for c in candidates)
        cache_key = (self.config_hash, alloy_context, pouring_temp_c, sku_sig)
        cached = self._cache.get(cache_key)
        if cached is not None:
            return PolicyBatchReport(
                config_hash=cached.config_hash,
                alloy_context=cached.alloy_context,
                pouring_temp_c=cached.pouring_temp_c,
                cache_hit=True,
                approved=cached.approved,
                blocked=cached.blocked,
            )

        approved: list[PolicyDecisionRecord] = []
        blocked: list[PolicyDecisionRecord] = []
        for cand in candidates:
            rec = self.evaluate_candidate(cand, alloy_context, pouring_temp_c)
            if rec.verdict == PolicyVerdict.BLOCKED:
                blocked.append(rec)
            else:
                approved.append(rec)

        approved.sort(key=lambda r: (-r.adjusted_logit, r.sku))
        blocked.sort(key=lambda r: r.sku)
        report = PolicyBatchReport(
            config_hash=self.config_hash,
            alloy_context=alloy_context,
            pouring_temp_c=pouring_temp_c,
            cache_hit=False,
            approved=tuple(approved),
            blocked=tuple(blocked),
        )
        self._cache[cache_key] = report
        return report
