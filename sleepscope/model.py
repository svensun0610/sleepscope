"""核心数据模型：信号、事件、记录、分析结果。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import numpy as np

EPOCH = 30.0  # AASM 判读帧长 (s)

# 体位名称（按编码 0..4 顺序，算法包/框架共用，纯标签数据非算法逻辑）
POSITIONS = ["仰卧", "左侧", "右侧", "俯卧", "直立"]

# 睡眠分期编码
W, N1, N2, N3, REM, UNSCORED = 0, 1, 2, 3, 4, -1
STAGE_NAMES = {0: "W", 1: "N1", 2: "N2", 3: "N3", 4: "R", -1: "?"}
STAGE_CN = {0: "清醒", 1: "N1", 2: "N2", 3: "N3", 4: "REM", -1: "未判读"}
STAGE_EN = {0: "Wake", 1: "N1", 2: "N2", 3: "N3", 4: "REM", -1: "Unscored"}

APNEA_TYPES = ("Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Apnea")
RESP_TYPES = APNEA_TYPES + ("Hypopnea",)

# 事件类型 -> 显示在哪个通道角色上
EVENT_ROLE = {
    "Obstructive Apnea": "flow", "Central Apnea": "flow", "Mixed Apnea": "flow",
    "Apnea": "flow", "Hypopnea": "flow", "Desaturation": "spo2",
    "Arousal": "eeg", "Limb Movement": "leg", "PLM": "leg", "Snore": "snore",
    "Bradycardia": "ecg", "Tachycardia": "ecg",
    "RERA": "flow", "Cheyne-Stokes": "flow", "Periodic Breathing": "flow",
    "Hypoventilation": "etco2", "Autonomic Arousal": "pleth",
    "Bruxism": "emg_chin", "RSWA": "emg_chin", "Lights Off": "eeg", "Lights On": "eeg",
    "Body Position Change": "position", "Atrial Fibrillation": "ecg",
    "Asystole": "ecg", "Custom": "", "Artifact": "",
}
EVENT_COLORS = {
    "Obstructive Apnea": (220, 50, 50), "Central Apnea": (60, 90, 220),
    "Mixed Apnea": (160, 60, 200), "Apnea": (200, 80, 80),
    "Hypopnea": (240, 160, 40), "Desaturation": (40, 170, 200),
    "Arousal": (110, 190, 50), "Limb Movement": (150, 110, 60), "PLM": (110, 70, 30),
    "Snore": (130, 130, 130), "Bradycardia": (240, 100, 160), "Tachycardia": (250, 60, 120),
    "Manual": (100, 100, 100),
    "RERA": (200, 170, 0), "Cheyne-Stokes": (0, 130, 130), "Periodic Breathing": (0, 160, 120),
    "Hypoventilation": (120, 0, 160), "Autonomic Arousal": (150, 210, 90),
    "Bruxism": (190, 120, 0), "RSWA": (230, 0, 230), "Lights Off": (0, 0, 0), "Lights On": (0, 0, 0),
    "Body Position Change": (90, 90, 90), "Atrial Fibrillation": (255, 0, 80),
    "Asystole": (150, 0, 0), "Custom": (0, 120, 255), "Artifact": (150, 150, 150),
}
EVENT_CN = {
    "Obstructive Apnea": "阻塞性呼吸暂停", "Central Apnea": "中枢性呼吸暂停",
    "Mixed Apnea": "混合性呼吸暂停", "Apnea": "呼吸暂停(未分类)", "Hypopnea": "低通气",
    "Desaturation": "血氧下降", "Arousal": "觉醒", "Limb Movement": "肢体运动",
    "PLM": "周期性肢体运动", "Snore": "鼾声", "Bradycardia": "心动过缓",
    "Tachycardia": "心动过速", "Manual": "手动标记",
    "RERA": "呼吸努力相关觉醒", "Cheyne-Stokes": "潮式呼吸(CSR)", "Periodic Breathing": "周期性呼吸",
    "Hypoventilation": "低通气综合征/通气不足", "Autonomic Arousal": "自主神经觉醒(PTT)",
    "Bruxism": "磨牙(RMMA)", "RSWA": "REM 期肌张力失弛缓", "Lights Off": "关灯", "Lights On": "开灯",
    "Body Position Change": "体位改变", "Atrial Fibrillation": "疑似房颤",
    "Asystole": "心脏停搏(>3s)", "Custom": "自定义事件", "Artifact": "伪迹",
}

EVENT_EN = {
    "Obstructive Apnea": "Obstructive Apnea", "Central Apnea": "Central Apnea",
    "Mixed Apnea": "Mixed Apnea", "Apnea": "Apnea (unclassified)", "Hypopnea": "Hypopnea",
    "Desaturation": "Desaturation", "Arousal": "Arousal", "Limb Movement": "Limb Movement",
    "PLM": "Periodic Limb Movement", "Snore": "Snore", "Bradycardia": "Bradycardia",
    "Tachycardia": "Tachycardia", "Manual": "Manual Marker",
    "RERA": "Respiratory Effort-Related Arousal", "Cheyne-Stokes": "Cheyne-Stokes Respiration",
    "Periodic Breathing": "Periodic Breathing",
    "Hypoventilation": "Hypoventilation Syndrome", "Autonomic Arousal": "Autonomic Arousal (PTT)",
    "Bruxism": "Bruxism (RMMA)", "RSWA": "REM Sleep Without Atonia", "Lights Off": "Lights Off",
    "Lights On": "Lights On",
    "Body Position Change": "Body Position Change", "Atrial Fibrillation": "Suspected AFib",
    "Asystole": "Asystole (>3s)", "Custom": "Custom Event", "Artifact": "Artifact",
}

EVENT_TYPES = list(EVENT_COLORS.keys())


def event_name(event_type: str) -> str:
    """按当前界面语言返回事件类型的显示名称（不改变事件内部存的英文 type 本身）。"""
    from .i18n import get_language
    table = EVENT_EN if get_language() == "en" else EVENT_CN
    return table.get(event_type, event_type)


def stage_name(stage_code: int) -> str:
    from .i18n import get_language
    table = STAGE_EN if get_language() == "en" else STAGE_CN
    return table.get(stage_code, "?")

# 屏幕显示用英文简写（列表/报告仍用中文全称）
EVENT_ABBR = {
    "Obstructive Apnea": "OA", "Central Apnea": "CA", "Mixed Apnea": "MA", "Apnea": "A",
    "Hypopnea": "H", "Desaturation": "Desat", "Arousal": "Ar", "Limb Movement": "LM", "PLM": "PLM",
    "Snore": "Sn", "Bradycardia": "Brady", "Tachycardia": "Tachy", "Manual": "M", "RERA": "RERA",
    "Cheyne-Stokes": "CSR", "Periodic Breathing": "PB", "Hypoventilation": "HypoV",
    "Autonomic Arousal": "AAr", "Bruxism": "Brx", "RSWA": "RSWA", "Lights Off": "L-Off", "Lights On": "L-On",
    "Body Position Change": "Pos", "Atrial Fibrillation": "AF", "Asystole": "Asys", "Custom": "C",
    "Artifact": "Art",
}


def event_abbr(t: str) -> str:
    return EVENT_ABBR.get(t, (t[:4] if t else "?"))


def event_color(t: str):
    return EVENT_COLORS.get(t, (120, 120, 120))


@dataclass
class Signal:
    name: str
    data: np.ndarray
    fs: float
    unit: str = ""

    @property
    def duration(self) -> float:
        return len(self.data) / self.fs

    def times(self) -> np.ndarray:
        return np.arange(len(self.data)) / self.fs

    def segment(self, t0: float, t1: float) -> np.ndarray:
        i0 = max(0, int(t0 * self.fs))
        i1 = min(len(self.data), int(np.ceil(t1 * self.fs)))
        return self.data[i0:i1]


@dataclass
class Event:
    type: str
    start: float
    duration: float
    channel: str = ""
    info: dict = field(default_factory=dict)

    @property
    def end(self) -> float:
        return self.start + self.duration

    def to_dict(self) -> dict:
        return {"type": self.type, "start": float(self.start), "duration": float(self.duration),
                "channel": self.channel,
                "info": {k: (float(v) if isinstance(v, (np.floating, np.integer)) else v)
                         for k, v in self.info.items()}}

    @staticmethod
    def from_dict(d: dict) -> "Event":
        return Event(d["type"], float(d["start"]), float(d["duration"]),
                     d.get("channel", ""), dict(d.get("info", {})))


@dataclass
class Recording:
    signals: dict
    start_time: Optional[datetime] = None
    path: str = ""
    annotations: list = field(default_factory=list)
    patient: str = ""

    @property
    def duration(self) -> float:
        return max((s.duration for s in self.signals.values()), default=0.0)

    @property
    def n_epochs(self) -> int:
        return int(self.duration // EPOCH)


@dataclass
class AnalysisResult:
    hypnogram: Optional[np.ndarray]
    stage_proba: Optional[np.ndarray]
    events: list
    trends: dict          # name -> (t, values), 1 Hz 趋势
    metrics: dict
    mapping: dict
    hyp_is_auto: bool = True
