"""Shift-stabilized LogSumExp Softmax calibration and energy-based OOD rejection."""

from __future__ import annotations

import math
from decimal import Decimal, getcontext

from foundry_sand_query.sand_score_cal.contracts import (
    CalibratedCandidate,
    CalibrationConfig,
    CalibrationResult,
    OodStatus,
    ScoreCandidate,
)


class SandScoreCalService:
    """Computes overflow-free LogSumExp probabilities and OOD free-energy gates."""

    def __init__(self, config: CalibrationConfig | None = None) -> None:
        self.config = config or CalibrationConfig()

    @staticmethod
    def stable_log_sum_exp(values: list[float] | tuple[float, ...]) -> float:
        """Compute log(sum(exp(x_i))) shifted by max(x) to avoid overflow/underflow."""
        if not values:
            raise ValueError("values must be non-empty")
        for v in values:
            if not math.isfinite(v):
                raise ValueError(f"Non-finite logit encountered: {v}")
        m = max(values)
        sum_exp = math.fsum(math.exp(v - m) for v in values)
        return m + math.log(sum_exp)

    @staticmethod
    def calibrate_decimal_reference(
        logits: list[float] | tuple[float, ...],
        temperature: float = 1.0,
        precision: int = 60,
    ) -> tuple[Decimal, list[Decimal]]:
        """High-precision Decimal reference for LogSumExp and Softmax probabilities."""
        if not logits:
            raise ValueError("logits must be non-empty")
        if temperature <= 0.0:
            raise ValueError("temperature must be positive")
        getcontext().prec = precision
        t_dec = Decimal(str(temperature))
        scaled = [Decimal(str(x)) / t_dec for x in logits]
        m = max(scaled)
        shifted_exps = [(x - m).exp() for x in scaled]
        sum_exp = sum(shifted_exps, Decimal(0))
        lse = m + sum_exp.ln()
        probs = [ex / sum_exp for ex in shifted_exps]
        return lse, probs

    def verify_against_decimal(
        self,
        candidates: list[ScoreCandidate] | tuple[ScoreCandidate, ...],
        rel_tol: float = 1e-6,
    ) -> tuple[bool, float]:
        """Compare float64 shifted calibration against 60-digit Decimal reference."""
        res = self.calibrate(candidates, domain_coverage=1.0)
        if not res.candidates:
            return True, 0.0
        raw_logits = [c.raw_logit for c in candidates]
        ref_lse, ref_probs = self.calibrate_decimal_reference(
            raw_logits, temperature=self.config.temperature
        )
        # Re-order reference probabilities to match input order
        by_id = {c.item_id: p for c, p in zip(candidates, ref_probs)}
        max_rel_err = 0.0
        for cal in res.candidates:
            ref_p = float(by_id[cal.item_id])
            if ref_p > 0.0:
                rel_err = abs(cal.probability - ref_p) / ref_p
                max_rel_err = max(max_rel_err, rel_err)
        lse_ref_f = float(ref_lse)
        if abs(lse_ref_f) > 1e-12:
            max_rel_err = max(max_rel_err, abs(res.log_sum_exp - lse_ref_f) / abs(lse_ref_f))
        return max_rel_err < rel_tol, max_rel_err

    def calibrate(
        self,
        candidates: list[ScoreCandidate] | tuple[ScoreCandidate, ...],
        domain_coverage: float = 1.0,
    ) -> CalibrationResult:
        """Run temperature-scaled Softmax and reject OOD inputs via free energy."""
        if not candidates:
            return CalibrationResult(
                ood_status=OodStatus.EMPTY_CANDIDATES,
                ood_rejected=True,
                rejection_reason="NO_ELIGIBLE_CANDIDATES",
                log_sum_exp=0.0,
                free_energy=0.0,
                top_probability=0.0,
                probability_sum=0.0,
                candidates=(),
            )

        temp = self.config.temperature
        scaled_logits = [c.raw_logit / temp for c in candidates]
        lse = self.stable_log_sum_exp(scaled_logits)
        free_energy = -temp * lse

        calibrated: list[CalibratedCandidate] = []
        prob_list: list[float] = []
        for cand, s_logit in zip(candidates, scaled_logits):
            log_p = s_logit - lse
            # Guard math.exp(-large) safely to 0.0
            prob = math.exp(log_p) if log_p > -745.0 else 0.0
            prob_list.append(prob)
            calibrated.append(
                CalibratedCandidate(
                    item_id=cand.item_id,
                    label=cand.label,
                    raw_logit=cand.raw_logit,
                    scaled_logit=s_logit,
                    probability=prob,
                    log_probability=log_p,
                )
            )

        calibrated.sort(key=lambda item: (-item.probability, -item.raw_logit, item.item_id))
        prob_sum = math.fsum(prob_list)
        top_prob = calibrated[0].probability

        ood_status = OodStatus.IN_DISTRIBUTION
        ood_rejected = False
        reason: str | None = None

        if domain_coverage < self.config.min_domain_coverage:
            ood_status = OodStatus.OOD_LOW_DOMAIN_SIGNAL
            ood_rejected = True
            reason = (
                f"LOW_DOMAIN_COVERAGE:{domain_coverage:.2f}<{self.config.min_domain_coverage:.2f}"
            )
        elif free_energy > self.config.energy_threshold:
            ood_status = OodStatus.OOD_ENERGY_REJECTED
            ood_rejected = True
            reason = (
                f"FREE_ENERGY_EXCEEDED:{free_energy:.3f}>{self.config.energy_threshold:.3f}"
            )
        elif top_prob < self.config.min_top_prob and len(calibrated) > 1:
            ood_status = OodStatus.OOD_ENERGY_REJECTED
            ood_rejected = True
            reason = f"LOW_PEAK_CONFIDENCE:{top_prob:.3f}<{self.config.min_top_prob:.3f}"

        return CalibrationResult(
            ood_status=ood_status,
            ood_rejected=ood_rejected,
            rejection_reason=reason,
            log_sum_exp=lse,
            free_energy=free_energy,
            top_probability=top_prob,
            probability_sum=prob_sum,
            candidates=tuple(calibrated),
        )
