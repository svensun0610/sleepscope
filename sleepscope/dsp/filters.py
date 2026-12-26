"""数字滤波（零相位）。"""
from __future__ import annotations

import numpy as np
from scipy import signal as ss


def bandpass(x, fs, lo, hi, order=4):
    x = np.asarray(x, float)
    nyq = fs / 2.0
    hi = min(hi, nyq * 0.95)
    if len(x) < 30 or lo >= hi or lo >= nyq * 0.95:
        return x.copy()
    if lo <= 0 and hi >= nyq * 0.95:
        return x.copy()
    finite = np.isfinite(x)
    if not finite.any():
        return x.copy()
    if finite.all():
        work = x
    else:
        work = np.where(finite, x, float(np.nanmedian(x)))
    if lo <= 0:
        sos = ss.butter(order, hi / nyq, "low", output="sos")
    elif hi >= nyq * 0.95:
        sos = ss.butter(order, lo / nyq, "high", output="sos")
    else:
        sos = ss.butter(order, [lo / nyq, hi / nyq], "band", output="sos")
    y = ss.sosfiltfilt(sos, work)
    if not finite.all():
        y[~finite] = np.nan
    return y


def highpass(x, fs, fc, order=4):
    return bandpass(x, fs, fc, fs, order)


def lowpass(x, fs, fc, order=4):
    return bandpass(x, fs, 0, fc, order)


def notch(x, fs, f0=50.0, q=30.0):
    if f0 >= fs / 2:
        return np.asarray(x, float)
    b, a = ss.iirnotch(f0, q, fs)
    return ss.filtfilt(b, a, np.asarray(x, float))


# 各通道显示用的默认滤波 (lo, hi)
DISPLAY_FILTERS = {
    "eeg": (0.3, 35), "eog": (0.3, 10), "emg_chin": (10, 100), "leg": (10, 100),
    "ecg": (0.5, 40), "flow": (0.03, 5), "thorax": (0.03, 5), "abdomen": (0.03, 5),
    "snore": (10, 1000), "pleth": (0.3, 10), "thermistor": (0.03, 5),
}


def display_filter(x, fs, role, mains=50.0):
    if role not in DISPLAY_FILTERS:
        return np.asarray(x, float)
    lo, hi = DISPLAY_FILTERS[role]
    y = bandpass(x, fs, lo, hi, order=2)
    if role in ("eeg", "eog", "emg_chin", "leg", "ecg"):
        y = notch(y, fs, mains)
    return y


def display_filter_custom(x, fs, lo, hi, notch_on=False, mains=50.0):
    """按显式参数滤波（而非按通道角色查默认值），用于每通道独立可调滤波参数。

    lo/hi 为 None 时表示该侧不设截止（即只做低通/只做高通/完全不滤波）。
    """
    lo = 0.0 if lo is None else float(lo)
    hi = fs / 2.0 if hi is None else float(hi)
    y = bandpass(x, fs, lo, hi, order=2)
    if notch_on:
        y = notch(y, fs, mains)
    return y
