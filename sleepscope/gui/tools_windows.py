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


# ------------------------------------------------------------------ 检查数据库 / 统一打开窗口
from ..io.study_library import (  # noqa: E402
    DB_FILE,
    copy_study_entries,
    export_studies_csv,
    load_study_history,
    prune_missing_history,
    record_study_history,
    remove_history_paths,
    scan_data_directory,
)


def db_add(entry):
    """兼容旧调用：原子记录/更新历史打开或分析条目。"""
    record_study_history(entry, DB_FILE)


class _SortItem(QtWidgets.QTableWidgetItem):
    """支持按 UserRole 真实数值/时间戳排序的表格单元格。"""

    def __init__(self, text: str, sort_val=None):
        super().__init__(text)
        self._sort_val = sort_val

    def __lt__(self, other):
        if isinstance(other, _SortItem):
            a, b = self._sort_val, other._sort_val
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                return a < b
            if a is not None and b is None:
                return False
            if a is None and b is not None:
                return True
        return self.text().lower() < other.text().lower()


def _fmt_size_mb(size_bytes: int) -> str:
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def _match_query(it: dict, query: str) -> bool:
    q = (query or "").strip().lower()
    if not q:
        return True
    _OPS = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}
    hay = " ".join(str(it.get(k, "") or "") for k in ("name", "id", "display_name", "path", "open_path", "diagnosis")).lower()
    for tok in q.split():
        matched_op = False
        for op in (">=", "<=", ">", "<"):
            if op in tok:
                k, v = tok.split(op, 1)
                try:
                    raw = it.get(k)
                    if raw is None or raw == "":
                        return False
                    if not _OPS[op](float(raw), float(v)):
                        return False
                except (TypeError, ValueError):
                    return False
                matched_op = True
                break
        if not matched_op and tok not in hay:
            return False
    return True


def _norm_abs(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)) if path else ""


class DatabaseDialog(QtWidgets.QDialog):
    """统一「打开」弹窗：Tab 1 当前目录数据（支持多选/排序/回收站/拷贝/CSV），Tab 2 历史打开记录。"""

    openPath = QtCore.Signal(str)

    def __init__(
        self,
        parent=None,
        *,
        active_path: str = "",
        on_browse_file=None,
        on_open_external=None,
    ):
        super().__init__(parent)
        self._active_path = active_path or ""
        self._on_browse_file = on_browse_file
        self._on_open_external = on_open_external
        self._all_dir_rows: list[dict] = []
        self._shown_dir_rows: list[dict] = []
        self._all_hist_rows: list[dict] = []
        self._shown_hist_rows: list[dict] = []

        self.setWindowTitle(tr("Open"))
        self.resize(1040, 620)
        lay = QtWidgets.QVBoxLayout(self)

        # 顶部栏：搜索 + 辅助打开入口 + 刷新
        top = QtWidgets.QHBoxLayout()
        self.q = QtWidgets.QLineEdit()
        self.q.setPlaceholderText(tr("Search name / ID / file, or filter like ahi>15 odi>10"))
        self.q.textChanged.connect(self._apply_filter)
        top.addWidget(self.q, 1)
        if self._on_browse_file is not None:
            btn_browse = QtWidgets.QPushButton(tr("Browse Local File…"))
            btn_browse.clicked.connect(self._trigger_browse_file)
            top.addWidget(btn_browse)
        if self._on_open_external is not None:
            btn_ext = QtWidgets.QPushButton(tr("External Device…"))
            btn_ext.clicked.connect(self._trigger_external)
            top.addWidget(btn_ext)
        btn_refresh = QtWidgets.QPushButton(tr("Refresh"))
        btn_refresh.clicked.connect(self.reload_all)
        top.addWidget(btn_refresh)
        lay.addLayout(top)

        self.tabs = QtWidgets.QTabWidget()
        lay.addWidget(self.tabs, 1)

        # -------- Tab 1: 当前目录数据 --------
        w_cur = QtWidgets.QWidget()
        vl_cur = QtWidgets.QVBoxLayout(w_cur)
        vl_cur.setContentsMargins(6, 6, 6, 6)

        self.cur_table = QtWidgets.QTableWidget(0, 10)
        self.cur_table.setHorizontalHeaderLabels([
            "", tr("Medical Record ID"), tr("Name"), tr("Recording Date"), tr("Size"),
            tr("Status"), "AHI", "ODI", tr("Lowest SpO2"), tr("File / Folder"),
        ])
        self.cur_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.cur_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.cur_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cur_table.setAlternatingRowColors(True)
        self.cur_table.verticalHeader().hide()
        self.cur_table.horizontalHeader().setStretchLastSection(True)
        self.cur_table.setColumnWidth(0, 32)
        self.cur_table.setSortingEnabled(True)
        self.cur_table.horizontalHeader().setSortIndicator(3, QtCore.Qt.DescendingOrder)
        self.cur_table.cellDoubleClicked.connect(self._open_cur_row)
        vl_cur.addWidget(self.cur_table, 1)

        cur_btns = QtWidgets.QHBoxLayout()
        btn_sel_all = QtWidgets.QPushButton(tr("Select All"))
        btn_sel_all.clicked.connect(lambda: self._set_all_checked(True))
        btn_sel_none = QtWidgets.QPushButton(tr("Select None"))
        btn_sel_none.clicked.connect(lambda: self._set_all_checked(False))
        btn_copy = QtWidgets.QPushButton(tr("Copy Selected…"))
        btn_copy.clicked.connect(self._copy_selected)
        btn_csv_cur = QtWidgets.QPushButton(tr("Export CSV…"))
        btn_csv_cur.clicked.connect(lambda: self._export_csv(self._checked_or_shown_dir_rows()))
        btn_trash = QtWidgets.QPushButton(tr("Move to Trash"))
        btn_trash.setStyleSheet("QPushButton{color:#b00020;}")
        btn_trash.clicked.connect(self._trash_selected)
        btn_open_cur = QtWidgets.QPushButton(tr("Open Selected"))
        btn_open_cur.setDefault(True)
        btn_open_cur.clicked.connect(lambda: self._open_cur_row(self.cur_table.currentRow(), 0))
        self.cur_count = QtWidgets.QLabel("")
        self.cur_count.setStyleSheet("color:#666;font-size:8.5pt;")
        cur_btns.addWidget(btn_sel_all)
        cur_btns.addWidget(btn_sel_none)
        cur_btns.addWidget(btn_copy)
        cur_btns.addWidget(btn_csv_cur)
        cur_btns.addWidget(btn_trash)
        cur_btns.addSpacing(8)
        cur_btns.addWidget(self.cur_count)
        cur_btns.addStretch(1)
        cur_btns.addWidget(btn_open_cur)
        vl_cur.addLayout(cur_btns)

        dir_bar = QtWidgets.QHBoxLayout()
        self.dir_label = QtWidgets.QLabel()
        self.dir_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.dir_label.setStyleSheet("color:#555;font-size:8.5pt;")
        btn_chg_dir = QtWidgets.QPushButton(tr("Change…"))
        btn_chg_dir.clicked.connect(self._change_data_dir)
        btn_rst_dir = QtWidgets.QPushButton(tr("Default"))
        btn_rst_dir.clicked.connect(self._reset_data_dir)
        dir_bar.addWidget(self.dir_label, 1)
        dir_bar.addWidget(btn_chg_dir)
        dir_bar.addWidget(btn_rst_dir)
        vl_cur.addLayout(dir_bar)
        self.tabs.addTab(w_cur, tr("Current Folder"))

        # -------- Tab 2: 历史打开记录 --------
        w_hist = QtWidgets.QWidget()
        vl_hist = QtWidgets.QVBoxLayout(w_hist)
        vl_hist.setContentsMargins(6, 6, 6, 6)

        self.hist_table = QtWidgets.QTableWidget(0, 7)
        self.hist_table.setHorizontalHeaderLabels([
            tr("Date"), tr("Medical Record ID"), tr("Name"), "AHI", "ODI", tr("Lowest SpO2"), tr("File Path"),
        ])
        self.hist_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.hist_table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.hist_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.hist_table.setAlternatingRowColors(True)
        self.hist_table.verticalHeader().hide()
        self.hist_table.horizontalHeader().setStretchLastSection(True)
        self.hist_table.setSortingEnabled(True)
        self.hist_table.horizontalHeader().setSortIndicator(0, QtCore.Qt.DescendingOrder)
        self.hist_table.cellDoubleClicked.connect(self._open_hist_row)
        vl_hist.addWidget(self.hist_table, 1)

        hist_btns = QtWidgets.QHBoxLayout()
        btn_csv_hist = QtWidgets.QPushButton(tr("Export CSV…"))
        btn_csv_hist.clicked.connect(lambda: self._export_csv(self._shown_hist_rows))
        btn_rm_hist = QtWidgets.QPushButton(tr("Remove Selected"))
        btn_rm_hist.clicked.connect(self._remove_selected_history)
        btn_prune = QtWidgets.QPushButton(tr("Clean Missing"))
        btn_prune.clicked.connect(self._prune_missing)
        btn_open_hist = QtWidgets.QPushButton(tr("Open Selected"))
        btn_open_hist.clicked.connect(lambda: self._open_hist_row(self.hist_table.currentRow(), 0))
        hist_btns.addWidget(btn_csv_hist)
        hist_btns.addWidget(btn_rm_hist)
        hist_btns.addWidget(btn_prune)
        hist_btns.addStretch(1)
        hist_btns.addWidget(btn_open_hist)
        vl_hist.addLayout(hist_btns)
        self.tabs.addTab(w_hist, tr("Recent History"))

        self.reload_all()

    def _trigger_browse_file(self):
        fn = self._on_browse_file
        self.reject()
        if fn is not None:
            fn()

    def _trigger_external(self):
        fn = self._on_open_external
        self.reject()
        if fn is not None:
            fn()

    def _current_data_dir(self) -> str:
        from ..io.sleepscreen_usb import get_download_dir
        return get_download_dir()

    def _change_data_dir(self):
        from ..io.sleepscreen_usb import set_download_dir
        cur = self._current_data_dir()
        d = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Data Folder"), cur if os.path.isdir(cur) else "")
        if not d:
            return
        set_download_dir(d)
        self.reload_all()

    def _reset_data_dir(self):
        from ..io.sleepscreen_usb import set_download_dir
        set_download_dir(None)
        self.reload_all()

    def reload_all(self):
        data_dir = self._current_data_dir()
        self.dir_label.setText(tr("Data folder: {path}", path=data_dir))
        self.dir_label.setToolTip(data_dir)
        self._all_hist_rows = load_study_history(DB_FILE)
        self._all_dir_rows = scan_data_directory(data_dir, self._all_hist_rows)
        self._apply_filter()

    def _apply_filter(self):
        q = self.q.text()
        self._shown_dir_rows = [r for r in self._all_dir_rows if _match_query(r, q)]
        self._shown_hist_rows = [r for r in self._all_hist_rows if _match_query(r, q)]
        self._fill_cur_table()
        self._fill_hist_table()

    def _fill_cur_table(self):
        sort_col = self.cur_table.horizontalHeader().sortIndicatorSection()
        sort_ord = self.cur_table.horizontalHeader().sortIndicatorOrder()
        self.cur_table.setSortingEnabled(False)
        self.cur_table.setRowCount(len(self._shown_dir_rows))
        for i, r in enumerate(self._shown_dir_rows):
            chk = QtWidgets.QTableWidgetItem("")
            chk.setFlags(QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
            chk.setCheckState(QtCore.Qt.Unchecked)
            chk.setData(QtCore.Qt.UserRole, r)
            self.cur_table.setItem(i, 0, chk)
            self.cur_table.setItem(i, 1, _SortItem(r.get("id", ""), r.get("id", "")))
            self.cur_table.setItem(i, 2, _SortItem(r.get("name", ""), r.get("name", "")))
            self.cur_table.setItem(i, 3, _SortItem(r.get("date", ""), r.get("sort_ts", 0.0)))
            sz_b = int(r.get("size_bytes", 0) or 0)
            self.cur_table.setItem(i, 4, _SortItem(_fmt_size_mb(sz_b), sz_b))
            st_raw = r.get("status", "Not Analyzed")
            st_item = _SortItem(tr(st_raw), st_raw)
            if st_raw == "Reported":
                st_item.setForeground(QtGui.QColor("#0a7d32"))
            elif st_raw == "Analyzed":
                st_item.setForeground(QtGui.QColor("#1d4ed8"))
            else:
                st_item.setForeground(QtGui.QColor("#6b7280"))
            self.cur_table.setItem(i, 5, st_item)
            for col_idx, key in ((6, "ahi"), (7, "odi"), (8, "spo2_min")):
                val = r.get(key)
                txt = f"{val:.1f}" if isinstance(val, (int, float)) else "—"
                it = _SortItem(txt, val if isinstance(val, (int, float)) else None)
                it.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                self.cur_table.setItem(i, col_idx, it)
            nm_it = _SortItem(r.get("display_name", ""), r.get("display_name", ""))
            nm_it.setToolTip(r.get("open_path", ""))
            self.cur_table.setItem(i, 9, nm_it)
        self.cur_table.resizeColumnsToContents()
        self.cur_table.setColumnWidth(0, 32)
        self.cur_table.setSortingEnabled(True)
        self.cur_table.sortItems(sort_col if sort_col >= 1 else 3, sort_ord)
        self.cur_count.setText(tr("{n} item(s)", n=len(self._shown_dir_rows)))

    def _fill_hist_table(self):
        sort_col = self.hist_table.horizontalHeader().sortIndicatorSection()
        sort_ord = self.hist_table.horizontalHeader().sortIndicatorOrder()
        self.hist_table.setSortingEnabled(False)
        self.hist_table.setRowCount(len(self._shown_hist_rows))
        for i, it in enumerate(self._shown_hist_rows):
            path = str(it.get("path", "") or "")
            exists = bool(path and os.path.exists(path))
            date_s = str(it.get("date", "") or it.get("opened_at", "")[:19].replace("T", " "))
            row_items = [
                _SortItem(date_s, date_s),
                _SortItem(str(it.get("id", "") or "")),
                _SortItem(str(it.get("name", "") or "")),
            ]
            for key in ("ahi", "odi", "spo2_min"):
                val = it.get(key)
                fv = float(val) if isinstance(val, (int, float)) else None
                si = _SortItem(f"{fv:.1f}" if fv is not None else "—", fv)
                si.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                row_items.append(si)
            p_item = _SortItem(path, path)
            p_item.setData(QtCore.Qt.UserRole, path)
            if not exists:
                p_item.setToolTip(tr("Path not found"))
            row_items.append(p_item)
            for j, cell in enumerate(row_items):
                if not exists:
                    cell.setForeground(QtGui.QColor("#9ca3af"))
                self.hist_table.setItem(i, j, cell)
        self.hist_table.resizeColumnsToContents()
        self.hist_table.setSortingEnabled(True)
        self.hist_table.sortItems(sort_col if sort_col >= 0 else 0, sort_ord)

    def _set_all_checked(self, checked: bool):
        state = QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked
        for i in range(self.cur_table.rowCount()):
            it = self.cur_table.item(i, 0)
            if it is not None:
                it.setCheckState(state)

    def _checked_dir_rows(self) -> list[dict]:
        out: list[dict] = []
        for i in range(self.cur_table.rowCount()):
            it = self.cur_table.item(i, 0)
            if it is not None and it.checkState() == QtCore.Qt.Checked:
                data = it.data(QtCore.Qt.UserRole)
                if isinstance(data, dict):
                    out.append(data)
        return out

    def _checked_or_shown_dir_rows(self) -> list[dict]:
        chk = self._checked_dir_rows()
        if chk:
            return chk
        return list(self._shown_dir_rows)

    def _open_cur_row(self, row: int, _col: int):
        if row < 0:
            return
        it = self.cur_table.item(row, 0)
        data = it.data(QtCore.Qt.UserRole) if it is not None else None
        if isinstance(data, dict) and data.get("open_path"):
            path = str(data["open_path"])
            self.accept()
            self.openPath.emit(path)

    def _open_hist_row(self, row: int, _col: int):
        if row < 0:
            return
        it = self.hist_table.item(row, 6)
        path = str(it.data(QtCore.Qt.UserRole) or it.text()) if it is not None else ""
        if path:
            self.accept()
            self.openPath.emit(path)

    def _copy_selected(self):
        entries = self._checked_dir_rows()
        if not entries:
            QtWidgets.QMessageBox.information(self, tr("Copy Selected…"), tr("Please check at least one recording first."))
            return
        dst = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Select Destination Folder"), "")
        if not dst:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            copied, errs = copy_study_entries(entries, dst)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if errs:
            QtWidgets.QMessageBox.warning(
                self, tr("Copy Selected…"),
                tr("Copied {n} item(s), {e} error(s):\n{detail}", n=copied, e=len(errs), detail="\n".join(errs[:6])),
            )
        else:
            QtWidgets.QMessageBox.information(
                self, tr("Copy Selected…"), tr("Copied {n} item(s) to:\n{dst}", n=copied, dst=dst),
            )

    def _trash_selected(self):
        entries = self._checked_dir_rows()
        if not entries:
            QtWidgets.QMessageBox.information(self, tr("Move to Trash"), tr("Please check at least one recording first."))
            return
        active_norm = _norm_abs(self._active_path)
        for ent in entries:
            mp = _norm_abs(str(ent.get("manage_path", "")))
            op = _norm_abs(str(ent.get("open_path", "")))
            if active_norm and (active_norm == mp or active_norm == op or (mp and active_norm.startswith(mp + os.sep))):
                QtWidgets.QMessageBox.warning(
                    self, tr("Move to Trash"),
                    tr("Cannot delete the currently open recording:\n{name}\nPlease close it first.",
                       name=ent.get("display_name", "")),
                )
                return

        total_bytes = sum(int(e.get("size_bytes", 0) or 0) for e in entries)
        preview = "\n".join(f"• {e.get('display_name', '')}" for e in entries[:8])
        if len(entries) > 8:
            preview += f"\n… (+{len(entries) - 8})"
        resp = QtWidgets.QMessageBox.question(
            self, tr("Move to Trash"),
            tr("Move {n} selected item(s) ({sz}) to Trash?\n\n{items}",
               n=len(entries), sz=_fmt_size_mb(total_bytes), items=preview),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if resp != QtWidgets.QMessageBox.Yes:
            return

        import shutil
        deleted_paths: list[str] = []
        errors: list[str] = []
        for ent in entries:
            mp = str(ent.get("manage_path") or ent.get("open_path") or "")
            if not mp or not os.path.exists(mp):
                continue
            ok = QtCore.QFile.moveToTrash(mp)
            if ok:
                deleted_paths.append(mp)
            else:
                perm = QtWidgets.QMessageBox.question(
                    self, tr("Move to Trash"),
                    tr("Could not move to Trash:\n{path}\nPermanently delete it instead?", path=mp),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No,
                )
                if perm == QtWidgets.QMessageBox.Yes:
                    try:
                        if os.path.isdir(mp):
                            shutil.rmtree(mp)
                        else:
                            os.remove(mp)
                        deleted_paths.append(mp)
                    except OSError as ex:
                        errors.append(f"{os.path.basename(mp)}: {ex}")
                else:
                    errors.append(f"{os.path.basename(mp)}: skipped")

        if deleted_paths:
            remove_history_paths(deleted_paths, DB_FILE)
        self.reload_all()
        if errors:
            QtWidgets.QMessageBox.warning(
                self, tr("Move to Trash"),
                tr("Removed {n} item(s), {e} error(s):\n{detail}",
                   n=len(deleted_paths), e=len(errors), detail="\n".join(errors[:6])),
            )

    def _export_csv(self, rows: list[dict]):
        if not rows:
            QtWidgets.QMessageBox.information(self, tr("Export CSV…"), tr("No records to export."))
            return
        default_p = os.path.join(self._current_data_dir(), "studies_summary.csv")
        out_p, _ = QtWidgets.QFileDialog.getSaveFileName(self, tr("Export CSV…"), default_p, "CSV (*.csv)")
        if not out_p:
            return
        try:
            n = export_studies_csv(out_p, rows)
        except OSError as ex:
            QtWidgets.QMessageBox.critical(self, tr("Export CSV…"), str(ex))
            return
        QtWidgets.QMessageBox.information(
            self, tr("Export CSV…"), tr("Exported {n} record(s) to:\n{path}", n=n, path=out_p),
        )

    def _remove_selected_history(self):
        rows = sorted({i.row() for i in self.hist_table.selectedIndexes()})
        if not rows:
            return
        targets = []
        for r in rows:
            it = self.hist_table.item(r, 6)
            if it is not None:
                p = str(it.data(QtCore.Qt.UserRole) or it.text())
                if p:
                    targets.append(p)
        if not targets:
            return
        remove_history_paths(targets, DB_FILE)
        self.reload_all()

    def _prune_missing(self):
        removed = prune_missing_history(DB_FILE)
        self.reload_all()
        QtWidgets.QMessageBox.information(
            self, tr("Clean Missing"), tr("Removed {n} missing record(s).", n=removed),
        )
