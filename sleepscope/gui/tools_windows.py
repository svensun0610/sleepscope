"""扩展功能窗口：患者信息/问卷、检查类型、频谱分析、趋势、判读一致性、PAP 滴定、MSLT、自定义事件、数据库检索。"""
from __future__ import annotations

import json
import os
import operator

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets
from scipy import signal as ss

from ..i18n import tr
from ..model import EPOCH, EVENT_COLORS, EVENT_CN, EVENT_ROLE
from ..utils import fmt_hms, to_microvolts

APPDIR = os.path.join(os.path.expanduser("~"), ".sleepscope")
os.makedirs(APPDIR, exist_ok=True)


def _bb(dlg, lay):
    bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    lay.addRow(bb) if isinstance(lay, QtWidgets.QFormLayout) else lay.addWidget(bb)


# ------------------------------------------------------------------ 患者信息 + 问卷
ESS_Q = ["坐着阅读时", "看电视时", "在公共场所坐着不动(如剧院、会议)", "乘车连续1小时(乘客)",
         "下午躺下休息时", "坐着与人谈话时", "午餐后(未饮酒)安静坐着", "开车等红灯数分钟时"]


class PatientDialog(QtWidgets.QDialog):
    def __init__(self, info: dict, parent=None, *, orig_start_time=None, current_start_time=None, has_recording=False):
        super().__init__(parent)
        self._has_recording = bool(has_recording)
        self._saved_override = str(info.get("start_time_override", "") or "")
        self.setWindowTitle(tr("Patient Info / Questionnaires (ESS, STOP-Bang)…"))
        tabs = QtWidgets.QTabWidget()
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(tabs)
        w = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(w)
        self.fields = {}
        for k, lab in (("name", "姓名"), ("id", "病历号"), ("sex", "性别"), ("age", "年龄"), ("height", "身高(cm)"),
                       ("weight", "体重(kg)"), ("neck", "颈围(cm)"), ("referrer", "申请医生"), ("diagnosis", "临床诊断"),
                       ("meds", "用药")):
            e = QtWidgets.QLineEdit(str(info.get(k, "")))
            f.addRow(lab, e)
            self.fields[k] = e
        self.bmi = QtWidgets.QLabel()
        f.addRow("BMI", self.bmi)
        for k in ("height", "weight"):
            self.fields[k].textChanged.connect(self._bmi)
        self._bmi()
        self.override_time_cb = None
        self.start_time_edit = None
        if self._has_recording:
            import datetime as _dt
            from ..io.sleepscreen_usb import parse_start_time_override

            ov_dt = parse_start_time_override(self._saved_override)
            base_dt = ov_dt or current_start_time or orig_start_time
            if base_dt is None:
                today = _dt.date.today()
                base_dt = _dt.datetime(today.year, today.month, today.day, 22, 0, 0)
            self.override_time_cb = QtWidgets.QCheckBox(tr("Override Recording Start Time"))
            self.override_time_cb.setChecked(ov_dt is not None)
            self.start_time_edit = QtWidgets.QDateTimeEdit()
            self.start_time_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            self.start_time_edit.setCalendarPopup(True)
            self.start_time_edit.setDateTime(QtCore.QDateTime(
                base_dt.year, base_dt.month, base_dt.day,
                base_dt.hour, base_dt.minute, base_dt.second,
            ))
            self.start_time_edit.setEnabled(ov_dt is not None)
            self.override_time_cb.toggled.connect(self.start_time_edit.setEnabled)
            orig_txt = (
                tr("Original: {t}", t=orig_start_time.strftime("%Y-%m-%d %H:%M:%S"))
                if orig_start_time is not None
                else tr("Original: Unsynced")
            )
            orig_lab = QtWidgets.QLabel(orig_txt)
            orig_lab.setStyleSheet("color:#6b7280;font-size:8pt;")
            tbox = QtWidgets.QVBoxLayout()
            tbox.setContentsMargins(0, 4, 0, 0)
            tbox.setSpacing(2)
            tbox.addWidget(self.start_time_edit)
            tbox.addWidget(orig_lab)
            f.addRow(self.override_time_cb, tbox)
        tabs.addTab(w, "基本信息")
        # ESS
        w2 = QtWidgets.QWidget()
        f2 = QtWidgets.QFormLayout(w2)
        self.ess = []
        for i, q in enumerate(ESS_Q):
            sb = QtWidgets.QSpinBox()
            sb.setRange(0, 3)
            sb.setValue(int(info.get("ess", [0] * 8)[i]))
            sb.valueChanged.connect(self._ess)
            f2.addRow(q, sb)
            self.ess.append(sb)
        self.ess_lab = QtWidgets.QLabel()
        f2.addRow("ESS 总分", self.ess_lab)
        self._ess()
        tabs.addTab(w2, "Epworth 嗜睡量表")
        # STOP-BANG
        w3 = QtWidgets.QWidget()
        f3 = QtWidgets.QVBoxLayout(w3)
        self.sb = []
        for i, q in enumerate(["S 打鼾响亮", "T 白天疲倦", "O 被观察到呼吸暂停", "P 高血压",
                               "B BMI>35", "A 年龄>50", "N 颈围>40cm", "G 男性"]):
            c = QtWidgets.QCheckBox(q)
            c.setChecked(bool(info.get("stopbang", [0] * 8)[i]))
            f3.addWidget(c)
            self.sb.append(c)
        tabs.addTab(w3, "STOP-Bang")
        _bb(self, lay)

    def _bmi(self):
        try:
            h, w = float(self.fields["height"].text()) / 100, float(self.fields["weight"].text())
            self.bmi.setText(f"{w / h / h:.1f}")
        except Exception:
            self.bmi.setText("—")

    def _ess(self):
        s = sum(b.value() for b in self.ess)
        lvl = "正常" if s <= 10 else "轻度嗜睡" if s <= 12 else "中度嗜睡" if s <= 15 else "重度嗜睡"
        self.ess_lab.setText(f"{s}（{lvl}）")

    def info(self):
        d = {k: e.text() for k, e in self.fields.items()}
        d["bmi"] = self.bmi.text()
        d["ess"] = [b.value() for b in self.ess]
        d["ess_total"] = sum(d["ess"])
        d["stopbang"] = [int(c.isChecked()) for c in self.sb]
        d["stopbang_total"] = sum(d["stopbang"])
        if self._has_recording and self.override_time_cb is not None and self.start_time_edit is not None:
            if self.override_time_cb.isChecked():
                d["start_time_override"] = self.start_time_edit.dateTime().toString("yyyy-MM-dd HH:mm:ss")
            else:
                d["start_time_override"] = ""
        else:
            d["start_time_override"] = self._saved_override
        return d


# ------------------------------------------------------------------ 检查类型
class StudyDialog(QtWidgets.QDialog):
    """PSG 诊断 / 分夜 / PAP 滴定 / HSAT / MSLT / MWT / 儿童。"""

    def __init__(self, duration, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Study Type (Diagnostic/Split/Titration/HSAT/MSLT/MWT/Pediatric)…"))
        f = QtWidgets.QFormLayout(self)
        self.kind = QtWidgets.QComboBox()
        for k in ("PSG Diagnostic", "Split-night", "PAP Titration", "HSAT (Home Sleep Apnea Test)", "MSLT (Multiple Sleep Latency Test)", "MWT (Maintenance of Wakefulness Test)"):
            self.kind.addItem(tr(k))
        f.addRow(tr("Type"), self.kind)
        self.ped = QtWidgets.QCheckBox(tr("Pediatric scoring criteria (AASM Pediatric)"))
        f.addRow(self.ped)
        self.split = QtWidgets.QTimeEdit()
        self.split.setDisplayFormat("HH:mm:ss")
        self.split.setTime(QtCore.QTime(0, 0).addSecs(int(duration / 2)))
        f.addRow(tr("Split-night switch (from start)"), self.split)
        self.naps = QtWidgets.QLineEdit("0,2h,4h,6h,8h")
        self.naps.setToolTip(tr("Nap start times (from study start)"))
        f.addRow(tr("Nap start times"), self.naps)
        self.nap_len = QtWidgets.QSpinBox()
        self.nap_len.setRange(10, 60)
        self.nap_len.setValue(20)
        f.addRow("每次小睡时长(min)", self.nap_len)
        _bb(self, f)

    def params(self):
        k = self.kind.currentIndex()
        out = {"pediatric": self.ped.isChecked()}
        if k == 1:
            t = self.split.time()
            out["split_s"] = t.hour() * 3600 + t.minute() * 60 + t.second()
        if k in (4, 5):
            naps = []
            for tok in self.naps.text().split(","):
                tok = tok.strip().lower()
                if not tok:
                    continue
                v = float(tok[:-1]) * 3600 if tok.endswith("h") else float(tok[:-1]) * 60 if tok.endswith("m") else float(tok)
                naps.append((v, self.nap_len.value() * 60))
            out["naps"] = naps
            out["nap_mode"] = "MSLT" if k == 4 else "MWT"
        return out


# ------------------------------------------------------------------ 频谱
class SpectrumWindow(QtWidgets.QDialog):
    """当前窗口 FFT 功率谱 + 整夜时频图（Spectrogram）+ δ/θ/α/σ/β 功率趋势。"""

    def __init__(self, rec, ch_name, t0, win, hyp=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{tr('Spectrum Analysis (FFT / Spectrogram)…')} — {ch_name}")
        self.resize(1100, 750)
        s = rec.signals[ch_name]
        x = to_microvolts(s)
        fs = s.fs
        lay = QtWidgets.QVBoxLayout(self)
        glw = pg.GraphicsLayoutWidget()
        glw.setBackground("w")
        lay.addWidget(glw)
        # 1) 当前窗口 PSD
        seg = x[int(t0 * fs): int((t0 + win) * fs)]
        p1 = glw.addPlot(row=0, col=0, title=f"功率谱 {fmt_hms(t0)} 起 {win:.0f}s")
        if len(seg) > fs * 2:
            f, p = ss.welch(seg - seg.mean(), fs, nperseg=int(min(len(seg), 4 * fs)))
            m = f <= min(40, fs / 2)
            p1.plot(f[m], 10 * np.log10(p[m] + 1e-12), pen=pg.mkPen((20, 60, 160), width=2))
            for lo, hi, c in ((0.5, 4, (60, 60, 200, 30)), (4, 8, (60, 180, 60, 30)), (8, 12, (230, 160, 0, 30)),
                              (11, 16, (200, 0, 200, 25)), (16, 30, (200, 50, 50, 25))):
                p1.addItem(pg.LinearRegionItem((lo, hi), movable=False, brush=c))
        p1.setLabel("bottom", "Hz")
        p1.setLabel("left", "dB µV²/Hz")
        # 2) 整夜频谱图（每 30 s）
        n_ep = int(len(x) / fs // EPOCH)
        nper = int(min(4 * fs, EPOCH * fs))
        ep = x[: int(n_ep * EPOCH * fs)].reshape(n_ep, -1)
        f, P = ss.welch(ep - ep.mean(axis=1, keepdims=True), fs, nperseg=nper, axis=1)
        m = f <= min(30, fs / 2)
        img = pg.ImageItem(10 * np.log10(P[:, m] + 1e-12))
        img.setColorMap(pg.colormap.get("viridis"))
        img.setRect(QtCore.QRectF(0, 0, n_ep * EPOCH / 3600, f[m][-1]))
        p2 = glw.addPlot(row=1, col=0, title="整夜时频图 (0–30 Hz)")
        p2.addItem(img)
        p2.setLabel("bottom", "小时")
        p2.setLabel("left", "Hz")
        # 3) 频段相对功率趋势
        p3 = glw.addPlot(row=2, col=0, title="频段相对功率")
        p3.addLegend()
        trapz = getattr(np, "trapezoid", None) or np.trapz   # 梯形积分；不能叫 tr，会遮住翻译函数 tr()
        tot = trapz(P[:, (f >= 0.5) & (f <= 30)], f[(f >= 0.5) & (f <= 30)], axis=1) + 1e-12
        th = np.arange(n_ep) * EPOCH / 3600
        for name, lo, hi, c in (("δ", 0.5, 4, (40, 40, 200)), ("θ", 4, 8, (40, 160, 40)), ("α", 8, 12, (230, 150, 0)),
                                ("σ", 11, 16, (190, 0, 190)), ("β", 16, 30, (200, 40, 40))):
            mm = (f >= lo) & (f < hi)
            v = trapz(P[:, mm], f[mm], axis=1) / tot
            from scipy.ndimage import uniform_filter1d
            p3.plot(th, uniform_filter1d(v, 5), pen=pg.mkPen(c, width=1.5), name=name)
        p3.setXLink(p2)


# ------------------------------------------------------------------ 趋势
TREND_ABBR = {"SpO2": "SpO2 %", "心率": "HR bpm", "呼吸频率": "RR /min", "体位": "Pos", "CO2 (mmHg)": "CO2",
              "分钟通气 %eupnea": "MV %", "胸腹相位角(°)": "Phase °", "脉搏波幅度%": "PWA %", "PTT (ms)": "PTT ms",
              "血压趋势 Δ(mmHg)": "ΔBP", "PAP 压力": "PAP"}


class TrendWindow(QtWidgets.QDialog):
    """整夜趋势：伪迹/开关灯范围外置空并灰色遮罩；事件或标记修改后由主窗口调用 refresh() 实时更新。"""
    jumpTo = QtCore.Signal(float)

    def __init__(self, result, parent=None, rec=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Overnight Trends…"))
        self.resize(1200, 800)
        self.setModal(False)
        self.rec = rec
        lay = QtWidgets.QVBoxLayout(self)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground("w")
        lay.addWidget(self.glw)
        self.glw.scene().sigMouseClicked.connect(self._click)
        self.refresh(result)

    def refresh(self, result):
        self.result = result
        self.glw.clear()
        self.plots = []
        first = None
        names = [k for k in result.trends if not k.startswith("_")]
        fsz = "9pt" if len(names) <= 6 else "8pt" if len(names) <= 10 else "7pt"
        excl = []
        if self.rec is not None:
            from ..analysis.pipeline import valid_masks
            from ..utils import runs
            g, _ = valid_masks(result.events, self.rec.duration)
            excl = [(a / 3600, b / 3600) for a, b in runs(~g)]
        for i, name in enumerate(names):
            t, v = result.trends[name]
            t = np.asarray(t, float) / 3600
            v = np.asarray(v, float)
            p = self.glw.addPlot(row=i, col=0)
            p.setMenuEnabled(False)
            p.hideButtons()
            la = p.getAxis("left")
            la.setWidth(44)
            la.setStyle(tickFont=QtGui.QFont("Arial", 7), tickTextOffset=2, maxTickLevel=0)
            p.setLabel("left", TREND_ABBR.get(name, name[:8]), **{"font-size": fsz})
            ok = np.isfinite(v)
            if ok.sum() > 10:
                lo, hi = np.percentile(v[ok], [1, 99])
                pad = (hi - lo) * 0.1 + 1e-6
                p.setYRange(lo - pad, hi + pad, padding=0)
            if len(v) > 4000:
                k = len(v) // 2000
                v, t = v[::k], t[::k]
            p.plot(t, v, connect="finite", pen=pg.mkPen((30, 70, 150), width=1))
            for x0, x1 in excl:
                r = pg.LinearRegionItem((x0, x1), movable=False, brush=pg.mkBrush(120, 120, 120, 70), pen=pg.mkPen(None))
                r.setZValue(-10)
                p.addItem(r)
            p.showGrid(x=True, alpha=0.2)
            if i < len(names) - 1:
                p.getAxis("bottom").setStyle(showValues=False)
            else:
                p.setLabel("bottom", "h")
            if first:
                p.setXLink(first)
            first = first or p
            self.plots.append(p)
        self.glw.ci.layout.setSpacing(0)

    def _click(self, ev):
        for p in self.plots:
            if p.sceneBoundingRect().contains(ev.scenePos()):
                self.jumpTo.emit(p.vb.mapSceneToView(ev.scenePos()).x() * 3600)
                return


# ------------------------------------------------------------------ 判读一致性
class InterScorerDialog(QtWidgets.QDialog):
    def __init__(self, res, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Inter-Scorer Agreement / κ…"))
        self.resize(640, 520)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel(f"比较帧数 {res['epochs']}　一致率 {res['agreement_pct']:.1f}%　Cohen κ = {res['kappa']:.3f}"))
        t = QtWidgets.QTableWidget(5, 5)
        lab = ["W", "N1", "N2", "N3", "R"]
        t.setHorizontalHeaderLabels([f"B:{x}" for x in lab])
        t.setVerticalHeaderLabels([f"A:{x}" for x in lab])
        for i in range(5):
            for j in range(5):
                it = QtWidgets.QTableWidgetItem(str(res["confusion"][i][j]))
                if i == j:
                    it.setBackground(pg.mkColor(200, 235, 200))
                t.setItem(i, j, it)
        lay.addWidget(t)
        if "events" in res:
            te = QtWidgets.QTableWidget(len(res["events"]), 4)
            te.setHorizontalHeaderLabels(["事件", "A 数量", "B 数量", "F1"])
            for i, (k, v) in enumerate(res["events"].items()):
                for j, x in enumerate((EVENT_CN.get(k, k), v["n1"], v["n2"], f"{v['f1']:.2f}")):
                    te.setItem(i, j, QtWidgets.QTableWidgetItem(str(x)))
            lay.addWidget(te)


# ------------------------------------------------------------------ 表格型结果（PAP / MSLT / 分夜）
class TableDialog(QtWidgets.QDialog):
    def __init__(self, title, headers, rows, note="", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 400)
        lay = QtWidgets.QVBoxLayout(self)
        if note:
            lay.addWidget(QtWidgets.QLabel(note))
        t = QtWidgets.QTableWidget(len(rows), len(headers))
        t.setHorizontalHeaderLabels(headers)
        for i, r in enumerate(rows):
            for j, v in enumerate(r):
                t.setItem(i, j, QtWidgets.QTableWidgetItem("—" if v is None else (f"{v:.1f}" if isinstance(v, float) else str(v))))
        t.resizeColumnsToContents()
        lay.addWidget(t)


# ------------------------------------------------------------------ 自定义事件类型
CUSTOM_FILE = os.path.join(APPDIR, "custom_events.json")


def load_custom_events():
    if os.path.exists(CUSTOM_FILE):
        try:
            with open(CUSTOM_FILE, encoding="utf-8") as f:
                items = json.load(f)
            for d in items:
                EVENT_CN[d["key"]] = d["name"]
                EVENT_COLORS[d["key"]] = tuple(d["color"])
                EVENT_ROLE[d["key"]] = d.get("role", "")
        except Exception:
            pass


class CustomEventDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Custom Event Types…"))
        f = QtWidgets.QFormLayout(self)
        self.key = QtWidgets.QLineEdit()
        self.name = QtWidgets.QLineEdit()
        self.role = QtWidgets.QComboBox()
        from ..channels import ROLE_CN
        for k, v in ROLE_CN.items():
            self.role.addItem(v, k)
        self.color = QtWidgets.QPushButton("选择颜色")
        self._c = (0, 120, 255)
        self.color.clicked.connect(self._pick)
        f.addRow("英文代码", self.key)
        f.addRow("中文名称", self.name)
        f.addRow("显示在通道", self.role)
        f.addRow("颜色", self.color)
        _bb(self, f)

    def _pick(self):
        c = QtWidgets.QColorDialog.getColor()
        if c.isValid():
            self._c = (c.red(), c.green(), c.blue())
            self.color.setStyleSheet(f"background: rgb{self._c}")

    def save(self):
        k = self.key.text().strip()
        if not k:
            return
        items = []
        if os.path.exists(CUSTOM_FILE):
            with open(CUSTOM_FILE, encoding="utf-8") as f:
                items = json.load(f)
        items = [i for i in items if i["key"] != k] + [{"key": k, "name": self.name.text() or k,
                                                        "color": list(self._c), "role": self.role.currentData()}]
        with open(CUSTOM_FILE, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False)
        load_custom_events()


# ------------------------------------------------------------------ 检查数据库
DB_FILE = os.path.join(APPDIR, "studies.json")


def db_add(entry):
    items = []
    if os.path.exists(DB_FILE):
        with open(DB_FILE, encoding="utf-8") as f:
            items = json.load(f)
    items = [i for i in items if i.get("path") != entry.get("path")] + [entry]
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)


class DatabaseDialog(QtWidgets.QDialog):
    openPath = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Study Database…"))
        self.resize(900, 500)
        lay = QtWidgets.QVBoxLayout(self)
        h = QtWidgets.QHBoxLayout()
        self.q = QtWidgets.QLineEdit()
        self.q.setPlaceholderText("搜索姓名/病历号，或条件如  ahi>30  odi>15")
        self.q.textChanged.connect(self._fill)
        h.addWidget(self.q)
        lay.addLayout(h)
        self.t = QtWidgets.QTableWidget(0, 7)
        self.t.setHorizontalHeaderLabels(["日期", "姓名", "病历号", "AHI", "ODI", "最低SpO2", "文件"])
        self.t.cellDoubleClicked.connect(lambda r, c: self.openPath.emit(self.t.item(r, 6).text()))
        lay.addWidget(self.t)
        self.items = []
        if os.path.exists(DB_FILE):
            with open(DB_FILE, encoding="utf-8") as f:
                self.items = json.load(f)
        self._fill()

    def _fill(self):
        q = self.q.text().strip().lower()
        rows = []
        for it in self.items:
            ok = True
            for tok in q.split():
                _OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}
                for op in (">=", "<=", ">", "<"):
                    if op in tok:
                        k, v = tok.split(op, 1)
                        try:
                            x, v = float(it.get(k, float("nan"))), float(v)
                            ok &= _OPS[op](x, v)
                        except Exception:
                            ok = False
                        break
                else:
                    ok &= tok in (str(it.get("name", "")) + str(it.get("id", ""))).lower()
            if ok:
                rows.append(it)
        self.t.setRowCount(len(rows))
        for i, it in enumerate(rows):
            for j, k in enumerate(("date", "name", "id", "ahi", "odi", "spo2_min", "path")):
                v = it.get(k, "")
                self.t.setItem(i, j, QtWidgets.QTableWidgetItem(f"{v:.1f}" if isinstance(v, float) else str(v)))
