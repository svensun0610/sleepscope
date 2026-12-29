"""纯 numpy 实现的 EDF / EDF+ 读写（含 EDF+ 注释 TAL 解析）。"""
from __future__ import annotations

import datetime as dt
import os

import numpy as np

from ..model import EPOCH, Event, Recording, Signal


def _parse_start(date_s: str, time_s: str):
    try:
        d, m, y = [int(v) for v in date_s.split(".")]
        hh, mm, ss = [int(v) for v in time_s.split(".")]
        y += 2000 if y < 85 else 1900
        return dt.datetime(y, m, d, hh, mm, ss)
    except Exception:
        return None


def _parse_tal(raw: bytes):
    events = []
    for tal in raw.split(b"\x00"):
        if not tal:
            continue
        parts = tal.split(b"\x14")
        head = parts[0].decode("latin-1")
        if "\x15" in head:
            on, du = head.split("\x15", 1)
        else:
            on, du = head, ""
        try:
            onset = float(on)
        except ValueError:
            continue
        dur = float(du) if du else 0.0
        for txt in parts[1:]:
            t = txt.decode("utf-8", "replace").strip()
            if t:
                events.append(Event(t, onset, dur, "annotation"))
    return events


def read_edf(path: str, load_channels=None) -> Recording:
    with open(path, "rb") as f:
        h = f.read(256)
        ns = int(h[252:256])
        nrec = int(h[236:244])
        recdur = float(h[244:252]) or 1.0
        start = _parse_start(h[168:176].decode("latin-1").strip(),
                             h[176:184].decode("latin-1").strip())
        patient = h[8:88].decode("latin-1").strip()
        hs = f.read(ns * 256)

        def fld(off, w):
            return [hs[off + i * w: off + (i + 1) * w].decode("latin-1").strip() for i in range(ns)], off + w * ns

        off = 0
        labels, off = fld(off, 16)
        _, off = fld(off, 80)
        dims, off = fld(off, 8)
        pmin, off = fld(off, 8)
        pmax, off = fld(off, 8)
        dmin, off = fld(off, 8)
        dmax, off = fld(off, 8)
        _, off = fld(off, 80)
        nsamp, off = fld(off, 8)
        raw = np.fromfile(f, dtype="<i2")

    nsamp = [int(v) for v in nsamp]
    rec_len = sum(nsamp)
    if nrec <= 0 or nrec * rec_len > len(raw):
        nrec = len(raw) // rec_len
    raw = raw[: nrec * rec_len].reshape(nrec, rec_len)
    offs = np.concatenate([[0], np.cumsum(nsamp)])

    signals, annots = {}, []
    for i, lab in enumerate(labels):
        block = raw[:, offs[i]: offs[i + 1]]
        if lab.lower() == "edf annotations":
            for r in range(nrec):
                annots += _parse_tal(block[r].astype("<i2").tobytes())
            continue
        if load_channels and lab not in load_channels:
            continue
        d = block.reshape(-1).astype(np.float64)
        pa, pb, da, db = float(pmin[i]), float(pmax[i]), float(dmin[i]), float(dmax[i])
        gain = (pb - pa) / (db - da) if db != da else 1.0
        phys = (d - da) * gain + pa
        name = lab
        k = 2
        while name in signals:
            name = f"{lab} ({k})"
            k += 1
        signals[name] = Signal(name, phys, nsamp[i] / recdur, dims[i])
    return Recording(signals, start, path, annots, patient)


def read_annotations(path: str):
    return read_edf(path, load_channels=["__none__"]).annotations


STAGE_MAP = {"W": 0, "1": 1, "2": 2, "3": 3, "4": 3, "R": 4, "N1": 1, "N2": 2, "N3": 3, "REM": 4}


def stage_from_text(text: str):
    t = text.strip().upper().replace("SLEEP STAGE", "").replace("STAGE", "").strip()
    return STAGE_MAP.get(t)


def hypnogram_from_annotations(events, n_epochs: int):
    """把 'Sleep stage W/1/2/3/4/R' 等注释转换为逐帧睡眠图。"""
    hyp = np.full(n_epochs, -1, int)
    found = False
    for e in events:
        st = stage_from_text(e.type)
        if st is None:
            continue
        found = True
        k0 = int(round(e.start / EPOCH))
        k1 = k0 + max(1, int(round(e.duration / EPOCH)))
        hyp[max(0, k0): min(n_epochs, k1)] = st
    return hyp if found else None


def _fmt(v, w):
    s = str(v)
    if isinstance(v, float):
        for p in range(8, 0, -1):
            s = f"{v:.{p}g}"
            if len(s) <= w:
                break
    return s[:w].ljust(w)


def _tal_bytes(events, nrec, record_duration, max_chars):
    """每个数据记录一个 EDF+ 注释通道块：首个 TAL 为记录时间戳，其后放落在该记录内的事件。"""
    per = [[] for _ in range(nrec)]
    for e in events or []:
        k = int(min(nrec - 1, max(0, e.start // record_duration)))
        per[k].append(e)
    blocks = []
    for k in range(nrec):
        s = f"+{k * record_duration:g}\x14\x14\x00".encode()
        for e in per[k]:
            txt = e.type.encode("utf-8")[:60]
            t = f"+{e.start:.3f}".encode() + (f"\x15{e.duration:.3f}".encode() if e.duration > 0 else b"") + b"\x14" + txt + b"\x14\x00"
            if len(s) + len(t) <= max_chars:
                s += t
        blocks.append(s.ljust(max_chars, b"\x00"))
    return blocks


def write_edf(path: str, rec: Recording, record_duration: float = 1.0, annotations=None):
    """写 EDF（annotations 不为空时写 EDF+C，带 'EDF Annotations' 通道）。"""
    sigs = []
    for s in rec.signals.values():
        n = s.fs * record_duration
        if abs(n - round(n)) > 1e-6 or round(n) < 1:
            # 非整数采样率：线性重采样到最近整数（EDF 规范要求每记录整数个样本）
            fs2 = max(1.0, round(s.fs))
            t = np.arange(len(s.data)) / s.fs
            s = Signal(s.name, np.interp(np.arange(int(len(s.data) / s.fs * fs2)) / fs2, t, s.data), fs2, s.unit)
        sigs.append(s)
    nsamp = []
    for s in sigs:
        nsamp.append(int(round(s.fs * record_duration)))
    nrec = int(min(len(s.data) // n for s, n in zip(sigs, nsamp)))
    use_annot = annotations is not None
    if use_annot:
        from collections import Counter
        cnt = Counter(int(max(0, e.start) // record_duration) for e in annotations)
        per_rec = max(1, max(cnt.values(), default=1))
        ann_n = int(min(4000, 16 + per_rec * 48) + 1) // 2
    ns = len(sigs) + (1 if use_annot else 0)
    start = rec.start_time or dt.datetime(2026, 1, 1, 22, 0, 0)
    pat = (rec.patient or "X X X X").encode("ascii", "replace").decode()
    hdr = (_fmt("0", 8) + _fmt(pat, 80) + _fmt("Startdate " + start.strftime("%d-%b-%Y").upper() + " X X X", 80)
           + start.strftime("%d.%m.%y") + start.strftime("%H.%M.%S")
           + _fmt(256 * (ns + 1), 8) + _fmt("EDF+C" if use_annot else "", 44) + _fmt(nrec, 8)
           + _fmt(float(record_duration), 8) + _fmt(ns, 4))
    pmins, pmaxs = [], []
    for s in sigs:
        a, b = (float(np.nanmin(s.data)), float(np.nanmax(s.data))) if np.isfinite(s.data).any() else (-1.0, 1.0)
        if b - a < 1e-9:
            a, b = a - 1, b + 1
        pmins.append(a)
        pmaxs.append(b)
    names = [s.name.encode("ascii", "replace").decode() if not s.name.isascii() else s.name for s in sigs]
    units = [(s.unit or "").encode("ascii", "ignore").decode() for s in sigs]
    labels = [_fmt(n, 16) for n in names]
    mins, maxs = [_fmt(v, 8) for v in pmins], [_fmt(v, 8) for v in pmaxs]
    dmin, dmax, samp, unit = [_fmt(-32768, 8)] * len(sigs), [_fmt(32767, 8)] * len(sigs), [_fmt(n, 8) for n in nsamp], [_fmt(u, 8) for u in units]
    if use_annot:
        labels.append(_fmt("EDF Annotations", 16))
        unit.append(_fmt("", 8))
        mins.append(_fmt(-1, 8))
        maxs.append(_fmt(1, 8))
        dmin.append(_fmt(-32768, 8))
        dmax.append(_fmt(32767, 8))
        samp.append(_fmt(ann_n, 8))
    cols = [labels, [_fmt("", 80)] * ns, unit, mins, maxs, dmin, dmax, [_fmt("", 80)] * ns, samp, [_fmt("", 32)] * ns]
    hdr += "".join("".join(c) for c in cols)
    blocks = []
    for s, n, a, b in zip(sigs, nsamp, pmins, pmaxs):
        x = np.nan_to_num(np.asarray(s.data[: nrec * n], float), nan=a)
        # 用写入头的(已截断)数值反算，保证读写一致
        a2, b2 = float(_fmt(a, 8)), float(_fmt(b, 8))
        if b2 == a2:
            b2 = a2 + 1e-6  # 避免极小/极大差值被截断为相等后除零
        dig = np.round((x - a2) / (b2 - a2) * 65535 - 32768)
        blocks.append(np.clip(dig, -32768, 32767).astype("<i2").reshape(nrec, n))
    if use_annot:
        tal = _tal_bytes(annotations, nrec, record_duration, ann_n * 2)
        blocks.append(np.frombuffer(b"".join(tal), "<i2").reshape(nrec, ann_n))
    out_path = os.path.abspath(path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp_path = out_path + ".tmp"
    try:
        with open(tmp_path, "wb") as f:
            f.write(hdr.encode("latin-1"))
            for k in range(0, nrec, 600):     # 分批写，避免整夜大数组占内存
                np.hstack([bk[k:k + 600] for bk in blocks]).astype("<i2").tofile(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, out_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
