"""通用数值工具。"""
from __future__ import annotations

import numpy as np
from scipy.ndimage import percentile_filter, uniform_filter1d


def runs(mask):
    """返回布尔数组中连续 True 段 [(start, end_exclusive), ...]。"""
    m = np.concatenate([[False], np.asarray(mask, bool), [False]])
    d = np.diff(m.astype(np.int8))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def merge_runs(rs, max_gap):
    out = []
    for s, e in rs:
        if out and s - out[-1][1] <= max_gap:
            out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def moving_rms(x, n):
    n = max(1, int(n))
    return np.sqrt(np.maximum(uniform_filter1d(np.asarray(x, float) ** 2, n), 0))


def block_resample(x, fs, fs_out):
    """把信号重采样到 fs_out（降采样时先做平均平滑）。"""
    x = np.asarray(x, float)
    if abs(fs - fs_out) < 1e-9:
        return x.copy()
    if fs > fs_out:
        x = uniform_filter1d(x, max(1, int(round(fs / fs_out))))
    t = np.arange(len(x)) / fs
    n_out = int(len(x) / fs * fs_out)
    return np.interp(np.arange(n_out) / fs_out, t, x)


def interp_nan(x):
    x = np.asarray(x, float).copy()
    ok = np.isfinite(x)
    if not ok.any():
        return np.zeros_like(x)
    idx = np.arange(len(x))
    x[~ok] = np.interp(idx[~ok], idx[ok], x[ok])
    return x


def trailing_percentile(x, fs, window, pct=75.0):
    """事件前基线：以 1 Hz 计算过去 window 秒内的百分位数。"""
    x = np.asarray(x, float)
    step = max(1, int(round(fs)))
    x1 = x[::step]
    n1 = max(3, int(window * fs / step))
    c = percentile_filter(x1, pct, size=n1, mode="nearest")
    h = n1 // 2
    tr = np.empty_like(c)
    if h > 0 and len(c) > h:
        tr[h:] = c[:-h]
        tr[:h] = c[0]
    else:
        tr[:] = c
    return np.interp(np.arange(len(x)), np.arange(len(tr)) * step, tr)


def to_microvolts(sig):
    u = (sig.unit or "").lower().replace("µ", "u").replace("μ", "u").strip()
    factor = {"v": 1e6, "mv": 1e3, "uv": 1.0, "nv": 1e-3}.get(u, 1.0)
    return np.asarray(sig.data, float) * factor


def fmt_hms(t: float) -> str:
    t = max(0, int(round(t)))
    return f"{t // 3600:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}"


def cohen_kappa(y1, y2, labels=None):
    y1, y2 = np.asarray(y1), np.asarray(y2)
    labels = labels if labels is not None else np.union1d(y1, y2)
    n = len(y1)
    if n == 0:
        return float("nan")
    po = np.mean(y1 == y2)
    pe = sum(np.mean(y1 == l) * np.mean(y2 == l) for l in labels)
    return float((po - pe) / (1 - pe)) if pe < 1 else 1.0
