"""
轻量级内置分析器（开源，教学/演示用途）。

实现最基础的通用统计——不含任何针对商业设备或人工判读数据调参的检测规则，
仅用公开教科书级别的方法演示框架如何接入分析逻辑：
  - SpO2 基础统计（均值/最低值/标准 ODI 定义：下降≥3%且恢复，这是公开发表的标准定义，非调参结果）
  - 心率：ECG 用简单峰值检测估计 R-R 间期；Pulse（已是数值心率，如 Nox/HSAT 常见）直接取有效范围统计
这些结果足以让任何人 clone 仓库后直接看到波形/总览/报告跑起来，但不能代表
扩展分析插件（如 sleepscope_algo）里经过人工判读数据验证调参的检测精度。
"""
from __future__ import annotations

import numpy as np
from scipy.signal import find_peaks

from .model import Event
from .utils import interp_nan


def basic_spo2_stats(spo2, fs):
    """SpO2 基础统计：均值/最低值，以及标准 ODI（下降≥3% 后回升，持续≥10s，按整个事件时长判断）。"""
    v = interp_nan(np.asarray(spo2, float))
    stats = {"spo2_mean": float(np.mean(v)), "spo2_min": float(np.min(v))}
    desats = []
    i = 0
    n = len(v)
    while i < n - 1:
        if v[i + 1] < v[i] - 0.05:
            j = i
            peak = v[i]
            while j < n - 1 and v[j + 1] <= v[j] + 0.05:
                j += 1
            drop = peak - v[j]
            if drop >= 3.0:
                k = j
                while k < n - 1 and v[k + 1] >= v[j] and v[k] - v[j] < drop * 0.8:
                    k += 1
                if (k - i) / fs >= 10:  # 整个事件（下降起点 i 到恢复点 k）持续 ≥10s，不是只看回升段
                    desats.append(Event("Desaturation", i / fs, (k - i) / fs, "spo2", {"drop": float(drop)}))
                i = k
                continue
        i += 1
    stats["odi_n"] = len(desats)
    return stats, desats


def basic_heart_rate_from_waveform(ecg, fs):
    """从 ECG 原始波形用简单峰值检测估计心率（非 Pan-Tompkins 级 R 波检测，仅供演示）。"""
    x = interp_nan(np.asarray(ecg, float))
    x = x - np.median(x)
    min_dist = int(fs * 0.33)  # 对应最高 180 bpm
    peaks, _ = find_peaks(np.abs(x), distance=max(1, min_dist), height=np.std(x) * 1.5)
    if len(peaks) < 2:
        return None, {}
    rr = np.diff(peaks) / fs
    hr = 60.0 / rr
    hr = hr[(hr >= 30) & (hr <= 220)]  # 丢弃生理范围外的假峰间期
    if len(hr) == 0:
        return None, {}
    return float(np.median(hr)), {"hr_mean": float(np.mean(hr)), "hr_min": float(np.min(hr)), "hr_max": float(np.max(hr))}


def basic_heart_rate_from_pulse(pulse_bpm, fs):
    """Pulse 通道本身已是数值心率（bpm），直接按生理范围过滤取统计，不做峰值检测。"""
    x = np.asarray(pulse_bpm, float)
    ok = np.isfinite(x) & (x >= 30) & (x <= 220)
    if not ok.any():
        return None, {}
    v = x[ok]
    return float(np.median(v)), {"hr_mean": float(np.mean(v)), "hr_min": float(np.min(v)), "hr_max": float(np.max(v))}
