"""根据通道名称自动识别通道角色。"""
from __future__ import annotations

import re

ROLES = ["eeg", "eog", "emg_chin", "flow", "thorax", "abdomen", "spo2", "pulse",
         "ecg", "leg", "position", "snore", "pleth", "etco2", "cpap", "thermistor", "temp"]
ROLE_CN = {"eeg": "脑电 EEG", "eog": "眼电 EOG", "emg_chin": "颏肌电", "flow": "气流/鼻压",
           "thorax": "胸带", "abdomen": "腹带", "spo2": "血氧 SpO2", "pulse": "脉率",
           "ecg": "心电 ECG", "leg": "腿动肌电", "position": "体位", "snore": "鼾声",
           "pleth": "脉搏波 Pleth", "etco2": "呼末/经皮 CO2", "cpap": "PAP 压力",
           "thermistor": "口鼻热敏", "temp": "体温"}

ROLE_EN = {"eeg": "EEG", "eog": "EOG", "emg_chin": "Chin EMG", "flow": "Flow/Nasal Pressure",
           "thorax": "Thorax", "abdomen": "Abdomen", "spo2": "SpO2", "pulse": "Pulse Rate",
           "ecg": "ECG", "leg": "Leg EMG", "position": "Position", "snore": "Snore",
           "pleth": "Pleth", "etco2": "EtCO2/TcCO2", "cpap": "PAP Pressure",
           "thermistor": "Oronasal Thermistor", "temp": "Temperature"}


def role_name(role: str) -> str:
    from .i18n import get_language
    table = ROLE_EN if get_language() == "en" else ROLE_CN
    return table.get(role, role)

# 按优先级匹配，短关键词只做整词匹配
PATTERNS = [
    ("pleth", ["pleth", "ppg", "plethysmogram"]),
    ("etco2", ["etco2", "tcco2", "pco2", "co2", "capno"]),
    ("cpap", ["cpap", "ipap", "epap", "therapy"]),
    ("thermistor", ["thermistor", "therm", "oronasal"]),
    ("temp", ["temp", "temperature"]),
    ("spo2", ["spo2", "sao2", "sat", "oxygen", "osat"]),
    ("pulse", ["pulse", "pr", "pulserate"]),
    ("position", ["position", "pos", "body"]),
    ("ecg", ["ecg", "ekg"]),
    ("leg", ["leg", "tib", "tibialis", "plm", "limb"]),
    ("eog", ["e1-m2", "lefteye", "righteye", "eye", "eog", "e1", "e2", "loc", "roc"]),
    ("emg_chin", ["chin 1-f", "chin", "submental", "emg"]),
    ("eeg", ["c4-m1", "c4a1", "c3-m2", "c3a2", "eeg", "c3", "c4", "f3", "f4", "o1", "o2", "fpz", "cz", "pz"]),
    ("flow", ["nasal pressure", "flow", "nasal", "pressure", "cannula", "airflow", "pflow"]),
    ("thorax", ["thorax", "thor", "chest", "thoracic", "ribcage", "rib"]),
    ("abdomen", ["abdomen", "abd", "abdo", "abdominal"]),
    ("snore", ["snore", "audio", "mic", "sound"]),
]


def _match(label: str, pats) -> bool:
    low = label.lower()
    toks = set(re.findall(r"[a-z0-9]+", low))
    for p in pats:
        if p in toks or (len(p) >= 4 and p in low):
            return True
    return False


def auto_map(labels) -> dict:
    """返回 {role: channel_label}。按关键词优先级匹配（先精确名称，后泛化关键词）。"""
    mapping, used = {}, set()
    labels = [l for l in labels if l.lower() != "edf annotations"]
    for role, pats in PATTERNS:
        for p in pats:
            hit = next((lab for lab in labels if lab not in used and _match(lab, [p])), None)
            if hit:
                mapping[role] = hit
                used.add(hit)
                break
    return mapping
