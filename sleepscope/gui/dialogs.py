"""对话框：通道映射、分析设置；后台分析线程。"""
from __future__ import annotations

import datetime as dt
import os
import threading

from PySide6 import QtCore, QtGui, QtWidgets

from ..channels import ROLE_CN, ROLES, role_name
from ..dsp.filters import DISPLAY_FILTERS
from ..i18n import tr
from ..io.devices import DEVICE_IMPORTERS, is_implemented


class ChannelMapDialog(QtWidgets.QDialog):
    def __init__(self, labels, mapping, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Channel Mapping…"))
        form = QtWidgets.QFormLayout(self)
        self.boxes = {}
        for r in ROLES:
            cb = QtWidgets.QComboBox()
            cb.addItem("（无）", "")
            for l in labels:
                cb.addItem(l, l)
            if mapping.get(r):
                cb.setCurrentIndex(cb.findData(mapping[r]))
            form.addRow(ROLE_CN[r], cb)
            self.boxes[r] = cb
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def mapping(self):
        return {r: cb.currentData() for r, cb in self.boxes.items() if cb.currentData()}


class ChannelManagerDialog(QtWidgets.QDialog):
    """通道管理器：集中管理显示顺序、是否显示、通道角色(类型)、增益、反相、
    高低频滤波与工频陷波。取代原来"选择显示通道"的简单勾选列表，覆盖硬件联调/
    判读时常用的"按顺序排好、只看需要的通道、临时调增益/滤波"这类工作流。

    数据模型：self.row_order 是全部信号名称的有序列表(含当前隐藏的)，
    self.row_state[name] 保存该通道的 {role, visible, gain, invert, lo, hi, notch}。
    每个控件的回调都按"名称"闭包，不按"行号"闭包——这样上移/下移/重建表格后，
    任何正在编辑的控件的修改都不会因为行号错位而写到别的通道上。
    """

    ROLE_DEFAULT_NOTCH = ("eeg", "eog", "emg_chin", "leg", "ecg")

    def __init__(self, rec, mapping, wave, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Choose Visible Channels…"))
        self.resize(980, 560)
        self.rec = rec

        rev = {v: k for k, v in mapping.items()}   # name -> role
        visible_names = [n for n, _ in wave.channels]
        # 优先沿用上次保存的完整排序(含隐藏的通道)，让隐藏的通道留在它原来的位置，
        # 而不是每次重新打开都被扔到列表末尾。只在从未保存过、或者信号集合已经
        # 变化(比如换了一份新数据)时，才退回到"可见的在前+剩余按信号原始顺序"。
        persisted = [n for n in getattr(wave, "channel_full_order", []) if n in rec.signals]
        remaining = [n for n in rec.signals if n not in persisted]
        base_order = persisted + remaining if persisted else list(visible_names) + \
            [n for n in rec.signals if n not in visible_names]
        self.row_order = base_order

        self.row_state = {}
        for name in self.row_order:
            role = rev.get(name, "")
            ov = wave.chan_filters.get(name)
            default_lo, default_hi = DISPLAY_FILTERS.get(role, (0.3, 35))
            self.row_state[name] = {
                "role": role,
                "visible": name in visible_names,
                "gain": float(wave.gains.get(name, 1.0)),
                "invert": name in wave.inverted,
                "lo": float(ov["lo"]) if ov and ov["lo"] is not None else default_lo,
                "hi": float(ov["hi"]) if ov and ov["hi"] is not None else default_hi,
                "notch": bool(ov["notch"]) if ov is not None else (role in self.ROLE_DEFAULT_NOTCH),
            }

        lay = QtWidgets.QVBoxLayout(self)
        tip = QtWidgets.QLabel(tr("▲▼ to reorder · check \"Show\" to display · set type/gain/filter per channel"))
        tip.setStyleSheet("color:#666;")
        lay.addWidget(tip)

        self.table = QtWidgets.QTableWidget()
        self.table.setColumnCount(10)
        self.table.setHorizontalHeaderLabels([
            "", tr("Show"), tr("Type"), tr("Channel Name"), tr("Gain"), tr("Invert"),
            tr("High-pass (Hz)"), tr("Low-pass (Hz)"), tr("Notch"), "",
        ])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        # 单选+整行选中：点一下通道名所在的格子（唯一没有自定义控件、不会吞掉
        # 点击事件的格子）就能选中该通道；选中后用下面固定位置的"上移/下移选中
        # 项"按钮操作——按钮位置始终不变，连续点击就能连续移动同一个通道，
        # 不需要像行内箭头那样每次把鼠标挪到新的一行上。
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self._selected_name = None
        self.table.setWordWrap(False)   # 避免较长通道名在窄列里换行、把那一行撑高
        self.table.verticalHeader().setDefaultSectionSize(30)
        lay.addWidget(self.table)

        btn_row = QtWidgets.QHBoxLayout()
        a_up = QtWidgets.QPushButton(tr("▲ Move Selected Up"))
        a_dn = QtWidgets.QPushButton(tr("▼ Move Selected Down"))
        a_up.clicked.connect(lambda: self._move_selected(-1))
        a_dn.clicked.connect(lambda: self._move_selected(1))
        btn_row.addWidget(a_up)
        btn_row.addWidget(a_dn)
        btn_row.addSpacing(16)
        a_all = QtWidgets.QPushButton(tr("Select All"))
        a_none = QtWidgets.QPushButton(tr("Select None"))
        a_all.clicked.connect(lambda: self._select_all(True))
        a_none.clicked.connect(lambda: self._select_all(False))
        btn_row.addWidget(a_all)
        btn_row.addWidget(a_none)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._rebuild_table()

    # ------------------------------------------------------------ 构建/重建
    def _rebuild_table(self):
        self.table.setRowCount(len(self.row_order))
        for i, name in enumerate(self.row_order):
            self._build_row(i, name, self.row_state[name])
        # 用显式固定列宽，而不是 resizeColumnsToContents()——后者会按实际渲染出的
        # 文字宽度自动撑开，在字体缺失/高DPI等环境下可能被撑得过宽导致意外的横向
        # 滚动条，固定宽度更可预期、跨环境更稳定。
        widths = [64, 56, 150, 160, 90, 60, 90, 90, 60, 64]
        for col, w in enumerate(widths):
            self.table.setColumnWidth(col, w)
        # 重建表格后恢复之前的选中项（按名称，不是按行号）——这样"上移/下移
        # 选中项"按钮在连续点击时始终作用在同一个通道上，而不会因为行号重排
        # 而跟错对象。_on_selection_changed 会在 selectRow 触发时把
        # self._selected_name 覆盖成当前行，所以这里用 blockSignals 避免
        # 重建时的程序化选中把 _selected_name 误改掉。
        if self._selected_name in self.row_order:
            self.table.blockSignals(True)
            self.table.selectRow(self.row_order.index(self._selected_name))
            self.table.blockSignals(False)

    def _build_row(self, i, name, st):
        # 上移/下移
        updown = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(updown)
        hl.setContentsMargins(2, 0, 2, 0)
        hl.setSpacing(2)
        up = QtWidgets.QToolButton()
        up.setText("▲")
        up.setEnabled(i > 0)
        up.clicked.connect(lambda _, n=name: self._move_row(n, -1))
        dn = QtWidgets.QToolButton()
        dn.setText("▼")
        dn.setEnabled(i < len(self.row_order) - 1)
        dn.clicked.connect(lambda _, n=name: self._move_row(n, 1))
        hl.addWidget(up)
        hl.addWidget(dn)
        self.table.setCellWidget(i, 0, updown)

        # 是否显示
        vis = QtWidgets.QCheckBox()
        vis.setChecked(st["visible"])
        vis.toggled.connect(lambda v, n=name: self.row_state[n].__setitem__("visible", v))
        self.table.setCellWidget(i, 1, self._centered(vis))

        # 类型(角色)
        combo = QtWidgets.QComboBox()
        combo.addItem(tr("(Unassigned)"), "")
        for r in ROLES:
            combo.addItem(role_name(r), r)
        found = combo.findData(st["role"])
        combo.setCurrentIndex(found if found >= 0 else 0)
        combo.currentIndexChanged.connect(lambda _, n=name, cb=combo: self._set_role(n, cb.currentData()))
        self.table.setCellWidget(i, 2, combo)

        # 名称（只读）
        name_item = QtWidgets.QTableWidgetItem(name)
        name_item.setFlags(QtCore.Qt.ItemIsEnabled)
        self.table.setItem(i, 3, name_item)

        # 增益
        gain = QtWidgets.QDoubleSpinBox()
        gain.setRange(0.001, 100000.0)
        gain.setDecimals(3)
        gain.setSuffix(" ×")
        gain.setValue(st["gain"])
        gain.valueChanged.connect(lambda v, n=name: self.row_state[n].__setitem__("gain", float(v)))
        self.table.setCellWidget(i, 4, gain)

        # 反相
        inv = QtWidgets.QCheckBox()
        inv.setChecked(st["invert"])
        inv.toggled.connect(lambda v, n=name: self.row_state[n].__setitem__("invert", v))
        self.table.setCellWidget(i, 5, self._centered(inv))

        # 高通（低截止）
        lo = QtWidgets.QDoubleSpinBox()
        lo.setRange(0.0, 500.0)
        lo.setDecimals(2)
        lo.setValue(st["lo"])
        lo.valueChanged.connect(lambda v, n=name: self.row_state[n].__setitem__("lo", float(v)))
        self.table.setCellWidget(i, 6, lo)

        # 低通（高截止）
        hi = QtWidgets.QDoubleSpinBox()
        hi.setRange(0.1, 2000.0)
        hi.setDecimals(2)
        hi.setValue(st["hi"])
        hi.valueChanged.connect(lambda v, n=name: self.row_state[n].__setitem__("hi", float(v)))
        self.table.setCellWidget(i, 7, hi)

        # 工频陷波
        notch = QtWidgets.QCheckBox()
        notch.setChecked(st["notch"])
        notch.toggled.connect(lambda v, n=name: self.row_state[n].__setitem__("notch", v))
        self.table.setCellWidget(i, 8, self._centered(notch))

        # 重置本行（增益/反相/滤波恢复默认，不影响排序和是否显示）
        reset = QtWidgets.QToolButton()
        reset.setText(tr("Reset"))
        reset.clicked.connect(lambda _, n=name: self._reset_row(n))
        self.table.setCellWidget(i, 9, reset)

    @staticmethod
    def _centered(widget):
        box = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addStretch(1)
        hl.addWidget(widget)
        hl.addStretch(1)
        return box

    # ------------------------------------------------------------ 交互
    def _move_row(self, name, delta):
        i = self.row_order.index(name)
        j = i + delta
        if 0 <= j < len(self.row_order):
            self.row_order[i], self.row_order[j] = self.row_order[j], self.row_order[i]
            self._rebuild_table()

    def _on_selection_changed(self):
        rows = self.table.selectionModel().selectedRows()
        self._selected_name = self.row_order[rows[0].row()] if rows else None

    def _move_selected(self, delta):
        """"上移/下移选中项"按钮的处理：按钮本身固定在同一个屏幕位置，连续点击
        （鼠标不需要移动）就能连续移动同一个选中的通道——解决行内▲▼箭头每次
        都要把鼠标挪到新一行上才能继续移动同一个通道的不便。"""
        if self._selected_name is None:
            return
        self._move_row(self._selected_name, delta)

    def _set_role(self, name, new_role):
        """同一个角色只能对应一个通道——选中已被别的通道占用的角色时，
        自动把原来那个通道的角色清空（最后一次选择生效），避免产生冲突映射。"""
        new_role = new_role or ""
        if new_role:
            for other, st in self.row_state.items():
                if other != name and st["role"] == new_role:
                    st["role"] = ""
        self.row_state[name]["role"] = new_role
        self._rebuild_table()

    def _reset_row(self, name):
        st = self.row_state[name]
        role = st["role"]
        default_lo, default_hi = DISPLAY_FILTERS.get(role, (0.3, 35))
        st["gain"] = 1.0
        st["invert"] = False
        st["lo"] = default_lo
        st["hi"] = default_hi
        st["notch"] = role in self.ROLE_DEFAULT_NOTCH
        self._rebuild_table()

    def _select_all(self, flag):
        for st in self.row_state.values():
            st["visible"] = flag
        self._rebuild_table()

    # ------------------------------------------------------------ 结果
    def result_value(self):
        """返回 (channels, gains, inverted, chan_filters, mapping)。
        channels: 按当前排序、仅含勾选可见的 [(name, role), ...]，直接喂给
                  WaveformView.set_channel_config()。
        mapping: 角色->通道名 的字典（角色为空的通道不出现在这里），结构和
                 main_window.self.mapping / ChannelMapDialog.mapping() 一致。
        """
        channels = []
        gains = {}
        inverted = set()
        chan_filters = {}
        mapping = {}
        for name in self.row_order:
            st = self.row_state[name]
            role = st["role"]
            gains[name] = st["gain"]
            if st["invert"]:
                inverted.add(name)
            default_lo, default_hi = DISPLAY_FILTERS.get(role, (0.3, 35))
            default_notch = role in self.ROLE_DEFAULT_NOTCH
            if (abs(st["lo"] - default_lo) > 1e-9 or abs(st["hi"] - default_hi) > 1e-9
                    or st["notch"] != default_notch):
                chan_filters[name] = {"lo": st["lo"], "hi": st["hi"], "notch": st["notch"]}
            if role:
                mapping[role] = name
            if st["visible"]:
                channels.append((name, role))
        return channels, gains, inverted, chan_filters, mapping


class AnalysisDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, has_annot=False):
        super().__init__(parent)
        self.setWindowTitle(tr("Auto Analyze…"))
        form = QtWidgets.QFormLayout(self)
        self.rule = QtWidgets.QComboBox()
        self.rule.addItem("AASM 推荐：低通气 ≥30% + ≥3% 氧减或觉醒 (1A)", "3A")
        self.rule.addItem("AASM 可接受 / CMS：低通气 ≥30% + ≥4% 氧减 (1B)", "4")
        self.rule.addItem("不要求氧减/觉醒：低通气仅按气流 ≥30% 下降（研究口径）", "flow")
        form.addRow("呼吸判读规则", self.rule)
        self.method = QtWidgets.QComboBox()
        self.method.addItem("自动（深度学习 > 机器学习 > 规则）", "auto")
        self.method.addItem("深度学习 CNN+LSTM", "dl")
        self.method.addItem("机器学习 GradientBoosting", "ml")
        self.method.addItem("规则法 (AASM 特征 + HMM)", "rule")
        form.addRow("自动分期方法", self.method)
        self.use_annot = QtWidgets.QCheckBox("若文件内含人工分期，则直接使用")
        self.use_annot.setChecked(has_annot)
        self.use_annot.setEnabled(has_annot)
        form.addRow(self.use_annot)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


class ChannelFilterDialog(QtWidgets.QDialog):
    """单通道滤波参数调整：高通/低通截止频率 + 工频陷波开关。

    用于硬件联调场景——自建放大器的噪声/增益特性和商业设备不同，需要现场试参数，
    不想改代码重启。"恢复默认"清除该通道的覆盖，回到按通道角色的默认滤波。
    """

    def __init__(self, name, role, current, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{tr('Filter Parameters')} — {name}")
        form = QtWidgets.QFormLayout(self)
        default_lo, default_hi = DISPLAY_FILTERS.get(role, (0.3, 35))
        self.lo = QtWidgets.QDoubleSpinBox()
        self.lo.setRange(0.0, 500.0)
        self.lo.setDecimals(2)
        self.lo.setSuffix(" Hz")
        self.hi = QtWidgets.QDoubleSpinBox()
        self.hi.setRange(0.1, 2000.0)
        self.hi.setDecimals(2)
        self.hi.setSuffix(" Hz")
        self.notch = QtWidgets.QCheckBox(tr("Mains Notch Filter (50/60 Hz)"))
        if current is not None:
            self.lo.setValue(current["lo"] if current["lo"] is not None else 0.0)
            self.hi.setValue(current["hi"] if current["hi"] is not None else default_hi)
            self.notch.setChecked(current["notch"])
        else:
            self.lo.setValue(default_lo)
            self.hi.setValue(default_hi)
            self.notch.setChecked(role in ("eeg", "eog", "emg_chin", "leg", "ecg"))
        form.addRow(tr("High-pass (low cutoff)"), self.lo)
        form.addRow(tr("Low-pass (high cutoff)"), self.hi)
        form.addRow(self.notch)
        form.addRow(QtWidgets.QLabel(f"{tr('Role Default')}: {default_lo:g}–{default_hi:g} Hz"))
        self.reset_btn = QtWidgets.QPushButton(tr("Restore Default"))
        self.reset_btn.clicked.connect(self._do_reset)
        form.addRow(self.reset_btn)
        self._reset = False
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _do_reset(self):
        self._reset = True
        self.accept()

    def result_value(self):
        """None 表示恢复默认（清除覆盖）；否则返回 {"lo", "hi", "notch"} 字典。"""
        if self._reset:
            return None
        return {"lo": float(self.lo.value()), "hi": float(self.hi.value()), "notch": self.notch.isChecked()}


class ReportDialog(QtWidgets.QDialog):
    def __init__(
        self,
        parent=None,
        *,
        default_template="psg",
        clinic="",
        doctor="",
        comments="",
        save_preview="",
        templates=None,
        department="",
        reviewer="",
        report_date="",
        output_format="pdf",
        has_existing_report=False,
        rec_path=None,
        fallback_dir=None,
        last_pdf="",
        last_docx="",
    ):
        super().__init__(parent)
        from ..report import is_docx_available, list_templates, load_comment_phrases

        self._rec_path = rec_path
        self._fallback_dir = fallback_dir
        self._last_pdf = last_pdf
        self._last_docx = last_docx
        self._has_existing = bool(has_existing_report)
        self._static_preview = save_preview
        self._templates = list(templates) if templates is not None else list_templates()
        self._docx_ok = is_docx_available()
        self._phrases = load_comment_phrases()

        self.setWindowTitle(tr("Generate Report"))
        self.resize(560, 440)
        form = QtWidgets.QFormLayout(self)

        # 模板选择 + 模板设置按钮
        tpl_row = QtWidgets.QHBoxLayout()
        self.template = QtWidgets.QComboBox()
        self.btn_tpl_cfg = QtWidgets.QPushButton(tr("Template Settings…"))
        self.btn_tpl_cfg.clicked.connect(self._open_template_editor)
        tpl_row.addWidget(self.template, 1)
        tpl_row.addWidget(self.btn_tpl_cfg)
        self._reload_template_combo(default_template)
        self.template.currentIndexChanged.connect(self._on_template_changed)
        form.addRow(tr("Report Template"), tpl_row)

        # 机构与科室
        org_row = QtWidgets.QHBoxLayout()
        self.clinic = QtWidgets.QLineEdit(clinic or tr("Sleep Center"))
        self.department = QtWidgets.QLineEdit(department or "")
        self.department.setPlaceholderText(tr("Department"))
        org_row.addWidget(self.clinic, 3)
        org_row.addWidget(self.department, 2)
        form.addRow(tr("Institution Name"), org_row)

        # 判读医生 / 审核医生
        doc_row = QtWidgets.QHBoxLayout()
        self.doctor = QtWidgets.QLineEdit(doctor or "")
        self.reviewer = QtWidgets.QLineEdit(reviewer or "")
        self.reviewer.setPlaceholderText(tr("Reviewed By"))
        doc_row.addWidget(self.doctor, 1)
        doc_row.addWidget(QtWidgets.QLabel(tr("Reviewed By")))
        doc_row.addWidget(self.reviewer, 1)
        form.addRow(tr("Scoring Physician"), doc_row)

        # 报告日期
        self.date_edit = QtWidgets.QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        parsed_d = QtCore.QDate.fromString(report_date, "yyyy-MM-dd") if report_date else QtCore.QDate()
        self.date_edit.setDate(parsed_d if parsed_d.isValid() else QtCore.QDate.currentDate())
        form.addRow(tr("Report Date"), self.date_edit)

        # 常用结论快捷插入 + 意见框
        phr_row = QtWidgets.QHBoxLayout()
        self.phrase_combo = QtWidgets.QComboBox()
        self.btn_insert_phrase = QtWidgets.QPushButton(tr("Insert"))
        self.btn_insert_phrase.clicked.connect(self._insert_phrase)
        self.btn_manage_phrases = QtWidgets.QPushButton(tr("Manage Phrases…"))
        self.btn_manage_phrases.clicked.connect(self._manage_phrases)
        self._reload_phrases_combo()
        phr_row.addWidget(self.phrase_combo, 1)
        phr_row.addWidget(self.btn_insert_phrase)
        phr_row.addWidget(self.btn_manage_phrases)
        form.addRow(tr("Quick Phrases"), phr_row)

        self.comments = QtWidgets.QPlainTextEdit(comments or "")
        self.comments.setMinimumHeight(96)
        form.addRow(tr("Physician's Comments"), self.comments)

        # 输出格式
        self.format_combo = QtWidgets.QComboBox()
        self.format_combo.addItem(tr("PDF (.pdf)"), "pdf")
        self.format_combo.addItem(tr("Word (.docx)"), "docx")
        self.format_combo.addItem(tr("PDF + Word (.pdf & .docx)"), "both")
        if not self._docx_ok:
            for idx in (1, 2):
                item = self.format_combo.model().item(idx)
                if item is not None:
                    item.setEnabled(False)
            self.format_combo.setToolTip(tr("python-docx is not installed; Word (.docx) export is unavailable."))
        want_fmt = output_format if (output_format == "pdf" or self._docx_ok) else "pdf"
        fidx = self.format_combo.findData(want_fmt)
        if fidx >= 0:
            self.format_combo.setCurrentIndex(fidx)
        self.format_combo.currentIndexChanged.connect(self._update_preview)
        form.addRow(tr("Output Format"), self.format_combo)

        # 保存策略（存在历史报告时可切换覆盖）
        self.rb_new = QtWidgets.QRadioButton(tr("New Version"))
        self.rb_overwrite = QtWidgets.QRadioButton(tr("Overwrite Last Version"))
        self.rb_new.setChecked(True)
        self.rb_new.toggled.connect(self._update_preview)
        if self._has_existing:
            mode_row = QtWidgets.QHBoxLayout()
            mode_row.addWidget(self.rb_new)
            mode_row.addWidget(self.rb_overwrite)
            mode_row.addStretch(1)
            form.addRow(tr("Save Mode"), mode_row)

        self.preview_label = QtWidgets.QLabel("")
        self.preview_label.setWordWrap(True)
        self.preview_label.setStyleSheet("color:#666;font-size:8pt;")
        form.addRow(self.preview_label)
        self._update_preview()

        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        ok_btn = bb.button(QtWidgets.QDialogButtonBox.Ok)
        if ok_btn is not None:
            ok_btn.setText(tr("Generate & Open"))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def _reload_template_combo(self, select_id: str):
        self.template.blockSignals(True)
        self.template.clear()
        for t in self._templates:
            lbl = tr(t["name"]) if t.get("builtin") else t["name"]
            self.template.addItem(lbl, t["id"])
        idx = self.template.findData(select_id)
        if idx < 0 and self.template.count() > 0:
            idx = 0
        if idx >= 0:
            self.template.setCurrentIndex(idx)
        self.template.blockSignals(False)

    def _reload_phrases_combo(self):
        self.phrase_combo.clear()
        for p in self._phrases:
            self.phrase_combo.addItem(p["title"], p["text"])
        has_p = bool(self._phrases)
        self.phrase_combo.setEnabled(has_p)
        self.btn_insert_phrase.setEnabled(has_p)

    def _on_template_changed(self):
        tid = self.selected_template()
        tpl = next((t for t in self._templates if t["id"] == tid), None)
        if tpl is None:
            return
        if not self.department.text().strip() and tpl.get("department"):
            self.department.setText(tpl["department"])
        if not self.reviewer.text().strip() and tpl.get("default_reviewer"):
            self.reviewer.setText(tpl["default_reviewer"])

    def _open_template_editor(self):
        from ..report import list_templates
        from .report_template_dialog import ReportTemplateDialog

        dlg = ReportTemplateDialog(self, initial_template_id=self.selected_template())
        if dlg.exec():
            self._templates = list_templates()
            self._reload_template_combo(dlg.selected_template_id())
            self._on_template_changed()

    def _insert_phrase(self):
        txt = str(self.phrase_combo.currentData() or "").strip()
        if not txt:
            return
        cur = self.comments.toPlainText().rstrip()
        self.comments.setPlainText((cur + "\n" + txt) if cur else txt)

    def _manage_phrases(self):
        from ..report import load_comment_phrases
        from .report_template_dialog import CommentPhrasesDialog

        dlg = CommentPhrasesDialog(self)
        if dlg.exec():
            self._phrases = load_comment_phrases()
            self._reload_phrases_combo()

    def _update_preview(self):
        from ..report import resolve_report_paths

        mode = "overwrite" if (self._has_existing and self.rb_overwrite.isChecked()) else "new"
        fmt = self.selected_format()
        if self._rec_path is not None or self._fallback_dir is not None:
            paths = resolve_report_paths(
                self._rec_path,
                fmt,
                mode=mode,
                last_pdf=self._last_pdf,
                last_docx=self._last_docx,
                fallback_dir=self._fallback_dir,
            )
            joined = " | ".join(paths.values())
            key = "Auto-overwrite: {path}" if mode == "overwrite" else "Auto-save to: {path}"
            self.preview_label.setText(tr(key, path=joined))
        elif self._static_preview:
            self.preview_label.setText(tr("Auto-save to: {path}", path=self._static_preview))

    def selected_template(self) -> str:
        return str(self.template.currentData() or "psg")

    def selected_format(self) -> str:
        return str(self.format_combo.currentData() or "pdf")

    def values(self) -> dict:
        mode = "overwrite" if (self._has_existing and self.rb_overwrite.isChecked()) else "new"
        return {
            "template_id": self.selected_template(),
            "clinic": self.clinic.text().strip(),
            "department": self.department.text().strip(),
            "doctor": self.doctor.text().strip(),
            "reviewer": self.reviewer.text().strip(),
            "report_date": self.date_edit.date().toString("yyyy-MM-dd"),
            "comments": self.comments.toPlainText(),
            "output_format": self.selected_format(),
            "save_mode": mode,
        }


class DeviceImportDialog(QtWidgets.QDialog):
    """选择外部设备厂商，用于"打开外部设备数据"。未实现的厂商置灰，提示暂不支持。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        from ..i18n import tr
        self.setWindowTitle(tr("Open External Device Data…"))
        lay = QtWidgets.QVBoxLayout(self)
        self.combo = QtWidgets.QComboBox()
        for key, item in DEVICE_IMPORTERS.items():
            label = item["label"] if is_implemented(key) else f"{item['label']} ({tr('not supported yet')})"
            self.combo.addItem(label, key)
            if not is_implemented(key):
                idx = self.combo.count() - 1
                self.combo.model().item(idx).setEnabled(False)
        lay.addWidget(self.combo)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def selected_device(self):
        return self.combo.currentData()


class _DownloadThread(QtCore.QThread):
    progress = QtCore.Signal(int, int)
    finished_ok = QtCore.Signal(str)
    failed = QtCore.Signal(str)
    cancelled = QtCore.Signal()

    def __init__(self, src_path, patient, *, overwrite_ssr_path=None, device_sn="", start_unix=0, parent=None):
        super().__init__(parent)
        self._src_path = src_path
        self._patient = dict(patient)
        self._overwrite_ssr_path = overwrite_ssr_path
        self._device_sn = device_sn
        self._start_unix = int(start_unix or 0)
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        from ..io.sleepscreen_usb import download_ssr_to_study
        try:
            dst = download_ssr_to_study(
                self._src_path,
                self._patient,
                overwrite_ssr_path=self._overwrite_ssr_path,
                device_sn=self._device_sn,
                start_unix=self._start_unix,
                progress_cb=lambda c, t: self.progress.emit(int(c), int(t)),
                cancel_event=self._cancel,
            )
        except InterruptedError:
            self.cancelled.emit()
        except Exception as ex:
            self.failed.emit(str(ex))
        else:
            self.finished_ok.emit(dst)


def _format_duration(dur_s: float | None) -> str:
    """统一将下载列表“记录时长”格式化为 HH:MM:SS。"""
    if dur_s is None:
        return "—"
    from ..utils import fmt_hms
    return fmt_hms(dur_s)


def _format_recording_time(start_unix: int, dur_s: float | None, mtime: float) -> str:
    """格式化下载列表的“记录时间”列（优先显示起止时间段，未校时回退文件系统修改时间）。"""
    if start_unix and start_unix > 0:
        st = dt.datetime.fromtimestamp(start_unix)
        if dur_s is not None and dur_s >= 1.0:
            en = dt.datetime.fromtimestamp(start_unix + dur_s)
            if en.date() == st.date():
                return f"{st.strftime('%Y-%m-%d %H:%M')} – {en.strftime('%H:%M')}"
            if en.year == st.year:
                return f"{st.strftime('%Y-%m-%d %H:%M')} – {en.strftime('%m-%d %H:%M')}"
            return f"{st.strftime('%Y-%m-%d %H:%M')} – {en.strftime('%Y-%m-%d %H:%M')}"
        return st.strftime("%Y-%m-%d %H:%M:%S")
    return dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")


def _format_local_status(matches: dict) -> tuple[bool, str]:
    """格式化下载列表的“本地状态”列（已下载时附带本地归属病历号/姓名）。"""
    exact = (matches or {}).get("exact") or []
    if not exact:
        return False, tr("Not Downloaded")
    meta = exact[0].get("meta") if isinstance(exact[0], dict) else {}
    pat = meta.get("patient") if isinstance(meta, dict) and isinstance(meta.get("patient"), dict) else {}
    pid = str(pat.get("id", "") or "").strip()
    pname = str(pat.get("name", "") or "").strip()
    tag = " ".join(x for x in (pid, pname) if x)
    if tag:
        return True, tr("Downloaded ({tag})", tag=tag)
    return True, tr("Downloaded")


class SleepScreenDeviceDialog(QtWidgets.QDialog):
    """SleepScreen V1 USB 设备管理弹窗：查看状态/电池/RTC/故障、校时、按次下载（含必填病历号）、重复检测与安全擦除 SD 卡。"""

    def __init__(self, snapshot, on_open_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("SleepScreen V1 Device"))
        self.resize(780, 600)
        self._snapshot = snapshot
        self._on_open_path = on_open_path
        self._extra_patient = {}
        self._dl_thread = None
        self._active_patient = None

        lay = QtWidgets.QVBoxLayout(self)
        self.info_label = QtWidgets.QLabel()
        self.info_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.info_label.setStyleSheet("padding:6px;background:#f5f7fa;border:1px solid #d9dee7;border-radius:4px;")
        lay.addWidget(self.info_label)

        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            tr("File Name"), tr("Duration"), tr("Size"), tr("Recording Time"), tr("Local Status"),
        ])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._download_selected())
        lay.addWidget(self.table, 1)

        # 患者信息（病历号为唯一必填标识）
        pbox = QtWidgets.QGroupBox(tr("Patient Information (Medical Record ID required)"))
        pg = QtWidgets.QGridLayout(pbox)
        pg.setContentsMargins(8, 6, 8, 6)
        pg.setHorizontalSpacing(8)
        pg.setVerticalSpacing(6)
        self.p_id = QtWidgets.QLineEdit()
        self.p_id.setPlaceholderText(tr("Required (Patient ID)"))
        self.p_id.editingFinished.connect(self._on_patient_id_edited)
        self.p_name = QtWidgets.QLineEdit()
        self.p_name.editingFinished.connect(self._update_patient_id_hint)
        self.p_sex = QtWidgets.QComboBox()
        self.p_sex.addItems(["", "男", "女"])
        self.p_age = QtWidgets.QLineEdit()
        self.p_age.setMaximumWidth(64)
        self.p_height = QtWidgets.QLineEdit()
        self.p_height.setMaximumWidth(72)
        self.p_weight = QtWidgets.QLineEdit()
        self.p_weight.setMaximumWidth(72)
        self.p_diag = QtWidgets.QLineEdit()
        self.btn_more_patient = QtWidgets.QPushButton(tr("More / Scales…"))
        self.btn_more_patient.clicked.connect(self._open_full_patient_dialog)
        self.patient_hint = QtWidgets.QLabel("")
        self.patient_hint.setStyleSheet("color:#0a7d32;font-size:8pt;")

        pg.addWidget(QtWidgets.QLabel(tr("Medical Record ID *")), 0, 0)
        pg.addWidget(self.p_id, 0, 1)
        pg.addWidget(QtWidgets.QLabel(tr("Name")), 0, 2)
        pg.addWidget(self.p_name, 0, 3)
        pg.addWidget(QtWidgets.QLabel(tr("Sex")), 0, 4)
        pg.addWidget(self.p_sex, 0, 5)
        pg.addWidget(QtWidgets.QLabel(tr("Age")), 0, 6)
        pg.addWidget(self.p_age, 0, 7)

        pg.addWidget(QtWidgets.QLabel(tr("Height (cm)")), 1, 0)
        pg.addWidget(self.p_height, 1, 1)
        pg.addWidget(QtWidgets.QLabel(tr("Weight (kg)")), 1, 2)
        pg.addWidget(self.p_weight, 1, 3)
        pg.addWidget(QtWidgets.QLabel(tr("Diagnosis / Notes")), 1, 4)
        pg.addWidget(self.p_diag, 1, 5, 1, 2)
        pg.addWidget(self.btn_more_patient, 1, 7)
        pg.addWidget(self.patient_hint, 2, 0, 1, 8)
        lay.addWidget(pbox)

        # 下载路径行
        dir_row = QtWidgets.QHBoxLayout()
        self.dl_dir_label = QtWidgets.QLabel()
        self.dl_dir_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.dl_dir_label.setStyleSheet("color:#555;font-size:8.5pt;")
        self.btn_change_dir = QtWidgets.QPushButton(tr("Change…"))
        self.btn_change_dir.clicked.connect(self._change_download_dir)
        self.btn_reset_dir = QtWidgets.QPushButton(tr("Default"))
        self.btn_reset_dir.clicked.connect(self._reset_download_dir)
        dir_row.addWidget(self.dl_dir_label, 1)
        dir_row.addWidget(self.btn_change_dir)
        dir_row.addWidget(self.btn_reset_dir)
        lay.addLayout(dir_row)

        # 下载进度条（默认隐藏）
        prog_row = QtWidgets.QHBoxLayout()
        self.dl_progress = QtWidgets.QProgressBar()
        self.dl_progress.setRange(0, 100)
        self.dl_progress.setTextVisible(True)
        self.btn_cancel_dl = QtWidgets.QPushButton(tr("Cancel"))
        self.btn_cancel_dl.clicked.connect(self._cancel_download)
        prog_row.addWidget(self.dl_progress, 1)
        prog_row.addWidget(self.btn_cancel_dl)
        self.dl_prog_widget = QtWidgets.QWidget()
        self.dl_prog_widget.setLayout(prog_row)
        self.dl_prog_widget.hide()
        lay.addWidget(self.dl_prog_widget)

        btns = QtWidgets.QHBoxLayout()
        self.btn_sync = QtWidgets.QPushButton(tr("Sync Time Now"))
        self.btn_sync.clicked.connect(self._sync_time)
        self.btn_refresh = QtWidgets.QPushButton(tr("Refresh"))
        self.btn_refresh.clicked.connect(self._refresh)
        self.btn_erase = QtWidgets.QPushButton(tr("Erase SD Data…"))
        self.btn_erase.setStyleSheet("QPushButton{color:#b00020;}")
        self.btn_erase.clicked.connect(self._erase_sd)
        self.chk_open_after = QtWidgets.QCheckBox(tr("Open after download"))
        self.chk_open_after.setChecked(True)
        self.chk_open_after.toggled.connect(self._update_download_btn_text)
        self.btn_download = QtWidgets.QPushButton(tr("Download & Open"))
        self.btn_download.setDefault(True)
        self.btn_download.clicked.connect(self._download_selected)
        self.btn_close = QtWidgets.QPushButton(tr("Close"))
        self.btn_close.clicked.connect(self.reject)
        btns.addWidget(self.btn_sync)
        btns.addWidget(self.btn_refresh)
        btns.addWidget(self.btn_erase)
        btns.addStretch(1)
        btns.addWidget(self.chk_open_after)
        btns.addWidget(self.btn_download)
        btns.addWidget(self.btn_close)
        lay.addLayout(btns)

        self._refresh_download_dir()
        self._render()

    def _update_download_btn_text(self, checked):
        self.btn_download.setText(tr("Download & Open") if checked else tr("Download"))

    def _collect_patient(self) -> dict:
        p = dict(self._extra_patient)
        p["id"] = self.p_id.text().strip()
        p["name"] = self.p_name.text().strip()
        p["sex"] = self.p_sex.currentText().strip()
        p["age"] = self.p_age.text().strip()
        p["height"] = self.p_height.text().strip()
        p["weight"] = self.p_weight.text().strip()
        p["diagnosis"] = self.p_diag.text().strip()
        try:
            h, w = float(p["height"]) / 100.0, float(p["weight"])
            if h > 0:
                p["bmi"] = f"{w / h / h:.1f}"
        except Exception:
            pass
        return p

    def _apply_patient(self, p: dict):
        self.p_id.setText(str(p.get("id", "")))
        self.p_name.setText(str(p.get("name", "")))
        sex = str(p.get("sex", ""))
        idx = self.p_sex.findText(sex)
        self.p_sex.setCurrentIndex(idx if idx >= 0 else 0)
        self.p_age.setText(str(p.get("age", "")))
        self.p_height.setText(str(p.get("height", "")))
        self.p_weight.setText(str(p.get("weight", "")))
        self.p_diag.setText(str(p.get("diagnosis", "")))
        self._extra_patient = {
            k: v for k, v in p.items()
            if k not in ("id", "name", "sex", "age", "height", "weight", "diagnosis")
        }

    def _open_full_patient_dialog(self):
        from .tools_windows import PatientDialog
        dlg = PatientDialog(self._collect_patient(), self)
        if dlg.exec():
            self._apply_patient(dlg.info())

    def _render(self):
        s = self._snapshot
        if s is None:
            self.info_label.setText(tr("No SleepScreen V1 device detected. Connect USB-C after powering on."))
            self.btn_sync.setEnabled(False)
            self.btn_erase.setEnabled(False)
            self.btn_download.setEnabled(False)
            self.table.setRowCount(0)
            self.patient_hint.setText("")
            return

        self.btn_sync.setEnabled(True)
        t_txt = dt.datetime.fromtimestamp(s.unix_time).strftime("%Y-%m-%d %H:%M:%S") if s.unix_time else "—"
        rtc_txt = f"{t_txt} ({tr('Synced') if s.rtc_valid else tr('Unsynced')})"
        fw_txt = f"{(s.fw_version >> 16) & 0xFF}.{(s.fw_version >> 8) & 0xFF}.{s.fw_version & 0xFF}"
        mount_txt = s.mount_dir or tr("Not mounted")
        fault_txt = f"0x{s.fault_code:04X}" + (f" (info=0x{s.fault_info:08X})" if s.fault_code else "")
        self.info_label.setText(
            f"<b>SN:</b> {s.sn} &nbsp;|&nbsp; <b>FW:</b> v{fw_txt} &nbsp;|&nbsp; <b>State:</b> {s.state_name}<br>"
            f"<b>{tr('Battery')}:</b> {s.bat_pct}% ({s.bat_mv} mV) &nbsp;|&nbsp; "
            f"<b>SD Free:</b> {s.sd_free_mb} MB &nbsp;|&nbsp; <b>Fault:</b> {fault_txt} &nbsp;|&nbsp; "
            f"<b>Boots:</b> {s.boot_count}<br>"
            f"<b>RTC:</b> {rtc_txt}<br>"
            f"<b>USB Drive:</b> {mount_txt} &nbsp;|&nbsp; <b>Port:</b> {s.port}"
        )

        from ..io.sleepscreen_usb import find_local_study_matches, get_download_dir
        from ..io.ssr import quick_ssr_summary

        dl_root = get_download_dir()
        prev_row = max(0, self.table.currentRow())
        self.table.blockSignals(True)
        self.table.setRowCount(len(s.ssr_files))
        for i, (full, name, sz, mtime) in enumerate(s.ssr_files):
            summary = quick_ssr_summary(full)
            dur_s = summary.get("duration_s")
            dur_txt = _format_duration(dur_s)
            sz_txt = f"{sz / (1024 * 1024):.2f} MB" if sz >= 1024 * 1024 else f"{sz / 1024:.1f} KB"
            start_unix = int(summary["start_unix"]) if summary.get("time_valid") and summary.get("start_unix") else 0
            mt_txt = _format_recording_time(start_unix, dur_s, mtime)
            matches = find_local_study_matches(dl_root, name, sz, device_sn=s.sn, start_unix=start_unix)
            is_downloaded, status_txt = _format_local_status(matches)

            it_name = QtWidgets.QTableWidgetItem(name)
            it_name.setData(QtCore.Qt.UserRole, {
                "full": full,
                "name": name,
                "size": sz,
                "start_unix": start_unix,
                "matches": matches,
            })
            it_status = QtWidgets.QTableWidgetItem(status_txt)
            it_status.setForeground(QtGui.QColor("#0a7d32") if is_downloaded else QtGui.QColor("#777777"))
            if is_downloaded:
                it_status.setToolTip(matches["exact"][0]["ssr_path"])
            self.table.setItem(i, 0, it_name)
            self.table.setItem(i, 1, QtWidgets.QTableWidgetItem(dur_txt))
            self.table.setItem(i, 2, QtWidgets.QTableWidgetItem(sz_txt))
            self.table.setItem(i, 3, QtWidgets.QTableWidgetItem(mt_txt))
            self.table.setItem(i, 4, it_status)
        self.table.resizeColumnsToContents()
        self.table.blockSignals(False)

        has_files = len(s.ssr_files) > 0
        if has_files:
            self.table.selectRow(min(prev_row, len(s.ssr_files) - 1))
            self._on_row_selected()
        else:
            self.patient_hint.setText("")
        self.btn_download.setEnabled(has_files)
        self.btn_erase.setEnabled(bool(s.mount_dir) and has_files)

    def _selected_entry(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        it = self.table.item(row, 0)
        return it.data(QtCore.Qt.UserRole) if it else None

    def _on_row_selected(self):
        ent = self._selected_entry()
        if not ent:
            self.patient_hint.setText("")
            return
        exact = ent["matches"]["exact"]
        if exact:
            meta = exact[0].get("meta") or {}
            pat = meta.get("patient") if isinstance(meta.get("patient"), dict) else None
            if pat:
                self._apply_patient(pat)
                self.patient_hint.setStyleSheet("color:#0a7d32;font-size:8pt;")
                self.patient_hint.setText(tr("Loaded saved patient info from local record"))
                return
        self.patient_hint.setText("")

    def _on_patient_id_edited(self):
        pid = self.p_id.text().strip()
        if not pid:
            self.patient_hint.setText("")
            return
        from ..io.sleepscreen_usb import find_studies_by_patient_id, get_download_dir
        studies = find_studies_by_patient_id(get_download_dir(), pid)
        if not studies:
            self.patient_hint.setText("")
            return
        latest = studies[0]["patient"]
        cur_name = self.p_name.text().strip()
        existing_name = str(latest.get("name", "")).strip()
        if existing_name and cur_name and cur_name != existing_name:
            self.patient_hint.setStyleSheet("color:#b45309;font-size:8pt;")
            self.patient_hint.setText(
                tr("Warning: ID '{pid}' is already linked to '{existing}'", pid=pid, existing=existing_name),
            )
            return
        if not cur_name:
            self._apply_patient(latest)
        self.patient_hint.setStyleSheet("color:#0a7d32;font-size:8pt;")
        self.patient_hint.setText(
            tr("Matched existing patient (ID: {pid}, {n} prior study/studies)", pid=pid, n=len(studies)),
        )

    def _update_patient_id_hint(self):
        pid = self.p_id.text().strip()
        name = self.p_name.text().strip()
        if not pid:
            return
        from ..io.sleepscreen_usb import find_patient_id_name_conflict, find_studies_by_patient_id, get_download_dir
        dl_root = get_download_dir()
        conflict = find_patient_id_name_conflict(dl_root, pid, name)
        if conflict is not None:
            existing_name = str(conflict["patient"].get("name", "")).strip()
            self.patient_hint.setStyleSheet("color:#b45309;font-size:8pt;")
            self.patient_hint.setText(
                tr("Warning: ID '{pid}' is already linked to '{existing}'", pid=pid, existing=existing_name),
            )
            return
        studies = find_studies_by_patient_id(dl_root, pid)
        if studies:
            self.patient_hint.setStyleSheet("color:#0a7d32;font-size:8pt;")
            self.patient_hint.setText(
                tr("Matched existing patient (ID: {pid}, {n} prior study/studies)", pid=pid, n=len(studies)),
            )

    def _sync_time(self):
        if self._snapshot is None:
            return
        from ..io.sleepscreen_usb import sync_device_time
        ok, unix_t = sync_device_time(self._snapshot.port)
        if ok:
            self._snapshot.rtc_valid = True
            self._snapshot.unix_time = unix_t
            self._render()
            QtWidgets.QMessageBox.information(self, tr("Sync Time Now"), tr("RTC time synchronized."))
        else:
            QtWidgets.QMessageBox.warning(self, tr("Sync Time Now"), tr("Failed to synchronize RTC time."))

    def _refresh(self):
        from ..io.sleepscreen_usb import probe_and_sync_device
        hint = self._snapshot.port if self._snapshot else None
        self._snapshot = probe_and_sync_device(auto_sync=False, port_hint=hint)
        self._render()

    def _refresh_download_dir(self):
        from ..io.sleepscreen_usb import get_download_dir
        path = get_download_dir()
        self.dl_dir_label.setText(tr("Download folder: {path}", path=path))
        self.dl_dir_label.setToolTip(path)

    def _change_download_dir(self):
        from ..io.sleepscreen_usb import get_download_dir, set_download_dir
        cur = get_download_dir()
        d = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Download Folder…"), cur if os.path.isdir(cur) else "")
        if not d:
            return
        set_download_dir(d)
        self._refresh_download_dir()
        self._render()

    def _reset_download_dir(self):
        from ..io.sleepscreen_usb import set_download_dir
        set_download_dir(None)
        self._refresh_download_dir()
        self._render()

    def _set_busy(self, busy: bool):
        for w in (
            self.table, self.btn_sync, self.btn_refresh, self.btn_erase,
            self.btn_download, self.btn_change_dir, self.btn_reset_dir,
            self.btn_more_patient, self.chk_open_after,
            self.p_id, self.p_name, self.p_sex, self.p_age,
            self.p_height, self.p_weight, self.p_diag, self.btn_close,
        ):
            w.setEnabled(not busy)
        self.dl_prog_widget.setVisible(busy)
        self.btn_cancel_dl.setEnabled(busy)

    def _download_selected(self):
        if self._dl_thread is not None and self._dl_thread.isRunning():
            return
        ent = self._selected_entry()
        if not ent or self._snapshot is None:
            return
        from ..io.sleepscreen_usb import (
            exact_match_for_patient,
            find_local_study_matches,
            find_patient_id_name_conflict,
            get_download_dir,
            save_study_meta,
        )

        dl_root = get_download_dir()
        matches = find_local_study_matches(
            dl_root, ent["name"], ent["size"],
            device_sn=self._snapshot.sn, start_unix=ent["start_unix"],
        )
        exact = matches["exact"]
        conflicts = matches["name_conflict"]

        patient = self._collect_patient()
        if not patient["id"] and exact:
            meta = exact[0].get("meta") or {}
            saved_pat = meta.get("patient") if isinstance(meta.get("patient"), dict) else None
            if saved_pat and saved_pat.get("id"):
                self._apply_patient(saved_pat)
                patient = self._collect_patient()

        if not patient["id"]:
            QtWidgets.QMessageBox.warning(
                self, tr("Download Failed"), tr("Please enter Medical Record ID (required)."),
            )
            self.p_id.setFocus()
            return

        exact_same_pid = exact_match_for_patient(exact, patient["id"])
        name_conflict = find_patient_id_name_conflict(
            dl_root,
            patient["id"],
            patient.get("name", ""),
            exclude_ssr_path=exact_same_pid["ssr_path"] if exact_same_pid else None,
        )
        if name_conflict is not None:
            existing_name = str(name_conflict["patient"].get("name", "")).strip()
            cbox = QtWidgets.QMessageBox(self)
            cbox.setIcon(QtWidgets.QMessageBox.Warning)
            cbox.setWindowTitle(tr("Patient ID / Name Mismatch"))
            cbox.setText(
                tr(
                    "Medical Record ID '{pid}' is already linked to '{existing}', but you entered '{current}'.\n"
                    "Please verify this is the same patient.",
                    pid=patient["id"], existing=existing_name, current=patient.get("name", ""),
                ),
            )
            btn_use_existing = cbox.addButton(
                tr("Use Existing Name ({existing})", existing=existing_name), QtWidgets.QMessageBox.AcceptRole,
            )
            btn_keep = cbox.addButton(tr("Continue Anyway"), QtWidgets.QMessageBox.DestructiveRole)
            cbox.addButton(tr("Cancel"), QtWidgets.QMessageBox.RejectRole)
            cbox.setDefaultButton(btn_use_existing)
            cbox.exec()
            c_clicked = cbox.clickedButton()
            if c_clicked is btn_use_existing:
                self.p_name.setText(existing_name)
                patient["name"] = existing_name
            elif c_clicked is not btn_keep:
                self.p_id.setFocus()
                return

        overwrite_path = None
        if exact_same_pid is not None:
            local_ssr = exact_same_pid["ssr_path"]
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Question)
            box.setWindowTitle(tr("Recording Already Downloaded"))
            box.setText(
                tr(
                    "This recording already exists for Medical Record ID '{pid}':\n{path}\n"
                    "To assign it to another patient, please change the Medical Record ID first.",
                    pid=patient["id"], path=local_ssr,
                ),
            )
            btn_open_local = box.addButton(tr("Open Local Copy"), QtWidgets.QMessageBox.AcceptRole)
            btn_redownload = box.addButton(tr("Re-download (Overwrite)"), QtWidgets.QMessageBox.DestructiveRole)
            box.addButton(tr("Cancel"), QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(btn_open_local)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_open_local:
                try:
                    save_study_meta(local_ssr, patient)
                except OSError:
                    pass
                if self.chk_open_after.isChecked():
                    self.accept()
                    self._on_open_path(local_ssr, patient)
                else:
                    self._render()
                return
            if clicked is btn_redownload:
                overwrite_path = local_ssr
            else:
                return
        elif exact:
            local_ssr = exact[0]["ssr_path"]
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Question)
            box.setWindowTitle(tr("Recording Already Downloaded"))
            box.setText(tr("This recording already exists on your computer:\n{path}", path=local_ssr))
            btn_open_local = box.addButton(tr("Open Local Copy"), QtWidgets.QMessageBox.AcceptRole)
            btn_redownload = box.addButton(tr("Re-download (Overwrite)"), QtWidgets.QMessageBox.DestructiveRole)
            btn_new_copy = box.addButton(
                tr("Save Under New ID ({pid})", pid=patient["id"]), QtWidgets.QMessageBox.ActionRole,
            )
            box.addButton(tr("Cancel"), QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(btn_open_local)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_open_local:
                try:
                    save_study_meta(local_ssr, patient)
                except OSError:
                    pass
                if self.chk_open_after.isChecked():
                    self.accept()
                    self._on_open_path(local_ssr, patient)
                else:
                    self._render()
                return
            if clicked is btn_redownload:
                overwrite_path = local_ssr
            elif clicked is btn_new_copy:
                overwrite_path = None
            else:
                return
        elif conflicts:
            local_ssr = conflicts[0]["ssr_path"]
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Warning)
            box.setWindowTitle(tr("File Name Conflict"))
            box.setText(
                tr("A different recording with the same name already exists:\n{path}\nHow would you like to save this file?",
                   path=local_ssr),
            )
            btn_new_copy = box.addButton(tr("Save as New Copy"), QtWidgets.QMessageBox.AcceptRole)
            btn_overwrite = box.addButton(tr("Overwrite Existing"), QtWidgets.QMessageBox.DestructiveRole)
            box.addButton(tr("Cancel"), QtWidgets.QMessageBox.RejectRole)
            box.setDefaultButton(btn_new_copy)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_new_copy:
                overwrite_path = None
            elif clicked is btn_overwrite:
                overwrite_path = local_ssr
            else:
                return

        self._active_patient = patient
        self.dl_progress.setValue(0)
        self.dl_progress.setFormat(tr("Downloading…"))
        self._set_busy(True)
        th = _DownloadThread(
            ent["full"], patient,
            overwrite_ssr_path=overwrite_path,
            device_sn=self._snapshot.sn,
            start_unix=ent["start_unix"],
            parent=self,
        )
        th.progress.connect(self._on_download_progress)
        th.finished_ok.connect(self._on_download_done)
        th.cancelled.connect(self._on_download_cancelled)
        th.failed.connect(self._on_download_failed)
        self._dl_thread = th
        th.start()

    def _on_download_progress(self, copied: int, total: int):
        pct = int(round(copied * 100.0 / total)) if total > 0 else 0
        self.dl_progress.setValue(max(0, min(100, pct)))
        self.dl_progress.setFormat(
            tr("Downloading {done:.1f} / {total:.1f} MB ({pct}%)",
               done=copied / (1024 * 1024), total=total / (1024 * 1024), pct=pct),
        )

    def _on_download_done(self, dst: str):
        self._set_busy(False)
        patient = self._active_patient
        self._active_patient = None
        if self.chk_open_after.isChecked():
            self.accept()
            self._on_open_path(dst, patient)
        else:
            self._render()
            QtWidgets.QMessageBox.information(self, tr("Download"), tr("Saved to:\n{path}", path=dst))

    def _on_download_cancelled(self):
        self._set_busy(False)
        self._active_patient = None

    def _on_download_failed(self, msg: str):
        self._set_busy(False)
        self._active_patient = None
        QtWidgets.QMessageBox.critical(self, tr("Download Failed"), msg)

    def _cancel_download(self):
        if self._dl_thread is not None and self._dl_thread.isRunning():
            self.btn_cancel_dl.setEnabled(False)
            self.dl_progress.setFormat(tr("Cancelling…"))
            self._dl_thread.cancel()

    def _erase_sd(self):
        s = self._snapshot
        if s is None or not s.mount_dir or not s.ssr_files:
            return
        from ..io.sleepscreen_usb import erase_device_recordings, find_local_study_matches, get_download_dir
        from ..io.ssr import quick_ssr_summary

        dl_root = get_download_dir()
        downloaded_names = []
        undownloaded_names = []
        total_bytes = 0
        for full, name, sz, _mtime in s.ssr_files:
            total_bytes += sz
            summary = quick_ssr_summary(full)
            start_unix = int(summary["start_unix"]) if summary.get("time_valid") and summary.get("start_unix") else 0
            matches = find_local_study_matches(dl_root, name, sz, device_sn=s.sn, start_unix=start_unix)
            if matches["exact"]:
                downloaded_names.append(name)
            else:
                undownloaded_names.append(name)

        total_n = len(s.ssr_files)
        total_mb = total_bytes / (1024 * 1024)
        msg = tr("SD card has {n} recording(s) ({mb:.1f} MB).", n=total_n, mb=total_mb)
        if undownloaded_names:
            msg += "\n\n" + tr(
                "Warning: {n} file(s) have NOT been downloaded locally yet and cannot be recovered!",
                n=len(undownloaded_names),
            )

        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Warning)
        box.setWindowTitle(tr("Erase SD Data…"))
        box.setText(msg)
        btn_dl_only = None
        if downloaded_names and undownloaded_names:
            btn_dl_only = box.addButton(
                tr("Erase Downloaded Only ({n})", n=len(downloaded_names)), QtWidgets.QMessageBox.AcceptRole,
            )
        btn_all = box.addButton(tr("Erase All ({n})", n=total_n), QtWidgets.QMessageBox.DestructiveRole)
        btn_cancel = box.addButton(tr("Cancel"), QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(btn_cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_dl_only and btn_dl_only is not None:
            targets = downloaded_names
        elif clicked is btn_all:
            targets = None
        else:
            return

        try:
            deleted, errs, used_cdc = erase_device_recordings(s.port, s.mount_dir, filenames=targets)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Erase SD Data…"), str(ex))
            return
        if used_cdc and deleted > 0:
            # 设备擦除后会软重连刷新只读盘视图，延迟 2.5s 非阻塞刷新列表
            QtCore.QTimer.singleShot(2500, self._refresh)
        else:
            self._refresh()
        if errs:
            QtWidgets.QMessageBox.warning(
                self, tr("Erase SD Data…"),
                tr("Deleted {n} file(s), {e} error(s):\n{detail}", n=deleted, e=len(errs), detail="\n".join(errs[:5])),
            )
        else:
            QtWidgets.QMessageBox.information(
                self, tr("Erase SD Data…"), tr("Erased {n} recording(s) from SD card.", n=deleted),
            )

    def reject(self):
        if self._dl_thread is not None and self._dl_thread.isRunning():
            self._cancel_download()
            self._dl_thread.wait(2000)
        super().reject()


class Worker(QtCore.QThread):
    progress = QtCore.Signal(str, int)
    done = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(self, fn, *a, **kw):
        super().__init__()
        self.fn, self.a, self.kw = fn, a, kw

    def run(self):
        try:
            self.done.emit(self.fn(*self.a, progress=lambda m, p: self.progress.emit(m, p), **self.kw))
        except Exception as ex:  # noqa
            import traceback
            self.failed.emit(f"{ex}\n\n{traceback.format_exc()}")
