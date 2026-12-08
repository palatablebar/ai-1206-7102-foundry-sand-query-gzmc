"""AFS grain fineness parser, sieve distribution builder, and pouring window mapper."""

from __future__ import annotations

import re

from foundry_sand_query.afs_grain_norm.contracts import (
    GrainNormRequest,
    GrainNormResult,
    GrainNormStatus,
    PouringTempBand,
    ResinQualitySpec,
    SieveDistribution,
)

_STANDARD_SIEVES: tuple[int, ...] = (20, 30, 40, 50, 70, 100, 140, 200, 270)
_AFS_MULTIPLIERS: dict[int, float] = {
    20: 10.0,
    30: 20.0,
    40: 30.0,
    50: 40.0,
    70: 50.0,
    100: 70.0,
    140: 100.0,
    200: 140.0,
    270: 200.0,
}

_SAND_BASE_PROFILES: dict[str, tuple[str, str, int, float]] = {
    "宝珠": ("ceramsite_sand", "宝珠砂", 1790, 2.1),
    "陶粒": ("ceramsite_sand", "宝珠砂", 1780, 2.2),
    "铬铁": ("chromite_sand", "铬铁矿砂", 1860, 1.8),
    "铬矿": ("chromite_sand", "铬铁矿砂", 1860, 1.8),
    "锆英": ("zircon_sand", "锆英砂", 2120, 1.5),
    "锆砂": ("zircon_sand", "锆英砂", 2120, 1.5),
    "刚玉": ("corundum_sand", "刚玉砂", 1980, 1.6),
    "再生": ("reclaimed_sand", "再生砂", 1490, 2.3),
    "石英": ("quartz_sand", "石英砂", 1480, 2.8),
    "硅砂": ("quartz_sand", "石英砂", 1480, 2.8),
}

_RESIN_TRAITS_MAP: tuple[tuple[str, str, float], ...] = (
    ("低氮酚醛", "低氮酚醛树脂", 4.6),
    ("低氮", "低氮酚醛树脂", 4.5),
    ("高氨", "高强高氨酚醛树脂", 4.9),
    ("改性", "耐高温改性酚醛树脂", 4.8),
    ("酚醛", "常规乌洛托品酚醛树脂", 4.2),
)

_ALLOY_BANDS: tuple[tuple[tuple[str, ...], str, int, int], ...] = (
    (("高锰钢", "ZGMn13", "Mn13"), "高锰钢 (cast_steel_high_mn)", 1525, 1610),
    (("铸钢", "ZG270", "ZG310", "合金铸钢"), "铸钢 (cast_steel)", 1520, 1640),
    (("球铁", "球墨铸铁", "QT500", "QT450"), "球墨铸铁 (ductile_iron)", 1360, 1440),
    (("灰铁", "HT250", "HT200"), "灰铸铁 (grey_iron)", 1300, 1410),
    (("铝合金", "ZL104", "ZL101"), "铸造铝合金 (aluminum_alloy)", 690, 750),
)

_DUAL_MESH_RE = re.compile(r"(\d{2,3})\s*/\s*(\d{2,3})\s*目")
_SINGLE_MESH_RE = re.compile(r"(?<!/)(\d{2,3})\s*目")
_AFS_RE = re.compile(r"(?:AFS|细度模数|AFS细度)\s*(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?", re.I)
_LOI_RE = re.compile(r"(?:灼减量|LOI)\s*(\d+(?:\.\d+)?)\s*%?", re.I)
_STRENGTH_RE = re.compile(r"(?:抗弯强度|热态抗弯)\s*(\d+(?:\.\d+)?)\s*(?:MPa)?|(\d+(?:\.\d+)?)\s*MPa", re.I)
_TEMP_RE = re.compile(r"(\d{3,4})\s*(?:°C|℃|度)")


class AfsGrainNormService:
    """Normalizes coated sand mesh dialects, AFS GFN, LOI, bending strength, and pouring windows."""

    @staticmethod
    def _snap_to_standard_sieve(mesh_val: int) -> int:
        return min(_STANDARD_SIEVES, key=lambda s: abs(s - mesh_val))

    @staticmethod
    def _compute_afs_gfn(weights: dict[int, float]) -> float:
        total_w = sum(weights.values())
        if total_w <= 0.0:
            return 0.0
        weighted = sum(w * _AFS_MULTIPLIERS.get(s, 50.0) for s, w in weights.items())
        return weighted / total_w

    def _build_distribution_from_range(self, coarse: int, fine: int) -> SieveDistribution:
        c_snap = self._snap_to_standard_sieve(coarse)
        f_snap = self._snap_to_standard_sieve(fine)
        if c_snap > f_snap:
            c_snap, f_snap = f_snap, c_snap

        in_band = [s for s in _STANDARD_SIEVES if c_snap <= s <= f_snap]
        if not in_band:
            in_band = [c_snap]

        raw_weights: dict[int, float] = {}
        mid_idx = (len(in_band) - 1) / 2.0
        for idx, sieve in enumerate(in_band):
            dist = abs(idx - mid_idx)
            raw_weights[sieve] = max(0.15, 1.0 - 0.25 * dist)

        total = sum(raw_weights.values())
        norm_weights = {s: w / total for s, w in raw_weights.items()}
        afs_gfn = self._compute_afs_gfn(norm_weights)
        dominant = tuple(
            s for s, _ in sorted(norm_weights.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        )
        return SieveDistribution(
            mesh_spec=f"{coarse}/{fine}目",
            coarse_mesh=coarse,
            fine_mesh=fine,
            afs_gfn=afs_gfn,
            sieve_weights=norm_weights,
            dominant_sieves=dominant,
        )

    def _build_distribution_from_afs(self, target_afs: float) -> SieveDistribution:
        best_pair = (50, 100)
        best_diff = 1e9
        for i in range(len(_STANDARD_SIEVES) - 1):
            for j in range(i + 1, min(i + 4, len(_STANDARD_SIEVES))):
                cand = self._build_distribution_from_range(
                    _STANDARD_SIEVES[i], _STANDARD_SIEVES[j]
                )
                diff = abs(cand.afs_gfn - target_afs)
                if diff < best_diff:
                    best_diff = diff
                    best_pair = (_STANDARD_SIEVES[i], _STANDARD_SIEVES[j])
        dist = self._build_distribution_from_range(best_pair[0], best_pair[1])
        return SieveDistribution(
            mesh_spec=dist.mesh_spec,
            coarse_mesh=dist.coarse_mesh,
            fine_mesh=dist.fine_mesh,
            afs_gfn=target_afs,
            sieve_weights=dist.sieve_weights,
            dominant_sieves=dist.dominant_sieves,
        )

    def _detect_sand_and_resin(
        self, text: str, loi_override: float | None, strength_override: float | None
    ) -> ResinQualitySpec:
        base_key = "quartz_sand"
        base_cn = "石英砂"
        refractoriness = 1480
        default_loi = 2.6

        for kw, (k, cn, ref_c, loi_v) in _SAND_BASE_PROFILES.items():
            if kw in text:
                base_key, base_cn, refractoriness, default_loi = k, cn, ref_c, loi_v
                break

        resin_grade = "常规乌洛托品酚醛树脂"
        default_strength = 4.2
        for kw, grade, st in _RESIN_TRAITS_MAP:
            if kw in text:
                resin_grade = grade
                default_strength = st
                break

        loi_val = loi_override if loi_override is not None else default_loi
        strength_val = strength_override if strength_override is not None else default_strength
        if loi_val >= 3.2:
            gas_risk = "HIGH"
        elif loi_val >= 2.5:
            gas_risk = "MEDIUM"
        else:
            gas_risk = "LOW"

        return ResinQualitySpec(
            sand_base_key=base_key,
            sand_base_cn=base_cn,
            resin_grade=resin_grade,
            loi_pct=loi_val,
            bending_mpa=strength_val,
            refractoriness_c=refractoriness,
            gas_porosity_risk=gas_risk,
        )

    @staticmethod
    def _detect_pouring_band(
        text: str,
        alloy_hint: str | None,
        pouring_temp_c: int | None,
        refractoriness_c: int,
    ) -> PouringTempBand:
        search_space = f"{alloy_hint or ''} {text}"
        temp_c = pouring_temp_c
        if temp_c is None:
            m_temp = _TEMP_RE.search(text)
            if m_temp:
                temp_c = int(m_temp.group(1))

        family = "通用铸铁 (general_cast_iron)"
        min_c, max_c = 1280, 1420
        for keywords, fam_label, band_lo, band_hi in _ALLOY_BANDS:
            if any(kw in search_space for kw in keywords):
                family, min_c, max_c = fam_label, band_lo, band_hi
                break

        effective_temp = temp_c if temp_c is not None else (min_c + max_c) // 2
        within_limit = refractoriness_c >= (effective_temp + 80)
        return PouringTempBand(
            alloy_family=family,
            min_temp_c=min_c,
            max_temp_c=max_c,
            requested_temp_c=temp_c,
            within_sand_limit=within_limit,
        )

    def normalize(self, request: GrainNormRequest) -> GrainNormResult:
        """Parse and normalize mesh, AFS fineness, LOI, strength, and pouring band."""
        text = request.query_text or ""
        warnings: list[str] = []

        loi_match = _LOI_RE.search(text)
        loi_val = float(loi_match.group(1)) if loi_match else None
        strength_match = _STRENGTH_RE.search(text)
        strength_val: float | None = None
        if strength_match:
            raw_st = strength_match.group(1) or strength_match.group(2)
            strength_val = float(raw_st)

        dual_match = _DUAL_MESH_RE.search(text)
        single_match = _SINGLE_MESH_RE.search(text)
        afs_match = _AFS_RE.search(text)

        status = GrainNormStatus.DEFAULTS_APPLIED
        if dual_match:
            coarse = int(dual_match.group(1))
            fine = int(dual_match.group(2))
            if coarse <= 0 or fine <= 0:
                status = GrainNormStatus.INVALID_RANGE
                warnings.append("INVALID_MESH_ZERO_OR_NEGATIVE")
                sieve = self._build_distribution_from_range(50, 100)
            else:
                if coarse > fine:
                    warnings.append("REVERSED_MESH_BOUNDS_NORMALIZED")
                    coarse, fine = fine, coarse
                sieve = self._build_distribution_from_range(coarse, fine)
                status = GrainNormStatus.ESTIMATED_FROM_MESH
        elif afs_match:
            low_afs = float(afs_match.group(1))
            hi_afs = float(afs_match.group(2)) if afs_match.group(2) else low_afs
            target_afs = (low_afs + hi_afs) / 2.0
            if target_afs <= 5.0 or target_afs > 300.0:
                status = GrainNormStatus.INVALID_RANGE
                warnings.append("AFS_OUT_OF_PHYSICAL_RANGE")
                sieve = self._build_distribution_from_range(50, 100)
            else:
                sieve = self._build_distribution_from_afs(target_afs)
                status = GrainNormStatus.PARSED
        elif single_match:
            center = int(single_match.group(1))
            idx = _STANDARD_SIEVES.index(self._snap_to_standard_sieve(center))
            lo = _STANDARD_SIEVES[max(0, idx - 1)]
            hi = _STANDARD_SIEVES[min(len(_STANDARD_SIEVES) - 1, idx + 1)]
            sieve = self._build_distribution_from_range(lo, hi)
            status = GrainNormStatus.ESTIMATED_FROM_MESH
        else:
            sieve = self._build_distribution_from_range(50, 100)
            warnings.append("DEFAULT_50_100_MESH_ASSUMED")

        quality = self._detect_sand_and_resin(text, loi_val, strength_val)
        pouring_band = self._detect_pouring_band(
            text,
            request.alloy_hint,
            request.pouring_temp_c,
            quality.refractoriness_c,
        )

        if quality.gas_porosity_risk == "HIGH" and sieve.afs_gfn >= 70.0:
            warnings.append("FINE_GRAIN_HIGH_LOI_GAS_DEFECT_RISK")
        if not pouring_band.within_sand_limit:
            warnings.append("REFRACTORY_BELOW_POURING_SAFETY_MARGIN")

        return GrainNormResult(
            status=status,
            sieve=sieve,
            quality=quality,
            pouring_band=pouring_band,
            warnings=tuple(warnings),
        )
