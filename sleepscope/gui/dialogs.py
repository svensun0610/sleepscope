"""对话框：通道映射、分析设置；后台分析线程。"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from ..channels import ROLE_CN, ROLES
from ..i18n import tr
from ..io.devices import DEVICE_IMPORTERS, is_implemented


class ChannelMapDialog(QtWidgets.QDialog):
    def __init__(self, labels, mapping, parent=None):
        super().__init__(parent)
        self.setWindowTitle("通道映射")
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


class AnalysisDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, has_annot=False):
        super().__init__(parent)
        self.setWindowTitle("自动分析设置")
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
