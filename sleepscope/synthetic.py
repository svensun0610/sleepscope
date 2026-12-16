"""
合成 PSG 数据生成器：用于演示和单元测试（已知"真值"事件）。
生成 EEG/EOG/EMG/ECG/气流/胸腹带/SpO2/腿动/体位/鼾声，并植入
阻塞性/中枢性/混合性暂停、低通气、氧减、觉醒、腿动序列。
"""
from __future__ import annotations

import datetime as dt

import numpy as np

from .dsp.filters import bandpass
from .model import EPOCH, N1, N2, N3, REM, W, Event, Recording, Signal


def _hypnogram(n_ep, rng):
    """典型 4–5 个睡眠周期。"""
    hyp = []
    hyp += [W] * 20 + [N1] * 6
    cyc = 0
    while len(hyp) < n_ep - 10:
        deep = max(0, 40 - 12 * cyc)
        hyp += [N2] * 30 + [N3] * deep + [N2] * 20 + [REM] * (10 + 10 * cyc)
        if rng.random() < 0.6:
            hyp += [W] * int(rng.integers(1, 4)) + [N1] * 2
        cyc += 1
    hyp = hyp[: n_ep - 10] + [W] * 10
    return np.array(hyp[:n_ep])


def _eeg(hyp, fs, rng):
    n = int(EPOCH * fs)
    out = np.zeros(len(hyp) * n)
    white = rng.standard_normal(len(out))
    comps = {
        "delta": bandpass(white, fs, 0.5, 2.0), "theta": bandpass(rng.standard_normal(len(out)), fs, 4, 8),
        "alpha": bandpass(rng.standard_normal(len(out)), fs, 8, 12),
        "beta": bandpass(rng.standard_normal(len(out)), fs, 16, 30),
    }
    for k in comps:
        comps[k] /= comps[k].std()
    gains = {W: (5, 8, 25, 10), N1: (8, 20, 6, 4), N2: (18, 14, 4, 3),
             N3: (60, 10, 3, 2), REM: (8, 18, 5, 5)}
    t = np.arange(n) / fs
    for i, s in enumerate(hyp):
        g = gains[s]
        sl = slice(i * n, (i + 1) * n)
        out[sl] = g[0] * comps["delta"][sl] + g[1] * comps["theta"][sl] + g[2] * comps["alpha"][sl] + g[3] * comps["beta"][sl]
        if s == N2:
            for _ in range(int(rng.integers(2, 6))):
                c = rng.uniform(1, EPOCH - 2)
                env = np.exp(-((t - c) / 0.35) ** 2)
                out[sl] += 25 * env * np.sin(2 * np.pi * 13 * t)
    return out


def generate(hours=7.5, seed=1, severity=20.0):
    """severity ≈ 目标 AHI (次/小时)。"""
    rng = np.random.default_rng(seed)
    n_ep = int(hours * 3600 / EPOCH)
    hyp = _hypnogram(n_ep, rng)
    dur = n_ep * EPOCH
    fs_eeg, fs_r, fs_ecg = 128, 32, 256

    eeg = _eeg(hyp, fs_eeg, rng)
    # EOG：REM 快速眼动、N1 慢眼动
    n = int(EPOCH * fs_eeg)
    eog = bandpass(rng.standard_normal(len(eeg)), fs_eeg, 0.3, 10) * 8
    emg = rng.standard_normal(len(eeg))
    emg_amp = {W: 20, N1: 12, N2: 8, N3: 7, REM: 2}
    for i, s in enumerate(hyp):
        sl = slice(i * n, (i + 1) * n)
        emg[sl] *= emg_amp[s]
        if s == REM:
            for _ in range(int(rng.integers(3, 9))):
                c = int(rng.integers(0, n - 64))
                eog[i * n + c: i * n + c + 30] += np.linspace(0, 1, 30) * rng.choice([-150, 150])
        if s == N1:
            eog[sl] += 60 * np.sin(2 * np.pi * 0.25 * np.arange(n) / fs_eeg)
    from scipy.ndimage import uniform_filter1d

    # 呼吸
    nr = int(dur * fs_r)
    tr = np.arange(nr) / fs_r
    rate = 0.25 + 0.02 * np.sin(2 * np.pi * tr / 900)
    phase = 2 * np.pi * np.cumsum(rate) / fs_r
    amp_flow = np.ones(nr)
    amp_eff = np.ones(nr)
    thor_phase = np.zeros(nr)
    spo2 = np.full(int(dur), 96.0) + rng.normal(0, 0.3, int(dur))

    truth = []
    sleep_ep = np.where(hyp > 0)[0]
    n_events = int(severity * (len(sleep_ep) * EPOCH / 3600))
    starts = np.sort(rng.choice(sleep_ep, size=min(n_events, len(sleep_ep)), replace=False)) * EPOCH
    starts = starts + rng.uniform(0, 10, len(starts))
    last_end = -100
    arousals = []
    for s0 in starts:
        if s0 < last_end + 25:
            continue
        d = float(rng.uniform(12, 35))
        kind = rng.choice(["Obstructive Apnea", "Hypopnea", "Hypopnea", "Central Apnea", "Mixed Apnea", "RERA"],
                          p=[0.32, 0.23, 0.18, 0.09, 0.09, 0.09])
        if kind == "RERA":
            d = min(d, 20.0)   # RERA 持续时间一般较短，须在计算 a/b 前就定下来
        a, b = int(s0 * fs_r), int((s0 + d) * fs_r)
        if kind == "Hypopnea":
            amp_flow[a:b] = 0.4
            amp_eff[a:b] = 0.7
        elif kind == "Obstructive Apnea":
            amp_flow[a:b] = 0.03
            thor_phase[a:b] = np.pi  # 胸腹矛盾
        elif kind == "Central Apnea":
            amp_flow[a:b] = 0.03
            amp_eff[a:b] = 0.03
        elif kind == "RERA":
            # RERA 特征：气流轻度下降（不满足暂停/低通气幅度标准）+ 呼吸努力进行性增大
            # （对抗上气道阻力），以觉醒结束——不触发显著氧减（恢复性大呼吸振幅调低）
            amp_flow[a:b] = 0.8
            amp_eff[a:b] = np.linspace(1.0, 1.8, b - a)
        else:
            mid = (a + b) // 2
            amp_flow[a:b] = 0.03
            amp_eff[a:mid] = 0.03
            thor_phase[mid:b] = np.pi
        # 事件后的恢复性大呼吸
        amp_flow[b:b + int(6 * fs_r)] = 1.6
        drop = rng.uniform(0.5, 1.5) if kind == "RERA" else (rng.uniform(3.5, 9) if kind != "Hypopnea" else rng.uniform(3.5, 6))
        i0, i1 = int(s0 + d * 0.5), int(s0 + d + 15)
        prof = np.concatenate([np.linspace(0, drop, max(1, int(s0 + d + 8) - i0)),
                               np.linspace(drop, 0, max(1, i1 - int(s0 + d + 8)))])
        spo2[i0:i0 + len(prof)] -= prof[: len(spo2) - i0]
        truth.append(Event(kind, float(s0), d, "flow"))
        ar = Event("Arousal", float(s0 + d), 5.0, "eeg")
        arousals.append(ar)
        last_end = s0 + d

    amp_flow = uniform_filter1d(amp_flow, int(2 * fs_r))
    amp_eff = uniform_filter1d(amp_eff, int(2 * fs_r))
    flow = amp_flow * np.sin(phase) + 0.03 * rng.standard_normal(nr)
    thorax = amp_eff * np.sin(phase + thor_phase / 2) + 0.03 * rng.standard_normal(nr)
    abdomen = amp_eff * np.sin(phase - thor_phase / 2) + 0.03 * rng.standard_normal(nr)

    # 觉醒：EEG 加 α/β 爆发、EMG 增高
    for ar in arousals:
        a, b = int(ar.start * fs_eeg), int(ar.end * fs_eeg)
        if b < len(eeg):
            tt = np.arange(b - a) / fs_eeg
            eeg[a:b] += 30 * np.sin(2 * np.pi * 10 * tt) + 15 * rng.standard_normal(b - a)
            emg[a:b] *= 3

    # ECG
    ne = int(dur * fs_ecg)
    ecg = 0.02 * rng.standard_normal(ne)
    hr = 62 + 4 * np.sin(np.arange(int(dur)) / 300)
    for ar in arousals:
        hr[int(ar.start): int(ar.start) + 10] += 12
    tcur = 0.5
    k = np.arange(int(0.1 * fs_ecg))
    qrs = np.exp(-((k - len(k) / 2) / 3) ** 2)
    while tcur < dur - 1:
        i = int(tcur * fs_ecg)
        ecg[i: i + len(k)] += qrs
        tcur += 60 / hr[int(tcur)]

    # 腿动：若干 PLM 序列
    leg = 3 * rng.standard_normal(len(eeg))
    truth_lm = []
    for _ in range(4):
        s0 = float(rng.choice(sleep_ep) * EPOCH)
        for j in range(int(rng.integers(5, 15))):
            t0 = s0 + j * rng.uniform(15, 35)
            a = int(t0 * fs_eeg)
            if a + 2 * fs_eeg < len(leg):
                leg[a: a + int(1.5 * fs_eeg)] += 40 * rng.standard_normal(int(1.5 * fs_eeg))
                truth_lm.append(Event("Limb Movement", t0, 1.5, "leg"))

    # 体位：仰卧 60%、左/右侧各 20%
    pos = np.zeros(int(dur))
    seg = int(dur / 5)
    for i, c in enumerate([0, 1, 0, 2, 0]):
        pos[i * seg:(i + 1) * seg] = c

    # 鼾声 (fs 128 包络型)
    snore = 0.5 * rng.standard_normal(len(eeg))
    for i in range(0, int(dur) - 4, 4):
        if amp_flow[int(i * fs_r)] > 0.9 and hyp[min(len(hyp) - 1, int(i // EPOCH))] in (N2, N3) and rng.random() < 0.3:
            a = int(i * fs_eeg)
            snore[a: a + int(0.8 * fs_eeg)] += 10 * rng.standard_normal(int(0.8 * fs_eeg))

    # 脉搏波 Pleth（与 R 峰同步，延迟约 PTT 250 ms；觉醒时幅度下降、PTT 缩短）
    fs_p = 64
    npl = int(dur * fs_p)
    pleth = 0.02 * rng.standard_normal(npl)
    amp_p = np.ones(int(dur))
    for ar in arousals:
        amp_p[int(ar.start): int(ar.start) + 8] = 0.5
    tcur = 0.5
    kp = np.arange(int(0.6 * fs_p))
    wave = np.exp(-((kp - 8) / 4.0) ** 2) + 0.4 * np.exp(-((kp - 22) / 6.0) ** 2)
    while tcur < dur - 2:
        i = int((tcur + 0.25) * fs_p)
        pleth[i: i + len(kp)] += amp_p[int(tcur)] * wave[: max(0, min(len(kp), npl - i))]
        tcur += 60 / hr[int(tcur)]
    # 经皮 CO2（mmHg），重度事件段略升高
    co2 = 42 + 3 * np.sin(np.arange(int(dur)) / 2000) + 0.3 * rng.standard_normal(int(dur))
    co2[np.repeat(hyp == REM, int(EPOCH))[: int(dur)]] += 4

    sigs = {
        "EEG C4-M1": Signal("EEG C4-M1", eeg, fs_eeg, "uV"),
        "EOG E1-M2": Signal("EOG E1-M2", eog, fs_eeg, "uV"),
        "EMG Chin": Signal("EMG Chin", emg, fs_eeg, "uV"),
        "ECG": Signal("ECG", ecg, fs_ecg, "mV"),
        "Nasal Pressure": Signal("Nasal Pressure", flow, fs_r, "cmH2O"),
        "Thorax": Signal("Thorax", thorax, fs_r, "uV"),
        "Abdomen": Signal("Abdomen", abdomen, fs_r, "uV"),
        "SpO2": Signal("SpO2", np.clip(spo2, 70, 100), 1, "%"),
        "Leg EMG": Signal("Leg EMG", leg, fs_eeg, "uV"),
        "Position": Signal("Position", pos, 1, ""),
        "Snore": Signal("Snore", snore, fs_eeg, ""),
        "Pleth": Signal("Pleth", pleth, fs_p, ""),
        "TcCO2": Signal("TcCO2", co2, 1, "mmHg"),
    }
    rec = Recording(sigs, dt.datetime(2026, 11, 24, 22, 30, 0), "", [], "DEMO Patient")
    return rec, hyp, truth + truth_lm
