"""自动评分可信度评估（V2.0，纯结果质控模块，不依赖任何闭源算法）。

评估维度（100 分起扣，截断至 0..100）：
1. 有效分析时长（AASM HSAT 底线 ≥ 4 h）与伪迹占比
2. 核心传感器有效率（Flow / SpO2）、双核心重叠有效率（Flow ∩ SpO2）及胸腹呼吸带可用性
3. AHI 与 ODI 一致性交叉验证（低值区免扣、PSG 优先比对 ahi_desat_only、给出偏离方向排查提示）
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from ..i18n import tr

_ROLE_LABELS = {
    "flow": "Airflow",
    "spo2": "SpO2",
    "thorax": "Thorax RIP",
    "abdomen": "Abdomen RIP",
    "eeg": "EEG",
    "snore": "Snore",
}


def _finite_float(val) -> Optional[float]:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(fv):
        return None
    return fv


def channel_valid_mask_1hz(sig, role: str, n_sec: int) -> np.ndarray:
    """计算单个通道按 1 秒窗口聚合的有效性掩码（长度 `n_sec`，dtype=bool）。"""
    n = max(0, int(n_sec))
    out = np.zeros(n, dtype=bool)
    if n == 0 or sig is None:
        return out
    arr = np.asarray(sig.data, dtype=np.float64)
    fs = float(getattr(sig, "fs", 0.0) or 0.0)
    if arr.size == 0 or fs <= 0.0:
        return out

    n_avail = min(n, int(np.ceil(arr.size / fs)))
    if role == "spo2":
        sample_ok = np.isfinite(arr) & (arr >= 50.0) & (arr <= 100.0)
        for s in range(n_avail):
            i0 = int(round(s * fs))
            i1 = min(arr.size, int(round((s + 1) * fs)))
            if i1 > i0 and np.mean(sample_ok[i0:i1]) >= 0.5:
                out[s] = True
        return out

    if role == "pulse":
        sample_ok = np.isfinite(arr) & (arr >= 25.0) & (arr <= 250.0)
        for s in range(n_avail):
            i0 = int(round(s * fs))
            i1 = min(arr.size, int(round((s + 1) * fs)))
            if i1 > i0 and np.mean(sample_ok[i0:i1]) >= 0.5:
                out[s] = True
        return out

    # 波形通道：高频时额外剔除死直线（ptp <= 1e-9）
    is_wave = fs > 2.0
    for s in range(n_avail):
        i0 = int(round(s * fs))
        i1 = min(arr.size, int(round((s + 1) * fs)))
        if i1 <= i0:
            continue
        seg = arr[i0:i1]
        ok = np.isfinite(seg)
        if np.mean(ok) < 0.5:
            continue
        if is_wave:
            vals = seg[ok]
            if vals.size >= 2 and float(np.ptp(vals)) <= 1e-9:
                continue
        out[s] = True
    return out


def assess_reliability(
    rec,
    result,
    mapping: Optional[dict] = None,
    *,
    g_mask: Optional[np.ndarray] = None,
    per_masks: Optional[dict] = None,
) -> dict:
    """评估自动分析结果的可信度，返回分数、等级、建议、扣分原因及各通道有效统计。"""
    from .pipeline import analysis_periods, valid_masks

    dur = float(getattr(rec, "duration", 0.0) or 0.0)
    n = int(np.ceil(dur))
    events = list(getattr(result, "events", None) or [])
    metrics = getattr(result, "metrics", None) or {}
    cmap = dict(mapping if mapping is not None else (getattr(result, "mapping", None) or {}))

    if g_mask is None or per_masks is None:
        g_mask, per_masks = valid_masks(events, dur)
    else:
        n = len(g_mask)

    # 开关灯区间总秒数与伪迹占比
    lights_mask = np.zeros(n, dtype=bool)
    for a0, a1 in analysis_periods(events, dur):
        lights_mask[int(a0):min(n, int(np.ceil(a1)))] = True
    lights_sec = int(lights_mask.sum())
    analysis_sec = int(g_mask.sum())
    analysis_h = analysis_sec / 3600.0
    artifact_sec = max(0, lights_sec - analysis_sec)
    artifact_pct = (100.0 * artifact_sec / lights_sec) if lights_sec > 0 else 0.0

    # 各已映射通道的有效秒数与有效率（在有效分析区间 g_mask 内计算）
    channels: dict[str, dict] = {}
    role_masks: dict[str, np.ndarray] = {}
    sigs = getattr(rec, "signals", None) or {}
    for role in ("flow", "spo2", "thorax", "abdomen", "eeg", "snore"):
        sig_name = cmap.get(role)
        if not sig_name or sig_name not in sigs:
            continue
        rmask = channel_valid_mask_1hz(sigs[sig_name], role, n)
        role_masks[role] = rmask
        eff_mask = rmask & g_mask
        valid_sec = int(eff_mask.sum())
        pct = (100.0 * valid_sec / analysis_sec) if analysis_sec > 0 else 0.0
        channels[role] = {
            "signal": sig_name,
            "valid_sec": valid_sec,
            "valid_pct": round(pct, 1),
        }

    overlap_sec: Optional[int] = None
    overlap_pct: Optional[float] = None
    overlap_h: Optional[float] = None
    if "flow" in role_masks and "spo2" in role_masks:
        ov_mask = role_masks["flow"] & role_masks["spo2"] & g_mask
        overlap_sec = int(ov_mask.sum())
        overlap_h = round(overlap_sec / 3600.0, 2)
        overlap_pct = round((100.0 * overlap_sec / analysis_sec) if analysis_sec > 0 else 0.0, 1)

    score = 100
    reasons: list[str] = []

    # 1. 有效时长与伪迹占比
    if analysis_h < 2.0:
        score -= 40
        reasons.append(tr("Short valid duration ({h:.1f}h < 2h)", h=analysis_h))
    elif analysis_h < 4.0:
        score -= 25
        reasons.append(tr("Valid duration below 4h ({h:.1f}h)", h=analysis_h))
    if artifact_pct > 20.0:
        score -= 10
        reasons.append(tr("High artifact ratio ({p:.0f}%)", p=artifact_pct))

    # 2. 传感器有效率
    core_severely_low = False
    for role in ("flow", "spo2"):
        if role not in channels:
            continue
        pct = channels[role]["valid_pct"]
        lbl = tr(_ROLE_LABELS[role])
        if pct < 60.0:
            score -= 25
            core_severely_low = True
            reasons.append(tr("{ch} valid rate low ({p:.0f}%)", ch=lbl, p=pct))
        elif pct < 80.0:
            score -= 10
            reasons.append(tr("{ch} valid rate moderate ({p:.0f}%)", ch=lbl, p=pct))

    if overlap_pct is not None and overlap_pct < 50.0:
        worse_core = min(channels["flow"]["valid_pct"], channels["spo2"]["valid_pct"])
        if (not core_severely_low) or (overlap_pct + 10.0 < worse_core):
            score -= 15
            reasons.append(tr("Low Airflow & SpO2 overlap ({p:.0f}%)", p=overlap_pct))

    rip_roles = [r for r in ("thorax", "abdomen") if r in channels]
    if rip_roles and all(channels[r]["valid_pct"] < 60.0 for r in rip_roles):
        score -= 8
        reasons.append(tr("RIP effort signal weak (event typing may be less accurate)"))

    # 3. AHI / ODI 交叉一致性
    ahi_odi_ratio: Optional[float] = None
    flow_ok = ("flow" in channels) and (channels["flow"]["valid_pct"] >= 50.0)
    spo2_ok = ("spo2" in channels) and (channels["spo2"]["valid_pct"] >= 50.0)
    if flow_ok and spo2_ok:
        is_psg = getattr(result, "hypnogram", None) is not None
        ahi_cmp = _finite_float(metrics.get("ahi_desat_only")) if is_psg else None
        cmp_label = "AHI(desat)" if ahi_cmp is not None else "AHI"
        if ahi_cmp is None:
            ahi_cmp = _finite_float(metrics.get("ahi"))
        odi_val = _finite_float(metrics.get("odi"))
        if ahi_cmp is not None and odi_val is not None:
            hi_v = max(ahi_cmp, odi_val)
            diff = abs(ahi_cmp - odi_val)
            if hi_v >= 5.0 and diff >= 3.0:
                lo_v = min(ahi_cmp, odi_val)
                ahi_odi_ratio = round(lo_v / hi_v, 2) if hi_v > 0 else 1.0
                if odi_val > ahi_cmp:
                    hint = tr("check airflow dropout or SpO2 artifact")
                else:
                    hint = tr("check airflow artifact or arousal-linked hypopneas")
                if ahi_odi_ratio < 0.30:
                    score -= 25
                    reasons.append(
                        tr("{lbl}/ODI strongly diverged ({lbl}={a:.1f}, ODI={o:.1f}; {h})",
                           lbl=cmp_label, a=ahi_cmp, o=odi_val, h=hint),
                    )
                elif ahi_odi_ratio < 0.50:
                    score -= 10
                    reasons.append(
                        tr("{lbl}/ODI moderately diverged ({lbl}={a:.1f}, ODI={o:.1f}; {h})",
                           lbl=cmp_label, a=ahi_cmp, o=odi_val, h=hint),
                    )

    score = max(0, min(100, int(round(score))))
    if score >= 85:
        level = "high"
        advice = tr("High confidence — suitable for direct review")
    elif score >= 60:
        level = "medium"
        advice = tr("Moderate confidence — spot-check flagged segments")
    else:
        level = "low"
        advice = tr("Low confidence — manual review or repeat study recommended")

    return {
        "score": score,
        "level": level,
        "advice": advice,
        "reasons": reasons,
        "analysis_h": round(analysis_h, 2),
        "artifact_pct": round(artifact_pct, 1),
        "overlap_sec": overlap_sec,
        "overlap_h": overlap_h,
        "overlap_pct": overlap_pct,
        "channels": channels,
        "ahi_odi_ratio": ahi_odi_ratio,
    }
