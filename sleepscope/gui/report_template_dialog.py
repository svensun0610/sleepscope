"""报告模板可视化编辑器与常用临床结论短语库管理弹窗。"""
from __future__ import annotations

import copy
import os
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

from ..i18n import tr
from ..report.templates import (
    ACCENT_PRESETS,
    ALL_PATIENT_FIELDS,
    ALL_TREND_PANELS,
    BUILTIN_TEMPLATE_IDS,
    REPORT_TEMPLATES,
    SECTION_LABELS,
    default_comment_phrases,
    delete_template,
    duplicate_template,
    export_template_file,
    import_template_file,
    list_templates,
    load_comment_phrases,
    normalize_template,
    save_comment_phrases,
    save_template,
)


def _set_swatch(lbl: QtWidgets.QLabel, hex_color: str):
    lbl.setStyleSheet(
        f"background:{hex_color};border:1px solid #8fa0b5;border-radius:3px;"
    )


def _update_img_preview(lbl: QtWidgets.QLabel, path: str, max_w: int = 160, max_h: int = 44):
    if path and os.path.isfile(path):
        pm = QtGui.QPixmap(path)
        if not pm.isNull():
            lbl.setPixmap(pm.scaled(max_w, max_h, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))
            lbl.setText("")
            return
    lbl.setPixmap(QtGui.QPixmap())
    lbl.setText(tr("No image selected"))


class CommentPhrasesDialog(QtWidgets.QDialog):
    """常用临床结论短语库管理弹窗。"""

    def __init__(self, parent=None, *, phrases_path: str | None = None):
        super().__init__(parent)
        self._phrases_path = phrases_path
        self.setWindowTitle(tr("Manage Quick Phrases"))
        self.resize(620, 400)
        self._phrases: list[dict[str, str]] = [
            {"title": p["title"], "text": p["text"]}
            for p in load_comment_phrases(phrases_path)
        ]
        self._cur_idx = -1
        self._loading = False

        lay = QtWidgets.QVBoxLayout(self)
        body = QtWidgets.QHBoxLayout()
        lay.addLayout(body, 1)

        left = QtWidgets.QVBoxLayout()
        self.list_w = QtWidgets.QListWidget()
        self.list_w.currentRowChanged.connect(self._on_row_changed)
        left.addWidget(self.list_w, 1)

        lbtns = QtWidgets.QHBoxLayout()
        self.btn_add = QtWidgets.QPushButton(tr("Add"))
        self.btn_add.clicked.connect(self._add_phrase)
        self.btn_del = QtWidgets.QPushButton(tr("Delete"))
        self.btn_del.clicked.connect(self._delete_phrase)
        self.btn_reset = QtWidgets.QPushButton(tr("Restore Default"))
        self.btn_reset.clicked.connect(self._reset_default)
        lbtns.addWidget(self.btn_add)
        lbtns.addWidget(self.btn_del)
        lbtns.addWidget(self.btn_reset)
        left.addLayout(lbtns)
        body.addLayout(left, 2)

        right = QtWidgets.QFormLayout()
        self.ed_title = QtWidgets.QLineEdit()
        self.ed_title.textChanged.connect(self._sync_current)
        self.ed_text = QtWidgets.QPlainTextEdit()
        self.ed_text.textChanged.connect(self._sync_current)
        right.addRow(tr("Title"), self.ed_title)
        right.addRow(tr("Content"), self.ed_text)
        body.addLayout(right, 3)

        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Save).setText(tr("Save"))
        bb.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Cancel"))
        bb.accepted.connect(self._on_save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._reload_list(0 if self._phrases else -1)

    def _reload_list(self, select_row: int):
        self._loading = True
        self.list_w.clear()
        for p in self._phrases:
            self.list_w.addItem(p["title"] or tr("Untitled"))
        self._loading = False
        if 0 <= select_row < len(self._phrases):
            self.list_w.setCurrentRow(select_row)
            self._on_row_changed(select_row)
        else:
            self._cur_idx = -1
            self.ed_title.clear()
            self.ed_text.clear()
            self.ed_title.setEnabled(False)
            self.ed_text.setEnabled(False)

    def _on_row_changed(self, row: int):
        if self._loading:
            return
        self._sync_current()
        self._cur_idx = row
        self._loading = True
        if 0 <= row < len(self._phrases):
            self.ed_title.setEnabled(True)
            self.ed_text.setEnabled(True)
            self.ed_title.setText(self._phrases[row]["title"])
            self.ed_text.setPlainText(self._phrases[row]["text"])
        else:
            self.ed_title.setEnabled(False)
            self.ed_text.setEnabled(False)
            self.ed_title.clear()
            self.ed_text.clear()
        self._loading = False

    def _sync_current(self):
        if self._loading or not (0 <= self._cur_idx < len(self._phrases)):
            return
        t = self.ed_title.text().strip()
        txt = self.ed_text.toPlainText()
        self._phrases[self._cur_idx]["title"] = t
        self._phrases[self._cur_idx]["text"] = txt
        it = self.list_w.item(self._cur_idx)
        if it is not None:
            it.setText(t or txt[:16] or tr("Untitled"))

    def _add_phrase(self):
        self._sync_current()
        self._phrases.append({"title": tr("New Phrase"), "text": ""})
        self._reload_list(len(self._phrases) - 1)
        self.ed_title.setFocus()
        self.ed_title.selectAll()

    def _delete_phrase(self):
        if not (0 <= self._cur_idx < len(self._phrases)):
            return
        idx = self._cur_idx
        self._phrases.pop(idx)
        self._reload_list(min(idx, len(self._phrases) - 1))

    def _reset_default(self):
        self._phrases = default_comment_phrases()
        self._reload_list(0 if self._phrases else -1)

    def _on_save(self):
        self._sync_current()
        save_comment_phrases(self._phrases, phrases_path=self._phrases_path)
        self.accept()


class ReportTemplateDialog(QtWidgets.QDialog):
    """报告模板可视化编辑器（抬头/外观、章节排序与开关、患者字段与签名）。"""

    def __init__(self, parent=None, *, initial_template_id: str = "psg", templates_dir: str | None = None):
        super().__init__(parent)
        self._templates_dir = templates_dir
        self.setWindowTitle(tr("Report Templates…"))
        self.resize(840, 560)

        self._templates: list[dict[str, Any]] = [
            copy.deepcopy(t) for t in list_templates(templates_dir)
        ]
        self._dirty_ids: set[str] = set()
        self._cur_idx = -1
        self._loading = False
        self._accent_color = "#1B365D"

        root = QtWidgets.QVBoxLayout(self)
        split = QtWidgets.QHBoxLayout()
        root.addLayout(split, 1)

        # ---- 左侧模板列表
        left = QtWidgets.QVBoxLayout()
        self.tpl_list = QtWidgets.QListWidget()
        self.tpl_list.setMinimumWidth(210)
        self.tpl_list.currentRowChanged.connect(self._on_tpl_selected)
        left.addWidget(self.tpl_list, 1)

        lg1 = QtWidgets.QHBoxLayout()
        self.btn_dup = QtWidgets.QPushButton(tr("Duplicate"))
        self.btn_dup.clicked.connect(self._duplicate_current)
        self.btn_del_reset = QtWidgets.QPushButton(tr("Restore Default"))
        self.btn_del_reset.clicked.connect(self._delete_or_reset_current)
        lg1.addWidget(self.btn_dup)
        lg1.addWidget(self.btn_del_reset)
        left.addLayout(lg1)

        lg2 = QtWidgets.QHBoxLayout()
        self.btn_import = QtWidgets.QPushButton(tr("Import…"))
        self.btn_import.clicked.connect(self._import_template)
        self.btn_export = QtWidgets.QPushButton(tr("Export…"))
        self.btn_export.clicked.connect(self._export_template)
        lg2.addWidget(self.btn_import)
        lg2.addWidget(self.btn_export)
        left.addLayout(lg2)

        split.addLayout(left, 2)

        # ---- 右侧 3 标签页
        self.tabs = QtWidgets.QTabWidget()
        split.addWidget(self.tabs, 5)
        self._build_appearance_tab()
        self._build_sections_tab()
        self._build_fields_sign_tab()

        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Save).setText(tr("Save"))
        bb.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr("Cancel"))
        bb.accepted.connect(self._on_save)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

        target_row = 0
        for i, t in enumerate(self._templates):
            if t["id"] == initial_template_id:
                target_row = i
                break
        self._rebuild_tpl_list(target_row)

    def _build_appearance_tab(self):
        w = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(w)
        self.ed_name = QtWidgets.QLineEdit()
        self.ed_name.textChanged.connect(self._mark_dirty)
        self.cb_base = QtWidgets.QComboBox()
        for tid in BUILTIN_TEMPLATE_IDS:
            self.cb_base.addItem(tr(REPORT_TEMPLATES[tid]), tid)
        self.cb_base.currentIndexChanged.connect(self._mark_dirty)
        self.ed_title = QtWidgets.QLineEdit()
        self.ed_title.textChanged.connect(self._mark_dirty)
        self.ed_clinic = QtWidgets.QLineEdit()
        self.ed_clinic.textChanged.connect(self._mark_dirty)
        self.ed_dept = QtWidgets.QLineEdit()
        self.ed_dept.textChanged.connect(self._mark_dirty)

        logo_row = QtWidgets.QHBoxLayout()
        self.ed_logo = QtWidgets.QLineEdit()
        self.ed_logo.textChanged.connect(self._on_logo_changed)
        btn_logo = QtWidgets.QPushButton(tr("Browse…"))
        btn_logo.clicked.connect(lambda: self._pick_image(self.ed_logo))
        btn_logo_clr = QtWidgets.QPushButton(tr("Clear"))
        btn_logo_clr.clicked.connect(self.ed_logo.clear)
        logo_row.addWidget(self.ed_logo, 1)
        logo_row.addWidget(btn_logo)
        logo_row.addWidget(btn_logo_clr)
        self.lbl_logo_prev = QtWidgets.QLabel(tr("No image selected"))
        self.lbl_logo_prev.setFixedHeight(46)
        self.lbl_logo_prev.setStyleSheet("color:#6b7280;font-size:8pt;")

        color_row = QtWidgets.QHBoxLayout()
        self.cb_color = QtWidgets.QComboBox()
        for label, hex_c in ACCENT_PRESETS:
            self.cb_color.addItem(tr(label), hex_c)
        self.cb_color.currentIndexChanged.connect(self._on_color_preset)
        self.lbl_swatch = QtWidgets.QLabel()
        self.lbl_swatch.setFixedSize(26, 20)
        btn_color = QtWidgets.QPushButton(tr("Custom Color…"))
        btn_color.clicked.connect(self._pick_custom_color)
        color_row.addWidget(self.cb_color, 1)
        color_row.addWidget(self.lbl_swatch)
        color_row.addWidget(btn_color)

        self.ed_footer = QtWidgets.QLineEdit()
        self.ed_footer.textChanged.connect(self._mark_dirty)

        f.addRow(tr("Template Name"), self.ed_name)
        f.addRow(tr("Base Type"), self.cb_base)
        f.addRow(tr("Report Title"), self.ed_title)
        f.addRow(tr("Default Institution"), self.ed_clinic)
        f.addRow(tr("Department"), self.ed_dept)
        f.addRow(tr("Logo Image"), logo_row)
        f.addRow("", self.lbl_logo_prev)
        f.addRow(tr("Accent Color"), color_row)
        f.addRow(tr("Footer Text"), self.ed_footer)
        self.tabs.addTab(w, tr("Header & Appearance"))

    def _build_sections_tab(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)

        self.chk_kpi = QtWidgets.QCheckBox(tr("Show 4-Card Summary Strip"))
        self.chk_kpi.toggled.connect(self._mark_dirty)
        lay.addWidget(self.chk_kpi)

        mid = QtWidgets.QHBoxLayout()
        self.sec_list = QtWidgets.QListWidget()
        self.sec_list.itemChanged.connect(lambda _it: self._mark_dirty())
        mid.addWidget(self.sec_list, 1)

        sbtns = QtWidgets.QVBoxLayout()
        btn_up = QtWidgets.QPushButton(tr("Move Up"))
        btn_up.clicked.connect(lambda: self._move_section(-1))
        btn_dn = QtWidgets.QPushButton(tr("Move Down"))
        btn_dn.clicked.connect(lambda: self._move_section(1))
        sbtns.addWidget(btn_up)
        sbtns.addWidget(btn_dn)
        sbtns.addStretch(1)
        mid.addLayout(sbtns)
        lay.addLayout(mid, 1)

        form = QtWidgets.QFormLayout()
        self.cb_rel_mode = QtWidgets.QComboBox()
        self.cb_rel_mode.addItem(tr("Always Show"), "always")
        self.cb_rel_mode.addItem(tr("Abnormal Only"), "abnormal_only")
        self.cb_rel_mode.addItem(tr("Hidden"), "hidden")
        self.cb_rel_mode.currentIndexChanged.connect(self._mark_dirty)

        self.sp_max_events = QtWidgets.QSpinBox()
        self.sp_max_events.setRange(0, 500)
        self.sp_max_events.setSpecialValueText(tr("All"))
        self.sp_max_events.valueChanged.connect(self._mark_dirty)

        self.chk_trend_pb = QtWidgets.QCheckBox(tr("Start Overnight Trends on New Page"))
        self.chk_trend_pb.toggled.connect(self._mark_dirty)

        panel_row = QtWidgets.QHBoxLayout()
        self.trend_checks: dict[str, QtWidgets.QCheckBox] = {}
        for pid, plab in ALL_TREND_PANELS:
            cb = QtWidgets.QCheckBox(tr(plab))
            cb.toggled.connect(self._mark_dirty)
            self.trend_checks[pid] = cb
            panel_row.addWidget(cb)

        form.addRow(tr("Confidence Display"), self.cb_rel_mode)
        form.addRow(tr("Max Event List Rows"), self.sp_max_events)
        form.addRow(self.chk_trend_pb)
        form.addRow(tr("Trend Panels"), panel_row)
        lay.addLayout(form)
        self.tabs.addTab(w, tr("Sections & Content"))

    def _build_fields_sign_tab(self):
        w = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(w)

        pf_box = QtWidgets.QGroupBox(tr("Patient Fields"))
        pf_lay = QtWidgets.QGridLayout(pf_box)
        self.pf_checks: dict[str, QtWidgets.QCheckBox] = {}
        for i, (fid, flab) in enumerate(ALL_PATIENT_FIELDS):
            cb = QtWidgets.QCheckBox(tr(flab))
            cb.toggled.connect(self._mark_dirty)
            self.pf_checks[fid] = cb
            pf_lay.addWidget(cb, i // 2, i % 2)
        f.addRow(pf_box)

        self.chk_reviewer = QtWidgets.QCheckBox(tr("Show Reviewed By Field"))
        self.chk_reviewer.toggled.connect(self._mark_dirty)
        self.ed_reviewer = QtWidgets.QLineEdit()
        self.ed_reviewer.textChanged.connect(self._mark_dirty)

        sig_row = QtWidgets.QHBoxLayout()
        self.ed_sig = QtWidgets.QLineEdit()
        self.ed_sig.textChanged.connect(self._on_sig_changed)
        btn_sig = QtWidgets.QPushButton(tr("Browse…"))
        btn_sig.clicked.connect(lambda: self._pick_image(self.ed_sig))
        btn_sig_clr = QtWidgets.QPushButton(tr("Clear"))
        btn_sig_clr.clicked.connect(self.ed_sig.clear)
        sig_row.addWidget(self.ed_sig, 1)
        sig_row.addWidget(btn_sig)
        sig_row.addWidget(btn_sig_clr)
        self.lbl_sig_prev = QtWidgets.QLabel(tr("No image selected"))
        self.lbl_sig_prev.setFixedHeight(44)
        self.lbl_sig_prev.setStyleSheet("color:#6b7280;font-size:8pt;")

        f.addRow(self.chk_reviewer)
        f.addRow(tr("Default Reviewer"), self.ed_reviewer)
        f.addRow(tr("Electronic Signature"), sig_row)
        f.addRow("", self.lbl_sig_prev)
        self.tabs.addTab(w, tr("Patient Fields & Signature"))

    def _rebuild_tpl_list(self, select_row: int):
        self._loading = True
        self.tpl_list.clear()
        for t in self._templates:
            label = tr(t["name"]) if t["builtin"] else t["name"]
            if t["builtin"] and t.get("customized"):
                label += " *"
            self.tpl_list.addItem(label)
        self._loading = False
        if 0 <= select_row < len(self._templates):
            self.tpl_list.setCurrentRow(select_row)
            self._load_tpl_to_ui(select_row)

    def _mark_dirty(self):
        if self._loading or not (0 <= self._cur_idx < len(self._templates)):
            return
        self._dirty_ids.add(self._templates[self._cur_idx]["id"])

    def _on_logo_changed(self, text: str):
        _update_img_preview(self.lbl_logo_prev, text.strip())
        self._mark_dirty()

    def _on_sig_changed(self, text: str):
        _update_img_preview(self.lbl_sig_prev, text.strip(), max_w=130, max_h=40)
        self._mark_dirty()

    def _on_color_preset(self):
        if self._loading:
            return
        hx = self.cb_color.currentData()
        if hx:
            self._accent_color = str(hx)
            _set_swatch(self.lbl_swatch, self._accent_color)
            self._mark_dirty()

    def _pick_custom_color(self):
        col = QtWidgets.QColorDialog.getColor(QtGui.QColor(self._accent_color), self, tr("Accent Color"))
        if col.isValid():
            self._accent_color = col.name().upper()
            _set_swatch(self.lbl_swatch, self._accent_color)
            self._mark_dirty()

    def _pick_image(self, target_edit: QtWidgets.QLineEdit):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, tr("Select Image"), "", "Images (*.png *.jpg *.jpeg *.bmp);;All Files (*)",
        )
        if p:
            target_edit.setText(p)

    def _move_section(self, delta: int):
        row = self.sec_list.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if not (0 <= new_row < self.sec_list.count()):
            return
        it = self.sec_list.takeItem(row)
        self.sec_list.insertItem(new_row, it)
        self.sec_list.setCurrentRow(new_row)
        self._mark_dirty()

    def _on_tpl_selected(self, row: int):
        if self._loading:
            return
        if 0 <= self._cur_idx < len(self._templates):
            self._store_ui_to_tpl(self._cur_idx)
        self._load_tpl_to_ui(row)

    def _load_tpl_to_ui(self, row: int):
        if not (0 <= row < len(self._templates)):
            return
        self._loading = True
        self._cur_idx = row
        t = self._templates[row]
        self.ed_name.setText(tr(t["name"]) if t["builtin"] else t["name"])
        self.cb_base.setEnabled(not t["builtin"])
        bidx = self.cb_base.findData(t["base"])
        if bidx >= 0:
            self.cb_base.setCurrentIndex(bidx)
        self.ed_title.setText(t["title"])
        self.ed_clinic.setText(t["clinic"])
        self.ed_dept.setText(t["department"])
        self.ed_logo.setText(t["logo_path"])
        _update_img_preview(self.lbl_logo_prev, t["logo_path"])

        self._accent_color = t["accent_color"]
        _set_swatch(self.lbl_swatch, self._accent_color)
        cidx = self.cb_color.findData(self._accent_color)
        if cidx >= 0:
            self.cb_color.setCurrentIndex(cidx)
        self.ed_footer.setText(t["footer_text"])

        self.chk_kpi.setChecked(bool(t["show_kpi_cards"]))
        self.sec_list.clear()
        for s_item in t["sections"]:
            sid = s_item["id"]
            it = QtWidgets.QListWidgetItem(tr(SECTION_LABELS.get(sid, sid)))
            it.setData(QtCore.Qt.UserRole, sid)
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(QtCore.Qt.Checked if s_item.get("enabled") else QtCore.Qt.Unchecked)
            self.sec_list.addItem(it)

        ridx = self.cb_rel_mode.findData(t["reliability_mode"])
        if ridx >= 0:
            self.cb_rel_mode.setCurrentIndex(ridx)
        self.sp_max_events.setValue(int(t["max_event_rows"]))
        self.chk_trend_pb.setChecked(bool(t["trend_page_break"]))
        p_set = set(t["trend_panels"])
        for pid, cb in self.trend_checks.items():
            cb.setChecked(pid in p_set)

        pf_set = set(t["patient_fields"])
        for fid, cb in self.pf_checks.items():
            cb.setChecked(fid in pf_set)
        self.chk_reviewer.setChecked(bool(t["show_reviewer"]))
        self.ed_reviewer.setText(t["default_reviewer"])
        self.ed_sig.setText(t["signature_path"])
        _update_img_preview(self.lbl_sig_prev, t["signature_path"], max_w=130, max_h=40)

        self.btn_del_reset.setText(tr("Restore Default") if t["builtin"] else tr("Delete"))
        self._loading = False

    def _store_ui_to_tpl(self, row: int):
        if not (0 <= row < len(self._templates)):
            return
        t = self._templates[row]
        sections = []
        for i in range(self.sec_list.count()):
            it = self.sec_list.item(i)
            sections.append({
                "id": str(it.data(QtCore.Qt.UserRole)),
                "enabled": it.checkState() == QtCore.Qt.Checked,
            })
        t["name"] = self.ed_name.text().strip() or t["name"]
        if not t["builtin"]:
            t["base"] = str(self.cb_base.currentData() or t["base"])
        t["title"] = self.ed_title.text().strip() or t["title"]
        t["clinic"] = self.ed_clinic.text().strip()
        t["department"] = self.ed_dept.text().strip()
        t["logo_path"] = self.ed_logo.text().strip()
        t["accent_color"] = self._accent_color
        t["footer_text"] = self.ed_footer.text().strip()
        t["show_kpi_cards"] = self.chk_kpi.isChecked()
        t["sections"] = sections
        t["reliability_mode"] = str(self.cb_rel_mode.currentData() or "always")
        t["max_event_rows"] = int(self.sp_max_events.value())
        t["trend_page_break"] = self.chk_trend_pb.isChecked()
        t["trend_panels"] = [pid for pid, cb in self.trend_checks.items() if cb.isChecked()]
        t["patient_fields"] = [fid for fid, cb in self.pf_checks.items() if cb.isChecked()]
        t["show_reviewer"] = self.chk_reviewer.isChecked()
        t["default_reviewer"] = self.ed_reviewer.text().strip()
        t["signature_path"] = self.ed_sig.text().strip()
        self._templates[row] = normalize_template(t, fallback_id=t["base"])

    def _duplicate_current(self):
        if not (0 <= self._cur_idx < len(self._templates)):
            return
        self._store_ui_to_tpl(self._cur_idx)
        src = self._templates[self._cur_idx]
        if src["id"] in self._dirty_ids:
            save_template(src, templates_dir=self._templates_dir)
            self._dirty_ids.discard(src["id"])
        name, ok = QtWidgets.QInputDialog.getText(
            self, tr("Duplicate"), tr("New Template Name"), text=f"{src['name']} (Copy)",
        )
        if not ok or not name.strip():
            return
        created = duplicate_template(src["id"], name.strip(), templates_dir=self._templates_dir)
        self._templates = [copy.deepcopy(t) for t in list_templates(self._templates_dir)]
        new_row = next((i for i, t in enumerate(self._templates) if t["id"] == created["id"]), len(self._templates) - 1)
        self._rebuild_tpl_list(new_row)

    def _delete_or_reset_current(self):
        if not (0 <= self._cur_idx < len(self._templates)):
            return
        t = self._templates[self._cur_idx]
        msg = (
            tr("Restore default settings for '{name}'?", name=t["name"])
            if t["builtin"]
            else tr("Delete template '{name}'?", name=t["name"])
        )
        if QtWidgets.QMessageBox.question(self, self.btn_del_reset.text(), msg) != QtWidgets.QMessageBox.Yes:
            return
        delete_template(t["id"], templates_dir=self._templates_dir)
        self._dirty_ids.discard(t["id"])
        keep_id = t["id"] if t["builtin"] else "psg"
        self._templates = [copy.deepcopy(x) for x in list_templates(self._templates_dir)]
        new_row = next((i for i, x in enumerate(self._templates) if x["id"] == keep_id), 0)
        self._rebuild_tpl_list(new_row)

    def _import_template(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, tr("Import…"), "", "Report Template (*.json);;All Files (*)",
        )
        if not p:
            return
        try:
            imp = import_template_file(p, templates_dir=self._templates_dir)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Import…"), str(ex))
            return
        self._templates = [copy.deepcopy(t) for t in list_templates(self._templates_dir)]
        new_row = next((i for i, t in enumerate(self._templates) if t["id"] == imp["id"]), 0)
        self._rebuild_tpl_list(new_row)
        QtWidgets.QMessageBox.information(self, tr("Import…"), tr("Template imported: {name}", name=imp["name"]))

    def _export_template(self):
        if not (0 <= self._cur_idx < len(self._templates)):
            return
        self._store_ui_to_tpl(self._cur_idx)
        t = self._templates[self._cur_idx]
        p, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Export…"), f"{t['id']}.json", "Report Template (*.json)",
        )
        if not p:
            return
        try:
            export_template_file(t, p)
        except Exception as ex:
            QtWidgets.QMessageBox.critical(self, tr("Export…"), str(ex))
            return
        QtWidgets.QMessageBox.information(self, tr("Export…"), tr("Template exported: {path}", path=p))

    def _on_save(self):
        if 0 <= self._cur_idx < len(self._templates):
            self._store_ui_to_tpl(self._cur_idx)
        for t in self._templates:
            if t["id"] in self._dirty_ids:
                save_template(t, templates_dir=self._templates_dir)
        self._dirty_ids.clear()
        self.accept()

    def selected_template_id(self) -> str:
        if 0 <= self._cur_idx < len(self._templates):
            return self._templates[self._cur_idx]["id"]
        return "psg"
