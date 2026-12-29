"""
Philips Respironics (.rml + .edf) 记录读取：Sleepware G3 / Alice (5/6/PDx/NightOne) 导出的
PatientStudy RML XML 标注文件与单个或分段 EDF 波形文件。

"Philips"、"Respironics"、"Alice"、"Sleepware G3" 为 Koninklijke Philips N.V. /
Respironics, Inc. 的商标。本模块是独立实现的第三方数据互通工具，用于读取该设备导出的
记录文件，与 Philips Respironics 无任何官方关联或授权。
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
from typing import Optional
import xml.etree.ElementTree as ET

import numpy as np

from ..channels import auto_map
from ..model import EPOCH, Event, Recording, Signal
from .edf import read_edf

_log = logging.getLogger(__name__)

# 官方 EventTypes.xsd 事件类型 → SleepScope 事件类型（None 表示技术性标记，跳过）
EVENT_MAP = {
    "ObstructiveApnea": "Obstructive Apnea",
    "CentralApnea": "Central Apnea",
    "MixedApnea": "Mixed Apnea",
    "Hypopnea": "Hypopnea",
    "ObstructiveHypopnea": "Hypopnea",
    "CentralHypopnea": "Hypopnea",
    "RERA": "RERA",
    "PeriodicRespiration": "Periodic Breathing",
    "CheyneStokesRespiration": "Cheyne-Stokes",
    "Hypoventilation": "Hypoventilation",
    "RelativeDesaturation": "Desaturation",
    "AbsoluteDesaturation": "Desaturation",
    "Arousal": "Arousal",
    "LegMovement": "Limb Movement",
    "Snore": "Snore",
    "Bradycardia": "Bradycardia",
    "Tachycardia": "Tachycardia",
    "SinusTachycardia": "Tachycardia",
    "NarrowComplexTachycardia": "Tachycardia",
    "WideComplexTachycardia": "Tachycardia",
    "VentricularTachycardia": "Tachycardia",
    "SupraventricularTachycardia": "Tachycardia",
    "AtrialFibrillation": "Atrial Fibrillation",
    "Asystole": "Asystole",
    "LongRR": "Asystole",
    "PttDrop": "Autonomic Arousal",
    "Bruxism": "Bruxism",
    "REMSleepBehaviorDisorder": "RSWA",
    "ChannelFail": "Artifact",
    "Comment": "Manual",
    "Bookmark": "Manual",
    "CustomRespiratory": "Custom",
    "CustomCardiac": "Custom",
    "CustomSpO2": "Custom",
    "CustomNasal": "Custom",
    "CustomNeuro": "Custom",
    "CustomLimb": "Custom",
    "CustomGastric": "Custom",
    "CustomUser": "Custom",
    "CustomState": "Custom",
    "CustomInstant": "Custom",
    "CustomEpoch": "Custom",
    # 明确跳过的技术性/非判读事件
    "Gain": None,
    "BodyPositionOverride": None,
    "Alice_PDx": None,
    "KComplex": None,
    "Spindle": None,
    "AlphaActivity": None,
    "DeltaActivity": None,
    "RapidEyeMovement": None,
    "SlowEyeMovement": None,
    "HeartRateDrop": None,
    "HeartRateRise": None,
    "VentricularEctopicBeat": None,
    "SupraventricularEctopicBeat": None,
    "STEpisode": None,
    "Hypercapnia": None,
    "pHDrop": None,
}

# 官方 SleepStageEnum → SleepScope 分期编码（-1 表示未判读/跳过）
STAGE_MAP = {
    "Wake": 0,
    "NonREM1": 1,
    "Stage1": 1,
    "NonREM2": 2,
    "Stage2": 2,
    "NonREM": 2,
    "NonREM3": 3,
    "Stage3": 3,
    "Stage4": 3,
    "QuietSleep": 3,
    "REM": 4,
    "ActiveSleep": 4,
    "NotScored": -1,
    "Movement": -1,
    "IndeterminateSleep": -1,
    "Transitional": -1,
}

STAGE_TEXT = {0: "W", 1: "1", 2: "2", 3: "3", 4: "R"}

# 官方 BodyPositionEnum → SleepScope 体位编码 (0仰卧, 1左, 2右, 3俯卧, 4直立)
POS_MAP = {
    "Supine": 0,
    "SupineLeft": 0,
    "SupineRight": 0,
    "Left": 1,
    "Right": 2,
    "Prone": 3,
    "ProneLeft": 3,
    "ProneRight": 3,
    "Up": 4,
}

_STAGING_ORDER = (
    "NeuroAdultAASMStaging",
    "NeuroRKStaging",
    "PneumoAASMStaging",
    "PneumoStaging",
    "NeuroInfantAASMStaging",
    "PneumoPrematureAASMStaging",
)

_SEG_INDEX_RE = re.compile(r"\[(\d+)\]\.edf$", re.IGNORECASE)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if tag else ""


def _child(el: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if el is None:
        return None
    for ch in el:
        if _local(ch.tag) == name:
            return ch
    return None


def _children(el: Optional[ET.Element], name: str) -> list[ET.Element]:
    if el is None:
        return []
    return [ch for ch in el if _local(ch.tag) == name]


def _child_text(el: Optional[ET.Element], name: str) -> str:
    ch = _child(el, name)
    return ch.text.strip() if (ch is not None and ch.text) else ""


def _find_descendant(el: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if el is None:
        return None
    for node in el.iter():
        if _local(node.tag) == name:
            return node
    return None


def _parse_iso_dt(text: str) -> Optional[dt.datetime]:
    if not text:
        return None
    s = text.strip().rstrip("Z")
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    # 处理带超长小数秒或时区偏移的 ISO 时间
    m = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?", s)
    if m:
        frac = (m.group(3) or "")[:6].ljust(6, "0") if m.group(3) else "000000"
        try:
            return dt.datetime.strptime(f"{m.group(1)}T{m.group(2)}.{frac}", "%Y-%m-%dT%H:%M:%S.%f")
        except ValueError:
            return None
    return None


def _safe_float(val: Optional[str], default: Optional[float] = None) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _safe_int(val: Optional[str], default: Optional[int] = None) -> Optional[int]:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except ValueError:
        return default


def _is_patient_study_rml(rml_path: str) -> bool:
    try:
        tree = ET.parse(rml_path)
        return _local(tree.getroot().tag) == "PatientStudy"
    except (ET.ParseError, OSError):
        return False


def _resolve_philips_files(path: str) -> tuple[Optional[str], list[str]]:
    if not path or not os.path.exists(path):
        return None, []
    rml: Optional[str] = None
    if os.path.isfile(path):
        if not path.lower().endswith(".rml"):
            return None, []
        if not _is_patient_study_rml(path):
            return None, []
        rml = path
        d = os.path.dirname(path)
    elif os.path.isdir(path):
        d = path
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            return None, []
        for fn in entries:
            if fn.lower().endswith(".rml"):
                full = os.path.join(d, fn)
                if os.path.isfile(full) and _is_patient_study_rml(full):
                    rml = full
                    break
        if rml is None:
            return None, []
    else:
        return None, []

    try:
        entries = sorted(os.listdir(d))
    except OSError:
        return None, []
    all_edfs = [
        os.path.join(d, fn)
        for fn in entries
        if fn.lower().endswith(".edf")
        and "hypnogram" not in fn.lower()
        and os.path.isfile(os.path.join(d, fn))
    ]
    if not all_edfs:
        return None, []
    rml_stem = os.path.splitext(os.path.basename(rml))[0].lower()
    matched = [p for p in all_edfs if os.path.basename(p).lower().startswith(rml_stem)]
    edfs = matched if matched else all_edfs
    return rml, edfs


def is_philips_dir(path: str) -> bool:
    """判断路径是否为包含有效 Philips PatientStudy .rml 和 .edf 的目录或 .rml 文件。"""
    rml, edfs = _resolve_philips_files(path)
    return bool(rml and edfs)


is_philips_path = is_philips_dir


def _seg_index(edf_path: str) -> int:
    m = _SEG_INDEX_RE.search(os.path.basename(edf_path))
    return int(m.group(1)) if m else 0


def _load_edf_segments(
    edf_paths: list[str],
    session_starts: list[dt.datetime],
    segments_meta: list[tuple[Optional[dt.datetime], Optional[float]]],
) -> Recording:
    loaded: list[tuple[int, str, Recording]] = []
    for p in edf_paths:
        loaded.append((_seg_index(p), p, read_edf(p)))
    loaded.sort(key=lambda item: (item[2].start_time or dt.datetime.max, item[0], item[1]))

    if len(loaded) == 1:
        rec = loaded[0][2]
        if rec.start_time is None and session_starts:
            rec.start_time = session_starts[0]
        return rec

    segs = [item[2] for item in loaded]
    t_start = min(
        (s.start_time for s in segs if s.start_time is not None),
        default=(session_starts[0] if session_starts else None),
    )

    placed: list[tuple[float, Recording]] = []
    prev_end = 0.0
    use_seg_meta = len(segments_meta) == len(segs) and t_start is not None
    for i, seg in enumerate(segs):
        off: Optional[float] = None
        if seg.start_time is not None and t_start is not None:
            delta = (seg.start_time - t_start).total_seconds()
            if delta >= -1.0:
                off = max(0.0, delta)
        if off is None and use_seg_meta and segments_meta[i][0] is not None and t_start is not None:
            delta = (segments_meta[i][0] - t_start).total_seconds()
            if delta >= -1.0:
                off = max(0.0, delta)
        if off is None:
            off = prev_end
        placed.append((off, seg))
        prev_end = max(prev_end, off + seg.duration)

    total_dur = max(off + seg.duration for off, seg in placed)
    ch_meta: dict[str, tuple[float, str]] = {}
    for _, seg in placed:
        for name, s in seg.signals.items():
            if name not in ch_meta:
                ch_meta[name] = (float(s.fs), s.unit)

    signals: dict[str, Signal] = {}
    for name, (fs, unit) in ch_meta.items():
        n_total = int(round(total_dur * fs))
        out = np.full(n_total, np.nan, dtype=np.float64)
        for off, seg in placed:
            s = seg.signals.get(name)
            if s is None or len(s.data) == 0:
                continue
            if abs(s.fs - fs) > 1e-6:
                tx = off + np.arange(len(s.data)) / s.fs
                i0 = max(0, int(np.ceil(tx[0] * fs)))
                i1 = min(n_total, int(np.floor(tx[-1] * fs)) + 1)
                if i1 > i0:
                    out[i0:i1] = np.interp(np.arange(i0, i1) / fs, tx, np.asarray(s.data, dtype=np.float64))
            else:
                i0 = int(round(off * fs))
                src_a = max(0, -i0)
                dst_a = max(0, i0)
                dst_b = min(n_total, i0 + len(s.data))
                if dst_b > dst_a:
                    out[dst_a:dst_b] = np.asarray(s.data[src_a: src_a + (dst_b - dst_a)], dtype=np.float64)
        signals[name] = Signal(name, out, fs, unit)

    annots: list[Event] = []
    for off, seg in placed:
        for ev in seg.annotations:
            annots.append(Event(ev.type, ev.start + off, ev.duration, ev.channel, dict(ev.info)))

    patient_hdr = next((s.patient for s in segs if s.patient), "")
    return Recording(signals, t_start, loaded[0][1], annots, patient_hdr)


def _parse_patient(root: ET.Element, ref_dt: Optional[dt.datetime]) -> dict:
    p_el = _child(root, "Patient")
    if p_el is None:
        return {}
    out: dict = {}
    pid = _child_text(p_el, "PatientID")
    if pid:
        out["id"] = pid

    ci = _child(p_el, "ContactInfo")
    if ci is not None:
        first = _child_text(ci, "FirstName")
        last = _child_text(ci, "LastName")
        full = " ".join(x for x in (first, last) if x) or _child_text(ci, "Name")
        if full:
            out["name"] = full

    gender = _child_text(p_el, "Gender")
    if gender:
        gl = gender.lower()
        if gl in ("male", "m"):
            out["sex"] = "男"
        elif gl in ("female", "f"):
            out["sex"] = "女"
        else:
            out["sex"] = gender

    birth_s = _child_text(p_el, "BirthDate")
    if birth_s:
        bdt = _parse_iso_dt(birth_s)
        if bdt is not None:
            ref_d = ref_dt.date() if ref_dt is not None else dt.date.today()
            age = ref_d.year - bdt.year - ((ref_d.month, ref_d.day) < (bdt.month, bdt.day))
            if 0 <= age <= 130:
                out["age"] = str(age)

    for tag, key in (("Height", "height"), ("Weight", "weight"), ("NeckSize", "neck")):
        v = _safe_float(_child_text(p_el, tag))
        if v is not None and v > 0:
            out[key] = f"{v:g}"

    diag_parts: list[str] = []
    comments = _child_text(p_el, "Comments")
    if comments:
        diag_parts.append(comments)
    diags_el = _child(root, "Diagnoses")
    for d_el in _children(diags_el, "Diagnosis"):
        txt = (d_el.text or "").strip()
        if txt:
            diag_parts.append(txt)
    if diag_parts:
        out["diagnosis"] = "; ".join(diag_parts)
    return out


def _parse_channel_labels(root: ET.Element) -> dict[int, str]:
    labels: dict[int, str] = {}
    cc = _child(root, "ChannelConfig")
    chs = _child(cc, "Channels")
    for ch in _children(chs, "Channel"):
        idx = _safe_int(ch.attrib.get("EdfSignal"))
        lbl = _child_text(ch, "Label")
        if idx is not None and lbl:
            labels[idx] = lbl
    return labels


def _parse_sessions(root: ET.Element) -> tuple[list[dt.datetime], list[tuple[Optional[dt.datetime], Optional[float]]], list[dict]]:
    acq = _child(root, "Acquisition")
    sessions_el = _child(acq, "Sessions")
    session_starts: list[dt.datetime] = []
    segments_meta: list[tuple[Optional[dt.datetime], Optional[float]]] = []
    session_info: list[dict] = []
    for s_el in _children(sessions_el, "Session"):
        rs = _parse_iso_dt(_child_text(s_el, "RecordingStart"))
        if rs is not None:
            session_starts.append(rs)
        lo = _safe_float(_child_text(s_el, "LightsOff"))
        ln = _safe_float(_child_text(s_el, "LightsOn"))
        session_info.append({"start": rs, "lights_off": lo, "lights_on": ln})
        segs_el = _child(s_el, "Segments")
        for seg_el in _children(segs_el, "Segment"):
            seg_st = _parse_iso_dt(_child_text(seg_el, "StartTime"))
            seg_du = _safe_float(_child_text(seg_el, "Duration"))
            segments_meta.append((seg_st, seg_du))
    return session_starts, segments_meta, session_info


def _artifact_channel_group(ch_label: str) -> str:
    low = ch_label.lower()
    if "spo2" in low or "o2" in low:
        return "spo2"
    if "pulse" in low or "pleth" in low:
        return "pulse"
    if any(k in low for k in ("flow", "resp", "nasal", "therm", "cannula", "effort")):
        return "flow"
    if any(k in low for k in ("eeg", "c3", "c4", "f3", "f4", "o1", "o2", "eog")):
        return "eeg"
    return ch_label


def _parse_events(
    root: ET.Element,
    channel_labels: dict[int, str],
) -> list[Event]:
    sd = _child(root, "ScoringData")
    evs_el = _child(sd, "Events")
    events: list[Event] = []
    unknown_types: set[str] = set()
    for ev_el in _children(evs_el, "Event"):
        validation = ev_el.attrib.get("Validation", "").strip().lower()
        if validation in ("rejected", "deleted"):
            continue
        p_type = ev_el.attrib.get("Type", "").strip()
        p_family = ev_el.attrib.get("Family", "").strip()
        if p_type not in EVENT_MAP:
            if p_type:
                unknown_types.add(p_type)
            continue
        mapped = EVENT_MAP[p_type]
        if mapped is None:
            continue
        start = _safe_float(ev_el.attrib.get("Start"))
        if start is None:
            continue
        dur = max(0.0, _safe_float(ev_el.attrib.get("Duration"), 0.0) or 0.0)

        info: dict = {"philips_type": p_type, "philips_family": p_family}
        if ev_el.attrib.get("Machine", "").strip().lower() == "true":
            info["machine"] = True
        custom_name = ev_el.attrib.get("CustomEventTypeName", "").strip()
        if custom_name:
            info["custom_name"] = custom_name

        if mapped == "Manual":
            txt = _child_text(ev_el, "Comment") or _child_text(ev_el, "Bookmark")
            if not txt:
                continue
            info["comment"] = txt

        for xml_tag, info_key in (
            ("O2Before", "o2_before"),
            ("O2Min", "o2_min"),
            ("HRBefore", "hr_before"),
            ("HRExtreme", "hr_extreme"),
        ):
            v = _safe_int(_child_text(ev_el, xml_tag))
            if v is not None:
                info[info_key] = v

        ch = ""
        if p_type == "ChannelFail":
            cf_el = _child(ev_el, "ChannelFail")
            if cf_el is not None:
                idx = _safe_int(cf_el.attrib.get("EdfSignal"))
                if idx is not None:
                    raw_lbl = channel_labels.get(idx, "")
                    ch = _artifact_channel_group(raw_lbl) if raw_lbl else ""
                    if raw_lbl:
                        info["channel_label"] = raw_lbl
        elif p_type == "LegMovement":
            lm_el = _child(ev_el, "LegMovement")
            if lm_el is not None:
                idx = _safe_int(lm_el.attrib.get("EdfSignal"))
                if idx is not None and idx in channel_labels:
                    ch = channel_labels[idx]

        events.append(Event(mapped, float(start), float(dur), ch, info))
    if unknown_types:
        _log.info("Skipped %d unmapped Philips RML event type(s): %s",
                  len(unknown_types), ", ".join(sorted(unknown_types)))
    return events


def _parse_staging(root: ET.Element, total_dur: float) -> list[tuple[float, float, int]]:
    sd = _child(root, "ScoringData")
    st_data = _child(sd, "StagingData")
    if st_data is None:
        return []
    display_hint = st_data.attrib.get("StagingDisplay", "").strip()
    candidates: list[str] = []
    if display_hint:
        candidates.append(f"{display_hint}Staging")
    for nm in _STAGING_ORDER:
        if nm not in candidates:
            candidates.append(nm)

    stage_els: list[ET.Element] = []
    for container_name in ("UserStaging", "MachineStaging"):
        container = _child(st_data, container_name)
        if container is None:
            continue
        for st_name in candidates:
            grp = _child(container, st_name)
            items = _children(grp, "Stage")
            if items:
                stage_els = items
                break
        if stage_els:
            break

    if not stage_els:
        return []

    raw_pts: list[tuple[float, int]] = []
    for el in stage_els:
        st = _safe_float(el.attrib.get("Start"))
        code = STAGE_MAP.get(el.attrib.get("Type", "").strip(), -1)
        if st is None:
            continue
        raw_pts.append((float(st), code))
    raw_pts.sort(key=lambda item: item[0])

    # 按 run-length 解码：每条 Stage 从当前 Start 持续到下一条 Start
    hyp_pts: list[tuple[float, float, int]] = []
    for i, (st, code) in enumerate(raw_pts):
        if i + 1 < len(raw_pts):
            du = raw_pts[i + 1][0] - st
        else:
            du = max(EPOCH, total_dur - st) if total_dur > st else EPOCH
        if du <= 0:
            continue
        if code >= 0:
            hyp_pts.append((st, du, code))
    return hyp_pts


def _parse_body_positions(root: ET.Element, total_dur: float) -> list[tuple[float, float, int]]:
    bp_state = _find_descendant(root, "BodyPositionState")
    if bp_state is None:
        return []
    raw: list[tuple[float, int]] = []
    for item in _children(bp_state, "BodyPositionItem"):
        pos_name = item.attrib.get("Position", "").strip()
        st = _safe_float(item.attrib.get("Start"))
        if st is None or pos_name not in POS_MAP:
            continue
        raw.append((float(st), POS_MAP[pos_name]))
    raw.sort(key=lambda x: x[0])

    out: list[tuple[float, float, int]] = []
    for i, (st, code) in enumerate(raw):
        if i + 1 < len(raw):
            du = raw[i + 1][0] - st
        else:
            du = max(1.0, total_dur - st) if total_dur > st else 1.0
        if du > 0:
            out.append((st, du, code))
    return out


def read_philips(path: str) -> Recording:
    """读取 Philips Respironics 记录（文件夹或 .rml 文件），返回 Recording。"""
    rml_path, edf_paths = _resolve_philips_files(path)
    if not rml_path or not edf_paths:
        raise ValueError(f"{path} 中未找到有效的 Philips PatientStudy .rml 和 .edf 文件")

    tree = ET.parse(rml_path)
    root = tree.getroot()
    if _local(root.tag) != "PatientStudy":
        raise ValueError(f"{rml_path} 不是有效的 Philips PatientStudy RML 文件")

    session_starts, segments_meta, session_info = _parse_sessions(root)
    rec = _load_edf_segments(edf_paths, session_starts, segments_meta)
    total_dur = rec.duration

    # 会话级开关灯标记
    events = list(rec.annotations)
    for i, s_info in enumerate(session_info):
        base_off = 0.0
        if i > 0 and s_info["start"] is not None and rec.start_time is not None:
            base_off = max(0.0, (s_info["start"] - rec.start_time).total_seconds())
        if s_info["lights_off"] is not None:
            events.append(Event("Lights Off", base_off + s_info["lights_off"], 1.0, "", {"philips_session": True}))
        if s_info["lights_on"] is not None:
            events.append(Event("Lights On", base_off + s_info["lights_on"], 1.0, "", {"philips_session": True}))

    channel_labels = _parse_channel_labels(root)
    events += _parse_events(root, channel_labels)

    hyp_pts = _parse_staging(root, total_dur)
    if any(s != 0 for _, _, s in hyp_pts):
        for st, du, s in hyp_pts:
            events.append(Event(f"Sleep stage {STAGE_TEXT[s]}", st, max(du, EPOCH), "", {"philips_stage": True}))

    events.sort(key=lambda q: q.start)
    rec.annotations = events
    rec.philips_hypnogram = hyp_pts
    rec.philips_rml_path = rml_path
    rec.path = rml_path

    # 患者信息
    pat = _parse_patient(root, rec.start_time)
    rec.philips_patient = pat
    if pat and (not rec.patient or rec.patient.strip() == "X X X X"):
        rec.patient = " ".join(x for x in (pat.get("id", ""), pat.get("name", "")) if x)

    # 体位状态 → 若 EDF 中无体位通道则合成 1 Hz Position 通道
    pos_pts = _parse_body_positions(root, total_dur)
    rec.philips_positions = pos_pts
    if pos_pts and "position" not in auto_map(list(rec.signals)):
        n_sec = max(1, int(np.ceil(total_dur)))
        pos_arr = np.zeros(n_sec, dtype=np.float64)
        for st, du, code in pos_pts:
            a = max(0, int(round(st)))
            b = min(n_sec, max(a + 1, int(round(st + du))))
            if a < n_sec:
                pos_arr[a:b] = float(code)
        rec.signals["Position"] = Signal("Position", pos_arr, 1.0, "code")

    return rec


def philips_hypnogram(rec: Recording, n_epochs: int) -> Optional[np.ndarray]:
    """Philips RML 判读中的分期（若有），转为 30 s 逐帧。"""
    pts = getattr(rec, "philips_hypnogram", [])
    if not pts:
        return None
    hyp = np.full(n_epochs, -1, int)
    for st, du, s in pts:
        k0 = int(round(st / EPOCH))
        k1 = k0 + max(1, int(round(du / EPOCH)))
        hyp[max(0, k0): min(n_epochs, k1)] = s
    return hyp
