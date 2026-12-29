"""
多通道波形浏览器（pyqtgraph）。

浏览     滚轮=翻页  Ctrl+滚轮=改跨度  Shift+滚轮=当前通道增益  底部滚动条拖动
         ←/→ 半页   PgUp/PgDn/空格 整页(对齐 30 s 帧)   Home/End   +/- 跨度
         ↑/↓ 全部通道增益    N / B 下一个 / 上一个事件    Esc 取消选中
标记     左键拖选 → 弹出按通道过滤的事件类型菜单（上次类型置顶）
         点击事件=选中高亮   Delete 删除   拖动事件左右边缘=调整起止   Ctrl+Z 撤销
通道     右键通道空白处：增益 ×2 / ×0.5 / 重置、反相、上移/下移、隐藏、显示全部、自动增益、滤波参数…
测量     Ctrl+左键拖拽：量测时值(Δt，周期信号附带换算频率)与幅度(Δy)，不修改事件/不进撤销栈
光标     贯穿所有通道的红色时间线，状态栏显示时刻与该通道数值

架构说明：所有通道画在同一张画布（单一 PlotItem / ViewBox）上，Y轴范围固定为
[0, 通道数]，每个通道占据一个单位高度的"格子"。增益调大时，信号在画布坐标系里
天然可以超出自己的格子、画进邻居的格子——这是几何上的自然结果，不依赖任何
裁剪标志位的开关，也不需要为"溢出到邻居"写专门的补丁逻辑。
"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ..dsp.filters import display_filter, display_filter_custom
from ..i18n import tr
from ..model import EVENT_CN, EVENT_ROLE, Event, event_abbr, event_color
from ..utils import fmt_hms

MAX_POINTS = 4000  # 每通道最多绘制点数（min/max 降采样）
EPOCH = 30         # 30 s 帧，睡眠分期的基本单位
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
POS_LABEL = {0: "↑S", 1: "←L", 2: "→R", 3: "↓P", 4: "•U"}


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


class _Chan:
    """单一共享画布下的一个"虚拟通道"：不是真正的 PlotItem，而是记录这个通道
    在共享画布坐标系里占据的格子范围 [slot_lo, slot_hi]，以及它自己的曲线/标题
    等图元。.vb/.addItem 代理到共享的 ViewBox/PlotItem，让原来大量"plot.vb.xxx()"
    "plot.addItem(...)" 风格的代码几乎不用改。
    """

    def __init__(self, view, name, role, idx, slot_lo, slot_hi):
        self._view = view
        self._name = name
        self._role = role
        self.idx = idx
        self.slot_lo = slot_lo
        self.slot_hi = slot_hi
        self._curve = None
        self._title = None
        self._cur_lo = 0.0
        self._cur_hi = 1.0

    @property
    def vb(self):
        return self._view.shared_plot.vb

    def addItem(self, item, ignoreBounds=False):
        self._view.shared_plot.addItem(item, ignoreBounds=ignoreBounds)


class WaveformView(QtWidgets.QWidget):
    windowChanged = QtCore.Signal(float, float)
    eventSelected = QtCore.Signal(object)
    eventsEdited = QtCore.Signal()
    scaleChanged = QtCore.Signal(float)
    cursorMoved = QtCore.Signal(str)
    showAllChannels = QtCore.Signal()
    ampRefToggled = QtCore.Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rec = None
        self.result = None
        self.channels = []          # [(name, role)]
        self.channel_full_order = []   # 全部通道名称的持久排序(含当前隐藏的)，供通道管理器弹窗复用
        self.gains = {}
        self.inverted = set()
        self.chan_filters = {}      # name -> {"lo": float|None, "hi": float|None, "notch": bool} 覆盖角色默认滤波
        self.t0 = 0.0
        self.win = 30.0
        self.filter_on = True
        self.mains = 50.0
        self.new_event_type = "Obstructive Apnea"
        self.selected = None
        self.nav_filter = ""
        self._undo = []
        self._drag = None
        self._drag_slot = None
        self._cache = {}
        self._pos_angle = {}
        self._items = []
        self._measure = None   # (chan, x0, x1, y0, y1) 物理单位，当前测量区间，Ctrl+左键拖拽产生
        self.amp_ref_uv = 37.5   # 脑电通道 ±参考线数值（µV），常用于快速判断是否达到慢波判读幅度(75µV峰峰值)
        self.show_amp_ref = True   # 是否显示该参考线（仅对 eeg 角色通道生效）
        self.shared_plot = None
        self._cross = None
        self._sel_rect = None
        self._in_layout = False

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground("w")
        # 画布宽度始终贴合视口宽度，避免在底部时间轴滚动条上方再出现第二条水平滚动条；
        # 走纸比例尺仍由 _px_per_sec() 决定，窗口变窄时自动显示对应更少的秒数。
        # 高度在通道数过多时仍按需出现垂直滚动条。
        self.vscroll = QtWidgets.QScrollArea()
        self.vscroll.setWidgetResizable(False)
        self.vscroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.vscroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.vscroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.vscroll.setWidget(self.glw)
        self.vscroll.viewport().installEventFilter(self)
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
        self.page_badge.hide()
        self.scroll = QtWidgets.QScrollBar(QtCore.Qt.Horizontal)
        self.scroll.setRange(0, 0)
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
        visible = {n for n, _ in channels}
        self.channel_full_order = [n for n, _ in channels] + [n for n in rec.signals if n not in visible]
        self._cache.clear()
        self._pos_angle = {}
        self.gains = {n: 1.0 for n, _ in channels}
        self.inverted = set()
        self.selected = None
        self._undo.clear()
        self._build()
        self.set_window(0, self.win)

    def collect_view_preset(self):
        """导出当前增益/反相/滤波覆盖/通道顺序+可见性/行高模式，供保存。"""
        return {
            "gains": dict(self.gains),
            "inverted": set(self.inverted),
            "chan_filters": dict(self.chan_filters),
            "channel_order": [n for n, _ in self.channels],
            "row_mode": self.row_mode,
        }

    def apply_view_preset(self, preset):
        """应用预设字典（load_view_preset() 的返回值）。只对当前存在的通道生效；
        通道顺序按预设重排，预设里没提到的通道追加到末尾，预设里提到但当前不存在的通道忽略。
        """
        self.gains.update(preset.get("gains", {}))
        self.inverted |= set(preset.get("inverted", set()))
        self.chan_filters.update(preset.get("chan_filters", {}))
        order = preset.get("channel_order") or []
        cur = {n: (n, role) for n, role in self.channels}
        new_order = [cur[n] for n in order if n in cur]
        new_order += [ch for ch in self.channels if ch[0] not in order]
        if new_order:
            self.channels = new_order
            self._build()
        rm = preset.get("row_mode")
        if rm:
            self.set_row_mode(rm)
        for q in self.plots:
            self._set_title(q)
        self._cache.clear()
        self.refresh()

    def set_channel_config(self, channels, gains, inverted, chan_filters, full_order=None):
        """供"通道管理器"弹窗使用：一次性整体更新通道顺序/可见性、各通道增益、
        反相、滤波覆盖。与 set_recording() 不同——不重置时间窗口位置到最开头，
        也不会把所有通道的增益清零重置为1.0，用户当前正在看的页面和已经调好的
        增益（对没在这次弹窗里改动的通道）都会保留。
        full_order：若提供（通道管理器弹窗的 row_order，含当前隐藏的通道），
        保存为 channel_full_order，下次再打开弹窗时能让隐藏的通道待在它原来的
        位置上，而不是被扔到列表末尾。
        """
        self.channels = list(channels)
        if full_order is not None:
            self.channel_full_order = list(full_order)
        self.gains = dict(gains)
        self.inverted = set(inverted)
        self.chan_filters = dict(chan_filters)
        self._cache.clear()   # 滤波覆盖可能变了，清缓存强制下次 refresh 重新计算
        self._build()
        for q in self.plots:
            self._set_title(q)
        self.refresh()

    def set_result(self, result):
        if result is not self.result:
            self.selected = None
            self._undo.clear()
        self.result = result
        self.refresh()

    def set_start_time(self, start_time):
        """动态更新底部时间轴起点（用于人工校准挂钟时间），保持当前视图与增益不变。"""
        if self.shared_plot is not None:
            ax = self.shared_plot.getAxis("bottom")
            if ax is not None:
                ax.start_time = start_time
                ax.update()
        self.refresh()

    def _filtered(self, name, role):
        ov = self.chan_filters.get(name)
        key = (name, self.filter_on, ov["lo"] if ov else None, ov["hi"] if ov else None, ov["notch"] if ov else None)
        if key not in self._cache:
            s = self.rec.signals[name]
            y = np.asarray(s.data, float)
            if self.filter_on:
                try:
                    if ov is not None:
                        y = display_filter_custom(y, s.fs, ov["lo"], ov["hi"], ov["notch"], self.mains)
                    else:
                        y = display_filter(y, s.fs, role, self.mains)
                except Exception:
                    pass
            self._cache[key] = y
        return self._cache[key]

    # ------------------------------------------------------------ 坐标换算（物理值 <-> 共享画布坐标）
    @staticmethod
    def _to_canvas(val, lo, hi, p):
        span = (hi - lo) + 1e-12
        return p.slot_lo + (val - lo) / span * (p.slot_hi - p.slot_lo)

    @staticmethod
    def _from_canvas(cy, lo, hi, p):
        span = (hi - lo) + 1e-12
        return lo + (cy - p.slot_lo) / (p.slot_hi - p.slot_lo) * span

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
        """通道名：横排、半透明底，放在每个通道格子左上角，字号随通道数自适应。
        位置跟随当前窗口左边界（self.t0），所以每次 refresh() 都会重新调用一次。"""
        from ._font import cjk_font
        fsz = getattr(self, "_fsz", "8pt")
        has_sig = (
            self.rec is not None
            and p._name in self.rec.signals
            and bool(np.any(np.isfinite(self.rec.signals[p._name].data)))
        )
        badge = "" if has_sig else f' <span style="color:#8a94a6;font-weight:400;">{tr("[No Signal]")}</span>'
        p._title.setHtml(f'<span style="font-family:{cjk_font()};font-size:{fsz};font-weight:600;'
                         f'color:#1f3b73;background-color:rgba(255,255,255,170);">&nbsp;{self._label(p._name)}{badge}&nbsp;</span>')
        p._title.setAnchor((0, 0))
        p._title.setZValue(50)
        p._title.setPos(self.t0, p.slot_hi)

    def _build(self):
        self.glw.clear()
        self.plots = []
        n = max(1, len(self.channels))
        fsz = "9pt" if n <= 8 else "8pt" if n <= 14 else "7pt"
        self._fsz = fsz
        ax = TimeAxis(self.rec.start_time)
        sp = self.glw.addPlot(row=0, col=0, axisItems={"bottom": ax})
        sp.setMenuEnabled(False)
        sp.hideButtons()
        sp.setMouseEnabled(x=False, y=False)
        sp.showGrid(x=True, y=False, alpha=0.25)
        sp.setYRange(0, n, padding=0)
        sp.enableAutoRange(x=False, y=False)
        sp.vb.setLimits(yMin=0, yMax=n)
        la = sp.getAxis("left")
        la.setStyle(showValues=False, tickLength=0)   # 去掉纵轴刻度数字，只留通道名
        la.setWidth(4)
        sp.vb.mouseDragEvent = self._make_drag()
        sp.vb.wheelEvent = self._make_wheel()
        self.shared_plot = sp

        self._cross = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen((220, 30, 30, 160), width=1))
        self._cross.hide()
        sp.addItem(self._cross, ignoreBounds=True)

        self._sel_rect = QtWidgets.QGraphicsRectItem()
        self._sel_rect.setBrush(pg.mkBrush(255, 200, 0, 60))
        self._sel_rect.setPen(pg.mkPen(None))
        self._sel_rect.hide()
        sp.addItem(self._sel_rect)

        for i, (name, role) in enumerate(self.channels):
            slot_hi = n - i
            slot_lo = n - i - 1
            p = _Chan(self, name, role, i, slot_lo, slot_hi)
            curve = sp.plot(pen=pg.mkPen((20, 40, 90), width=1))
            p._curve = curve
            title = pg.TextItem(anchor=(0, 1))
            sp.addItem(title)
            p._title = title
            self._set_title(p)
            self.plots.append(p)

        # 通道格子分隔线（纯装饰，标出每个通道格子的边界）
        self._dividers = []
        for k in range(1, n):
            ln = pg.InfiniteLine(pos=k, angle=0, pen=pg.mkPen((225, 225, 225), width=1))
            ln.setZValue(-30)
            sp.addItem(ln, ignoreBounds=True)
            self._dividers.append(ln)

        self._apply_layout()

        # 窗口被拖到另一块屏幕时，重新计算布局（新屏幕的可用宽度可能不同）
        try:
            win = self.window().windowHandle()
            if win is not None:
                # 避免重复连接：用 unique connection 模式，Qt 会自动保证只连一次
                win.screenChanged.connect(self._on_screen_changed,
                                          QtCore.Qt.UniqueConnection)
        except Exception:
            pass

    def _slot_at_canvas_y(self, y):
        n = len(self.plots)
        if n == 0:
            return None
        idx = int(np.clip(np.floor(n - y), 0, n - 1))
        return self.plots[idx]

    def _slot_at(self, scene_pos):
        if not self.plots or self.shared_plot is None:
            return None
        if not self.shared_plot.sceneBoundingRect().contains(scene_pos):
            return None
        y = self.shared_plot.vb.mapSceneToView(scene_pos).y()
        return self._slot_at_canvas_y(y)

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
        if plot is None:
            return None
        w = max(1.0, plot.vb.width())
        vis = self._visible_secs()
        tol = 6.0 * vis / w
        best = None
        for e in self._ev_on_plot(plot):
            if e.end < self.t0 or e.start > self.t0 + vis:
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

    def _make_drag(self):
        def drag(ev, axis=None):
            if ev.button() != QtCore.Qt.LeftButton:
                ev.ignore()
                return
            ev.accept()
            if ev.modifiers() & QtCore.Qt.ControlModifier:
                self._measure_drag(ev)
                return
            start_view = self.shared_plot.vb.mapSceneToView(ev.buttonDownScenePos())
            x0 = start_view.x()
            x1 = self.shared_plot.vb.mapSceneToView(ev.scenePos()).x()
            if ev.isStart():
                self._drag = None
                self._drag_slot = self._slot_at_canvas_y(start_view.y())
                hit = self._edge_hit(self._drag_slot, x0) if self.result is not None else None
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
            p = self._drag_slot
            if p is None:
                return
            a, b = sorted((x0, x1))
            self._sel_rect.setRect(a, p.slot_lo, max(1e-6, b - a), p.slot_hi - p.slot_lo)
            self._sel_rect.show()
            if ev.isFinish():
                self._sel_rect.hide()
                if b - a >= 0.5 and self.result is not None:
                    self._mark_menu(a, b, p._role)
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
        e = Event(etype, self.t0 + self._visible_secs() / 2, 1.0, "eeg", {"manual": True})
        self.result.events.append(e)
        self.result.events.sort(key=lambda q: q.start)
        self.eventsEdited.emit()
        self.refresh()

    # ------------------------------------------------------------ 点击 / 右键
    def _on_click(self, ev):
        p = self._slot_at(ev.scenePos())
        if p is None:
            return
        if self._measure is not None and not (ev.modifiers() & QtCore.Qt.ControlModifier):
            self._measure = None
        self.setFocus()
        x = self.shared_plot.vb.mapSceneToView(ev.scenePos()).x()
        hit = None
        if self.result is not None:
            vis = self._visible_secs()
            hits = [e for e in self._ev_on_plot(p) if e.start <= x <= max(e.end, e.start + 0.02 * vis)]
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
            # 双击空白：以该点为中心切换到 30 s 比例尺判读页
            self.win = float(min(30.0, self.rec.duration)) if self.rec is not None else 30.0
            self.set_window(x - self._visible_secs() / 2, self.win)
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
        aauto = menu.addAction("自动增益")
        afit = menu.addAction("合适尺寸")
        afilt = menu.addAction("滤波参数…")
        aamp = None
        if p._role == "eeg":
            aamp = menu.addAction(f"显示 ±{self.amp_ref_uv:g}µV 辅助线")
            aamp.setCheckable(True)
            aamp.setChecked(self.show_amp_ref)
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
        elif a is aauto:
            self._autoscale_channel(p)
        elif a is afit:
            self._fit_channel(p)
        elif a is afilt:
            self._edit_channel_filter(name, p._role)
            self.refresh()
            return
        elif aamp is not None and a is aamp:
            self.show_amp_ref = not self.show_amp_ref
            self.ampRefToggled.emit(self.show_amp_ref)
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

    def _autoscale_channel(self, p):
        """自动增益：重置该通道增益为 1.0（恢复到每帧自动按百分位算出的显示范围），
        并在状态栏汇报当前窗口内该通道的实际峰峰值/均值，方便硬件联调时判断增益是否合适。"""
        name = p._name
        self.gains[name] = 1.0
        s = self.rec.signals[name]
        y = self._filtered(name, p._role)
        i0 = max(0, int(self.t0 * s.fs))
        i1 = min(len(y), int((self.t0 + self._visible_secs()) * s.fs) + 1)
        seg = y[i0:i1]
        if len(seg) and np.any(np.isfinite(seg)):
            lo, hi = float(np.nanmin(seg)), float(np.nanmax(seg))
            self.cursorMoved.emit(f"{name} 自动增益：当前窗口 峰峰值 {hi - lo:.2f} {s.unit}"
                                 f"（{lo:.2f} ~ {hi:.2f} {s.unit}）")

    def _fit_channel(self, p):
        """合适尺寸：按当前窗口内信号的真实幅度，自动算出一个让波形恰好完整显示在
        本通道自己格子里（留一点边距，既不溢出到邻道，也不会显得过小）的增益值。
        与"自动增益"（固定重置为 ×1）不同——不管之前增益被调到多大导致溢出成什么
        样子，点一下都能按当前信号的实际幅度重新算出"刚好合适"的增益，而不是
        固定回到某个默认值。仅对 dynamic 类通道（走百分位数增益逻辑的通道）生效，
        spo2/position/pulse 等有专属Y轴逻辑的通道不受影响。"""
        if p._role in ("spo2", "position", "pulse"):
            return
        name = p._name
        s = self.rec.signals[name]
        y = self._filtered(name, p._role)
        i0 = max(0, int(self.t0 * s.fs))
        i1 = min(len(y), int((self.t0 + self._visible_secs()) * s.fs) + 1)
        seg = y[i0:i1]
        if name in self.inverted:
            seg = -seg
        if not len(seg) or not np.any(np.isfinite(seg)):
            return
        c = np.nanmedian(seg)
        r_base = np.nanpercentile(np.abs(seg - c), 99.5) * 1.2 + 1e-9
        # 取 99.9 百分位数作为"真实幅度"（比直接用min/max更抗单点尖峰干扰），
        # 再除以 target_frac 留一点边距，让波形顶部/底部不会贴死在格子边界线上。
        r_actual = np.nanpercentile(np.abs(seg - c), 99.9) + 1e-9
        target_frac = 0.9
        r_target = r_actual / target_frac
        gain = float(np.clip(r_base / r_target, 0.01, 1000.0))
        self.gains[name] = gain
        self.cursorMoved.emit(f"{name} 合适尺寸：增益已设为 ×{gain:.3g}")

    def _edit_channel_filter(self, name, role):
        from .dialogs import ChannelFilterDialog
        cur = self.chan_filters.get(name)
        dlg = ChannelFilterDialog(name, role, cur, self)
        if dlg.exec() == QtWidgets.QDialog.Accepted:
            result = dlg.result_value()
            if result is None:
                self.chan_filters.pop(name, None)
            else:
                self.chan_filters[name] = result
            self._cache.clear()

    # ------------------------------------------------------------ 测量工具 (Ctrl+左键拖拽)
    def _measure_drag(self, ev):
        """Ctrl+左键拖拽：量测时值(Δt/频率)与幅度(Δy)，不修改事件、不进撤销栈。
        硬件联调时用于核对采样率/延迟是否符合预期、信号幅度是否在量程内。"""
        pt0 = self.shared_plot.vb.mapSceneToView(ev.buttonDownScenePos())
        pt1 = self.shared_plot.vb.mapSceneToView(ev.scenePos())
        p = self._slot_at_canvas_y(pt0.y())
        if p is None:
            return
        lo, hi = p._cur_lo, p._cur_hi
        x0, x1 = pt0.x(), pt1.x()
        y0 = self._from_canvas(pt0.y(), lo, hi, p)
        y1 = self._from_canvas(pt1.y(), lo, hi, p)
        self._measure = (p, x0, x1, y0, y1)
        self.refresh()
        if ev.isFinish():
            dt = abs(x1 - x0)
            dy = abs(y1 - y0)
            s = self.rec.signals[p._name]
            freq = f"，若为周期信号≈{1.0 / dt:.3f} Hz" if dt > 1e-6 else ""
            self.cursorMoved.emit(f"{p._name} 测量：Δt {dt:.3f} s{freq}  Δ幅度 {dy:.3f} {s.unit}")

    def _measure_item(self):
        """在 refresh() 里调用：若当前有测量区间，画出矩形框+文字标注。"""
        if self._measure is None:
            return
        p, x0, x1, y0, y1 = self._measure
        lo, hi = getattr(p, "_cur_lo", 0.0), getattr(p, "_cur_hi", 1.0)
        cy0 = self._to_canvas(y0, lo, hi, p)
        cy1 = self._to_canvas(y1, lo, hi, p)
        rect = QtWidgets.QGraphicsRectItem(min(x0, x1), min(cy0, cy1), abs(x1 - x0), abs(cy1 - cy0))
        rect.setPen(pg.mkPen((0, 140, 60), width=1.5, style=QtCore.Qt.DashLine))
        rect.setBrush(pg.mkBrush(0, 140, 60, 25))
        self.shared_plot.addItem(rect)
        self._items.append(rect)
        lab = pg.TextItem(f"Δt {abs(x1 - x0):.3f}s  Δy {abs(y1 - y0):.3f}", color=(0, 110, 50), anchor=(0, 1))
        lab.setPos(max(x0, x1), max(cy0, cy1))
        self.shared_plot.addItem(lab)
        self._items.append(lab)

    def _amp_ref_item_all(self):
        """脑电通道 ±amp_ref_uv 幅度辅助线（常用于快速判断是否达到慢波判读幅度 75µV 峰峰值）。"""
        if not self.show_amp_ref:
            return
        for p in self.plots:
            if p._role != "eeg":
                continue
            v = self.amp_ref_uv
            s = self.rec.signals[p._name]
            unit = s.unit or ""
            lo, hi = p._cur_lo, p._cur_hi
            for sign in (1, -1):
                cy = self._to_canvas(sign * v, lo, hi, p)
                ln = pg.InfiniteLine(cy, angle=0, pen=pg.mkPen((150, 60, 180), width=1, style=QtCore.Qt.DotLine))
                self.shared_plot.addItem(ln, ignoreBounds=True)
                self._items.append(ln)
            lab = pg.TextItem(f"±{v:g} {unit}", color=(150, 60, 180), anchor=(0, 0))
            lab.setPos(self.t0, self._to_canvas(v, lo, hi, p))
            self.shared_plot.addItem(lab)
            self._items.append(lab)

    # ------------------------------------------------------------ 光标
    def _on_move(self, pos):
        p = self._slot_at(pos)
        if p is None:
            if self._cross is not None:
                self._cross.hide()
            return
        x = self.shared_plot.vb.mapSceneToView(pos).x()
        self._cross.setPos(x)
        self._cross.show()
        if self._drag is None and self.result is not None:
            hit = self._edge_hit(p, x)
            self.glw.setCursor(QtCore.Qt.SizeHorCursor if hit else QtCore.Qt.ArrowCursor)
        if self.rec is None:
            return
        s = self.rec.signals[p._name]
        y = self._filtered(p._name, p._role)
        i = int(x * s.fs)
        if 0 <= i < len(y):
            if np.isfinite(y[i]):
                val = f"{y[i]:.2f} {s.unit}"
            elif p._role in ("spo2", "pulse", "pleth"):
                unit_part = f" {s.unit}" if s.unit else ""
                val = f"0{unit_part} ({tr('No Signal')})"
            else:
                val = tr("No Signal")
        else:
            val = ""
        st = self.rec.start_time
        clock = fmt_hms(((st.hour * 3600 + st.minute * 60 + st.second) if st else 0) + x)
        self.cursorMoved.emit(f"{clock}  (+{fmt_hms(x)})  帧 {int(x // 30) + 1}  {p._name}: {val}")

    def _make_wheel(self):
        def wheel(ev, axis=None):
            d = ev.delta() if hasattr(ev, "delta") else ev.angleDelta().y()
            mods = ev.modifiers()
            ev.accept()
            if mods & QtCore.Qt.ControlModifier:
                self.zoom(-1 if d > 0 else 1)
            elif mods & QtCore.Qt.ShiftModifier:
                pos = ev.scenePos() if hasattr(ev, "scenePos") else None
                p = self._slot_at(pos) if pos is not None else None
                if p is not None:
                    self.gains[p._name] = self.gains.get(p._name, 1) * (1.25 if d > 0 else 0.8)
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
        self.t0 = float(t0)
        self._measure = None
        self._sync_viewport_span(emit=True)

    MIN_ROW = 36        # auto 模式下每通道最小像素高度
    AXIS_H = 32         # 底部时间轴高度
    AXIS_LEFT_W = 4     # 左侧纵轴刻度区宽度(与 _build 里 la.setWidth(4) 一致)

    def _px_per_sec(self):
        """每秒钟波形在屏幕上应占的逻辑像素数。

        规则：当窗口最大化时，恰好把 self.win 秒的波形铺满屏幕可用宽度；
        窗口变小时比例尺不变，波形形状不变，画布严格贴合视口宽度，自动显示
        当前窗口尺寸放得下的秒数（不产生第二条多余的水平滚动条）。
        """
        screen = self.screen() or QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail_w = screen.availableGeometry().width()
        else:
            avail_w = 1280
        draw_w = max(1, avail_w - self.AXIS_LEFT_W)
        win_sec = self.win if self.win > 0 else 30.0
        return draw_w / win_sec

    def _visible_secs(self):
        """当前视口中实际显示的秒数（窗口比最大化窄时自动 < self.win）。"""
        if self.rec is None:
            return float(self.win)
        if self.win >= self.rec.duration - 1e-6:
            return float(self.rec.duration)
        raw_vp_w = self.vscroll.viewport().width()
        if not self.isVisible() and raw_vp_w <= 100:
            return float(min(self.win, self.rec.duration))
        vp_draw_w = max(1, raw_vp_w - self.AXIS_LEFT_W)
        vis = vp_draw_w / self._px_per_sec()
        return float(min(self.rec.duration, max(0.5, min(self.win, vis))))

    def _apply_layout(self):
        """画布宽度始终贴合视口宽度（不出多余水平滚动条）；高度按通道模式计算。"""
        n = len(self.plots)
        vp_w = max(100, self.vscroll.viewport().width())
        vp_h = max(100, self.vscroll.viewport().height())

        if n == 0:
            self.glw.setFixedSize(vp_w, vp_h)
            return

        if self.row_mode == "fit":
            need = 0
        elif self.row_mode == "auto":
            need = n * self.MIN_ROW + self.AXIS_H
        else:
            need = n * int(self.row_mode) + self.AXIS_H
        target_h = max(need, vp_h)
        self.glw.setFixedSize(vp_w, max(1, target_h))

    def _sync_viewport_span(self, emit=True):
        if self._in_layout:
            return
        self._in_layout = True
        try:
            self._apply_layout()
            self._place_badge()
            if self.rec is None:
                return
            disp = self._visible_secs()
            self.t0 = float(np.clip(self.t0, 0.0, max(0.0, self.rec.duration - disp)))
            self.n_frames = max(1, int(np.ceil(self.rec.duration / EPOCH)))
            self.cur_frame_no = int(self.t0 // EPOCH) + 1
            max_t0 = int(max(0, np.ceil(self.rec.duration - disp)))
            self.scroll.blockSignals(True)
            self.scroll.setRange(0, max_t0)
            self.scroll.setPageStep(max(1, int(round(disp))))
            self.scroll.setSingleStep(max(1, int(round(disp / 2))))
            self.scroll.setValue(int(round(self.t0)))
            self.scroll.blockSignals(False)
            self.page_badge.setText("")
            self.page_badge.hide()
            self.refresh()
            if emit:
                self.windowChanged.emit(self.t0, disp)
        finally:
            self._in_layout = False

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
        self._apply_layout()
        self._place_badge()

    def _on_screen_changed(self, screen):
        """窗口移到另一块屏幕时重新计算布局与当前窗口可见秒数。"""
        self._sync_viewport_span(emit=True)

    def _place_badge(self):
        if hasattr(self, "page_badge"):
            sb = self.vscroll.verticalScrollBar()
            off = sb.width() if sb.isVisible() else 0
            self.page_badge.move(max(0, self.width() - self.page_badge.width() - 12 - off), 4)
            self.page_badge.raise_()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._sync_viewport_span(emit=True)

    def goto_frame(self, n):
        """跳到第 n 帧（1-based）：t0 = (n-1) * 30，让该帧在可见区域左边缘。"""
        n = int(np.clip(n, 1, getattr(self, "n_frames", 1)))
        self.set_window((n - 1) * EPOCH)

    def page(self, n):
        """翻页：前进/后退当前可见秒数。

        仅当所选比例尺 ≥ 30 s 且视口完整容纳 self.win（如最大化下看 30 s/1 分…）时，
        才将起点向下对齐到 30 s 帧边界；< 30 s（5/10/15 s）或窄窗模式下按可见秒数
        连续滚动，避免 floor 到 30 s 边界后卡死回弹到起点。
        """
        import math
        step = self._visible_secs()
        new_t0 = self.t0 + n * step
        if self.win >= EPOCH and step >= self.win - 1e-6:
            new_t0 = math.floor(new_t0 / EPOCH) * EPOCH
        self.set_window(new_t0)

    def zoom(self, step):
        full = self.rec.duration if self.rec else 1e9
        opts = [s for s in SCALES if s < full] + [full]
        cur = min(range(len(opts)), key=lambda i: abs(opts[i] - self.win))
        j = int(np.clip(cur + step, 0, len(opts) - 1))
        center = self.t0 + self._visible_secs() / 2
        w = opts[j]
        self.set_window((center // w) * w if w < full else 0, w)   # 跳到包含中心的那一页
        self.scaleChanged.emit(w)

    def jump_event(self, direction):
        if self.result is None:
            return
        evs = [e for e in self.result.events if (not self.nav_filter or e.type == self.nav_filter)
               and e.type not in ("Body Position Change",)]
        ref = self.selected.start if self.selected else self.t0 + (self._visible_secs() if direction > 0 else 0)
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
        self.set_window(e.start - self._visible_secs() / 3)
        self.eventSelected.emit(e)

    def refresh(self):
        if self.rec is None or not self.plots:
            return
        disp = self._visible_secs()
        t0, t1 = self.t0, self.t0 + disp
        sp = self.shared_plot
        if disp <= 5:
            sp.getAxis("bottom").setTickSpacing(1, 0.2)
        elif disp <= 10:
            sp.getAxis("bottom").setTickSpacing(1, 0.5)
        elif disp <= 30:
            sp.getAxis("bottom").setTickSpacing(5, 1)
        else:
            sp.getAxis("bottom").setTickSpacing()
        for it in self._items:
            sp.removeItem(it)
        self._items = []
        sp.setXRange(t0, t1, padding=0)
        sp.setYRange(0, len(self.plots), padding=0)

        # 每像素采样数按当前可见宽度（像素）动态算，保证降采样精度随比例尺一致
        vis_px = max(100, self.vscroll.viewport().width() - self.AXIS_LEFT_W)
        n_out = max(MAX_POINTS, vis_px * 2)   # min/max 降采样：每像素 2 个点（min+max）

        for p in self.plots:
            self._set_title(p)
            s = self.rec.signals[p._name]
            y = self._filtered(p._name, p._role)
            i0, i1 = max(0, int(t0 * s.fs)), min(len(y), int(t1 * s.fs) + 1)
            seg = y[i0:i1]
            is_oxi_role = p._role in ("spo2", "pulse", "pleth")
            zero_y = p.slot_lo + 0.08 * (p.slot_hi - p.slot_lo)
            mid_y = (p.slot_lo + p.slot_hi) * 0.5
            t = np.arange(i0, i1) / s.fs

            if not np.any(np.isfinite(y)):
                p._curve.setPen(pg.mkPen((110, 125, 145), width=1.2))
                base_y = zero_y if is_oxi_role else mid_y
                if p._role == "spo2":
                    p._cur_lo, p._cur_hi = 80.0, 102.5
                elif p._role == "pulse":
                    p._cur_lo, p._cur_hi = 40.0, 120.0
                elif p._role == "position":
                    p._cur_lo, p._cur_hi = -0.5, 4.5
                else:
                    p._cur_lo, p._cur_hi = 0.0, 1.0
                p._curve.setData([t0, t1], [base_y, base_y])
                if p._role in ("spo2", "pulse"):
                    self._value_labels(p, t, seg, t0, t1)
                continue

            p._curve.setPen(pg.mkPen((20, 40, 90), width=1))
            if p._role == "position":
                if p._name not in self._pos_angle:
                    self._pos_angle[p._name] = bool(np.nanmax(np.abs(y)) > 5) if len(y) else False
                seg = pos_codes(seg, self._pos_angle[p._name])
            if p._name in self.inverted:
                seg = -seg
            tt, yy = _decimate_minmax(t, seg, n_out)
            if len(seg) and np.any(np.isfinite(seg)):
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
            else:
                if p._role == "spo2":
                    lo, hi = 80.0, 102.5
                elif p._role == "pulse":
                    lo, hi = 40.0, 120.0
                elif p._role == "position":
                    lo, hi = -0.5, 4.5
                else:
                    lo, hi = 0.0, 1.0
            p._cur_lo, p._cur_hi = lo, hi
            # 核心：把物理值线性映射进这个通道在共享画布里的格子——增益越大，
            # 同样的物理幅度在画布坐标里的跨度就越大，天然可以画出格子、
            # 穿过任意多层邻居通道，不需要任何"借用邻居viewbox"的补丁逻辑。
            canvas_yy = p.slot_lo + (yy - lo) / ((hi - lo) + 1e-12) * (p.slot_hi - p.slot_lo)
            if is_oxi_role:
                if len(canvas_yy):
                    canvas_yy = np.where(np.isfinite(yy), canvas_yy, zero_y)
                else:
                    tt = np.array([t0, t1], dtype=float)
                    canvas_yy = np.array([zero_y, zero_y], dtype=float)
            p._curve.setData(tt, canvas_yy)
            if p._role in ("spo2", "pulse"):
                self._value_labels(p, t, seg, t0, t1)
            elif p._role == "position":
                self._position_labels(p, t, seg, t0, t1)
        self._measure_item()
        self._amp_ref_item_all()

        # 30 s 帧分隔线：始终绘制（≤10 min 时显示，整夜模式不画以免过密）。
        # 帧线贯穿全部通道，单一画布下每帧只需一条线。
        # 当前帧（可见区域左边缘所在的帧）用较粗的橙色线高亮。
        cur_frame = int(t0 // EPOCH)
        if self.win <= 600:
            for k in range(int(t0 // EPOCH), int(t1 // EPOCH) + 1):
                frame_x = k * EPOCH
                if frame_x < t0 - 1e-6 or frame_x > t1 + 1e-6:
                    continue
                is_cur = (k == cur_frame)
                if is_cur:
                    pen = pg.mkPen((210, 100, 0), width=2)   # 当前帧：橙色粗线
                else:
                    pen = pg.mkPen((180, 180, 180), style=QtCore.Qt.DashLine)
                ln = pg.InfiniteLine(frame_x, pen=pen)
                ln.setZValue(-5 if is_cur else -15)
                sp.addItem(ln)
                self._items.append(ln)
            # 当前帧背景色高亮（浅橙半透明矩形覆盖该 30s 帧范围）
            n_ch = len(self.plots)
            frame_start = cur_frame * EPOCH
            frame_end = frame_start + EPOCH
            vis_start = max(frame_start, t0)
            vis_end = min(frame_end, t1)
            if vis_end > vis_start:
                hl = pg.LinearRegionItem(
                    (vis_start, vis_end), movable=False,
                    brush=pg.mkBrush(255, 170, 50, 22),
                    pen=pg.mkPen(None))
                hl.setZValue(-18)
                sp.addItem(hl)
                self._items.append(hl)
            # 在每个可见 30 s 分页的右上角标注简明页码（如 111/293）
            from ._font import cjk_font
            n_frames = getattr(self, "n_frames", max(1, int(np.ceil(self.rec.duration / EPOCH))))
            vp_draw_w = max(100, self.vscroll.viewport().width() - self.AXIS_LEFT_W)
            px_per_sec_vis = vp_draw_w / max(1e-6, disp)
            k_first = max(0, int(t0 // EPOCH))
            k_last = min(n_frames, int(np.ceil(t1 / EPOCH)))
            for k in range(k_first, k_last):
                e_start = max(k * EPOCH, t0)
                e_end = min((k + 1) * EPOCH, t1)
                if (e_end - e_start) * px_per_sec_vis < 65.0:
                    continue
                is_cur = (k == cur_frame)
                col = "#1f3b73" if is_cur else "#6b7c93"
                fw = "700" if is_cur else "600"
                tag = pg.TextItem(anchor=(1, 0))
                tag.setHtml(
                    f'<span style="font-family:{cjk_font()};font-size:9pt;font-weight:{fw};'
                    f'color:{col};background-color:rgba(255,255,255,190);">&nbsp;{k + 1}/{n_frames}&nbsp;</span>'
                )
                tag.setZValue(55)
                tag.setPos(e_end, n_ch)
                sp.addItem(tag)
                self._items.append(tag)
        # 分析范围外（关灯前 / 开灯后 / 多段关开之间的间隔）灰色遮罩
        if self.result is not None:
            from ..analysis.pipeline import analysis_periods
            dur = float(self.rec.duration)
            periods = analysis_periods(self.result.events, dur)
            excluded = []
            cur = 0.0
            for a0, a1 in periods:
                if a0 > cur:
                    excluded.append((cur, a0))
                cur = max(cur, a1)
            if cur < dur:
                excluded.append((cur, dur))
            for x0, x1 in excluded:
                if x1 > x0 and x1 > t0 and x0 < t1:
                    r = pg.LinearRegionItem((max(x0, t0), min(x1, t1)), movable=False,
                                            brush=pg.mkBrush(110, 110, 110, 45), pen=pg.mkPen(None))
                    r.setZValue(-20)
                    sp.addItem(r)
                    self._items.append(r)
        # 事件叠加
        if self.result is not None:
            role_plots = {}
            for p in self.plots:
                role_plots.setdefault(p._role, []).append(p)
            n_ch = len(self.plots)
            for e in self.result.events:
                if e.end < t0 or e.start > t1:
                    continue
                c = event_color(e.type)
                sel = e is self.selected
                if e.type in LINE_TYPES:
                    ln = pg.InfiniteLine(e.start, pen=pg.mkPen(*c, width=3 if sel else 2))
                    sp.addItem(ln)
                    self._items.append(ln)
                    lab = pg.TextItem(event_abbr(e.type), color=c, anchor=(0, 0))
                    lab.setPos(e.start, n_ch)
                    sp.addItem(lab)
                    self._items.append(lab)
                    continue
                targets = role_plots.get(self._ev_role(e)) or (role_plots.get("flow", []) if e.type == "RERA" else [])
                if e.type == "Artifact" and not e.channel:
                    targets = self.plots
                fade = e.info.get("excluded", False)
                for p in targets:
                    rect = QtWidgets.QGraphicsRectItem(e.start, p.slot_lo, max(1e-6, e.end - e.start),
                                                       p.slot_hi - p.slot_lo)
                    rect.setBrush(pg.mkBrush(*c, 20 if fade else (130 if sel else 70)))
                    rect.setPen(pg.mkPen((0, 90, 255) if sel else c, width=3 if sel else 1))
                    rect.setZValue(-10)
                    sp.addItem(rect)
                    self._items.append(rect)
                    lab = pg.TextItem(event_abbr(e.type), color=c, anchor=(0, 0))
                    lab.setPos(e.start, p.slot_hi)
                    from ._font import cjk_font
                    lab.setFont(QtGui.QFont(cjk_font(), 7, QtGui.QFont.Bold if sel else QtGui.QFont.Normal))
                    sp.addItem(lab)
                    self._items.append(lab)

    def _value_labels(self, p, t, seg, t0, t1):
        """血氧/脉率曲线上按间隔标数值（取该段平均）；脱落/无值区段在底部零线标浅灰 0。"""
        if not len(seg):
            return
        step = nice_interval(t1 - t0, max(100, p.vb.width()))
        k0 = int(np.floor(t0 / step))
        font = QtGui.QFont("Arial", 7, QtGui.QFont.Bold)
        col = (20, 60, 150) if p._role == "spo2" else (170, 40, 90)
        lo, hi = p._cur_lo, p._cur_hi
        zero_y = p.slot_lo + 0.08 * (p.slot_hi - p.slot_lo)
        for k in range(k0, int(np.ceil(t1 / step)) + 1):
            a, b = k * step, (k + 1) * step
            m = (t >= a) & (t < b)
            if not m.any():
                continue
            x = min(max((a + b) / 2, t0 + step * 0.3), t1 - step * 0.3)
            vals = seg[m]
            if not np.any(np.isfinite(vals)):
                lab = pg.TextItem("0", color=(140, 150, 165), anchor=(0.5, 1.0))
                lab.setFont(font)
                lab.setPos(x, zero_y)
                self.shared_plot.addItem(lab)
                self._items.append(lab)
                continue
            v = np.nanmean(vals)
            if not np.isfinite(v):
                continue
            lab = pg.TextItem(f"{v:.0f}", color=col, anchor=(0.5, 1.05))
            lab.setFont(font)
            lab.setPos(x, self._to_canvas(v, lo, hi, p))
            self.shared_plot.addItem(lab)
            self._items.append(lab)

    def _position_labels(self, p, t, seg, t0, t1):
        """体位：箭头+英文字母标注(↑S/←L/→R/↓P/•U)。每段体位开始处必标一次（不错过切换），
        稳定不变的长时间段内再按屏幕宽度自适应补充重复标注（同血氧数值标注的密度逻辑），
        而不是只在变化点标一次之后整段空白。"""
        if not len(seg):
            return
        lo, hi = p._cur_lo, p._cur_hi
        sec_per_px = (t1 - t0) / max(100, p.vb.width())
        min_gap = 55 * sec_per_px
        step = nice_interval(t1 - t0, max(100, p.vb.width()))
        c = np.where(np.isfinite(seg), seg, -1).astype(int)
        change_starts = np.concatenate([[0], np.where(np.diff(c) != 0)[0] + 1])
        # 变化点 ∪ 均匀网格采样点（网格点落在哪段就用那段的体位码），两者取并集按时间排序
        k0 = int(np.floor(t0 / step))
        grid_idx = []
        fs_local = (len(t) - 1) / max(1e-9, (t[-1] - t[0])) if len(t) > 1 else 1.0
        for k in range(k0, int(np.ceil(t1 / step)) + 1):
            gt = (k + 0.5) * step
            if gt < t0 or gt >= t1:
                continue
            gi = int(round((gt - t[0]) * fs_local))
            if 0 <= gi < len(seg):
                grid_idx.append(gi)
        starts = np.unique(np.concatenate([change_starts, np.array(grid_idx, dtype=int)]))
        last_x = -1e18
        font = QtGui.QFont("Arial", 8, QtGui.QFont.Bold)
        for i in starts:
            code = c[i]
            if code < 0:
                continue
            x = max(t[i], t0)
            if x - last_x < min_gap:
                continue
            lab = pg.TextItem(POS_LABEL.get(code, ""), color=(40, 40, 40), anchor=(0, 0.5))
            lab.setFont(font)
            lab.setPos(x, self._to_canvas(code, lo, hi, p))
            self.shared_plot.addItem(lab)
            self._items.append(lab)
            last_x = x

    def _ev_role(self, e):
        return EVENT_ROLE.get(e.type) or e.channel

    # ------------------------------------------------------------ 键盘
    def eventFilter(self, obj, ev):
        if obj is self.vscroll.viewport() and ev.type() == QtCore.QEvent.Resize:
            self._sync_viewport_span(emit=True)
            return False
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
            self.set_window(self.t0 - self._visible_secs() / 2)
        elif k == QtCore.Qt.Key_Right:
            self.set_window(self.t0 + self._visible_secs() / 2)
        elif k in (QtCore.Qt.Key_PageDown, QtCore.Qt.Key_Space):
            self.page(1)
        elif k == QtCore.Qt.Key_PageUp:
            self.page(-1)
        elif k == QtCore.Qt.Key_G and ctrl:
            n, ok = QtWidgets.QInputDialog.getInt(self, "跳转帧", f"帧号 (1–{self.n_frames})：", self.cur_frame_no, 1, self.n_frames)
            if ok:
                self.goto_frame(n)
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
