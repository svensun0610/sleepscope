"""
Compumedics (ProFusion EDF + XML) 记录读取：支持标准 ProFusion XML (<CMPStudyConfig>)
或 NSRR/SHHS 常见导出格式 (<PSGAnnotation>) 与同名/同目录 .edf 配对读取。

"Compumedics"、"ProFusion" 为 Compumedics Limited 的商标。本模块是独立实现的第三方
数据互通工具，用于读取该设备导出的开放格式记录文件，与 Compumedics 无任何官方关联或授权。
原生私有二进制格式 (.sdy/.rda/.cmp) 不在本模块支持范围内。
"""
from __future__ import annotations

import os
from typing import Optional
import xml.etree.ElementTree as ET

import numpy as np

from ..model import EPOCH, Event, Recording
from .edf import read_edf

STAGE_CODE_MAP = {
    "0": 0,
    "1": 1,
    "2": 2,
    "3": 3,
    "4": 3,   # R&K S4 → AASM N3
    "5": 4,   # ProFusion 5 = REM
    "6": -1,
    "9": -1,
    "-1": -1,
    "W": 0,
    "WAKE": 0,
    "N1": 1,
    "STAGE 1": 1,
    "STAGE1": 1,
    "N2": 2,
    "STAGE 2": 2,
    "STAGE2": 2,
    "N3": 3,
    "STAGE 3": 3,
    "STAGE3": 3,
    "STAGE 4": 3,
    "STAGE4": 3,
    "R": 4,
    "REM": 4,
}

STAGE_TEXT = {0: "W", 1: "1", 2: "2", 3: "3", 4: "R"}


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


def _safe_float(val: Optional[str], default: Optional[float] = None) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _is_profusion_xml(xml_path: str) -> bool:
    try:
        root = ET.parse(xml_path).getroot()
    except (ET.ParseError, OSError):
        return False
    tag = _local(root.tag)
    if tag == "CMPStudyConfig":
        return True
    if tag == "PSGAnnotation":
        return (_child(root, "ScoredEvents") is not None) or (_child(root, "SleepStages") is not None)
    return False


def _stem_base(filename: str) -> str:
    s = filename.lower()
    for suffix in (".edf.xml", "-profusion.xml", "_profusion.xml", "-nsrr.xml", "_nsrr.xml", ".xml", ".edf"):
        if s.endswith(suffix):
            return s[: -len(suffix)]
    return os.path.splitext(s)[0]


def _resolve_compumedics_files(path: str) -> tuple[Optional[str], Optional[str]]:
    if not path or not os.path.exists(path):
        return None, None
    if os.path.isfile(path):
        d = os.path.dirname(path)
        low = path.lower()
        if low.endswith(".xml"):
            if not _is_profusion_xml(path):
                return None, None
            xml_path = path
            xml_base = _stem_base(os.path.basename(xml_path))
            try:
                entries = sorted(os.listdir(d))
            except OSError:
                return None, None
            edfs = [
                os.path.join(d, fn)
                for fn in entries
                if fn.lower().endswith(".edf")
                and "hypnogram" not in fn.lower()
                and os.path.isfile(os.path.join(d, fn))
            ]
            if not edfs:
                return None, None
            for e in edfs:
                if _stem_base(os.path.basename(e)) == xml_base:
                    return e, xml_path
            return (edfs[0], xml_path) if len(edfs) == 1 else (None, None)
        if low.endswith(".edf"):
            edf_path = path
            edf_base = _stem_base(os.path.basename(edf_path))
            try:
                entries = sorted(os.listdir(d))
            except OSError:
                return None, None
            xmls = [
                os.path.join(d, fn)
                for fn in entries
                if fn.lower().endswith(".xml")
                and os.path.isfile(os.path.join(d, fn))
                and _is_profusion_xml(os.path.join(d, fn))
            ]
            if not xmls:
                return None, None
            for x in xmls:
                if _stem_base(os.path.basename(x)) == edf_base:
                    return edf_path, x
            return (edf_path, xmls[0]) if len(xmls) == 1 else (None, None)
        return None, None

    if os.path.isdir(path):
        try:
            entries = sorted(os.listdir(path))
        except OSError:
            return None, None
        edfs = [
            os.path.join(path, fn)
            for fn in entries
            if fn.lower().endswith(".edf")
            and "hypnogram" not in fn.lower()
            and os.path.isfile(os.path.join(path, fn))
        ]
        xmls = [
            os.path.join(path, fn)
            for fn in entries
            if fn.lower().endswith(".xml")
            and os.path.isfile(os.path.join(path, fn))
            and _is_profusion_xml(os.path.join(path, fn))
        ]
        if not edfs or not xmls:
            return None, None
        xml_by_base = {_stem_base(os.path.basename(x)): x for x in xmls}
        for e in edfs:
            eb = _stem_base(os.path.basename(e))
            if eb in xml_by_base:
                return e, xml_by_base[eb]
        return edfs[0], xmls[0]
    return None, None


def is_compumedics_dir(path: str) -> bool:
    """判断路径是否为可配对读取的 Compumedics ProFusion EDF + XML 目录或文件。"""
    edf_path, xml_path = _resolve_compumedics_files(path)
    return bool(edf_path and xml_path)


is_compumedics_path = is_compumedics_dir


def _artifact_channel_group(text: str) -> str:
    low = text.lower()
    if "spo2" in low or "sao2" in low:
        return "spo2"
    if "pulse" in low or "pleth" in low:
        return "pulse"
    if any(k in low for k in ("flow", "resp", "nasal", "therm", "cannula")):
        return "flow"
    if any(k in low for k in ("eeg", "c3", "c4", "f3", "f4", "o1", "o2", "eog")):
        return "eeg"
    return ""


def _map_event_name(name: str, input_ch: str) -> tuple[Optional[str], str]:
    n = name.strip()
    if not n:
        return None, input_ch
    low = n.lower()
    if "recording start time" in low:
        return None, input_ch
    if "obstructive apnea" in low:
        return "Obstructive Apnea", input_ch
    if "central apnea" in low:
        return "Central Apnea", input_ch
    if "mixed apnea" in low:
        return "Mixed Apnea", input_ch
    if "hypopnea" in low:
        return "Hypopnea", input_ch
    if "rera" in low or "respiratory effort related arousal" in low:
        return "RERA", input_ch
    if "cheyne" in low or "csr" in low:
        return "Cheyne-Stokes", input_ch
    if "periodic breathing" in low:
        return "Periodic Breathing", input_ch
    if "hypoventilation" in low:
        return "Hypoventilation", input_ch
    if "desaturation" in low or "spo2 drop" in low:
        return "Desaturation", input_ch
    if "artifact" in low:
        return "Artifact", _artifact_channel_group(f"{n} {input_ch}")
    if "lights off" in low or "lights out" in low:
        return "Lights Off", input_ch
    if "lights on" in low:
        return "Lights On", input_ch
    if "arousal" in low:
        return "Arousal", input_ch
    if "periodic leg" in low or "plm" in low:
        return "PLM", input_ch
    if "limb movement" in low or "leg movement" in low or low == "lm" or low.startswith("lm ") or low.startswith("lm("):
        return "Limb Movement", input_ch
    if "snor" in low:
        return "Snore", input_ch
    if "bradycardia" in low:
        return "Bradycardia", input_ch
    if "tachycardia" in low:
        return "Tachycardia", input_ch
    if "atrial fibrillation" in low or "afib" in low:
        return "Atrial Fibrillation", input_ch
    if "asystole" in low:
        return "Asystole", input_ch
    if "bruxism" in low:
        return "Bruxism", input_ch
    if "apnea" in low:
        return "Apnea", input_ch
    return "Custom", input_ch


def _parse_profusion_xml(xml_path: str) -> tuple[list[Event], list[tuple[float, float, int]]]:
    root = ET.parse(xml_path).getroot()
    ep_len = _safe_float(_child_text(root, "EpochLength"), EPOCH) or EPOCH
    if ep_len <= 0:
        ep_len = EPOCH

    hyp_pts: list[tuple[float, float, int]] = []
    stages_el = _child(root, "SleepStages")
    if stages_el is not None:
        for idx, st_el in enumerate(_children(stages_el, "SleepStage")):
            raw = (st_el.text or "").strip().upper()
            code = STAGE_CODE_MAP.get(raw, -1)
            if code >= 0:
                hyp_pts.append((idx * ep_len, ep_len, code))

    events: list[Event] = []
    evs_el = _child(root, "ScoredEvents")
    if evs_el is not None:
        for ev_el in _children(evs_el, "ScoredEvent"):
            name = _child_text(ev_el, "Name") or _child_text(ev_el, "EventConcept")
            # NSRR 格式 EventConcept 可能是 "Obstructive apnea|Obstructive Apnea"
            if "|" in name:
                name = name.split("|")[-1].strip()
            start = _safe_float(_child_text(ev_el, "Start"))
            if start is None:
                continue
            dur = max(0.0, _safe_float(_child_text(ev_el, "Duration"), 0.0) or 0.0)
            input_ch = _child_text(ev_el, "Input")
            mapped, ch = _map_event_name(name, input_ch)
            if mapped is None:
                continue
            if mapped in ("Lights Off", "Lights On"):
                dur = max(dur, 1.0)
            info: dict = {"compumedics_name": name, "compumedics_input": input_ch}
            ev_type_txt = _child_text(ev_el, "EventType")
            if ev_type_txt:
                info["compumedics_type"] = ev_type_txt
            low_spo2 = _safe_float(_child_text(ev_el, "LowestSpO2"))
            if low_spo2 is not None:
                info["lowest_spo2"] = low_spo2
            desat = _safe_float(_child_text(ev_el, "Desaturation"))
            if desat is not None:
                info["desaturation"] = desat
            events.append(Event(mapped, float(start), float(dur), ch, info))

    return events, hyp_pts


def read_compumedics(path: str) -> Recording:
    """读取 Compumedics ProFusion EDF + XML 记录，返回 Recording。"""
    edf_path, xml_path = _resolve_compumedics_files(path)
    if not edf_path or not xml_path:
        raise ValueError(f"{path} 中未找到可配对的 Compumedics .edf 和 ProFusion .xml 文件")

    rec = read_edf(edf_path)
    events, hyp_pts = _parse_profusion_xml(xml_path)
    merged = list(rec.annotations) + events
    if any(s != 0 for _, _, s in hyp_pts):
        for st, du, s in hyp_pts:
            merged.append(Event(f"Sleep stage {STAGE_TEXT[s]}", st, max(du, EPOCH), "", {"compumedics_stage": True}))
    merged.sort(key=lambda q: q.start)
    rec.annotations = merged
    rec.compumedics_hypnogram = hyp_pts
    rec.compumedics_xml_path = xml_path
    rec.path = edf_path
    return rec


def compumedics_hypnogram(rec: Recording, n_epochs: int) -> Optional[np.ndarray]:
    """Compumedics ProFusion XML 中的分期（若有），转为 30 s 逐帧。"""
    pts = getattr(rec, "compumedics_hypnogram", [])
    if not pts:
        return None
    hyp = np.full(n_epochs, -1, int)
    for st, du, s in pts:
        k0 = int(round(st / EPOCH))
        k1 = k0 + max(1, int(round(du / EPOCH)))
        hyp[max(0, k0): min(n_epochs, k1)] = s
    return hyp
