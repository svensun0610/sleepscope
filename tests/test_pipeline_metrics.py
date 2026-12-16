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
