"""数字滤波（零相位）。"""
from __future__ import annotations

import numpy as np
from scipy import signal as ss


def bandpass(x, fs, lo, hi, order=4):
    x = np.asarray(x, float)
    nyq = fs / 2.0
    hi = min(hi, nyq * 0.95)
    if len(x) < 30:
        return x.copy()
    if lo <= 0 and hi >= nyq * 0.95:
        return x.copy()
    if lo <= 0:
        sos = ss.butter(order, hi / nyq, "low", output="sos")
    elif hi >= nyq * 0.95:
        sos = ss.butter(order, lo / nyq, "high", output="sos")
    else:
        sos = ss.butter(order, [lo / nyq, hi / nyq], "band", output="sos")
    return ss.sosfiltfilt(sos, x)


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
