"""主窗口。"""
from __future__ import annotations

import os

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .. import __version__
from ..analysis import analyze, recompute_metrics
from ..channels import auto_map
from ..io.edf import read_edf, write_edf
from ..i18n import tr
from ..io.project import export_events_csv, load_scoring, load_view_preset, save_scoring, save_view_preset
from ..model import EPOCH, EVENT_CN, AnalysisResult, event_abbr, event_color, event_name, stage_name
from ..utils import fmt_hms
from .dialogs import AnalysisDialog, ChannelManagerDialog, ChannelMapDialog, ReportDialog, Worker
from .overview import OverviewView
from .tools_windows import (CustomEventDialog, DatabaseDialog, InterScorerDialog, PatientDialog,
                            SpectrumWindow, StudyDialog, TableDialog, TrendWindow, db_add,
                            load_custom_events)
from .waveform import WaveformView

WINDOWS = [5, 10, 15, 30, 60, 120, 300, 600, 0]          # 0 = 整夜 all
WIN_LABEL = {5: "5 秒", 10: "10 秒", 15: "15 秒", 30: "30 秒", 60: "1 分", 120: "2 分",
             300: "5 分", 600: "10 分", 0: "全部"}
ROLE_ORDER = ["eeg", "eog", "emg_chin", "ecg", "flow", "thorax", "abdomen", "spo2", "pulse",
              "snore", "leg", "position", "pleth", "etco2", "cpap", "thermistor", "temp"]
METRIC_ROWS = [
    ("tst_min", "总睡眠时间 (min)"), ("sleep_efficiency", "睡眠效率 (%)"),
    ("sleep_latency_min", "入睡潜伏期 (min)"), ("rem_latency_min", "REM 潜伏期 (min)"),
    ("waso_min", "WASO (min)"), ("n1_pct", "N1 (%)"), ("n2_pct", "N2 (%)"), ("n3_pct", "N3 (%)"),
    ("rem_pct", "REM (%)"), ("ahi", "AHI (次/h)"), ("severity", "严重程度"), ("reliability", "评分可信度"), ("oai", "阻塞性暂停指数"),
    ("cai", "中枢性暂停指数"), ("mai", "混合性暂停指数"), ("hi", "低通气指数"), ("rdi", "RDI"),
    ("ahi_rem", "REM AHI"), ("ahi_nrem", "NREM AHI"), ("odi", "ODI (次/h)"),
    ("spo2_mean", "平均 SpO2 (%)"), ("spo2_min", "最低 SpO2 (%)"), ("t90_min", "T90 (min)"),
    ("hypoxic_burden", "缺氧负荷 (%·min/h)"), ("arousal_index", "觉醒指数"), ("plmi", "PLM 指数"),
    ("snore_index", "鼾声指数"), ("hr_mean", "平均心率"), ("sdnn_ms", "SDNN (ms)"), ("rmssd_ms", "RMSSD (ms)"),
    ("oahi", "阻塞性 AHI (OA+MA+OH)"), ("cahi", "中枢性 AHI (CA+CH)"), ("ahi_desat_only", "AHI(仅≥3%氧减)"),
    ("ventilatory_burden", "通气负荷 (%eupnea·min/h)"), ("csr_min", "潮式呼吸 (min)"),
    ("phase_angle_mean", "胸腹相位角均值 (°)"), ("co2_max", "最高 CO2 (mmHg)"), ("co2_gt50_min", "CO2>50 时间 (min)"),
    ("autonomic_arousal_index", "自主神经觉醒指数"), ("ptt_mean_ms", "PTT 均值 (ms)"),
    ("lf_hf", "HRV LF/HF"), ("af_suspect_min", "疑似房颤 (min)"), ("asystole_n", "停搏次数"),
    ("bruxism_index", "磨牙指数"), ("rswa_phasic_pct", "RSWA 时相性 (%)"), ("rswa_tonic_pct", "RSWA 紧张性 (%)"),
    ("cap_rate_pct", "CAP 率 (%)"), ("snore_time_min", "打鼾时间 (min)"), ("pap_optimal", "建议 PAP 压力"),
]


# 事件分类（右侧事件列表）
EVENT_CATS = [
    ("All", None),
    ("System Events (lights/artifact)", ("Lights Off", "Lights On", "Artifact", "Manual", "Custom")),
    ("Respiratory", ("Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Apnea", "Hypopnea", "RERA",
              "Cheyne-Stokes", "Periodic Breathing", "Hypoventilation")),
    ("SpO2", ("Desaturation",)),
    ("Arousal", ("Arousal", "Autonomic Arousal")),
    ("Limb Movement / EMG", ("Limb Movement", "PLM", "Bruxism", "RSWA")),
    ("Cardiac", ("Bradycardia", "Tachycardia", "Atrial Fibrillation", "Asystole")),
    ("Snore / Position", ("Snore", "Body Position Change")),
]

# 右侧面板：短名称 + 悬停显示全称
METRIC_ABBR = {lab: (ab, lab) for lab, ab in [
    ("总睡眠时间 (min)", "TST"), ("睡眠效率 (%)", "SE %"), ("入睡潜伏期 (min)", "SL"), ("REM 潜伏期 (min)", "REM-L"),
    ("WASO (min)", "WASO"), ("N1 (%)", "N1 %"), ("N2 (%)", "N2 %"), ("N3 (%)", "N3 %"), ("REM (%)", "REM %"),
    ("AHI (次/h)", "AHI"), ("严重程度", "Sev."), ("评分可信度", "Rel."), ("阻塞性暂停指数", "OAI"), ("中枢性暂停指数", "CAI"),
    ("混合性暂停指数", "MAI"), ("低通气指数", "HI"), ("RDI", "RDI"), ("REM AHI", "AHI-R"), ("NREM AHI", "AHI-NR"),
    ("ODI (次/h)", "ODI"), ("平均 SpO2 (%)", "SpO2 avg"), ("最低 SpO2 (%)", "SpO2 min"), ("T90 (min)", "T90"),
    ("缺氧负荷 (%·min/h)", "HB"), ("觉醒指数", "ArI"), ("PLM 指数", "PLMI"), ("鼾声指数", "SnI"),
    ("平均心率", "HR avg"), ("SDNN (ms)", "SDNN"), ("RMSSD (ms)", "RMSSD"),
    ("阻塞性 AHI (OA+MA+OH)", "oAHI"), ("中枢性 AHI (CA+CH)", "cAHI"), ("AHI(仅≥3%氧减)", "AHI3%"),
    ("通气负荷 (%eupnea·min/h)", "VB"), ("潮式呼吸 (min)", "CSR"), ("胸腹相位角均值 (°)", "Phase"),
    ("最高 CO2 (mmHg)", "CO2 max"), ("CO2>50 时间 (min)", "CO2>50"), ("自主神经觉醒指数", "AArI"),
    ("PTT 均值 (ms)", "PTT"), ("HRV LF/HF", "LF/HF"), ("疑似房颤 (min)", "AF min"), ("停搏次数", "Asys"),
    ("磨牙指数", "BrxI"), ("RSWA 时相性 (%)", "RSWA-p"), ("RSWA 紧张性 (%)", "RSWA-t"), ("CAP 率 (%)", "CAP %"),
    ("打鼾时间 (min)", "Snore min"), ("建议 PAP 压力", "PAP opt")]}
for _p, _a in (("仰卧", "Sup"), ("左侧", "Left"), ("右侧", "Right"), ("俯卧", "Prone"), ("直立", "Up")):
    METRIC_ABBR[f"{_p} AHI"] = (f"AHI-{_a}", f"{_p} AHI")


def _compact_table(t):
    """紧凑表格：小字号、窄行高、列宽随内容自适应、无行号。"""
    from ._font import cjk_font
    f = QtGui.QFont(cjk_font(), 8)
    t.setFont(f)
    t.horizontalHeader().setFont(f)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(18)
    t.horizontalHeader().setMinimumSectionSize(30)
    t.horizontalHeader().setStretchLastSection(True)
    t.setWordWrap(False)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)


class _ReliabilityBanner(QtWidgets.QFrame):
    """自动评分可信度提示条（绿/橙/红三色，可关闭，含快捷生成报告按钮）。"""

    reportRequested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ReliabilityBanner")
        self.setFixedHeight(36)
        self._dismissed = False
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(10, 2, 8, 2)
        lay.setSpacing(8)
        self.lbl_score = QtWidgets.QLabel()
        self.lbl_score.setStyleSheet("font-weight:700;font-size:11pt;color:#fff;")
        self.lbl_msg = QtWidgets.QLabel()
        self.lbl_msg.setStyleSheet("font-size:8.5pt;color:#fff;")
        self.lbl_msg.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.btn_report = QtWidgets.QPushButton(tr("Generate Report"))
        self.btn_report.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_report.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,0.22);border:1px solid rgba(255,255,255,0.8);"
            "color:#fff;border-radius:3px;padding:2px 10px;font-size:8.5pt;}"
            "QPushButton:hover{background:rgba(255,255,255,0.38);}"
        )
        self.btn_report.clicked.connect(self.reportRequested.emit)
        btn_close = QtWidgets.QToolButton()
        btn_close.setText("✕")
        btn_close.setAutoRaise(True)
        btn_close.setStyleSheet("QToolButton{color:#fff;font-weight:700;padding:0 4px;}")
        btn_close.clicked.connect(self._dismiss)
        lay.addWidget(self.lbl_score)
        lay.addWidget(self.lbl_msg, 1)
        lay.addWidget(self.btn_report)
        lay.addWidget(btn_close)
        self.hide()

    def _dismiss(self):
        self._dismissed = True
        self.hide()

    def reset(self):
        self._dismissed = False
        self.hide()

    def show_detail(self, detail: dict | None, *, force: bool = False):
        if not detail:
            self.hide()
            return
        if self._dismissed and not force:
            return
        if force:
            self._dismissed = False
        score = int(detail.get("score", 0))
        level = detail.get("level", "high")
        if level == "high":
            bg = "#1e7e46"
            tag = tr("High")
        elif level == "medium":
            bg = "#c96f14"
            tag = tr("Moderate")
        else:
            bg = "#b42318"
            tag = tr("Low")
        self.setStyleSheet(f"QFrame#ReliabilityBanner{{background:{bg};border-bottom:1px solid rgba(0,0,0,0.15);}}")
        self.lbl_score.setText(f"{tr('QC')} {score}")
        parts = [f"[{tag}]", tr("{h:.1f}h valid", h=float(detail.get("analysis_h", 0.0)))]
        if detail.get("overlap_pct") is not None:
            parts.append(tr("Flow∩SpO2 {p:.0f}%", p=float(detail["overlap_pct"])))
        reasons = detail.get("reasons") or []
        if reasons:
            shown = " · ".join(reasons[:2])
            if len(reasons) > 2:
                shown += f" (+{len(reasons) - 2})"
            parts.append(shown)
        else:
            parts.append(detail.get("advice", ""))
        self.lbl_msg.setText("  |  ".join(p for p in parts if p))
        self.setToolTip(
            detail.get("advice", "") + ("\n" + "\n".join(f"• {r}" for r in reasons) if reasons else "")
        )
        self.show()


class _DeviceProbeThread(QtCore.QThread):
    probed = QtCore.Signal(object)

    def __init__(self, port_hint=None, parent=None):
        super().__init__(parent)
        self._port_hint = port_hint

    def run(self):
        try:
            from ..io.sleepscreen_usb import probe_and_sync_device
            snap = probe_and_sync_device(auto_sync=True, port_hint=self._port_hint)
        except Exception:
            snap = None
        self.probed.emit(snap)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"SleepScope {__version__}")
        self.resize(1500, 950)
        self.rec = None
        self.result = None
        self.mapping = {}
        self.rule = "3A"
        self.dirty = False
        self.study = {}
        self.patient = {}
        self.reference = None   # 用于一致性比较的另一份判读
        self._pending_report = False
        self._report_comments = ""
        self.worker = None
        load_custom_events()

        self.wave = WaveformView()
        self.overview = OverviewView()
        self.overview.setMinimumHeight(120)
        self.overview.setMaximumHeight(260)
        split = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        split.addWidget(self.overview)
        split.addWidget(self.wave)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setCollapsible(0, True)
        split.setCollapsible(1, False)
        split.setHandleWidth(6)
        split.setStyleSheet(
            "QSplitter::handle:vertical{"
            "background:#e3e7ee;border-top:1px solid #c2cad6;border-bottom:1px solid #c2cad6;}"
            "QSplitter::handle:vertical:hover{background:#cfd7e6;}"
        )
        self.split = split
        self.overview.hide()              # 没有数据时不显示总览，避免中间出现空白条
        self.rel_banner = _ReliabilityBanner()
        self.rel_banner.reportRequested.connect(self.make_report)
        center = QtWidgets.QWidget()
        center_lay = QtWidgets.QVBoxLayout(center)
        center_lay.setContentsMargins(0, 0, 0, 0)
        center_lay.setSpacing(0)
        center_lay.addWidget(self.rel_banner)
        center_lay.addWidget(split, 1)
        self.setCentralWidget(center)

        # 右侧：事件列表 + 指标
        self.ev_table = QtWidgets.QTableWidget(0, 3)
        self.ev_table.setHorizontalHeaderLabels(["Time", "Type", "Dur"])
        _compact_table(self.ev_table)
        self.ev_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.ev_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.ev_table.cellDoubleClicked.connect(self._jump_event_row)
        self.ev_filter = QtWidgets.QComboBox()
        self.ev_cat = QtWidgets.QComboBox()
        for name, _ in EVENT_CATS:
            self.ev_cat.addItem(tr(name))
        self.ev_cat.currentIndexChanged.connect(self._on_ev_cat)
        self.ev_filter.currentIndexChanged.connect(self._fill_events)
        self._on_ev_cat(0)
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 2)
        v.addWidget(self.ev_cat)
        v.addWidget(self.ev_filter)
        self.ev_count = QtWidgets.QLabel()
        self.ev_count.setStyleSheet("color:#666;font-size:8pt;")
        v.addWidget(self.ev_count)
        v.addWidget(self.ev_table)
        d1 = QtWidgets.QDockWidget("Events", self)
        d1.setWidget(w)
        self.addDockWidget(QtCore.Qt.RightDockWidgetArea, d1)

        self.metric_table = QtWidgets.QTableWidget(0, 2)
        self.metric_table.setHorizontalHeaderLabels(["Index", "Value"])
        _compact_table(self.metric_table)
        d2 = QtWidgets.QDockWidget("Results", self)
        d2.setWidget(self.metric_table)
        self.addDockWidget(QtCore.Qt.RightDockWidgetArea, d2)
        self.tabifyDockWidget(d1, d2)
        d1.raise_()
        for d in (d1, d2):
            d.setMinimumWidth(150)
        self.resizeDocks([d1], [210], QtCore.Qt.Horizontal)

        self._build_toolbar()
        self._build_menu()
        self.status = self.statusBar()
        self.pos_label = QtWidgets.QLabel()
        self.status.addPermanentWidget(self.pos_label)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setMaximumWidth(200)
        self.progress.hide()
        self.status.addPermanentWidget(self.progress)

        self.wave.windowChanged.connect(self._on_window)
        self.wave.eventsEdited.connect(self._on_edited)
        self.wave.eventSelected.connect(lambda e: self.status.showMessage(
            f"{event_name(e.type)}  {fmt_hms(e.start)}  {e.duration:.1f}s  {e.info}", 8000))
        self.wave.scaleChanged.connect(self._sync_scale)
        self.wave.cursorMoved.connect(lambda s: self.cursor_label.setText("  " + s + "  "))
        self.wave.showAllChannels.connect(lambda: self._setup_channels(list(self.rec.signals)[:24]) if self.rec else None)
        self.wave.ampRefToggled.connect(self._sync_amp_ref_action)
        self.overview.jumpTo.connect(lambda t: self.wave.set_window(t - self.wave._visible_secs() / 2))
        self.ev_table.installEventFilter(self)
        self.ev_table.itemSelectionChanged.connect(self._ev_row_selected)
        self.cursor_label = QtWidgets.QLabel()
        self.status.insertPermanentWidget(0, self.cursor_label)

        # SleepScreen V1 USB 设备后台自动探测与校时
        self._dev_snapshot = None
        self._dev_probe_busy = False
        self._dev_worker = None
        self.dev_btn = QtWidgets.QToolButton()
        self.dev_btn.setAutoRaise(True)
        self.dev_btn.setStyleSheet("QToolButton{color:#0a7d32;font-weight:600;padding:0 6px;}"
                                   "QToolButton:hover{background:#e6f4ea;border-radius:3px;}")
        self.dev_btn.clicked.connect(self.open_sleepscreen_device)
        self.dev_btn.hide()
        self.status.addPermanentWidget(self.dev_btn)
        self._dev_timer = QtCore.QTimer(self)
        self._dev_timer.setInterval(1200)
        self._dev_timer.timeout.connect(self._poll_sleepscreen_device)
        self._dev_timer.start()
        QtCore.QTimer.singleShot(800, self._poll_sleepscreen_device)

    # ------------------------------------------------------------ UI
    def _build_toolbar(self):
        tb = self.addToolBar(tr("Main Toolbar"))
        tb.addAction(tr("Open"), self.show_db)
        tb.addAction(tr("Open External Device Data…"), self.open_external_device)
        tb.addSeparator()
        tb.addAction(tr("Auto Analyze"), self.run_analysis)
        tb.addAction(tr("Generate Report"), self.make_report)
        # 第二行：浏览导航（单独一行，保证页码始终可见）
        self.addToolBarBreak()
        tb = self.addToolBar(tr("Navigation"))
        tb.addAction(tr("◀ Prev Page"), lambda: self.wave.page(-1))
        tb.addAction(tr("Next Page ▶"), lambda: self.wave.page(1))
        tb.addWidget(QtWidgets.QLabel(tr(" Window: ")))
        self.win_box = QtWidgets.QComboBox()
        for s in WINDOWS:
            self.win_box.addItem(WIN_LABEL[s], s)
        self.win_box.setCurrentIndex(WINDOWS.index(30))
        self.win_box.currentIndexChanged.connect(self._on_win_box)
        tb.addWidget(self.win_box)
        tb.addWidget(QtWidgets.QLabel(tr("  Frame: ")))
        self.page_spin = QtWidgets.QSpinBox()
        self.page_spin.setRange(1, 1)
        self.page_spin.setKeyboardTracking(False)
        self.page_spin.setMinimumWidth(70)
        self.page_spin.valueChanged.connect(lambda n: self.wave.goto_frame(n))
        tb.addWidget(self.page_spin)
        self.page_total = QtWidgets.QLabel(" / 1 帧")
        tb.addWidget(self.page_total)
        self.filter_cb = QtWidgets.QCheckBox(tr("Show Filter"))
        self.filter_cb.setChecked(True)
        self.filter_cb.toggled.connect(self._toggle_filter)
        tb.addWidget(self.filter_cb)
        tb.addSeparator()
        tb.addAction(tr("◀ Prev Event"), lambda: self.wave.jump_event(-1))
        tb.addAction(tr("Next Event ▶"), lambda: self.wave.jump_event(1))
        self.nav_box = QtWidgets.QComboBox()
        self.nav_box.addItem(tr("All Types"), "")
        for t in ("Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Hypopnea", "Desaturation", "Arousal",
                  "PLM", "RERA", "Snore", "Artifact", "Lights Off", "Lights On"):
            self.nav_box.addItem(event_name(t), t)
        self.nav_box.currentIndexChanged.connect(lambda i: setattr(self.wave, "nav_filter", self.nav_box.currentData()))
        tb.addWidget(self.nav_box)
        tb.addAction(tr("Lights Off"), lambda: self.wave.mark_at_center("Lights Off"))
        tb.addAction(tr("Lights On"), lambda: self.wave.mark_at_center("Lights On"))
        tb.addAction(tr("Undo"), self.wave.undo)
        tb.addSeparator()
        a_fit = tb.addAction(tr("Channels Fit"), lambda: self.wave.set_row_mode("fit"))
        a_fit.setToolTip(tr("Fit all channels into one screen"))
        a_auto = tb.addAction(tr("Channels Default"), lambda: self.wave.set_row_mode("auto"))
        a_auto.setToolTip(tr("Keep each channel at a readable height; a scrollbar appears when they don't fit"))
        tb.addAction(tr("Channel +"), lambda: self.wave.set_row_mode("bigger")).setToolTip(tr("Increase each channel's height"))
        tb.addAction(tr("Channel −"), lambda: self.wave.set_row_mode("smaller")).setToolTip(tr("Decrease each channel's height"))
        self.addToolBarBreak()
        tb = self.addToolBar(tr("Scoring"))
        tb.addWidget(QtWidgets.QLabel(tr(" Current Frame Stage: ")))
        for s, key in ((0, "W"), (1, "1"), (2, "2"), (3, "3"), (4, "R")):
            a = QtGui.QAction(stage_name(s), self)
            a.setShortcut(key)
            a.triggered.connect(lambda _=False, s=s: self.set_stage(s))
            tb.addAction(a)

    def _build_menu(self):
        mb = self.menuBar()
        btn = QtWidgets.QToolButton(mb)
        btn.setText("✕")
        btn.setToolTip(tr("Close current data (Ctrl+W)"))
        btn.setAutoRaise(True)
        btn.setStyleSheet("QToolButton{font:bold 11pt 'Segoe UI';color:#555;padding:0 6px;}"
                          "QToolButton:hover{background:#e81123;color:white;}")
        btn.clicked.connect(self.close_data)
        mb.setCornerWidget(btn, QtCore.Qt.TopRightCorner)
        self.close_data_btn = btn
        f = mb.addMenu(tr("File"))
        f.addAction(tr("Open…"), self.show_db, QtGui.QKeySequence.Open)
        f.addAction(tr("Browse Local File…"), self.open_file)
        f.addAction(tr("Open External Device Data…"), self.open_external_device)
        f.addAction(tr("SleepScreen V1 Device…"), self.open_sleepscreen_device)
        f.addAction(tr("Open Demo Data"), self.open_demo)
        f.addSeparator()
        f.addAction(tr("Save Scoring…"), self.save_scoring, QtGui.QKeySequence.Save)
        f.addAction(tr("Load Scoring…"), self.load_scoring)
        f.addAction(tr("Export Events CSV…"), self.export_csv)
        f.addAction(tr("Export EDF…"), self.export_edf)
        f.addSeparator()
        f.addAction(tr("Close Data"), self.close_data, "Ctrl+W")
        f.addAction(tr("Exit"), self.close)
        a = mb.addMenu(tr("Analysis"))
        a.addAction(tr("Channel Mapping…"), self.edit_mapping)
        a.addAction(tr("Study Type (Diagnostic/Split/Titration/HSAT/MSLT/MWT/Pediatric)…"), self.edit_study)
        a.addAction(tr("Auto Analyze…"), self.run_analysis, "F5")
        a.addAction(tr("Recompute Metrics"), self._recalc)
        a.addSeparator()
        a.addAction(tr("Spectrum Analysis (FFT / Spectrogram)…"), self.show_spectrum, "F6")
        a.addAction(tr("Overnight Trends…"), self.show_trends, "F7")
        a.addAction(tr("PAP Titration Table…"), self.show_pap)
        a.addAction(tr("MSLT / MWT Results…"), self.show_mslt)
        a.addAction(tr("Split-Night Comparison…"), self.show_split)
        a.addSeparator()
        a.addAction(tr("Load Reference Scoring (another scorer)…"), self.load_reference)
        a.addAction(tr("Inter-Scorer Agreement / κ…"), self.show_interscorer)
        a.addSeparator()
        a.addAction(tr("Generate Report…"), self.make_report, "Ctrl+P")
        pmenu = mb.addMenu(tr("Patient"))
        pmenu.addAction(tr("Patient Info / Questionnaires (ESS, STOP-Bang)…"), self.edit_patient)
        pmenu.addAction(tr("Study Database…"), self.show_db)
        e = mb.addMenu(tr("Events"))
        e.addAction(tr("Custom Event Types…"), self.custom_event)
        e.addAction(tr("Repeat Last Event Type (default on drag)"), lambda: self.status.showMessage(
            tr("New event default type: {t}", t=event_name(self.wave.new_event_type)), 4000))
        v = mb.addMenu(tr("View"))
        v.addAction(tr("Choose Visible Channels…"), self.choose_channels)
        v.addSeparator()
        self.amp_ref_action = v.addAction(tr("EEG ±37.5µV Reference Lines"))
        self.amp_ref_action.setCheckable(True)
        self.amp_ref_action.setChecked(True)
        self.amp_ref_action.toggled.connect(self._toggle_amp_ref)
        v.addSeparator()
        v.addAction(tr("Save View Preset…"), self.save_view_preset)
        v.addAction(tr("Load View Preset…"), self.load_view_preset)
        self._build_settings_menu(mb)
        h = mb.addMenu(tr("Help"))
        h.addAction(tr("Shortcuts"), lambda: QtWidgets.QMessageBox.information(self, tr("Shortcuts"),
            tr("[Browse] Wheel = page · Ctrl+Wheel = change span · Shift+Wheel = single-channel gain · bottom scrollbar\n"
               "  ←/→ half page · PgUp/PgDn/Space full page · Home/End · +/- span · ↑/↓ gain (all)\n"
               "  Double-click blank area = jump to the 30s scoring page centered there · click overview to jump\n"
               "[Marking] Left-drag → menu (filtered by channel, last type pinned to top)\n"
               "  Click event to select · Delete to remove · drag event edges to resize · Ctrl+Z undo\n"
               "  N / B next / previous event (toolbar can filter by type)\n"
               "[Channels] Right-click a channel: gain / invert / reorder / hide / show all\n"
               "  Autoscale / Filter Parameters… (per-channel filter override) / Save & Load View Preset\n"
               "[Measure] Ctrl+Left-drag on a channel: Δt (and frequency for periodic signals) and Δamplitude\n"
               "[Staging] W 1 2 3 R set current frame and auto-advance\nF5 Analyze · F6 Spectrum · F7 Trends")))
        h.addAction(tr("About"), lambda: QtWidgets.QMessageBox.about(self, tr("About"),
            tr("SleepScope {version}\nSleep study (PSG / HSAT) analysis software.\n"
               "Scoring rules follow the AASM Scoring Manual.\n"
               "Results are for reference only and must be reviewed by a qualified professional.",
               version=__version__)))

    def _build_settings_menu(self, mb):
        from ..i18n import available_languages, get_language, tr
        s = mb.addMenu(tr("Settings"))
        lang_menu = s.addMenu(tr("Language"))
        group = QtGui.QActionGroup(self)
        group.setExclusive(True)
        for code, name in available_languages().items():
            act = lang_menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(code == get_language())
            act.triggered.connect(lambda _=False, c=code: self._on_set_language(c))
            group.addAction(act)
        s.addSeparator()
        s.addAction(tr("Download Folder…"), self._on_set_download_dir)
        s.addAction(tr("Reset Download Folder"), self._on_reset_download_dir)
        s.addSeparator()
        s.addAction(tr("Report Templates…"), self.edit_report_templates)

    def edit_report_templates(self):
        from .report_template_dialog import ReportTemplateDialog
        dlg = ReportTemplateDialog(self)
        dlg.exec()

    def _on_set_download_dir(self):
        from ..io.sleepscreen_usb import get_download_dir, set_download_dir
        cur = get_download_dir()
        d = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Download Folder…"), cur if os.path.isdir(cur) else "")
        if not d:
            return
        eff = set_download_dir(d)
        self.status.showMessage(tr("Download folder updated: {path}", path=eff), 8000)

    def _on_reset_download_dir(self):
        from ..io.sleepscreen_usb import set_download_dir
        eff = set_download_dir(None)
        self.status.showMessage(tr("Download folder reset to default: {path}", path=eff), 8000)

    def _on_set_language(self, code):
        from ..i18n import save_language, set_language, tr
        set_language(code)
        try:
            save_language(code)
        except OSError:
            pass
        QtWidgets.QMessageBox.information(self, tr("Language"),
                                           tr("Restart required for language change to fully apply to all text."))

    # ------------------------------------------------------------ 文件
    def open_file(self):
        from ..io.sleepscreen_usb import get_download_dir
        dl_dir = get_download_dir()
        start_dir = dl_dir if os.path.isdir(dl_dir) else ""
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "打开记录", start_dir,
            "Sleep 记录 (*.ssr *.SSR *.edf *.EDF *.rml *.RML);;SleepScreen (*.ssr *.SSR);;EDF 文件 (*.edf *.EDF);;Philips RML (*.rml *.RML);;所有文件 (*)")
        if not p:
            return
        from ..io.ssr import is_ssr_file
        if p.lower().endswith(".ssr") or is_ssr_file(p):
            self._open_ssr(p)
            return
        if p.lower().endswith(".rml"):
            self._open_philips(p)
            return
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            rec = read_edf(p)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Read Failed"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        # 同目录下 *-Hypnogram.edf (Sleep-EDF 格式) 自动加载
        base = os.path.dirname(p)
        for fn in os.listdir(base):
            if "hypnogram" in fn.lower() and fn.lower().endswith(".edf") and fn[:6] == os.path.basename(p)[:6]:
                try:
                    rec.annotations += read_edf(os.path.join(base, fn), load_channels=["__none__"]).annotations
                except Exception:
                    pass
        self.load_recording(rec)

    def _default_study_save_path(self, default_name: str) -> str:
        if self.rec and self.rec.path:
            d = os.path.dirname(self.rec.path)
            if d and os.path.isdir(d):
                return os.path.join(d, default_name)
        return default_name

    def _open_ssr(self, path, patient=None):
        from ..io.sleepscreen_usb import load_study_patient
        from ..io.ssr import read_ssr
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            rec = read_ssr(path)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Read Failed"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.load_recording(rec)
        pat = dict(patient) if isinstance(patient, dict) else (load_study_patient(path) or {})
        self.patient = pat
        if pat:
            self.result.metrics["patient"] = dict(pat)
            tag = " ".join(x for x in (str(pat.get("id", "")).strip(), str(pat.get("name", "")).strip()) if x)
            if tag:
                self.setWindowTitle(f"SleepScope {__version__} — {os.path.basename(path)} [{tag}]")
        calibrated = False
        if pat.get("start_time_override"):
            calibrated = self._apply_start_time_override(pat.get("start_time_override"))
        self._record_current_in_history()
        if rec.annotations:
            self.result.events = list(rec.annotations)
            self.wave.set_result(self.result)
            self.overview.set_data(rec, self.result)
            self._refresh_all()
        meta = getattr(rec, "ssr_meta", {}) or {}
        present = meta.get("present_channels", [])
        notes = [f"{len(present)}/{len(rec.signals)} 通道有信号", fmt_hms(rec.duration)]
        if calibrated:
            notes.append(tr("start time calibrated"))
        elif not meta.get("time_valid", True):
            notes.append(tr("RTC unsynced"))
        if not meta.get("has_footer", True):
            notes.append(tr("recovered without footer"))
        if meta.get("corrupt_blocks", 0):
            notes.append(tr("{n} bad blocks skipped", n=meta["corrupt_blocks"]))
        if len(present) == 0:
            notes.append(tr("recording too short, no sensor data yet"))
            if rec.duration < 1.5:
                QtWidgets.QMessageBox.information(
                    self, "SleepScreen .ssr",
                    tr("This recording is only {d:.1f}s long and sensors had not produced waveforms yet. Please select a longer recording.",
                       d=rec.duration))
        self.status.showMessage("SleepScreen .ssr: " + " · ".join(notes), 12000)

    def _on_dev_worker_finished(self, worker):
        self._dev_probe_busy = False
        if self._dev_worker is worker:
            self._dev_worker = None
        worker.deleteLater()

    def _on_analysis_worker_finished(self, worker):
        if self.worker is worker:
            self.worker = None
        worker.deleteLater()

    def _poll_sleepscreen_device(self):
        if self._dev_probe_busy:
            return
        self._dev_probe_busy = True
        hint = self._dev_snapshot.port if self._dev_snapshot else None
        worker = _DeviceProbeThread(port_hint=hint, parent=self)
        worker.probed.connect(self._on_sleepscreen_probed)
        worker.finished.connect(lambda w=worker: self._on_dev_worker_finished(w))
        self._dev_worker = worker
        worker.start()

    def _on_sleepscreen_probed(self, snap):
        prev = self._dev_snapshot
        self._dev_snapshot = snap
        if snap is None:
            self.dev_btn.hide()
            self._dev_timer.setInterval(1200)
            return
        self._dev_timer.setInterval(4000 if snap.mount_dir else 1200)
        rtc_tag = "RTC OK" if snap.rtc_valid else "RTC!"
        n_ssr = len(snap.ssr_files)
        self.dev_btn.setText(f"● SleepScreen | {snap.bat_pct}% ({snap.bat_mv / 1000.0:.2f}V) | {rtc_tag} | {n_ssr} .ssr")
        self.dev_btn.setToolTip(f"SN: {snap.sn} | {snap.port} | {snap.mount_dir or tr('Not mounted')}")
        self.dev_btn.show()

        if prev is None or prev.sn != snap.sn:
            parts = [f"SleepScreen V1 ({snap.bat_pct}%, {snap.bat_mv}mV)"]
            if snap.synced_just_now:
                parts.append(tr("RTC auto-synced"))
            if n_ssr:
                parts.append(tr("{n} .ssr files found", n=n_ssr))
            if snap.fault_code:
                parts.append(f"FAULT=0x{snap.fault_code:04X}")
            self.status.showMessage(" · ".join(parts), 10000)

    def open_sleepscreen_device(self):
        from .dialogs import SleepScreenDeviceDialog
        dlg = SleepScreenDeviceDialog(self._dev_snapshot, self._open_ssr, self)
        dlg.exec()
        if dlg._snapshot is not None:
            self._on_sleepscreen_probed(dlg._snapshot)

    def open_external_device(self):
        """打开外部设备数据：先选厂商，再选路径。目前支持 SleepScreen V1 与 Nox，其余厂商为占位。"""
        from ..io.devices import DEVICE_IMPORTERS
        from .dialogs import DeviceImportDialog
        dlg = DeviceImportDialog(self)
        if not dlg.exec():
            return
        device_id = dlg.selected_device()
        if device_id == "sleepscreen":
            start_dir = ""
            if self._dev_snapshot and self._dev_snapshot.mount_dir:
                rec_dir = os.path.join(self._dev_snapshot.mount_dir, "REC")
                if os.path.isdir(rec_dir):
                    start_dir = rec_dir
            p, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, tr("Select SleepScreen .ssr file"), start_dir, "SleepScreen (*.ssr *.SSR);;所有文件 (*)")
            if p:
                self._open_ssr(p)
        elif device_id == "nox":
            self._open_nox()
        elif device_id == "philips":
            self._open_philips()
        elif device_id == "compumedics":
            self._open_compumedics()
        else:
            label = DEVICE_IMPORTERS[device_id]["label"]
            QtWidgets.QMessageBox.information(self, tr("Open External Device Data…"),
                                               f"{label}: {tr('not supported yet')}")

    def _open_nox(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Select Nox recording folder (containing .ndf files)"), "")
        if not d:
            return
        from ..io.nox import is_nox_dir, nox_hypnogram, read_nox
        if not is_nox_dir(d):
            QtWidgets.QMessageBox.warning(self, "Nox", tr("No .ndf channel files found in that folder"))
            return
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            rec = read_nox(d)
            for s in rec.signals.values():
                ok = np.isfinite(s.data)
                if not ok.all():
                    s.data = np.where(ok, s.data, np.nanmedian(s.data) if ok.any() else 0.0)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Read Failed"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.load_recording(rec)
        # 把 Nox 自身判读作为"对比判读"，可在 分析→判读一致性 中与 SleepScope 结果比较
        hyp = nox_hypnogram(rec, rec.n_epochs)
        self.reference = AnalysisResult(hyp, None, list(rec.annotations), {}, {}, {}, False)
        self.status.showMessage(tr("Opened Nox recording: {n} channels, {m} Nox-scored events (set as reference scoring)",
                                   n=len(rec.signals), m=len(rec.annotations)), 12000)

    def _open_philips(self, path=None):
        if path is None:
            path = QtWidgets.QFileDialog.getExistingDirectory(
                self, tr("Select Philips study folder (containing .rml and .edf files)"), "")
            if not path:
                return
        from ..io.philips import is_philips_dir, philips_hypnogram, read_philips
        if not is_philips_dir(path):
            QtWidgets.QMessageBox.warning(
                self, "Philips Respironics", tr("No Philips .rml and .edf files found in that folder"))
            return
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            rec = read_philips(path)
            for s in rec.signals.values():
                ok = np.isfinite(s.data)
                if not ok.all():
                    s.data = np.where(ok, s.data, np.nanmedian(s.data) if ok.any() else 0.0)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Read Failed"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.load_recording(rec)
        pat = getattr(rec, "philips_patient", None) or {}
        if pat:
            self.patient = dict(pat)
            self.result.metrics["patient"] = dict(self.patient)
            tag = " ".join(x for x in (str(pat.get("id", "")).strip(), str(pat.get("name", "")).strip()) if x)
            if tag:
                self.setWindowTitle(f"SleepScope {__version__} — {os.path.basename(rec.path)} [{tag}]")
        hyp = philips_hypnogram(rec, rec.n_epochs)
        self.reference = AnalysisResult(hyp, None, list(rec.annotations), {}, {}, {}, False)
        self.status.showMessage(tr("Opened Philips recording: {n} channels, {m} scored events (set as reference scoring)",
                                   n=len(rec.signals), m=len(rec.annotations)), 12000)

    def _open_compumedics(self, path=None):
        if path is None:
            path = QtWidgets.QFileDialog.getExistingDirectory(
                self, tr("Select Compumedics study folder (containing .edf and ProFusion .xml files)"), "")
            if not path:
                return
        from ..io.compumedics import compumedics_hypnogram, is_compumedics_dir, read_compumedics
        if not is_compumedics_dir(path):
            QtWidgets.QMessageBox.warning(
                self, "Compumedics", tr("No Compumedics .edf and ProFusion .xml files found in that folder"))
            return
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            rec = read_compumedics(path)
            for s in rec.signals.values():
                ok = np.isfinite(s.data)
                if not ok.all():
                    s.data = np.where(ok, s.data, np.nanmedian(s.data) if ok.any() else 0.0)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Read Failed"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.load_recording(rec)
        hyp = compumedics_hypnogram(rec, rec.n_epochs)
        self.reference = AnalysisResult(hyp, None, list(rec.annotations), {}, {}, {}, False)
        self.status.showMessage(tr("Opened Compumedics recording: {n} channels, {m} scored events (set as reference scoring)",
                                   n=len(rec.signals), m=len(rec.annotations)), 12000)

    def _markers(self):
        """把已标记的开关灯/伪迹带入重新分析（没有则用文件自带的，如 Nox 的分析起止）。"""
        from ..model import Event
        kinds = ("Lights Off", "Lights On", "Artifact")
        src = [e for e in (self.result.events if self.result else []) if e.type in kinds and not e.info.get("auto")]
        if not src and self.rec is not None:
            src = [e for e in self.rec.annotations if e.type in kinds]
        return [Event(e.type, e.start, e.duration, e.channel, dict(e.info)) for e in src]

    def _show_overview(self, on):
        """总览固定约 200 px，其余空间全部给波形；打开数据后立即生效，无需手动拖动。"""
        self.overview.setVisible(on)
        total = max(400, self.split.height())
        top = 200 if on else 0
        self.split.setSizes([top, total - top])

    def showEvent(self, ev):
        super().showEvent(ev)
        QtCore.QTimer.singleShot(0, lambda: self._show_overview(self.rec is not None))

    def close_data(self):
        """关闭当前记录（软件保持运行）。"""
        if self.rec is None:
            return
        if self.dirty and QtWidgets.QMessageBox.question(
                self, tr("Close Data"), tr("Scoring not saved yet. Close anyway?")) != QtWidgets.QMessageBox.Yes:
            return
        self.rec, self.result, self.reference = None, None, None
        self.mapping, self.dirty, self.patient = {}, False, {}
        self._pending_report = False
        self._report_comments = ""
        self.wave.rec = None
        self.wave.result = None
        self.wave.channels = []
        self.wave.glw.clear()
        self.wave.plots = []
        self.wave.page_badge.setText("")
        self.wave.scroll.setRange(0, 0)
        self.overview.clear()
        self.overview.rec = None
        self.rel_banner.reset()
        self._show_overview(False)
        self.ev_table.setRowCount(0)
        self.metric_table.setRowCount(0)
        self.page_spin.setRange(1, 1)
        self.page_total.setText(" / 1 帧")
        self.pos_label.setText("")
        self.cursor_label.setText("")
        self.setWindowTitle(f"SleepScope {__version__}")
        self.status.showMessage("已关闭数据", 4000)

    def open_demo(self):
        from ..synthetic import generate
        from ..analysis.pipeline import respiratory_metrics, sleep_metrics
        import numpy as np
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            rec, hyp, truth = generate(hours=7.5, seed=1)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.load_recording(rec)
        # 演示数据自带真值（hyp/truth），不需要算法包即可展示总览/波形/事件编辑/报告，
        # 让没装扩展分析插件的用户也能完整体验界面功能
        mapping = self.mapping
        metrics = dict(sleep_metrics(hyp))
        dur = rec.duration
        tst_h = (metrics.get("tst_min") or dur / 60) / 60
        metrics["index_basis"] = "TST"
        metrics["staging_method"] = "demo_truth"
        metrics.update(respiratory_metrics(truth, hyp, None, tst_h, dur))
        metrics["duration_h"] = dur / 3600
        trends = {}
        spo2_sig = rec.signals.get(mapping.get("spo2"))
        if spo2_sig is not None:
            trends["SpO2"] = (np.arange(len(spo2_sig.data)) / spo2_sig.fs, np.asarray(spo2_sig.data, float))
        res = AnalysisResult(hyp, None, list(truth), trends, metrics, mapping, True)
        from ..analysis.pipeline import apply_exclusions
        apply_exclusions(rec, res)
        self.result = res
        self.wave.set_result(res)
        self.overview.set_data(self.rec, res)
        self.rel_banner.show_detail(res.metrics.get("reliability_detail"), force=True)
        self._refresh_all()
        self.status.showMessage(f"{tr('Demo Data')} loaded (with ground‑truth events/staging), AHI {metrics.get('ahi', 0):.1f}", 8000)

    def _record_current_in_history(self, metrics: dict | None = None):
        if self.rec is None or not self.rec.path or self.rec.path == "demo":
            return
        m = metrics or {}
        pat = self.patient or {}
        entry = {
            "path": self.rec.path,
            "date": self.rec.start_time.strftime("%Y-%m-%d %H:%M:%S") if self.rec.start_time else "",
            "name": pat.get("name", self.rec.patient),
            "id": pat.get("id", ""),
            "sex": pat.get("sex", ""),
            "age": pat.get("age", ""),
            "diagnosis": pat.get("diagnosis", ""),
        }
        if "ahi" in m:
            entry["ahi"] = m.get("ahi")
        if "odi" in m:
            entry["odi"] = m.get("odi")
        if "spo2_min" in m:
            entry["spo2_min"] = m.get("spo2_min")
        try:
            db_add(entry)
        except Exception:
            pass

    def load_recording(self, rec):
        rec._orig_start_time = rec.start_time
        self.rec = rec
        self._pending_report = False
        self._report_comments = ""
        self.mapping = auto_map(list(rec.signals))
        self.result = AnalysisResult(None, None, [], {}, {}, self.mapping, False)
        self._setup_channels()
        self.overview.set_data(rec, self.result)
        self.rel_banner.reset()
        self._show_overview(True)
        self._refresh_all()
        name = os.path.basename(rec.path) if rec.path else tr("Demo Data")
        self.setWindowTitle(f"SleepScope {__version__} — {name}")
        self._record_current_in_history()
        self.status.showMessage(f"已加载 {len(rec.signals)} 个通道，时长 {fmt_hms(rec.duration)}。按 F5 自动分析。", 10000)

    def _setup_channels(self, names=None):
        rev = {v: k for k, v in self.mapping.items()}
        if names is None:
            hidden = set((getattr(self.rec, "ssr_meta", None) or {}).get("default_hidden_channels", ()))
            mapped = [(self.mapping[r], r) for r in ROLE_ORDER if r in self.mapping and self.mapping[r] not in hidden]
            others = [(n, "") for n in self.rec.signals if n not in rev and n not in hidden]
            chans = (mapped + others)[:16]
        else:
            chans = [(n, rev.get(n, "")) for n in names]
        self.wave.set_recording(self.rec, chans)
        self.wave.set_result(self.result)

    def choose_channels(self):
        if not self.rec:
            return
        dlg = ChannelManagerDialog(self.rec, self.mapping, self.wave, self)
        if dlg.exec():
            channels, gains, inverted, chan_filters, mapping = dlg.result_value()
            if not channels:
                QtWidgets.QMessageBox.information(self, tr("Notice"), tr("Please keep at least one channel visible"))
                return
            self.mapping = mapping
            self.wave.set_channel_config(channels, gains, inverted, chan_filters, full_order=dlg.row_order)

    def edit_mapping(self):
        if not self.rec:
            return
        dlg = ChannelMapDialog(list(self.rec.signals), self.mapping, self)
        if dlg.exec():
            self.mapping = dlg.mapping()
            self._setup_channels()

    def save_scoring(self):
        if not self.result:
            return
        stem = os.path.splitext(os.path.basename(self.rec.path))[0] if (self.rec and self.rec.path) else "scoring"
        default_p = self._default_study_save_path(f"{stem}.sscore.json")
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "保存判读结果", default_p, "判读文件 (*.sscore.json)")
        if p:
            save_scoring(p, self.result, self.rec.path)
            self.dirty = False
            self.status.showMessage("已保存", 4000)

    def load_scoring(self):
        if not self.rec:
            return
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "加载判读结果", "", "判读文件 (*.sscore.json *.json)")
        if p:
            r = load_scoring(p)
            if r.mapping:
                self.mapping = r.mapping
            self.result = r
            self._recalc()

    def save_view_preset(self):
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, tr("Save View Preset…"), "", "View Preset (*.view.json)")
        if p:
            preset = self.wave.collect_view_preset()
            save_view_preset(p, preset["gains"], preset["inverted"], preset["chan_filters"],
                             preset["channel_order"], preset["row_mode"])
            self.status.showMessage(tr("View preset saved"), 4000)

    def load_view_preset(self):
        if not self.rec:
            return
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Load View Preset…"), "", "View Preset (*.view.json *.json)")
        if p:
            preset = load_view_preset(p)
            self.wave.apply_view_preset(preset)
            self.status.showMessage(tr("View preset loaded"), 4000)

    def export_csv(self):
        if not self.result:
            return
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出事件", self._default_study_save_path("events.csv"), "CSV (*.csv)",
        )
        if p:
            export_events_csv(p, self.result.events)

    def export_edf(self):
        if not self.rec:
            return
        stem = os.path.splitext(os.path.basename(self.rec.path))[0] if self.rec.path else "recording"
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "导出 EDF", self._default_study_save_path(f"{stem}.edf"), "EDF (*.edf)",
        )
        if p:
            try:
                write_edf(p, self.rec)
                self.status.showMessage("已导出 EDF", 4000)
            except Exception as ex:
                QtWidgets.QMessageBox.warning(self, tr("Export Failed"), str(ex))

    # ------------------------------------------------------------ 分析
    def run_analysis(self):
        if not self.rec:
            QtWidgets.QMessageBox.information(self, tr("Notice"), tr("Please open a recording first"))
            return
        if self.worker is not None and self.worker.isRunning():
            self.status.showMessage(tr("Analysis is already running…"), 4000)
            return
        has_annot = any(e.type.lower().startswith("sleep stage") for e in self.rec.annotations)
        dlg = AnalysisDialog(self, has_annot)
        if not dlg.exec():
            self._pending_report = False
            return
        self.rule = dlg.rule.currentData()
        self.progress.show()
        worker = Worker(analyze, self.rec, self.mapping, rule=self.rule,
                        use_annot_hyp=dlg.use_annot.isChecked(),
                        pediatric=self.study.get("pediatric", False), split_s=self.study.get("split_s"),
                        naps=self.study.get("naps"), nap_mode=self.study.get("nap_mode", "MSLT"))
        worker.kw["staging"] = dlg.method.currentData()
        worker.kw["markers"] = self._markers()
        worker.progress.connect(lambda m, p: (self.progress.setValue(p), self.status.showMessage(m)))
        worker.done.connect(self._analysis_done)
        worker.failed.connect(self._analysis_failed)
        worker.finished.connect(lambda w=worker: self._on_analysis_worker_finished(w))
        self.worker = worker
        worker.start()

    def _analysis_failed(self, msg):
        self.progress.hide()
        if "BackendNotAvailable" in msg:
            resp = QtWidgets.QMessageBox.question(
                self, "未安装扩展分析插件",
                "未安装扩展分析插件（sleepscope_algo），无法使用完整判读算法。\n\n"
                "是否改用内置的基础分析器（公开标准方法，精度低于完整算法，仅供演示/框架自测）？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
            if resp == QtWidgets.QMessageBox.Yes:
                from ..analysis import basic_analyze
                if self.worker is not None and self.worker.isRunning():
                    self.worker.wait(500)
                self.progress.show()
                worker = Worker(basic_analyze, self.rec, self.mapping)
                worker.progress.connect(lambda m, p: (self.progress.setValue(p), self.status.showMessage(m)))
                worker.done.connect(self._analysis_done)
                worker.failed.connect(lambda m: (
                    setattr(self, "_pending_report", False),
                    self.progress.hide(),
                    QtWidgets.QMessageBox.critical(self, tr("Basic Analysis Failed"), m),
                ))
                worker.finished.connect(lambda w=worker: self._on_analysis_worker_finished(w))
                self.worker = worker
                worker.start()
            else:
                self._pending_report = False
            return
        self._pending_report = False
        QtWidgets.QMessageBox.critical(self, tr("Analysis Failed"), msg)

    def _analysis_done(self, res):
        self.progress.hide()
        self.result = res
        if self.patient:
            self.result.metrics["patient"] = dict(self.patient)
        self.mapping = res.mapping
        self.wave.set_result(res)
        self.overview.set_data(self.rec, res)
        self._refresh_all()
        m = res.metrics
        self.rel_banner.show_detail(m.get("reliability_detail"), force=True)
        self._record_current_in_history(m)
        if self._pending_report:
            self._pending_report = False
            QtCore.QTimer.singleShot(0, self.make_report)
        self.status.showMessage(f"分析完成：AHI {m.get('ahi', 0):.1f} ({m.get('severity', '')})，"
                                f"ODI {m.get('odi', 0):.1f}，事件 {len(res.events)} 个", 15000)

    def _recalc(self):
        if self.rec and self.result:
            recompute_metrics(self.rec, self.result, self.rule)
            tw = getattr(self, "trend_win", None)
            if tw is not None and tw.isVisible():
                tw.refresh(self.result)
            self.wave.set_result(self.result)
            self.overview.set_data(self.rec, self.result)
            if self.result.metrics.get("reliability_detail"):
                self.rel_banner.show_detail(self.result.metrics.get("reliability_detail"), force=False)
            self._refresh_all()

    def _on_edited(self):
        self.dirty = True
        self._recalc()

    def set_stage(self, s):
        if not self.rec:
            return
        if self.result.hypnogram is None:
            self.result.hypnogram = np.full(self.rec.n_epochs, -1, int)
        k = int(self.wave.t0 // EPOCH)
        if k < len(self.result.hypnogram):
            self.result.hypnogram[k] = s
            self.result.hyp_is_auto = False
            self._recalc()
            # 标完当前帧后前进到下一帧；若下一帧不在可见范围内，才滚动/翻页
            if self.wave.win <= 30:
                next_start = (k + 1) * EPOCH
                visible_end = self.wave.t0 + self.wave._visible_secs()
                if next_start >= visible_end - 1e-6:
                    self.wave.page(1)

    # ------------------------------------------------------------ 扩展功能
    def edit_study(self):
        if not self.rec:
            return
        dlg = StudyDialog(self.rec.duration, self)
        if dlg.exec():
            self.study = dlg.params()
            self.status.showMessage(f"检查类型：{dlg.kind.currentText()}，按 F5 重新分析", 6000)

    def _apply_start_time_override(self, override_str: str | None) -> bool:
        if self.rec is None:
            return False
        from ..io.sleepscreen_usb import parse_start_time_override
        dt_ov = parse_start_time_override(override_str)
        if dt_ov is not None:
            self.rec.start_time = dt_ov
            applied = True
        else:
            self.rec.start_time = getattr(self.rec, "_orig_start_time", self.rec.start_time)
            applied = False
        self.wave.set_start_time(self.rec.start_time)
        self.overview.set_data(self.rec, self.result)
        self._refresh_all()
        return applied

    def edit_patient(self):
        dlg = PatientDialog(
            self.patient,
            self,
            orig_start_time=getattr(self.rec, "_orig_start_time", None) if self.rec else None,
            current_start_time=self.rec.start_time if self.rec else None,
            has_recording=self.rec is not None,
        )
        if dlg.exec():
            self.patient = dlg.info()
            if self.result:
                self.result.metrics["patient"] = dict(self.patient)
            if self.rec is not None:
                self._apply_start_time_override(self.patient.get("start_time_override"))
            if self.rec and self.rec.path and self.rec.path.lower().endswith(".ssr"):
                from ..io.sleepscreen_usb import get_download_dir, save_study_meta, study_patient_path
                dl_root = os.path.abspath(get_download_dir())
                rec_abs = os.path.abspath(self.rec.path)
                if os.path.isfile(study_patient_path(rec_abs)) or rec_abs.startswith(dl_root + os.sep):
                    try:
                        save_study_meta(rec_abs, self.patient)
                    except OSError:
                        pass
                tag = " ".join(x for x in (str(self.patient.get("id", "")).strip(),
                                           str(self.patient.get("name", "")).strip()) if x)
                if tag:
                    self.setWindowTitle(f"SleepScope {__version__} — {os.path.basename(self.rec.path)} [{tag}]")
            self._record_current_in_history(self.result.metrics if self.result else None)

    def show_db(self):
        d = DatabaseDialog(
            self,
            active_path=self.rec.path if self.rec else "",
            on_browse_file=self.open_file,
            on_open_external=self.open_external_device,
        )
        d.openPath.connect(self._open_db_path)
        d.exec()

    def _open_db_path(self, p):
        if p == "demo":
            self.open_demo()
            return
        if not os.path.exists(p):
            QtWidgets.QMessageBox.warning(self, tr("Open Recording"), tr("Path does not exist; it may have been moved or deleted"))
            return
        from ..io.ssr import is_ssr_file
        if p.lower().endswith(".ssr") or is_ssr_file(p):
            self._open_ssr(p)
            return
        from ..io.philips import is_philips_dir
        if is_philips_dir(p):
            self._open_philips(p)
            return
        from ..io.compumedics import is_compumedics_dir
        if is_compumedics_dir(p):
            self._open_compumedics(p)
            return
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            from ..io.nox import is_nox_dir, read_nox
            rec = read_nox(p) if os.path.isdir(p) and is_nox_dir(p) else read_edf(p)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Open Recording"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.load_recording(rec)

    def custom_event(self):
        d = CustomEventDialog(self)
        if d.exec():
            d.save()
            self._on_ev_cat(self.ev_cat.currentIndex())

    def _pick_channel(self, roles=("eeg",)):
        names = list(self.rec.signals)
        default = next((self.mapping[r] for r in roles if r in self.mapping), names[0])
        n, ok = QtWidgets.QInputDialog.getItem(self, "选择通道", "通道：", names, names.index(default), False)
        return n if ok else None

    def show_spectrum(self):
        if not self.rec:
            return
        ch = self._pick_channel(("eeg", "eog"))
        if ch:
            SpectrumWindow(self.rec, ch, self.wave.t0, self.wave.win,
                           self.result.hypnogram if self.result else None, self).show()

    def show_trends(self):
        if self.result and self.result.trends:
            self.trend_win = TrendWindow(self.result, self, self.rec)
            self.trend_win.jumpTo.connect(lambda t: self.wave.set_window(t - self.wave.win / 2))
            self.trend_win.show()

    def show_pap(self):
        rows = (self.result.metrics.get("pap_table") if self.result else None) or []
        if not rows:
            QtWidgets.QMessageBox.information(self, tr("PAP Titration"), tr("No PAP pressure channel found, or not yet analyzed"))
            return
        TableDialog(tr("PAP Titration"), ["压力 cmH2O", "时间 min", "AHI", "CAI", "觉醒指数", "REM min", "平均SpO2", "最低SpO2"],
                    [[r["pressure"], r["minutes"], r["ahi"], r["cai"], r["arousal_index"], r["rem_min"],
                      r.get("spo2_mean"), r.get("spo2_min")] for r in rows],
                    f"建议压力：{self.result.metrics.get('pap_optimal') or '未达标 (AHI<5 且 ≥15 min)'}", self).exec()

    def show_mslt(self):
        ms = self.result.metrics.get("mslt") if self.result else None
        if not ms:
            QtWidgets.QMessageBox.information(self, "MSLT / MWT", tr("Please select MSLT/MWT under Analysis → Study Type and analyze first"))
            return
        TableDialog(tr("{mode} Results", mode=ms['mode']), ["小睡", "睡眠潜伏期 min", "入睡", "REM 潜伏期 min", "SOREMP"],
                    [[i + 1, n["latency_min"], "是" if n["slept"] else "否", n["rem_latency_min"], "是" if n["soremp"] else ""]
                     for i, n in enumerate(ms["naps"])],
                    f"平均睡眠潜伏期 {ms['mean_latency_min']:.1f} min，SOREMP {ms['n_soremp']} 次，入睡 {ms['n_slept']} 次", self).exec()

    def show_split(self):
        sp = self.result.metrics.get("split_night") if self.result else None
        if not sp:
            QtWidgets.QMessageBox.information(self, tr("Split Night"), tr("Please select split-night under Analysis → Study Type and analyze first"))
            return
        keys = ["tst_min", "sleep_efficiency", "rem_pct", "ahi", "oai", "cai", "hi", "odi", "arousal_index"]
        TableDialog(tr("Split-night Comparison"), ["段"] + keys, [[k] + [v.get(x) for x in keys] for k, v in sp.items()], parent=self).exec()

    def load_reference(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "加载对比判读", "", "判读文件 (*.json)")
        if p:
            self.reference = load_scoring(p)
            self.status.showMessage("已加载对比判读", 4000)

    def show_interscorer(self):
        if not self.result or self.result.hypnogram is None:
            return
        ref = self.reference
        from ..analysis.backend import BackendNotAvailable, load_backend
        try:
            inter_scorer = load_backend().advanced.inter_scorer
        except BackendNotAvailable as ex:
            QtWidgets.QMessageBox.warning(self, tr("Agreement"), str(ex))
            return
        if ref is None or ref.hypnogram is None:
            QtWidgets.QMessageBox.information(self, tr("Agreement"), tr("Please load another scoring result first (or a file with manual staging)"))
            return
        n = min(len(ref.hypnogram), len(self.result.hypnogram))
        res = inter_scorer(self.result.hypnogram[:n], ref.hypnogram[:n], self.result.events, ref.events,
                           types=["Obstructive Apnea", "Central Apnea", "Hypopnea", "Arousal", "Desaturation", "PLM"])
        InterScorerDialog(res, self).exec()

    def make_report(self):
        if not self.rec:
            QtWidgets.QMessageBox.information(self, tr("Notice"), tr("Please open a recording first"))
            return
        if self.result is None:
            self.result = AnalysisResult(None, None, [], {}, {}, self.mapping, False)
        has_data = bool(self.result.metrics or self.result.hypnogram is not None or self.result.events)
        if not has_data:
            resp = QtWidgets.QMessageBox.question(
                self, tr("Generate Report"),
                tr("No analysis results yet. Run Auto Analyze now and open the report automatically?"),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            )
            if resp == QtWidgets.QMessageBox.Yes:
                self._pending_report = True
                self.run_analysis()
            return
        try:
            recompute_metrics(self.rec, self.result, self.rule)
            self._fill_metrics()
        except Exception:
            pass
        if self.patient:
            self.result.metrics["patient"] = dict(self.patient)

        from ..io.sleepscreen_usb import get_download_dir
        from ..report import (
            build_docx_report,
            build_report,
            get_report_prefs,
            get_template,
            list_templates,
            load_report_draft,
            resolve_report_paths,
            save_report_draft,
            set_report_prefs,
            suggest_report_template,
        )

        tpl_list = list_templates()
        tpl_ids = {t["id"] for t in tpl_list}
        draft = load_report_draft(self.rec.path)
        prefs = get_report_prefs()

        draft_tpl = str(draft.get("template_id") or "")
        default_tpl = draft_tpl if draft_tpl in tpl_ids else suggest_report_template(
            self.rec, self.result, self.mapping, self.study,
        )
        default_cfg = get_template(default_tpl)
        clinic_init = str(draft.get("clinic") or prefs["clinic"] or default_cfg.get("clinic") or "")
        dept_init = str(draft.get("department") or prefs["department"] or default_cfg.get("department") or "")
        doctor_init = str(draft.get("doctor") or prefs["doctor"] or "")
        reviewer_init = str(draft.get("reviewer") or prefs["reviewer"] or default_cfg.get("default_reviewer") or "")
        comments_init = str(draft.get("comments") if "comments" in draft else self._report_comments)
        fmt_init = str(draft.get("output_format") or prefs["report_format"] or "pdf")
        last_pdf = str(draft.get("last_pdf_path") or "")
        last_docx = str(draft.get("last_docx_path") or "")
        report_date_init = str(draft.get("report_date") or "")

        dl_dir = get_download_dir()
        existing_probe = resolve_report_paths(
            self.rec.path, "pdf", mode="overwrite", last_pdf=last_pdf, last_docx=last_docx, fallback_dir=dl_dir,
        )
        has_existing = bool(
            (last_pdf and os.path.isfile(last_pdf))
            or (last_docx and os.path.isfile(last_docx))
            or os.path.isfile(existing_probe["pdf"])
        )

        dlg = ReportDialog(
            self,
            default_template=default_tpl,
            clinic=clinic_init,
            department=dept_init,
            doctor=doctor_init,
            reviewer=reviewer_init,
            report_date=report_date_init,
            comments=comments_init,
            output_format=fmt_init,
            templates=tpl_list,
            has_existing_report=has_existing,
            rec_path=self.rec.path,
            fallback_dir=dl_dir,
            last_pdf=last_pdf,
            last_docx=last_docx,
        )
        if not dlg.exec():
            return
        vals = dlg.values()
        clinic = vals["clinic"] or tr("Sleep Center")
        dept = vals["department"]
        doctor = vals["doctor"]
        reviewer = vals["reviewer"]
        report_date = vals["report_date"]
        comments = vals["comments"]
        tpl_id = vals["template_id"]
        out_fmt = vals["output_format"]
        save_mode = vals["save_mode"]
        self._report_comments = comments
        try:
            set_report_prefs(clinic, doctor, department=dept, reviewer=reviewer, report_format=out_fmt)
        except OSError:
            pass

        tpl_cfg = get_template(tpl_id)
        paths = resolve_report_paths(
            self.rec.path,
            out_fmt,
            mode=save_mode,
            last_pdf=last_pdf,
            last_docx=last_docx,
            fallback_dir=dl_dir,
        )
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            if "pdf" in paths:
                build_report(
                    paths["pdf"], self.rec, self.result, clinic, doctor, comments,
                    template=tpl_id, reviewer=reviewer, department=dept,
                    report_date=report_date, template_cfg=tpl_cfg,
                )
            if "docx" in paths:
                build_docx_report(
                    paths["docx"], self.rec, self.result, clinic, doctor, comments,
                    template=tpl_id, reviewer=reviewer, department=dept,
                    report_date=report_date, template_cfg=tpl_cfg,
                )
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Report Failed"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()

        new_draft = {
            "template_id": tpl_id,
            "clinic": clinic,
            "department": dept,
            "doctor": doctor,
            "reviewer": reviewer,
            "report_date": report_date,
            "comments": comments,
            "output_format": out_fmt,
            "last_pdf_path": paths.get("pdf", last_pdf),
            "last_docx_path": paths.get("docx", last_docx),
        }
        try:
            save_report_draft(self.rec.path, new_draft)
        except OSError:
            pass
        self._record_current_in_history(self.result.metrics if self.result else None)

        if "pdf" in paths and "docx" in paths:
            self.status.showMessage(tr("Reports saved: {pdf} and {docx}", pdf=paths["pdf"], docx=paths["docx"]), 12000)
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(paths["pdf"]))
        elif "docx" in paths:
            self.status.showMessage(tr("Report saved: {path}", path=paths["docx"]), 10000)
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(paths["docx"]))
        else:
            self.status.showMessage(tr("Report saved: {path}", path=paths["pdf"]), 10000)
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(paths["pdf"]))

    # ------------------------------------------------------------ 刷新
    def _sync_scale(self, s):
        key = 0 if self.rec is not None and s >= self.rec.duration else int(round(s))
        if key in WINDOWS:
            self.win_box.blockSignals(True)
            self.win_box.setCurrentIndex(WINDOWS.index(key))
            self.win_box.blockSignals(False)

    def _on_win_box(self, i):
        if not self.rec:
            return
        w = WINDOWS[i] or self.rec.duration
        if abs(self.wave.win - w) < 1e-6:
            return
        center = self.wave.t0 + self.wave._visible_secs() / 2
        self.wave.set_window((center // w) * w if WINDOWS[i] else 0, w)
        self.wave.setFocus()

    def _ev_row_selected(self):
        rows = sorted({i.row() for i in self.ev_table.selectedIndexes()})
        if len(rows) == 1 and rows[0] < len(getattr(self, "_shown_events", [])):
            e = self._shown_events[rows[0]]
            self.wave.selected = e
            self.wave.refresh()

    def eventFilter(self, obj, ev):
        if obj is self.ev_table and ev.type() == QtCore.QEvent.KeyPress:
            if ev.key() == QtCore.Qt.Key_Delete and self.result:
                rows = sorted({i.row() for i in self.ev_table.selectedIndexes()}, reverse=True)
                if rows:
                    self.wave.push_undo()
                    for r in rows:
                        e = self._shown_events[r]
                        if e in self.result.events:
                            self.result.events.remove(e)
                    self.wave.selected = None
                    self._on_edited()
                return True
            if ev.key() in (QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                r = self.ev_table.currentRow()
                if r >= 0:
                    self._jump_event_row(r, 0)
                return True
        return super().eventFilter(obj, ev)

    def _toggle_filter(self, on):
        self.wave.filter_on = on
        self.wave.refresh()

    def _toggle_amp_ref(self, on):
        self.wave.show_amp_ref = on
        self.wave.refresh()

    def _sync_amp_ref_action(self, on):
        """通道右键菜单切换了辅助线开关后，同步 View 菜单里的勾选状态（反向不需要同步，
        因为 _toggle_amp_ref 本身就是 View 菜单勾选变化时调用的）。"""
        self.amp_ref_action.blockSignals(True)
        self.amp_ref_action.setChecked(on)
        self.amp_ref_action.blockSignals(False)

    def _on_window(self, t0, disp_win):
        self.overview.set_cursor(t0, disp_win)
        n_frames = getattr(self.wave, "n_frames", 1)
        cur_frame = getattr(self.wave, "cur_frame_no", 1)
        self.page_spin.blockSignals(True)
        self.page_spin.setRange(1, n_frames)
        self.page_spin.setValue(cur_frame)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f" / {n_frames} 帧")
        self._sync_scale(self.wave.win)
        k = int(t0 // EPOCH)
        st = ""
        if self.result and self.result.hypnogram is not None and k < len(self.result.hypnogram):
            st = stage_name(int(self.result.hypnogram[k]))
        n = self.rec.n_epochs if self.rec else 0
        if self.rec and self.wave.win >= self.rec.duration - 1e-6:
            span = "全部"
        elif abs(disp_win - self.wave.win) < 0.25:
            span = WIN_LABEL.get(int(round(self.wave.win)), f"{disp_win:.0f} 秒")
        elif disp_win < 60:
            span = f"{disp_win:.1f} 秒"
        else:
            span = f"{disp_win / 60:.1f} 分"
        self.pos_label.setText(f"  第 {cur_frame}/{n_frames} 帧 ({span}/屏)  帧 {k + 1}/{n}  "
                               f"{fmt_hms(t0)}–{fmt_hms(t0 + disp_win)}  分期: {st}  ")

    def _refresh_all(self):
        self._fill_events()
        self._fill_metrics()
        self._on_window(self.wave.t0, self.wave.win)

    def _fill_events(self):
        flt = self.ev_filter.currentData()
        cat = EVENT_CATS[max(0, self.ev_cat.currentIndex())][1]
        evs = [e for e in (self.result.events if self.result else [])
               if (not flt or e.type == flt) and (cat is None or e.type in cat)]
        n_ex = sum(1 for e in evs if e.info.get("excluded"))
        self.ev_count.setText(f"{len(evs)} 个" + (f"（{n_ex} 个不参与分析）" if n_ex else ""))
        self._shown_events = evs
        self.ev_table.setRowCount(len(evs))
        for i, e in enumerate(evs):
            info = ", ".join(f"{k}={v:.1f}" if isinstance(v, float) else f"{k}={v}" for k, v in e.info.items())
            st = self.rec.start_time if self.rec else None
            clock = fmt_hms(((st.hour * 3600 + st.minute * 60 + st.second) if st else 0) + e.start)
            for j, txt in enumerate((clock, event_abbr(e.type), f"{e.duration:.0f}")):
                it = QtWidgets.QTableWidgetItem(txt)
                it.setToolTip(f"{event_name(e.type)}\n{info}")
                if j == 1:
                    it.setForeground(QtGui.QColor(*event_color(e.type)))
                if e.info.get("excluded"):
                    it.setForeground(QtGui.QColor(175, 175, 175))
                    it.setToolTip("（伪迹/开关灯范围外，不参与分析）\n" + it.toolTip())
                self.ev_table.setItem(i, j, it)
        self.ev_table.resizeColumnsToContents()

    def _on_ev_cat(self, i):
        types = EVENT_CATS[i][1]
        self.ev_filter.blockSignals(True)
        self.ev_filter.clear()
        self.ev_filter.addItem(tr("All"), "")
        for t, cn in EVENT_CN.items():
            if types is None or t in types:
                self.ev_filter.addItem(f"{event_abbr(t)}  {event_name(t)}", t)
        self.ev_filter.blockSignals(False)
        if hasattr(self, "ev_count"):
            self._fill_events()

    def _jump_event_row(self, row, _col):
        e = self._shown_events[row]
        self.wave.select_event(e)

    def _fill_metrics(self):
        m = self.result.metrics if self.result else {}
        rows = [(lab, m[k]) for k, lab in METRIC_ROWS if k in m and m[k] is not None]
        for name, v in (m.get("by_position") or {}).items():
            rows.append((f"{name} AHI", v["ahi"]))
        self.metric_table.setRowCount(len(rows))
        for i, (lab, v) in enumerate(rows):
            if isinstance(v, (str, bool)):
                txt = ("是" if v else "否") if isinstance(v, bool) else v
            else:
                txt = f"{v:.1f}" if np.isfinite(float(v)) else "—"
            short, full = METRIC_ABBR.get(lab, (lab, lab))
            a = QtWidgets.QTableWidgetItem(short)
            a.setToolTip(full)
            self.metric_table.setItem(i, 0, a)
            b = QtWidgets.QTableWidgetItem(txt)
            b.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            self.metric_table.setItem(i, 1, b)
        self.metric_table.resizeColumnsToContents()

    def closeEvent(self, ev):
        if self.dirty and QtWidgets.QMessageBox.question(self, tr("Exit"), tr("Scoring not saved yet. Exit anyway?")) != QtWidgets.QMessageBox.Yes:
            ev.ignore()
            return
        self._dev_timer.stop()
        if self._dev_worker is not None and self._dev_worker.isRunning():
            self._dev_worker.wait(800)
        if self.worker is not None and self.worker.isRunning():
            if not self.worker.wait(1500):
                QtWidgets.QMessageBox.warning(
                    self, tr("Exit"),
                    tr("Analysis is still running. Please wait for it to finish before exiting."),
                )
                self._dev_timer.start()
                ev.ignore()
                return
        ev.accept()
