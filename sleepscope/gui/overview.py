"""整夜总览：睡眠图 + 事件栅格 + SpO2/心率趋势，点击跳转，显示当前窗口位置。"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui

from ..model import EPOCH, event_color
from .waveform import TimeAxis

STAGE_Y = {0: 4, 4: 3, 1: 2, 2: 1, 3: 0}
STAGE_COL = {0: (230, 160, 40), 4: (210, 50, 50), 1: (120, 180, 230), 2: (60, 120, 200), 3: (20, 50, 130)}
ROWS = ["Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Hypopnea", "Desaturation", "Arousal", "PLM"]
ROW_LAB = ["OA", "CA", "MA", "H", "Desat", "Ar", "PLM"]


class OverviewView(pg.GraphicsLayoutWidget):
    jumpTo = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setBackground("w")
        self.rec = None
        self.result = None
        self.plots = []
        self.cursor = []
        self.scene().sigMouseClicked.connect(self._click)

    def set_data(self, rec, result):
        self.rec, self.result = rec, result
        self.clear()
        self.plots, self.cursor = [], []
        dur = rec.duration
        specs = [("Stage", 1.4), ("Event", 1.2)]
        if result is not None and "SpO2" in result.trends:
            specs.append(("SpO2", 1.0))
        if result is not None and "心率" in result.trends:
            specs.append(("HR", 0.8))
        for i, (name, _) in enumerate(specs):
            ax = TimeAxis(rec.start_time) if i == len(specs) - 1 else None
            p = self.addPlot(row=i, col=0, axisItems={"bottom": ax} if ax else None)
            p.setMenuEnabled(False)
            p.hideButtons()
            p.setMouseEnabled(x=False, y=False)
            la = p.getAxis("left")
            la.setWidth(42)
            la.setStyle(tickFont=QtGui.QFont("Arial", 7), tickTextOffset=2)
            p.setLabel("left", name, **{"font-size": "8pt"})
            if i < len(specs) - 1:
                p.getAxis("bottom").setStyle(showValues=False)
            if self.plots:
                p.setXLink(self.plots[0][1])
            p.setXRange(0, dur, padding=0)
            self.plots.append((name, p))
            c = pg.LinearRegionItem((0, 30), movable=False, brush=(255, 220, 0, 90))
            p.addItem(c)
            self.cursor.append(c)
        self.ci.layout.setSpacing(0)
        self.redraw()

    def redraw(self):
        if self.rec is None:
            return
        self._shade_excluded()
        r = self.result
        for name, p in self.plots:
            for it in list(p.items):
                if isinstance(it, (pg.PlotDataItem, pg.BarGraphItem)):
                    p.removeItem(it)
            if name == "Stage" and r is not None and r.hypnogram is not None:
                hyp = r.hypnogram
                x = np.arange(len(hyp) + 1) * EPOCH
                y = np.array([STAGE_Y.get(int(s), np.nan) for s in hyp] + [np.nan])
                p.plot(x, y, stepMode=False, pen=pg.mkPen((30, 50, 100), width=1),
                       connect="finite")
                for s, col in STAGE_COL.items():
                    idx = np.where(hyp == s)[0]
                    if len(idx):
                        p.addItem(pg.BarGraphItem(x0=idx * EPOCH, width=EPOCH, y0=STAGE_Y[s] - 0.35,
                                                  height=0.7, brush=col, pen=None))
                p.getAxis("left").setTicks([[(0, "N3"), (1, "N2"), (2, "N1"), (3, "R"), (4, "W")]])
                p.setYRange(-0.5, 4.5, padding=0)
            elif name == "Event" and r is not None:
                for j, t in enumerate(ROWS):
                    ev = [e for e in r.events if e.type == t]
                    if ev:
                        p.addItem(pg.BarGraphItem(x0=[e.start for e in ev], width=[max(e.duration, 20) for e in ev],
                                                  y0=j - 0.4, height=0.8, brush=event_color(t), pen=None))
                p.getAxis("left").setTicks([[(j, l) for j, l in enumerate(ROW_LAB)]])
                p.setYRange(-0.6, len(ROWS) - 0.4, padding=0)
            elif name in ("SpO2", "HR") and r is not None:
                t, v = r.trends["SpO2" if name == "SpO2" else "心率"]
                p.plot(t, v, connect="finite", pen=pg.mkPen((30, 110, 190) if name == "SpO2" else (190, 30, 90), width=1))
                if name == "SpO2":
                    finite = v[np.isfinite(v)]
                    lo = max(60, float(finite.min()) - 2) if finite.size else 60
                    p.setYRange(lo, 100.5, padding=0)

    def _shade_excluded(self):
        for it, p in getattr(self, "_excl", []):
            p.removeItem(it)
        self._excl = []
        if self.result is None or self.rec is None:
            return
        from ..analysis.pipeline import valid_masks
        from ..utils import runs
        g, _ = valid_masks(self.result.events, self.rec.duration)
        for a, b in runs(~g):
            for _, p in self.plots:
                r = pg.LinearRegionItem((a, b), movable=False, brush=pg.mkBrush(110, 110, 110, 60), pen=pg.mkPen(None))
                r.setZValue(-20)
                p.addItem(r)
                self._excl.append((r, p))

    def set_cursor(self, t0, win):
        for c in self.cursor:
            c.setRegion((t0, t0 + max(win, 30)))

    def _click(self, ev):
        for _, p in self.plots:
            if p.sceneBoundingRect().contains(ev.scenePos()):
                self.jumpTo.emit(p.vb.mapSceneToView(ev.scenePos()).x())
                return
