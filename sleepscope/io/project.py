"""判读结果的保存/加载（JSON）与事件 CSV 导出。"""
from __future__ import annotations

import csv
import json

import numpy as np

from ..model import EVENT_CN, AnalysisResult, Event
from ..utils import fmt_hms


def save_scoring(path, result: AnalysisResult, edf_path=""):
    data = {
        "format": "sleepscope-scoring-1",
        "edf": edf_path,
        "mapping": result.mapping,
        "hypnogram": None if result.hypnogram is None else [int(v) for v in result.hypnogram],
        "hyp_is_auto": result.hyp_is_auto,
        "events": [e.to_dict() for e in result.events],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def load_scoring(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    hyp = None if d.get("hypnogram") is None else np.asarray(d["hypnogram"], int)
    return AnalysisResult(hyp, None, [Event.from_dict(e) for e in d.get("events", [])],
                          {}, {}, d.get("mapping", {}), d.get("hyp_is_auto", False))


def export_events_csv(path, events):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["类型", "Type", "开始(s)", "开始", "持续(s)", "通道", "详情"])
        for e in sorted(events, key=lambda e: e.start):
            w.writerow([EVENT_CN.get(e.type, e.type), e.type, f"{e.start:.2f}", fmt_hms(e.start),
                        f"{e.duration:.2f}", e.channel,
                        "; ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}"
                                  for k, v in e.info.items())])
