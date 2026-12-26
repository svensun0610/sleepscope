"""对话框：通道映射、分析设置；后台分析线程。"""
from __future__ import annotations

import datetime as dt
import os
import shutil

from PySide6 import QtCore, QtWidgets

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
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Generate Report"))
        form = QtWidgets.QFormLayout(self)
        self.clinic = QtWidgets.QLineEdit(tr("Sleep Center"))
        self.doctor = QtWidgets.QLineEdit()
        self.comments = QtWidgets.QPlainTextEdit()
        form.addRow(tr("Institution Name"), self.clinic)
        form.addRow(tr("Scoring Physician"), self.doctor)
        form.addRow(tr("Physician's Comments"), self.comments)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)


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


class SleepScreenDeviceDialog(QtWidgets.QDialog):
    """SleepScreen V1 USB 设备管理弹窗：查看状态/电池/RTC/故障、手动校时及直接打开/复制 .ssr 文件。"""

    def __init__(self, snapshot, on_open_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("SleepScreen V1 Device"))
        self.resize(620, 420)
        self._snapshot = snapshot
        self._on_open_path = on_open_path

        lay = QtWidgets.QVBoxLayout(self)
        self.info_label = QtWidgets.QLabel()
        self.info_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.info_label.setStyleSheet("padding:6px;background:#f5f7fa;border:1px solid #d9dee7;border-radius:4px;")
        lay.addWidget(self.info_label)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([tr("File Name"), tr("Duration"), tr("Size"), tr("Modified")])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._open_selected())
        lay.addWidget(self.table, 1)

        btns = QtWidgets.QHBoxLayout()
        self.btn_sync = QtWidgets.QPushButton(tr("Sync Time Now"))
        self.btn_sync.clicked.connect(self._sync_time)
        self.btn_refresh = QtWidgets.QPushButton(tr("Refresh"))
        self.btn_refresh.clicked.connect(self._refresh)
        self.btn_copy = QtWidgets.QPushButton(tr("Copy & Open Locally…"))
        self.btn_copy.clicked.connect(self._copy_and_open)
        self.btn_open = QtWidgets.QPushButton(tr("Open Selected"))
        self.btn_open.setDefault(True)
        self.btn_open.clicked.connect(self._open_selected)
        btn_close = QtWidgets.QPushButton(tr("Close"))
        btn_close.clicked.connect(self.accept)
        btns.addWidget(self.btn_sync)
        btns.addWidget(self.btn_refresh)
        btns.addStretch(1)
        btns.addWidget(self.btn_copy)
        btns.addWidget(self.btn_open)
        btns.addWidget(btn_close)
        lay.addLayout(btns)

        self._render()

    def _render(self):
        s = self._snapshot
        if s is None:
            self.info_label.setText(tr("No SleepScreen V1 device detected. Connect USB-C after powering on."))
            self.btn_sync.setEnabled(False)
            self.btn_copy.setEnabled(False)
            self.btn_open.setEnabled(False)
            self.table.setRowCount(0)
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

        from ..io.ssr import quick_ssr_summary
        from ..utils import fmt_hms

        self.table.setRowCount(len(s.ssr_files))
        for i, (full, name, sz, mtime) in enumerate(s.ssr_files):
            summary = quick_ssr_summary(full)
            dur_s = summary.get("duration_s")
            if dur_s is None:
                dur_txt = "—"
            elif dur_s < 10.0:
                dur_txt = f"{dur_s:.1f}s"
            else:
                dur_txt = fmt_hms(dur_s)
            sz_txt = f"{sz / (1024 * 1024):.2f} MB" if sz >= 1024 * 1024 else f"{sz / 1024:.1f} KB"
            if summary.get("time_valid") and summary.get("start_unix"):
                mt_txt = dt.datetime.fromtimestamp(summary["start_unix"]).strftime("%Y-%m-%d %H:%M:%S")
            else:
                mt_txt = dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
            it_name = QtWidgets.QTableWidgetItem(name)
            it_name.setData(QtCore.Qt.UserRole, full)
            self.table.setItem(i, 0, it_name)
            self.table.setItem(i, 1, QtWidgets.QTableWidgetItem(dur_txt))
            self.table.setItem(i, 2, QtWidgets.QTableWidgetItem(sz_txt))
            self.table.setItem(i, 3, QtWidgets.QTableWidgetItem(mt_txt))
        self.table.resizeColumnsToContents()
        has_files = len(s.ssr_files) > 0
        if has_files:
            self.table.selectRow(0)
        self.btn_copy.setEnabled(has_files)
        self.btn_open.setEnabled(has_files)

    def _selected_path(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        it = self.table.item(row, 0)
        return it.data(QtCore.Qt.UserRole) if it else None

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

    def _open_selected(self):
        p = self._selected_path()
        if not p:
            return
        self.accept()
        self._on_open_path(p)

    def _copy_and_open(self):
        p = self._selected_path()
        if not p:
            return
        dst_dir = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Choose local folder to save .ssr"), "")
        if not dst_dir:
            return
        dst = os.path.join(dst_dir, os.path.basename(p))
        try:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            shutil.copy2(p, dst)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Copy Failed"), str(ex))
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.accept()
        self._on_open_path(dst)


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
