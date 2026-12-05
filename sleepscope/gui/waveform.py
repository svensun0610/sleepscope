"""
多通道波形浏览器（pyqtgraph）。

浏览     滚轮=翻页  Ctrl+滚轮=改跨度  Shift+滚轮=当前通道增益  底部滚动条拖动
         ←/→ 半页   PgUp/PgDn/空格 整页(对齐 30 s 帧)   Home/End   +/- 跨度
         ↑/↓ 全部通道增益    N / B 下一个 / 上一个事件    Esc 取消选中
标记     左键拖选 → 弹出按通道过滤的事件类型菜单（上次类型置顶）
         点击事件=选中高亮   Delete 删除   拖动事件左右边缘=调整起止   Ctrl+Z 撤销
通道     右键通道空白处：增益 ×2 / ×0.5 / 重置、反相、上移/下移、隐藏、显示全部
光标     贯穿所有通道的红色时间线，状态栏显示时刻与该通道数值
"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ..dsp.filters import display_filter
from ..model import EVENT_CN, EVENT_ROLE, Event, event_abbr, event_color
from ..utils import fmt_hms

MAX_POINTS = 4000  # 每通道最多绘制点数（min/max 降采样）
SCALES = [5, 10, 15, 30, 60, 120, 300, 600]   # "all" = 整夜，由 set_window 处理
LINE_TYPES = ("Lights Off", "Lights On")
_RESP = ["Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Hypopnea", "RERA", "Cheyne-Stokes"]
ROLE_TYPES = {
    "flow": _RESP, "thermistor": _RESP, "thorax": _RESP, "abdomen": _RESP,
    "spo2": ["Desaturation"], "ecg": ["Bradycardia", "Tachycardia", "Atrial Fibrillation", "Asystole"],
    "pulse": ["Bradycardia", "Tachycardia"], "eeg": ["Arousal"], "eog": ["Arousal"],
    "emg_chin": ["Bruxism", "RSWA", "Arousal"], "leg": ["Limb Movement", "PLM"], "snore": ["Snore"],
    "position": ["Body Position Change"], "pleth": ["Autonomic Arousal"], "etco2": ["Hypoventilation"],
}


def _decimate_minmax(t, y, n_out):
    if len(y) <= n_out:
        return t, y
    k = len(y) // (n_out // 2)
    m = len(y) // k
    yy = y[: m * k].reshape(m, k)
    tt = t[: m * k].reshape(m, k)[:, 0]
    out_y = np.empty(m * 2)
    out_y[0::2] = yy.min(axis=1)
    out_y[1::2] = yy.max(axis=1)
    out_t = np.repeat(tt, 2)
    return out_t, out_y


# ------------------------------------------------------------ 数值标注 / 体位显示
NICE_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
POS_LABEL = {0: "↑仰卧", 1: "←左侧", 2: "→右侧", 3: "↓俯卧", 4: "坐/立"}


def nice_interval(win, width_px, px_per_label=70):
    """按屏幕宽度决定标注间隔：每个标注约占 70 px，窗口越长间隔越大。"""
    n_max = max(1, int(width_px / px_per_label))
    need = win / n_max
    return next((st for st in NICE_STEPS if st >= need), NICE_STEPS[-1])


def pos_codes(x, is_angle):
    """体位：编码 0 仰卧 1 左 2 右 3 俯卧 4 直立；角度信号(°)按 ±45°/135° 分区换算。"""
    x = np.asarray(x, float)
    if not is_angle:
        return np.clip(np.round(x), 0, 4)
    a = ((x + 180) % 360) - 180
    c = np.zeros(len(a))
    c[(a >= 45) & (a < 135)] = 1
    c[(a <= -45) & (a > -135)] = 2
    c[np.abs(a) >= 135] = 3
    c[~np.isfinite(x)] = np.nan
    return c


def _copy_ev(e):
    return Event(e.type, e.start, e.duration, e.channel, dict(e.info))


class TimeAxis(pg.AxisItem):
    def __init__(self, start_time=None, **kw):
        super().__init__(orientation="bottom", **kw)
        self.start_time = start_time

    def tickStrings(self, values, scale, spacing):
        out = []
        for v in values:
            if self.start_time is not None:
                sec = self.start_time.hour * 3600 + self.start_time.minute * 60 + self.start_time.second + v
                out.append(fmt_hms(sec % 86400))
            else:
                out.append(fmt_hms(v))
        return out


class WaveformView(QtWidgets.QWidget):
    windowChanged = QtCore.Signal(float, float)
    eventSelected = QtCore.Signal(object)
    eventsEdited = QtCore.Signal()
    scaleChanged = QtCore.Signal(float)
    cursorMoved = QtCore.Signal(str)
    showAllChannels = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rec = None
        self.result = None
        self.channels = []          # [(name, role)]
        self.gains = {}
        self.inverted = set()
        self.t0 = 0.0
        self.win = 30.0
        self.filter_on = True
        self.mains = 50.0
        self.new_event_type = "Obstructive Apnea"
        self.selected = None
        self.nav_filter = ""
        self._undo = []
        self._drag = None
        self._cache = {}
        self._pos_angle = {}
        self._items = []

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground("w")
        # 通道多时可上下滚动：波形区放进滚动区域（只开垂直滚动条）
        self.vscroll = QtWidgets.QScrollArea()
        self.vscroll.setWidgetResizable(True)
        self.vscroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.vscroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.vscroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.vscroll.setWidget(self.glw)
        lay.addWidget(self.vscroll)
        # 通道高度模式：auto=尽量铺满、每通道不低于 MIN_ROW，放不下就出滚动条；fit=全部挤进一屏；数字=固定像素
        self.row_mode = "auto"
        # 页码角标：叠加在波形右上角
        self.page_badge = QtWidgets.QLabel(self)
        from ._font import cjk_font
        self.page_badge.setStyleSheet(
            "QLabel{background:transparent;color:rgba(31,59,115,200);"
            f"padding:2px 8px;font:bold 10pt '{cjk_font()}';}}")
        self.page_badge.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.page_badge.raise_()
        self.scroll = QtWidgets.QScrollBar(QtCore.Qt.Horizontal)
        self.scroll.valueChanged.connect(lambda v: self.set_window(float(v)))
        lay.addWidget(self.scroll)
        self.plots = []
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.glw.installEventFilter(self)
        self.glw.scene().sigMouseClicked.connect(self._on_click)
        self.glw.scene().sigMouseMoved.connect(self._on_move)

    # ------------------------------------------------------------ 数据
    def set_recording(self, rec, channels):
        self.rec = rec
        self.channels = list(channels)
        self._cache.clear()
        self._pos_angle = {}
        self.gains = {n: 1.0 for n, _ in channels}
        self.inverted = set()
        self.selected = None
        self._undo.clear()
        self._build()
        self.set_window(0, self.win)

    def set_result(self, result):
        if result is not self.result:
            self.selected = None
            self._undo.clear()
        self.result = result
        self.refresh()

    def _filtered(self, name, role):
        key = (name, self.filter_on)
        if key not in self._cache:
            s = self.rec.signals[name]
            y = np.asarray(s.data, float)
            if self.filter_on:
                try:
                    y = display_filter(y, s.fs, role, self.mains)
                except Exception:
                    pass
            self._cache[key] = y
        return self._cache[key]

    # ------------------------------------------------------------ 布局
    def _label(self, name):
        g = self.gains.get(name, 1.0)
        short = name if len(name) <= 14 else name[:13] + "…"
        s = short + (f" ×{g:g}" if abs(g - 1) > 1e-6 else "") + (" ⇅" if name in self.inverted else "")
        return s

    def _label_width(self):
        """左侧通道名宽度随最长名称自适应（竖排文字，宽度只取决于字号，这里控制在 26–40 px）。"""
        return 30

    def _set_title(self, p):
        """通道名：横排、半透明底，放在每个通道左上角，字号随通道数自适应。"""
        from ._font import cjk_font
        fsz = getattr(self, "_fsz", "8pt")
        p._title.setHtml(f'<span style="font-family:{cjk_font()};font-size:{fsz};font-weight:600;'
                         f'color:#1f3b73;background-color:rgba(255,255,255,170);">&nbsp;{self._label(p._name)}&nbsp;</span>')

    def _build(self):
        self.glw.clear()
        self.plots = []
        axis = None
        n = max(1, len(self.channels))
        fsz = "9pt" if n <= 8 else "8pt" if n <= 14 else "7pt"
        self._fsz = fsz
        for i, (name, role) in enumerate(self.channels):
            ax = TimeAxis(self.rec.start_time) if i == len(self.channels) - 1 else None
            p = self.glw.addPlot(row=i, col=0, axisItems={"bottom": ax} if ax else None)
            p.setMenuEnabled(False)
            p.hideButtons()
            p.setMouseEnabled(x=False, y=False)
            p.showGrid(x=True, y=False, alpha=0.25)
            la = p.getAxis("left")
            la.setStyle(showValues=False, tickLength=0)   # 去掉纵轴刻度数字，只留通道名
            la.setPen(pg.mkPen(200, 200, 200))
            la.setTextPen(pg.mkPen(30, 40, 70))
            la.setWidth(4)
            title = pg.TextItem(anchor=(0, 0))
            title.setParentItem(p.vb)
            title.setPos(3, 1)
            title.setZValue(50)
            p._title = title
            if i < len(self.channels) - 1:
                p.getAxis("bottom").setStyle(showValues=False)
            if axis is not None:
                p.setXLink(axis)
            else:
                axis = p
            curve = p.plot(pen=pg.mkPen((20, 40, 90), width=1))
            p._curve = curve
            p._name, p._role = name, role
            region = pg.LinearRegionItem(brush=(255, 200, 0, 60), movable=False)
            region.hide()
            p.addItem(region)
            p._region = region
            cross = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen((220, 30, 30, 160), width=1))
            cross.hide()
            p.addItem(cross, ignoreBounds=True)
            p._cross = cross
            self._set_title(p)
            p.vb.mouseDragEvent = self._make_drag(p)
            p.vb.wheelEvent = self._make_wheel(p)
            p.setMinimumHeight(8)
            self.plots.append(p)
        self.glw.ci.layout.setSpacing(0)
        self._apply_heights()

    def _plot_at(self, scene_pos):
        for p in self.plots:
            if p.sceneBoundingRect().contains(scene_pos):
                return p
        return None

    # ------------------------------------------------------------ 撤销
    def push_undo(self):
        if self.result is None:
            return
        self._undo.append([_copy_ev(e) for e in self.result.events])
        del self._undo[:-50]

    def undo(self):
        if self.result is None or not self._undo:
            return
        self.result.events[:] = self._undo.pop()
        self.selected = None
        self.eventsEdited.emit()
        self.refresh()

    # ------------------------------------------------------------ 拖拽：选区 / 边缘调整
    def _ev_on_plot(self, plot):
        if self.result is None:
            return []
        return [e for e in self.result.events if self._ev_role(e) == plot._role or
                (e.type in LINE_TYPES) or (e.type == "Artifact" and not e.channel)]

    def _edge_hit(self, plot, x):
        w = max(1.0, plot.vb.width())
        tol = 6.0 * self.win / w
        best = None
        for e in self._ev_on_plot(plot):
            if e.end < self.t0 or e.start > self.t0 + self.win:
                continue
            if e.type in LINE_TYPES:
                if abs(x - e.start) < tol:
                    return e, "m"
                continue
            for side, pos in (("l", e.start), ("r", e.end)):
                d = abs(x - pos)
                if d < tol and (best is None or d < best[2]):
                    best = (e, side, d)
        return (best[0], best[1]) if best else None

    def _make_drag(self, plot):
        def drag(ev, axis=None):
            if ev.button() != QtCore.Qt.LeftButton:
                ev.ignore()
                return
            ev.accept()
            x0 = plot.vb.mapSceneToView(ev.buttonDownScenePos()).x()
            x1 = plot.vb.mapSceneToView(ev.scenePos()).x()
            if ev.isStart():
                self._drag = None
                hit = self._edge_hit(plot, x0) if self.result is not None else None
                if hit:
                    self.push_undo()
                    self._drag = hit
            if self._drag:
                e, side = self._drag
                x1 = max(0.0, x1)
                if side == "m":
                    e.start = x1
                elif side == "l":
                    end = e.end
                    new = min(x1, end - 0.5)
                    e.start, e.duration = new, end - new
                else:
                    e.duration = max(0.5, x1 - e.start)
                e.info["edited"] = True
                self.selected = e
                self.refresh()
                if ev.isFinish():
                    self._drag = None
                    self.result.events.sort(key=lambda q: q.start)
                    self.eventsEdited.emit()
                return
            a, b = sorted((x0, x1))
            plot._region.setRegion((a, b))
            plot._region.show()
            if ev.isFinish():
                plot._region.hide()
                if b - a >= 0.5 and self.result is not None:
                    self._mark_menu(a, b, plot._role)
        return drag

    def _mark_menu(self, a, b, role):
        menu = QtWidgets.QMenu(self)
        menu.addAction(f"标记 {fmt_hms(a)}  时长 {b - a:.1f} s").setEnabled(False)
        acts = {}
        last = self.new_event_type
        if last in EVENT_CN:
            acts[menu.addAction(f"★ {EVENT_CN[last]}（上次）")] = last
            menu.addSeparator()
        for t in ROLE_TYPES.get(role, []):
            if t != last and t in EVENT_CN:
                acts[menu.addAction(EVENT_CN[t])] = t
        menu.addSeparator()
        acts[menu.addAction("Art  伪迹（本通道，不参与分析）")] = "Artifact"
        acts[menu.addAction("Art  伪迹（全部通道，不参与分析）")] = "Artifact*"
        acts[menu.addAction("L-Off  关灯（选区起点）")] = "Lights Off"
        acts[menu.addAction("L-On  开灯（选区起点）")] = "Lights On"
        sub = menu.addMenu("其他类型")
        for t, cn in EVENT_CN.items():
            acts[sub.addAction(cn)] = t
        a_sel = menu.exec(QtGui.QCursor.pos())
        if a_sel not in acts:
            return
        t = acts[a_sel]
        ch = role
        if t == "Artifact*":
            t, ch = "Artifact", ""
        if t in LINE_TYPES:
            b = a + 1.0
        self.new_event_type = t
        self.push_undo()
        e = Event(t, float(a), float(b - a), ch, {"manual": True})
        self.result.events.append(e)
        self.result.events.sort(key=lambda q: q.start)
        self.selected = e
        self.eventsEdited.emit()
        self.refresh()

    def mark_at_center(self, etype):
        if self.result is None:
            return
        self.push_undo()
        e = Event(etype, self.t0 + self.win / 2, 1.0, "eeg", {"manual": True})
        self.result.events.append(e)
        self.result.events.sort(key=lambda q: q.start)
        self.eventsEdited.emit()
        self.refresh()

    # ------------------------------------------------------------ 点击 / 右键
    def _on_click(self, ev):
        p = self._plot_at(ev.scenePos())
        if p is None:
            return
        self.setFocus()
        x = p.vb.mapSceneToView(ev.scenePos()).x()
        hit = None
        if self.result is not None:
            hits = [e for e in self._ev_on_plot(p) if e.start <= x <= max(e.end, e.start + 0.02 * self.win)]
            hit = min(hits, key=lambda e: e.duration) if hits else None
        if ev.button() == QtCore.Qt.RightButton:
            if hit:
                self.selected = hit
                self.refresh()
                self._event_menu(hit, ev.screenPos())
            else:
                self._channel_menu(p, ev.screenPos())
            return
        if ev.double() and hit is None:
            # 双击空白：以该点为中心切换到 30 s 判读页
            self.set_window(x - 15, 30)
            self.scaleChanged.emit(30)
            return
        self.selected = hit
        if hit:
            self.eventSelected.emit(hit)
        self.refresh()

    def _event_menu(self, e, screen_pos):
        menu = QtWidgets.QMenu(self)
        menu.addAction(f"{EVENT_CN.get(e.type, e.type)}  {fmt_hms(e.start)}  {e.duration:.1f}s").setEnabled(False)
        act_del = menu.addAction("删除事件 (Delete)")
        change = menu.addMenu("更改类型")
        acts = {}
        for t in ROLE_TYPES.get(self._ev_role(e), []):
            acts[change.addAction(EVENT_CN.get(t, t))] = t
        change.addSeparator()
        for t, cn in EVENT_CN.items():
            acts[change.addAction(cn)] = t
        a = menu.exec(QtCore.QPoint(int(screen_pos.x()), int(screen_pos.y())))
        if a is None:
            return
        self.push_undo()
        if a is act_del:
            self.result.events.remove(e)
            self.selected = None
        elif a in acts:
            e.type = acts[a]
            e.info["edited"] = True
        else:
            self._undo.pop()
            return
        self.eventsEdited.emit()
        self.refresh()

    def _channel_menu(self, p, screen_pos):
        name = p._name
        menu = QtWidgets.QMenu(self)
        menu.addAction(name).setEnabled(False)
        a2 = menu.addAction("增益 ×2")
        a05 = menu.addAction("增益 ×0.5")
        ar = menu.addAction("重置增益")
        ainv = menu.addAction("反相显示")
        ainv.setCheckable(True)
        ainv.setChecked(name in self.inverted)
        menu.addSeparator()
        aup = menu.addAction("上移")
        adn = menu.addAction("下移")
        ahide = menu.addAction("隐藏此通道")
        aall = menu.addAction("显示全部通道")
        a = menu.exec(QtCore.QPoint(int(screen_pos.x()), int(screen_pos.y())))
        idx = next((i for i, (n, _) in enumerate(self.channels) if n == name), None)
        if a is a2:
            self.gains[name] = self.gains.get(name, 1) * 2
        elif a is a05:
            self.gains[name] = self.gains.get(name, 1) / 2
        elif a is ar:
            self.gains[name] = 1.0
        elif a is ainv:
            self.inverted ^= {name}
        elif a in (aup, adn) and idx is not None:
            j = idx - 1 if a is aup else idx + 1
            if 0 <= j < len(self.channels):
                self.channels[idx], self.channels[j] = self.channels[j], self.channels[idx]
                self._build()
        elif a is ahide and idx is not None and len(self.channels) > 1:
            self.channels.pop(idx)
            self._build()
        elif a is aall:
            self.showAllChannels.emit()
            return
        else:
            return
        for q in self.plots:
            self._set_title(q)
        self.refresh()

    # ------------------------------------------------------------ 光标
    def _on_move(self, pos):
        p = self._plot_at(pos)
        if p is None:
            for q in self.plots:
                q._cross.hide()
            return
        x = p.vb.mapSceneToView(pos).x()
        for q in self.plots:
            q._cross.setPos(x)
            q._cross.show()
        if self._drag is None and self.result is not None:
            hit = self._edge_hit(p, x)
            self.glw.setCursor(QtCore.Qt.SizeHorCursor if hit else QtCore.Qt.ArrowCursor)
        if self.rec is None:
            return
        s = self.rec.signals[p._name]
        y = self._filtered(p._name, p._role)
        i = int(x * s.fs)
        val = f"{y[i]:.2f} {s.unit}" if 0 <= i < len(y) else ""
        st = self.rec.start_time
        clock = fmt_hms(((st.hour * 3600 + st.minute * 60 + st.second) if st else 0) + x)
        self.cursorMoved.emit(f"{clock}  (+{fmt_hms(x)})  帧 {int(x // 30) + 1}  {p._name}: {val}")

    def _make_wheel(self, plot):
        def wheel(ev, axis=None):
            d = ev.delta() if hasattr(ev, "delta") else ev.angleDelta().y()
            mods = ev.modifiers()
            ev.accept()
            if mods & QtCore.Qt.ControlModifier:
                self.zoom(-1 if d > 0 else 1)
            elif mods & QtCore.Qt.ShiftModifier:
                self.gains[plot._name] = self.gains.get(plot._name, 1) * (1.25 if d > 0 else 0.8)
                self._set_title(plot)
                self.refresh()
            else:
                self.page(-1 if d > 0 else 1)
        return wheel

    # ------------------------------------------------------------ 导航
    def set_window(self, t0, win=None):
        if self.rec is None:
            return
        if win is not None:
            self.win = float(self.rec.duration if win in ("all", 0, None) or win >= self.rec.duration else win)
        self.t0 = float(np.clip(t0, 0, max(0, self.rec.duration - self.win)))
        # 页码：页从 1 开始，按当前跨度对齐
        self.n_pages = max(1, int(np.ceil(self.rec.duration / self.win - 1e-9)))
        self.page_no = min(self.n_pages, int(self.t0 // self.win + 1e-9) + 1)
        self.scroll.blockSignals(True)
        self.scroll.setRange(0, int(max(0, self.rec.duration - self.win)))
        self.scroll.setPageStep(int(self.win))
        self.scroll.setSingleStep(max(1, int(self.win / 2)))
        self.scroll.setValue(int(self.t0))
        self.scroll.blockSignals(False)
        span = (f"{int(self.win)} 秒" if self.win < 60 else f"{self.win / 60:g} 分") \
            if self.win < self.rec.duration else "全部"
        self.page_badge.setText(f"第 {self.page_no} / {self.n_pages} 页 · {span}/页")
        self.page_badge.adjustSize()
        self._place_badge()
        self.refresh()
        self.windowChanged.emit(self.t0, self.win)

    MIN_ROW = 36        # auto 模式下每通道最小像素高度
    AXIS_H = 32         # 底部时间轴高度

    def _apply_heights(self):
        n = len(self.plots)
        vp = max(100, self.vscroll.viewport().height())
        if n == 0:
            self.glw.setMinimumHeight(0)
            return
        if self.row_mode == "fit":
            need = 0
        elif self.row_mode == "auto":
            need = n * self.MIN_ROW + self.AXIS_H
            need = need if need > vp else 0
        else:
            need = n * int(self.row_mode) + self.AXIS_H
        self.glw.setMinimumHeight(need)

    def set_row_mode(self, mode):
        """mode: 'fit' / 'auto' / 'bigger' / 'smaller'。"""
        n = max(1, len(self.plots))
        vp = max(100, self.vscroll.viewport().height())
        cur = (vp - self.AXIS_H) / n if self.row_mode in ("fit", "auto") else int(self.row_mode)
        if mode in ("bigger", "smaller"):
            h = int(round(cur * (1.25 if mode == "bigger" else 0.8)))
            h = int(np.clip(h, 12, 400))
            self.row_mode = "fit" if h * n + self.AXIS_H <= vp and mode == "smaller" and h < self.MIN_ROW else h
        else:
            self.row_mode = mode
        self._apply_heights()
        self._place_badge()

    def _place_badge(self):
        if hasattr(self, "page_badge"):
            sb = self.vscroll.verticalScrollBar()
            off = sb.width() if sb.isVisible() else 0
            self.page_badge.move(max(0, self.width() - self.page_badge.width() - 12 - off), 4)
            self.page_badge.raise_()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._apply_heights()
        self._place_badge()

    def goto_page(self, n):
        n = int(np.clip(n, 1, getattr(self, "n_pages", 1)))
        self.set_window((n - 1) * self.win)

    def page(self, n):
        # 翻页始终对齐页边界，保证页码连续
        self.goto_page(int(self.t0 // self.win) + 1 + n)

    def zoom(self, step):
        full = self.rec.duration if self.rec else 1e9
        opts = [s for s in SCALES if s < full] + [full]
        cur = min(range(len(opts)), key=lambda i: abs(opts[i] - self.win))
        j = int(np.clip(cur + step, 0, len(opts) - 1))
        center = self.t0 + self.win / 2
        w = opts[j]
        self.set_window((center // w) * w if w < full else 0, w)   # 跳到包含中心的那一页
        self.scaleChanged.emit(w)

    def jump_event(self, direction):
        if self.result is None:
            return
        evs = [e for e in self.result.events if (not self.nav_filter or e.type == self.nav_filter)
               and e.type not in ("Body Position Change",)]
        ref = self.selected.start if self.selected else self.t0 + (self.win if direction > 0 else 0)
        if direction > 0:
            cand = [e for e in evs if e.start > ref + 1e-6]
            e = cand[0] if cand else None
        else:
            cand = [e for e in evs if e.start < ref - 1e-6]
            e = cand[-1] if cand else None
        if e:
            self.select_event(e)

    def select_event(self, e):
        self.selected = e
        self.set_window(e.start - self.win / 3)
        self.eventSelected.emit(e)

    def refresh(self):
        if self.rec is None or not self.plots:
            return
        t0, t1 = self.t0, self.t0 + self.win
        if self.win <= 30:
            for p in self.plots:   # 短跨度：每秒细网格
                p.getAxis("bottom").setTickSpacing(5 if self.win > 10 else 1, 1)
        else:
            for p in self.plots:
                p.getAxis("bottom").setTickSpacing()
        for it, p in self._items:
            p.removeItem(it)
        self._items = []
        for p in self.plots:
            s = self.rec.signals[p._name]
            y = self._filtered(p._name, p._role)
            i0, i1 = max(0, int(t0 * s.fs)), min(len(y), int(t1 * s.fs) + 1)
            seg = y[i0:i1]
            if p._role == "position":
                if p._name not in self._pos_angle:
                    self._pos_angle[p._name] = bool(np.nanmax(np.abs(y)) > 5) if len(y) else False
                seg = pos_codes(seg, self._pos_angle[p._name])
            if p._name in self.inverted:
                seg = -seg
            t = np.arange(i0, i1) / s.fs
            tt, yy = _decimate_minmax(t, seg, MAX_POINTS)
            p._curve.setData(tt, yy)
            p.setXRange(t0, t1, padding=0)
            if len(seg):
                if p._role in ("spo2",):
                    lo, hi = min(80, np.nanmin(seg) - 1), 102.5
                elif p._role in ("position",):
                    lo, hi = -0.5, 4.5
                elif p._role in ("pulse",):
                    lo, hi = np.nanmin(seg) - 5, np.nanmax(seg) + 5
                else:
                    c = np.nanmedian(seg)
                    r = np.nanpercentile(np.abs(seg - c), 99.5) * 1.2 + 1e-9
                    r /= self.gains.get(p._name, 1.0)
                    lo, hi = c - r, c + r
                p.setYRange(lo, hi, padding=0)
                if p._role in ("spo2", "pulse"):
                    self._value_labels(p, t, seg, t0, t1)
                elif p._role == "position":
                    self._position_labels(p, t, seg, t0, t1)
        # 30 s 帧分隔线（跨度 >30 s 且 ≤10 min 时显示，整夜模式不画以免过密）
        if 30 < self.win <= 600:
            for k in range(int(t0 // 30) + 1, int(t1 // 30) + 1):
                for p in self.plots:
                    ln = pg.InfiniteLine(k * 30, pen=pg.mkPen((180, 180, 180), style=QtCore.Qt.DashLine))
                    p.addItem(ln)
                    self._items.append((ln, p))
        # 分析范围外（关灯前 / 开灯后）灰色遮罩
        if self.result is not None:
            from ..analysis.pipeline import analysis_period
            a0, a1 = analysis_period(self.result.events, self.rec.duration)
            for x0, x1 in ((0.0, a0), (a1, self.rec.duration)):
                if x1 > x0 and x1 > t0 and x0 < t1:
                    for p in self.plots:
                        r = pg.LinearRegionItem((max(x0, t0), min(x1, t1)), movable=False,
                                                brush=pg.mkBrush(110, 110, 110, 45), pen=pg.mkPen(None))
                        r.setZValue(-20)
                        p.addItem(r)
                        self._items.append((r, p))
        # 事件叠加
        if self.result is not None:
            role_plots = {}
            for p in self.plots:
                role_plots.setdefault(p._role, []).append(p)
            for e in self.result.events:
                if e.end < t0 or e.start > t1:
                    continue
                c = event_color(e.type)
                sel = e is self.selected
                if e.type in LINE_TYPES:
                    for p in self.plots:
                        ln = pg.InfiniteLine(e.start, pen=pg.mkPen(*c, width=3 if sel else 2))
                        p.addItem(ln)
                        self._items.append((ln, p))
                    lab = pg.TextItem(event_abbr(e.type), color=c, anchor=(0, 0))
                    lab.setPos(e.start, self.plots[0].vb.viewRange()[1][1])
                    self.plots[0].addItem(lab)
                    self._items.append((lab, self.plots[0]))
                    continue
                targets = role_plots.get(self._ev_role(e)) or (role_plots.get("flow", []) if e.type == "RERA" else [])
                if e.type == "Artifact" and not e.channel:
                    targets = self.plots
                fade = e.info.get("excluded", False)
                for p in targets:
                    r = pg.LinearRegionItem((e.start, e.end), movable=False,
                                            brush=pg.mkBrush(*c, 20 if fade else (130 if sel else 70)),
                                            pen=pg.mkPen((0, 90, 255) if sel else c, width=3 if sel else 1))
                    r.setZValue(-10)
                    p.addItem(r)
                    self._items.append((r, p))
                    lab = pg.TextItem(event_abbr(e.type), color=c, anchor=(0, 0))
                    lab.setPos(e.start, p.vb.viewRange()[1][1])
                    from ._font import cjk_font
                    lab.setFont(QtGui.QFont(cjk_font(), 7, QtGui.QFont.Bold if sel else QtGui.QFont.Normal))
                    p.addItem(lab)
                    self._items.append((lab, p))

    def _value_labels(self, p, t, seg, t0, t1):
        """血氧/脉率曲线上按间隔标数值（取该段平均），个数随时间刻度和屏幕宽度自适应。"""
        if not len(seg):
            return
        step = nice_interval(t1 - t0, max(100, p.vb.width()))
        k0 = int(np.floor(t0 / step))
        font = QtGui.QFont("Arial", 7, QtGui.QFont.Bold)
        col = (20, 60, 150) if p._role == "spo2" else (170, 40, 90)
        for k in range(k0, int(np.ceil(t1 / step)) + 1):
            a, b = k * step, (k + 1) * step
            m = (t >= a) & (t < b)
            if not m.any():
                continue
            v = np.nanmean(seg[m])
            if not np.isfinite(v):
                continue
            x = min(max((a + b) / 2, t0 + step * 0.3), t1 - step * 0.3)
            lab = pg.TextItem(f"{v:.0f}", color=col, anchor=(0.5, 1.05))
            lab.setFont(font)
            lab.setPos(x, v)
            p.addItem(lab)
            self._items.append((lab, p))

    def _position_labels(self, p, t, seg, t0, t1):
        """体位：在每段体位开始处标 ↑仰卧/←左侧/→右侧/↓俯卧/坐立，过密时自动省略。"""
        if not len(seg):
            return
        p.getAxis("left").setTicks([[(c, POS_LABEL[c][-2:]) for c in range(5)]])
        sec_per_px = (t1 - t0) / max(100, p.vb.width())
        min_gap = 55 * sec_per_px
        c = np.where(np.isfinite(seg), seg, -1).astype(int)
        starts = np.concatenate([[0], np.where(np.diff(c) != 0)[0] + 1])
        last_x = -1e18
        from ._font import cjk_font
        font = QtGui.QFont(cjk_font(), 8, QtGui.QFont.Bold)
        for i in starts:
            code = c[i]
            if code < 0:
                continue
            x = max(t[i], t0)
            if x - last_x < min_gap:
                continue
            lab = pg.TextItem(POS_LABEL.get(code, ""), color=(40, 40, 40), anchor=(0, 0.5))
            lab.setFont(font)
            lab.setPos(x, code)
            p.addItem(lab)
            self._items.append((lab, p))
            last_x = x

    def _ev_role(self, e):
        return EVENT_ROLE.get(e.type) or e.channel

    # ------------------------------------------------------------ 键盘
    def eventFilter(self, obj, ev):
        if obj is self.glw and ev.type() == QtCore.QEvent.KeyPress:
            self.keyPressEvent(ev)
            return ev.isAccepted()
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        k = ev.key()
        ctrl = bool(ev.modifiers() & QtCore.Qt.ControlModifier)
        ev.accept()
        if k == QtCore.Qt.Key_Z and ctrl:
            self.undo()
        elif k == QtCore.Qt.Key_Left:
            self.set_window(self.t0 - self.win / 2)
        elif k == QtCore.Qt.Key_Right:
            self.set_window(self.t0 + self.win / 2)
        elif k in (QtCore.Qt.Key_PageDown, QtCore.Qt.Key_Space):
            self.page(1)
        elif k == QtCore.Qt.Key_PageUp:
            self.page(-1)
        elif k == QtCore.Qt.Key_G and ctrl:
            n, ok = QtWidgets.QInputDialog.getInt(self, "跳转页", f"页码 (1–{self.n_pages})：", self.page_no, 1, self.n_pages)
            if ok:
                self.goto_page(n)
        elif k == QtCore.Qt.Key_Home:
            self.set_window(0)
        elif k == QtCore.Qt.Key_End and self.rec is not None:
            self.set_window(self.rec.duration)
        elif k in (QtCore.Qt.Key_Plus, QtCore.Qt.Key_Equal):
            self.zoom(-1)
        elif k == QtCore.Qt.Key_Minus:
            self.zoom(1)
        elif k == QtCore.Qt.Key_N:
            self.jump_event(1)
        elif k == QtCore.Qt.Key_B:
            self.jump_event(-1)
        elif k == QtCore.Qt.Key_Escape:
            self.selected = None
            self.refresh()
        elif k in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace) and self.selected is not None and self.result:
            self.push_undo()
            if self.selected in self.result.events:
                self.result.events.remove(self.selected)
            self.selected = None
            self.eventsEdited.emit()
            self.refresh()
        elif k == QtCore.Qt.Key_Up and self.plots:
            for n in self.gains:
                self.gains[n] *= 1.5
            self.refresh()
        elif k == QtCore.Qt.Key_Down and self.plots:
            for n in self.gains:
                self.gains[n] /= 1.5
            self.refresh()
        else:
            ev.ignore()
            super().keyPressEvent(ev)
