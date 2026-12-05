"""
Nox (T3 / A1) 原始记录读取：记录文件夹内的 *.ndf 通道文件 + Data.ndb (SQLite) 判读事件。

"Nox"、"Noxturnal" 为 Nox Medical 的商标。本模块是独立实现的第三方数据互通工具，
用于读取该设备导出的记录文件，与 Nox Medical 无任何官方关联或授权。


.ndf 结构（按公开样本分析，仅用于数据互通）：
  'NOX' 03 01 00 | UTF-16 记录 GUID | UTF-16 XML 通道描述 <Channel>…</Channel>
  然后是若干 TLV 记录：uint16 tag + uint32 length + payload
    0x200  块起始时间  UTF-16 'YYYYMMDDTHHMMSS.ffffff'
    0x202  采样率      float64
    0x201  采样数据    Format(Int16/Int32/…) × Scale + Offset = 物理值
  一个通道可有多个块（记录中断/续录），块之间的空隙填 NaN。
Data.ndb：temporary_scoring_marker(starts_at, ends_at, type, location)，时间为 .NET ticks (100 ns, 自 0001-01-01)。
"""
from __future__ import annotations

import datetime as dt
import glob
import os
import re
import sqlite3
import struct

import numpy as np

from ..model import Event, Recording, Signal

DTYPES = {"Int16": "<i2", "Int32": "<i4", "UInt16": "<u2", "Byte": "u1", "Float": "<f4", "Single": "<f4", "Double": "<f8"}
# 跳过：阻抗、电压、重复(…1.ndf)、音频原始波形(8 kHz μ-law)、电感 DC、环境光高速
# Resp.Pressure-PneumoFlow：A1 基站的压力口，未接 PAP 时是一条平线，而且独立记录整晚，会把时长拉长
SKIP_TYPES = ("Imp.", "Voltage-", "Audio-Respiratory", "Luminance-C1", "Resp.Inductance", "Resp.Pressure-PneumoFlow")

# Nox 事件类型 → SleepScope 事件类型
EVENT_MAP = {
    "apnea-obstructive": "Obstructive Apnea", "apnea-central": "Central Apnea", "apnea-mixed": "Mixed Apnea",
    "apnea": "Apnea", "hypopnea": "Hypopnea", "hypopnea-obstructive": "Hypopnea", "hypopnea-central": "Hypopnea",
    "rera": "RERA", "oxygensaturation-drop": "Desaturation", "arousal": "Arousal", "arousal-respiratory": "Arousal",
    "arousal-spontaneous": "Arousal", "arousal-plm": "Arousal", "limbmovement": "Limb Movement",
    "limbmovement-twitch": None, "plm": "PLM", "snore-train": "Snore", "snorebreath": None,
    "arrhythmia-tachycardia": "Tachycardia", "arrhythmia-bradycardia": "Bradycardia",
    "pulsewave-drop": "Autonomic Arousal", "breathing-paradoxical": None, "breath-limitation": None,
    "breath-normal": None, "activity-movement": None, "signal-artifact": "Artifact",
    "period-analysisstart": "Lights Off", "period-analysisstop": "Lights On",
    "lights-off": "Lights Off", "lights-on": "Lights On", "cheynestokes": "Cheyne-Stokes",
}
STAGE_TYPES = {"sleep-wake": 0, "sleep-n1": 1, "sleep-n2": 2, "sleep-n3": 3, "sleep-rem": 4}
POS_TYPES = {"position-supine": 0, "position-left": 1, "position-right": 2, "position-prone": 3, "position-upright": 4}
TICK0 = dt.datetime(1, 1, 1)

# Nox 通道类型 → 英文通道名（EDF 标签只能是 ASCII，且便于自动识别通道角色）
TYPE_NAME = {
    "EEG-C3": "C3", "EEG-C4": "C4", "EEG-F3": "F3", "EEG-F4": "F4", "EEG-O1": "O1", "EEG-O2": "O2",
    "EEG-M1": "M1", "EEG-M2": "M2", "EOG-E1": "E1", "EOG-E2": "E2",
    "EMG.Submental-1": "Chin1", "EMG.Submental-2": "Chin2", "EMG.Submental-F": "ChinF",
    "EKG": "ECG", "HeartRate-EKG": "HR ECG",
    "EMG.Tibialis-Leg.Left": "Leg L", "EMG.Tibialis-Leg.Right": "Leg R",
    "Resp.Pressure-Cannula.Nasal": "Nasal Pressure", "Resp.Flow-Cannula.Nasal": "Nasal Flow",
    "Resp.Snore-Cannula.Nasal": "Snore Cannula", "Resp.Flattening-Cannula.Nasal": "Flow Limitation",
    "Resp.FlowTemp-Thermistor.NasalOral": "Thermistor",
    "Resp.Movement-Inductive.Thorax": "Thorax RIP", "Resp.Movement-Inductive.Abdomen": "Abdomen RIP",
    "Resp.Sum-RIP": "RIP Sum", "Resp.Flow-RIP": "RIP Flow", "Resp.FlowCal-RIP": "cRIP Flow",
    "Resp.Phase-RIP": "RIP Phase", "Resp.K-RIP": "RIP K", "Resp.Rate": "Resp Rate",
    "Resp.Pressure-Mask": "CPAP Mask", "Resp.SetPressure-Mask": "CPAP Set", "Resp.Pressure-PneumoFlow": "PneumoFlow",
    "SpO2.Averaged-Probe": "SpO2", "SpO2.BeatBeat-Probe": "SpO2 BtB", "Pulse.Averaged-Probe": "Pulse",
    "Pleth": "Pleth", "Pleth-Amplitude": "Pleth Amp", "PTT": "PTT",
    "Pos.Angle-Gravity": "Position", "Activity-Gravity": "Activity", "Pos.Elevation-Gravity": "Elevation",
    "Gravity.X-Thorax": "Accel X", "Gravity.Y-Thorax": "Accel Y", "Gravity.Z-Thorax": "Accel Z",
    "Snore.Envelope-Audio": "Audio Volume", "Snore.Envelope-Audio.dB": "Snore dB", "Luminance": "Light",
}


def position_angle_to_code(angle_deg):
    """Nox 体位角（°，绕身体纵轴）：约 0 仰卧、+90 左/−90 右、±180 俯卧；直立由 Elevation 判断。"""
    a = ((np.asarray(angle_deg, float) + 180) % 360) - 180
    code = np.zeros(len(a), int)
    code[(a >= 45) & (a < 135)] = 1
    code[(a <= -45) & (a > -135)] = 2
    code[np.abs(a) >= 135] = 3
    return code


def _ticks(t):
    return TICK0 + dt.timedelta(microseconds=int(t) // 10)


def _ts(s):
    return dt.datetime.strptime(s.strip("\x00")[:22].ljust(22, "0")[:22], "%Y%m%dT%H%M%S.%f")


def read_ndf(path):
    """返回 dict(label, type, unit, fs, blocks=[(start_dt, ndarray)])，非 Nox 文件返回 None。"""
    with open(path, "rb") as f:
        b = f.read()
    if b[:3] != b"NOX":
        return None
    i = b.find("<Channel>".encode("utf-16-le"))
    j = b.find("</Channel>".encode("utf-16-le"))
    if i < 0 or j < 0:
        return None
    j += len("</Channel>".encode("utf-16-le"))
    xml = b[i:j].decode("utf-16-le", "replace")

    def g(k, d=None):
        m = re.search(f"<{k}>(.*?)</{k}>", xml, re.S)
        return m.group(1) if m else d

    fmt = g("Format", "Int16")
    dtype = DTYPES.get(fmt)
    scale, offset = float(g("Scale", 1) or 1), float(g("Offset", 0) or 0)
    pos = j
    while pos < len(b) and b[pos] == 0:
        pos += 1
    pos -= 1
    blocks, cur_t, fs = [], None, None
    while pos + 6 <= len(b):
        tag, ln = struct.unpack_from("<HI", b, pos)
        if ln > len(b) - pos - 6:
            break
        pl = b[pos + 6: pos + 6 + ln]
        if tag == 0x200:
            cur_t = _ts(pl.decode("utf-16-le", "replace"))
        elif tag == 0x202:
            fs = struct.unpack("<d", pl)[0]
        elif tag == 0x201 and dtype:
            n = len(pl) // np.dtype(dtype).itemsize
            x = np.frombuffer(pl[: n * np.dtype(dtype).itemsize], dtype).astype(np.float64) * scale + offset
            blocks.append((cur_t, x))
        pos += 6 + ln
    return {"label": g("Label", os.path.basename(path)), "type": g("Type", ""), "unit": g("Unit", "") or "",
            "fs": fs or 1.0, "format": fmt, "blocks": blocks}


def _assemble(ch, t_start, duration, fs_out=None):
    """把多个块按时间拼成连续数组，空隙填 NaN；可选重采样到整数采样率（EDF 需要）。"""
    fs = ch["fs"]
    fs_o = fs_out or fs
    n = int(round(duration * fs_o))
    out = np.full(n, np.nan)
    for t, x in ch["blocks"]:
        if t is None or not len(x):
            continue
        off = (t - t_start).total_seconds()
        if abs(fs_o - fs) > 1e-9:
            tx = off + np.arange(len(x)) / fs
            i0 = max(0, int(np.ceil(tx[0] * fs_o)))
            i1 = min(n, int(np.floor(tx[-1] * fs_o)) + 1)
            if i1 > i0:
                out[i0:i1] = np.interp(np.arange(i0, i1) / fs_o, tx, x)
        else:
            i0 = int(round(off * fs))
            a, bb = max(0, i0), min(n, i0 + len(x))
            if bb > a:
                out[a:bb] = x[a - i0: bb - i0]
    return out


def nice_fs(fs):
    """200.013 → 200, 74.996 → 75, 2.99986 → 3（EDF 需每记录整数个采样点）。"""
    r = round(fs)
    return float(r) if r >= 1 else fs


def _unit(u):
    u = (u or "").replace("秒", "s").replace("分贝", "dB").replace("°", "deg")
    return u.encode("ascii", "ignore").decode() or ""


def _derive_bipolar(sig, a, b, name):
    if a in sig and b in sig:
        n = min(len(sig[a].data), len(sig[b].data))
        return Signal(name, sig[a].data[:n] - sig[b].data[:n], sig[a].fs, sig[a].unit)
    return None


def read_events(ndb, t_start):
    events, hyp_pts, pos_pts = [], [], []
    if not os.path.exists(ndb):
        return events, hyp_pts, pos_pts
    con = sqlite3.connect(f"file:{ndb}?mode=ro", uri=True)
    try:
        rows = con.execute("select starts_at, ends_at, type, location, is_deleted from temporary_scoring_marker").fetchall()
        try:
            rows += con.execute("select starts_at, ends_at, type, location, is_deleted from scoring_marker").fetchall()
        except Exception:
            pass
    finally:
        con.close()
    for s, e, typ, loc, deleted in rows:
        if deleted:
            continue
        st = (_ticks(s) - t_start).total_seconds()
        du = max(0.0, (_ticks(e) - _ticks(s)).total_seconds())
        if typ in STAGE_TYPES:
            hyp_pts.append((st, du, STAGE_TYPES[typ]))
            continue
        if typ in POS_TYPES:
            pos_pts.append((st, du, POS_TYPES[typ]))
            continue
        mapped = EVENT_MAP.get(typ, "Custom" if typ else None)
        if mapped:
            info = {"nox_type": typ, "nox_location": loc or ""}
            if mapped == "Artifact":
                l = (loc or "").lower()
                loc = ("spo2" if "spo2" in l else "pulse" if "pulse" in l or "pleth" in l else
                       "flow" if l.startswith("resp") else "eeg" if l.startswith("eeg") else "")
            if mapped in ("Lights Off", "Lights On"):
                du = 1.0
            events.append(Event(mapped, st, du, loc or "", info))
    events.sort(key=lambda q: q.start)
    return events, hyp_pts, pos_pts


def find_recording_dir(path):
    if os.path.isfile(path):
        path = os.path.dirname(path)
    return path


def is_nox_dir(path):
    path = find_recording_dir(path)
    return os.path.isdir(path) and bool(glob.glob(os.path.join(path, "*.ndf")))


def read_nox(path, integer_fs=True, derive=True):
    """读取 Nox 记录文件夹，返回 Recording（annotations 中含 Nox 自身的判读事件，便于对比）。"""
    d = find_recording_dir(path)
    files = sorted(glob.glob(os.path.join(d, "*.ndf")))
    chans, seen_types = [], set()
    for f in files:
        base = os.path.splitext(os.path.basename(f))[0]
        if " 阻抗" in base or base.endswith("阻抗1"):
            continue
        ch = read_ndf(f)
        if ch is None or not ch["blocks"] or any(ch["type"].startswith(s) for s in SKIP_TYPES):
            continue
        if ch["type"] in seen_types:      # c41.ndf 等重复副本
            continue
        seen_types.add(ch["type"])
        chans.append(ch)
    if not chans:
        raise ValueError(f"{d} 中没有可读取的 Nox 通道")
    starts = [b[0] for c in chans for b in c["blocks"] if b[0] is not None]
    # 丢弃远离主记录的孤立块（如环境光通道几天后的零星数据），否则时长会被拉长到上百小时
    core = sorted(starts)[len(starts) // 2]
    for c in chans:
        c["blocks"] = [(t, x) for t, x in c["blocks"]
                       if t is not None and abs((t - core).total_seconds()) < 24 * 3600]
    chans = [c for c in chans if c["blocks"]]
    starts = [b[0] for c in chans for b in c["blocks"]]
    ends = [b[0] + dt.timedelta(seconds=len(b[1]) / c["fs"]) for c in chans for b in c["blocks"] if b[0] is not None]
    t_start = min(starts).replace(microsecond=0)
    duration = (max(ends) - t_start).total_seconds()
    sig = {}
    for c in chans:
        fs_o = nice_fs(c["fs"]) if integer_fs else c["fs"]
        x = _assemble(c, t_start, duration, fs_o)
        name = TYPE_NAME.get(c["type"], c["type"] or c["label"])
        if name in sig:
            name = f"{name} ({c['type']})"
        s = Signal(name, x, fs_o, _unit(c["unit"]))
        s.nox_type = c["type"]
        s.label_cn = c["label"]
        sig[name] = s
    # PSG：生成 AASM 推荐导联 C4-M1 / F4-M1 / O2-M1 / E1-M2 / E2-M2 / 颏肌电 1-F
    if derive:
        by_type = {getattr(s, "nox_type", ""): n for n, s in sig.items()}
        pairs = [("EEG-C4", "EEG-M1", "C4-M1"), ("EEG-C3", "EEG-M2", "C3-M2"), ("EEG-F4", "EEG-M1", "F4-M1"),
                 ("EEG-O2", "EEG-M1", "O2-M1"), ("EOG-E1", "EEG-M2", "E1-M2"), ("EOG-E2", "EEG-M2", "E2-M2"),
                 ("EMG.Submental-1", "EMG.Submental-F", "Chin 1-F")]
        derived = {}
        for a, b, nm in pairs:
            if a in by_type and b in by_type:
                s = _derive_bipolar(sig, by_type[a], by_type[b], nm)
                if s is not None:
                    derived[nm] = s
        sig = {**derived, **sig}
    events, hyp_pts, pos_pts = read_events(os.path.join(d, "Data.ndb"), t_start)
    # Nox 自带的睡眠分期 → 作为文件内人工分期注释（分析时"使用文件内分期"会直接采用）
    stage_name = {0: "W", 1: "1", 2: "2", 3: "3", 4: "R"}
    # 只有分期里含有非清醒的睡眠期才采用；全部为清醒说明 Nox 自动分期失败，改由 SleepScope 自己分期
    if any(s != 0 for _, _, s in hyp_pts):
        for st, du, s in hyp_pts:
            events.append(Event(f"Sleep stage {stage_name[s]}", st, max(du, 30.0), "", {"nox_stage": True}))
    # 没有数据的时段 → 自动标为伪迹（按通道组；三组都没有数据时标为全通道伪迹）
    events += _no_data_artifacts(sig, duration)
    events.sort(key=lambda q: q.start)
    rec = Recording(sig, t_start, d, events, _patient(d))
    rec.nox_hypnogram = hyp_pts
    rec.nox_positions = pos_pts
    return rec


NO_DATA_GROUPS = {"flow": ("Resp.Pressure-Cannula.Nasal", "Resp.Flow-Cannula.Nasal", "Resp.FlowTemp-Thermistor.NasalOral"),
                  "spo2": ("SpO2.Averaged-Probe",), "eeg": ("EEG-C4", "EEG-C3", "EEG-F4", "EEG-O2")}


def _no_data_artifacts(sig, duration, min_gap=60):
    n = int(np.ceil(duration))
    have = {}
    for grp, types in NO_DATA_GROUPS.items():
        m = None
        for s in sig.values():
            if getattr(s, "nox_type", "") in types:
                k = max(1, int(round(s.fs)))
                x = np.asarray(s.data[: (len(s.data) // k) * k], np.float32).reshape(-1, k)
                ok = np.isfinite(x).any(axis=1)
                ok = np.pad(ok, (0, max(0, n - len(ok))))[:n]
                m = ok if m is None else (m | ok)
        if m is not None:
            have[grp] = m
    out = []
    if not have:
        return out
    none = np.ones(n, bool)
    for m in have.values():
        none &= ~m
    masks = [("", none)] + [(g, ~m & ~none) for g, m in have.items()]
    for ch, mask in masks:
        e = np.concatenate([[False], mask, [False]]).astype(np.int8)
        dd = np.diff(e)
        for a, b in zip(np.where(dd == 1)[0], np.where(dd == -1)[0]):
            if b - a >= min_gap:
                out.append(Event("Artifact", float(a), float(b - a), ch, {"auto": "no_data"}))
    return out


def _patient(d):
    for f in ("PatientInfo.npf", "PATINF.NPF"):
        p = os.path.join(d, f)
        if os.path.exists(p):
            with open(p, "rb") as fh:
                raw = fh.read()
            for enc in ("utf-16-le", "utf-8"):
                m = re.search(r"<(?:Name|FullName|FirstName)>(.*?)</", raw.decode(enc, "ignore"))
                if m and m.group(1).strip():
                    return m.group(1).strip()[:60]
    return ""


def nox_hypnogram(rec, n_epochs):
    """Nox 判读中的分期（若有），转为 30 s 逐帧。"""
    pts = getattr(rec, "nox_hypnogram", [])
    if not pts:
        return None
    hyp = np.full(n_epochs, -1, int)
    for st, du, s in pts:
        k0 = int(round(st / 30))
        hyp[max(0, k0): min(n_epochs, k0 + max(1, int(round(du / 30))))] = s
    return hyp


def to_edf(nox_dir, out_path, with_events=True):
    """Nox 文件夹 → EDF+ (带 Nox 判读事件注释 + 同名 .events.csv)。"""
    from .edf import write_edf
    rec = read_nox(nox_dir)
    for s in rec.signals.values():
        s.data = np.nan_to_num(s.data, nan=float(np.nanmedian(s.data)) if np.isfinite(s.data).any() else 0.0)
    write_edf(out_path, rec, record_duration=1.0, annotations=rec.annotations if with_events else None)
    if with_events:
        from .project import export_events_csv
        export_events_csv(os.path.splitext(out_path)[0] + ".nox_events.csv", rec.annotations)
    return rec
