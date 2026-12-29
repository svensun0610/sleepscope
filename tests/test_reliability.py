"""自动评分可信度评估（V2.0）单元测试。"""
from __future__ import annotations

import os

import numpy as np
import pytest

from sleepscope.analysis.pipeline import apply_exclusions
from sleepscope.analysis.reliability import assess_reliability, channel_valid_mask_1hz
from sleepscope.model import AnalysisResult, Event, N2, Recording, Signal


def _make_wave(duration_s: int, fs: float, valid_slices=None) -> np.ndarray:
    t = np.arange(int(duration_s * fs), dtype=np.float64) / fs
    arr = np.sin(2.0 * np.pi * 0.25 * t)
    if valid_slices is not None:
        mask = np.zeros_like(arr, dtype=bool)
        for a, b in valid_slices:
            mask[int(a * fs): int(b * fs)] = True
        arr[~mask] = np.nan
    return arr


def _make_spo2(duration_s: int, valid_slices=None) -> np.ndarray:
    arr = np.full(duration_s, 96.0, dtype=np.float64)
    if valid_slices is not None:
        mask = np.zeros(duration_s, dtype=bool)
        for a, b in valid_slices:
            mask[int(a): int(b)] = True
        arr[~mask] = np.nan
    return arr


def _build_rec(dur_s: int, *, flow_slices=None, spo2_slices=None, rip_slices=None, include_rip=True):
    sigs = {
        "Flow": Signal("Flow", _make_wave(dur_s, 10.0, flow_slices), 10.0, "Pa"),
        "SpO2": Signal("SpO2", _make_spo2(dur_s, spo2_slices), 1.0, "%"),
    }
    mapping = {"flow": "Flow", "spo2": "SpO2"}
    if include_rip:
        sigs["Thorax"] = Signal("Thorax", _make_wave(dur_s, 5.0, rip_slices), 5.0, "kHz")
        sigs["Abdomen"] = Signal("Abdomen", _make_wave(dur_s, 5.0, rip_slices), 5.0, "kHz")
        mapping["thorax"] = "Thorax"
        mapping["abdomen"] = "Abdomen"
    return Recording(sigs, None, "test.ssr"), mapping


def test_channel_valid_mask_handles_flatline_and_all_nan():
    flat = Signal("Flow", np.ones(100, dtype=np.float64), 10.0, "Pa")
    assert not channel_valid_mask_1hz(flat, "flow", 10).any()

    all_nan = Signal("SpO2", np.full(10, np.nan), 1.0, "%")
    assert not channel_valid_mask_1hz(all_nan, "spo2", 10).any()

    good = Signal("SpO2", np.full(10, 95.0), 1.0, "%")
    assert channel_valid_mask_1hz(good, "spo2", 10).all()


def test_high_quality_recording_scores_100():
    dur = 6 * 3600
    rec, mapping = _build_rec(dur)
    res = AnalysisResult(None, None, [], {}, {"ahi": 12.0, "odi": 10.5}, mapping, False)
    rel = assess_reliability(rec, res, mapping)
    assert rel["score"] == 100
    assert rel["level"] == "high"
    assert rel["reasons"] == []
    assert rel["overlap_pct"] == pytest.approx(100.0)


def test_duration_thresholds():
    # 3h -> 扣 25 分
    rec3, m3 = _build_rec(3 * 3600)
    r3 = assess_reliability(rec3, AnalysisResult(None, None, [], {}, {"ahi": 2.0, "odi": 1.0}, m3, False), m3)
    assert r3["score"] == 75 and r3["level"] == "medium"

    # 1.5h -> 扣 40 分
    rec1, m1 = _build_rec(int(1.5 * 3600))
    r1 = assess_reliability(rec1, AnalysisResult(None, None, [], {}, {"ahi": 2.0, "odi": 1.0}, m1, False), m1)
    assert r1["score"] == 60 and r1["level"] == "medium"


def test_ahi_odi_low_value_no_penalty_and_direction_hints():
    dur = 5 * 3600
    rec, mapping = _build_rec(dur)

    # 低值正常区：AHI=1.8, ODI=0.5 -> 不应误扣
    res_low = AnalysisResult(None, None, [], {}, {"ahi": 1.8, "odi": 0.5}, mapping, False)
    assert assess_reliability(rec, res_low, mapping)["score"] == 100

    # ODI >> AHI -> 重扣 25 并提示复核气流/血氧伪迹
    res_odi_hi = AnalysisResult(None, None, [], {}, {"ahi": 3.0, "odi": 20.0}, mapping, False)
    rel_odi = assess_reliability(rec, res_odi_hi, mapping)
    assert rel_odi["score"] == 75
    assert any("airflow dropout" in r for r in rel_odi["reasons"])

    # AHI >> ODI -> 重扣 25 并提示复核气流伪迹/觉醒型低通气
    res_ahi_hi = AnalysisResult(None, None, [], {}, {"ahi": 20.0, "odi": 3.0}, mapping, False)
    rel_ahi = assess_reliability(rec, res_ahi_hi, mapping)
    assert rel_ahi["score"] == 75
    assert any("arousal-linked" in r for r in rel_ahi["reasons"])

    # PSG 模式：优先用 ahi_desat_only 与 ODI 比对，不误伤觉醒型低通气
    hyp = np.full(dur // 30, N2, dtype=int)
    res_psg = AnalysisResult(hyp, None, [], {}, {"ahi": 20.0, "ahi_desat_only": 10.0, "odi": 9.5}, mapping, False)
    rel_psg = assess_reliability(rec, res_psg, mapping)
    assert rel_psg["score"] == 100


def test_staggered_sensor_dropout_penalizes_overlap():
    dur = 6 * 3600
    # 气流前 65% 有效，血氧后 65% 有效 -> 单通道均 >= 60%，但重叠只有 30%
    rec, mapping = _build_rec(
        dur,
        flow_slices=[(0, dur * 0.65)],
        spo2_slices=[(dur * 0.35, dur)],
        rip_slices=[(0, dur * 0.20)],
    )
    res = AnalysisResult(None, None, [], {}, {"ahi": 2.0, "odi": 2.0}, mapping, False)
    rel = assess_reliability(rec, res, mapping)
    assert rel["overlap_pct"] == pytest.approx(30.0, abs=0.5)
    # flow 65% (-10) + spo2 65% (-10) + overlap 30% (-15) + RIP weak (-8) = 57
    assert rel["score"] == 57
    assert rel["level"] == "low"


def test_apply_exclusions_and_pdf_report_include_reliability(tmp_path):
    dur = 5 * 3600
    rec, mapping = _build_rec(dur)
    evs = [Event("Obstructive Apnea", 600.0, 15.0, "flow")]
    res = AnalysisResult(
        None, None, evs,
        {"SpO2": (np.arange(dur, dtype=float), np.full(dur, 96.0))},
        {"duration_h": 5.0, "rule": "3A", "index_basis": "REI", "odi": 0.2, "spo2_mean": 96.0, "spo2_min": 95.0},
        mapping, False,
    )
    met = apply_exclusions(rec, res)
    assert "reliability" in met and "reliability_detail" in met
    assert met["reliability"] == 100

    from sleepscope.i18n import set_language
    from sleepscope.report import build_report
    try:
        for lang in ("en", "zh"):
            set_language(lang)
            out = str(tmp_path / f"qc_{lang}.pdf")
            build_report(out, rec, res, clinic="Test Clinic", doctor="Dr. Li", template="respiratory")
            assert os.path.isfile(out)
            with open(out, "rb") as f:
                assert f.read(5) == b"%PDF-"
    finally:
        set_language("en")
