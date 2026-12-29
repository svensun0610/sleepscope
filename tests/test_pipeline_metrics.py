"""analysis.pipeline 指标计算测试（severity 分级、sleep_metrics、respiratory_metrics）。
这些都是纯计数/统计函数，不依赖扩展分析插件，可以直接单测（不会触发 load_backend()）。
"""
import numpy as np
import pytest

from sleepscope.analysis.pipeline import respiratory_metrics, severity, sleep_metrics
from sleepscope.model import N2, W, Event


def test_severity_thresholds():
    assert severity(0) == "Normal"
    assert severity(4.9) == "Normal"
    assert severity(5) == "Mild"
    assert severity(14.9) == "Mild"
    assert severity(15) == "Moderate"
    assert severity(29.9) == "Moderate"
    assert severity(30) == "Severe"
    assert severity(100) == "Severe"


def test_sleep_metrics_basic():
    # 2 分钟清醒 + 6 分钟 N2 + 2 分钟清醒：共 20 帧 (30s/帧)
    hyp = np.array([W] * 4 + [N2] * 12 + [W] * 4)
    m = sleep_metrics(hyp)
    assert m["tst_min"] == pytest.approx(6.0)
    assert m["n2_min"] == pytest.approx(6.0)
    assert m["sleep_latency_min"] == pytest.approx(2.0)


def test_sleep_metrics_all_wake_returns_zero_tst():
    hyp = np.array([W] * 10)
    m = sleep_metrics(hyp)
    assert m["tst_min"] == 0.0


def test_respiratory_metrics_ahi_counts_apnea_and_hypopnea():
    # 1 小时记录，2 个 OA + 1 个 Hypopnea = AHI 3
    events = [
        Event("Obstructive Apnea", 100, 15, "flow"),
        Event("Obstructive Apnea", 500, 12, "flow"),
        Event("Hypopnea", 1000, 20, "flow"),
    ]
    m = respiratory_metrics(events, None, None, tst_h=1.0, duration=3600)
    assert m["ahi_n"] == 3
    assert m["ahi"] == pytest.approx(3.0)
    assert m["oai_n"] == 2
    assert m["hi_n"] == 1
    assert m["severity"] == "Normal"


def test_lights_off_on_analysis_periods_and_exclusions():
    from sleepscope.analysis.pipeline import analysis_period, analysis_periods, apply_exclusions
    from sleepscope.model import AnalysisResult, Recording, Signal

    def loff(t, auto=False):
        return Event("Lights Off", t, 1.0, "eeg", {"auto": auto} if auto else {})

    def lon(t, auto=False):
        return Event("Lights On", t, 1.0, "eeg", {"auto": auto} if auto else {})

    # 1) 无标记 -> 整段
    assert analysis_periods([], 1000) == [(0.0, 1000.0)]
    # 2) 连续两个关灯 -> 以后面那个为准
    assert analysis_periods([loff(100), loff(250)], 1000) == [(250.0, 1000.0)]
    assert analysis_periods([loff(100), loff(250), lon(800)], 1000) == [(250.0, 800.0)]
    # 3) 连续两个开灯 -> 取前面那个（更严格内侧区间）
    assert analysis_periods([loff(100), lon(600), lon(750)], 1000) == [(100.0, 600.0)]
    assert analysis_periods([lon(300), lon(500)], 1000) == [(0.0, 300.0)]
    assert analysis_periods([loff(100), lon(300), lon(400), loff(500), lon(800)], 1000) == [(100.0, 300.0), (500.0, 800.0)]
    # 4) 关-开-关-开 -> 两段有效区间
    evs_multi = [loff(100), lon(300), loff(500), lon(800)]
    assert analysis_periods(evs_multi, 1000) == [(100.0, 300.0), (500.0, 800.0)]
    assert analysis_period(evs_multi, 1000) == (100.0, 800.0)
    # 5) 末尾未配对的关灯 -> 持续到记录结束
    assert analysis_periods([loff(100), lon(300), loff(500)], 1000) == [(100.0, 300.0), (500.0, 1000.0)]
    # 6) 开头先有开灯 -> [0, 开] 有效
    assert analysis_periods([lon(300)], 1000) == [(0.0, 300.0)]
    assert analysis_periods([lon(300), loff(500), lon(800)], 1000) == [(0.0, 300.0), (500.0, 800.0)]
    # 7) 自动标记忽略
    assert analysis_periods([loff(100, auto=True), lon(200, auto=True)], 1000) == [(0.0, 1000.0)]

    # apply_exclusions 集成校验：中间开->关间隔内事件被排除，index_hours 仅统计两段之和
    rec = Recording(signals={"Flow": Signal("Flow", np.zeros(1000), 1.0, "Pa")}, start_time=None, path="t.edf")
    e_before = Event("Obstructive Apnea", 50, 10, "flow")
    e_seg1 = Event("Obstructive Apnea", 200, 10, "flow")
    e_mid = Event("Obstructive Apnea", 400, 10, "flow")
    e_seg2 = Event("Obstructive Apnea", 650, 10, "flow")
    e_after = Event("Obstructive Apnea", 900, 10, "flow")
    res = AnalysisResult(None, None, evs_multi + [e_before, e_seg1, e_mid, e_seg2, e_after], {}, {}, {"flow": "Flow"}, False)
    met = apply_exclusions(rec, res)
    assert met["analysis_periods"] == [(100.0, 300.0), (500.0, 800.0)]
    assert met["index_hours"] == pytest.approx((200.0 + 300.0) / 3600.0)
    assert met["ahi_n"] == 2
    assert e_before.info.get("excluded") is True
    assert e_mid.info.get("excluded") is True
    assert e_after.info.get("excluded") is True
    assert "excluded" not in e_seg1.info
    assert "excluded" not in e_seg2.info


def test_backend_missing_degrades_to_basic_analyze(monkeypatch):
    """未安装 sleepscope_algo 时 load_backend 抛 BackendNotAvailable，basic_analyze 仍可正常运行。"""
    import importlib

    from sleepscope.analysis import backend
    from sleepscope.analysis.pipeline import basic_analyze
    from sleepscope.model import AnalysisResult, Recording, Signal

    monkeypatch.setattr(backend, "_cache", {})

    def _raise_import(name, *args, **kwargs):
        if name == "sleepscope_algo":
            raise ImportError("mock missing plugin")
        return real_import(name, *args, **kwargs)

    real_import = importlib.import_module
    monkeypatch.setattr(importlib, "import_module", _raise_import)

    assert backend.is_available() is False
    with pytest.raises(backend.BackendNotAvailable):
        backend.load_backend()

    rec = Recording(
        signals={
            "SpO2": Signal("SpO2", np.full(120, 96.0), 1.0, "%"),
            "Pulse": Signal("Pulse", np.full(120, 68.0), 1.0, "bpm"),
        },
        start_time=None,
        path="fallback.edf",
    )
    res = basic_analyze(rec)
    assert isinstance(res, AnalysisResult)
    assert res.metrics.get("analysis_mode") == "basic"
    assert res.metrics.get("spo2_mean") == pytest.approx(96.0)
