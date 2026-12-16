"""basic_analyzer 回归测试：ODI 判断整段事件时长（曾有 bug 只判断回升段时长）。"""
import numpy as np

from sleepscope.basic_analyzer import basic_heart_rate_from_pulse, basic_heart_rate_from_waveform, basic_spo2_stats


def _make_desat(n, fs, drop_start, drop_len, recovery_len, drop_amount=5.0, baseline=96.0):
    """构造一个基线 -> 快速下降 -> 短恢复段 的 SpO2 片段，回升段本身 < 10s 但整段事件 >= 10s。"""
    v = np.full(n, baseline, float)
    i0 = drop_start
    i1 = i0 + drop_len
    v[i0:i1] = np.linspace(baseline, baseline - drop_amount, drop_len)
    i2 = i1 + recovery_len
    v[i1:i2] = np.linspace(baseline - drop_amount, baseline, recovery_len)
    v[i2:] = baseline
    return v


def test_odi_counts_event_when_only_recovery_segment_is_short():
    """下降段 8s + 回升段 7s：回升段单独 <10s，但整段事件(下降起点到恢复点) >=10s，应该被计入 ODI。"""
    fs = 1.0
    spo2 = _make_desat(n=60, fs=fs, drop_start=10, drop_len=8, recovery_len=7, drop_amount=5.0)
    stats, desats = basic_spo2_stats(spo2, fs)
    assert stats["odi_n"] >= 1, "整段事件时长 >=10s 应该被计入 ODI，不应该被回升段时长 <10s 误判掉"


def test_odi_zero_for_flat_signal():
    stats, desats = basic_spo2_stats(np.full(100, 96.0), 1.0)
    assert stats["odi_n"] == 0


def test_heart_rate_from_pulse_handles_nan_gaps():
    pulse = np.concatenate([np.full(30, 65.0), np.full(10, np.nan), np.full(30, 70.0)])
    hr, stats = basic_heart_rate_from_pulse(pulse, 1.0)
    assert hr is not None
    assert 60 <= hr <= 75


def test_heart_rate_from_pulse_ignores_out_of_range_values():
    """非生理范围的数值（如传感器掉线输出的 0 或 300）不应该拉低/拉高统计。"""
    pulse = np.concatenate([np.full(50, 70.0), [0.0, 300.0]])
    hr, stats = basic_heart_rate_from_pulse(pulse, 1.0)
    assert stats["hr_min"] >= 30
    assert stats["hr_max"] <= 220


def test_heart_rate_from_waveform_returns_none_on_flat_signal():
    hr, stats = basic_heart_rate_from_waveform(np.zeros(1000), 100.0)
    assert hr is None
    assert stats == {}
