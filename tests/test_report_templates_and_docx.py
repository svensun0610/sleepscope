"""报告模板配置、短语库、草稿持久化、版本解析、DOCX 导出与 GUI 单元测试。"""
from __future__ import annotations

import datetime as dt
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pytest

from sleepscope.i18n import set_language
from sleepscope.io.study_library import scan_data_directory
from sleepscope.model import AnalysisResult, Event, Recording, Signal
from sleepscope.report import (
    build_docx_report,
    build_report,
    delete_template,
    duplicate_template,
    export_template_file,
    get_report_prefs,
    get_template,
    import_template_file,
    is_docx_available,
    list_templates,
    load_comment_phrases,
    load_report_draft,
    resolve_report_paths,
    save_comment_phrases,
    save_report_draft,
    save_template,
    set_report_prefs,
)
from sleepscope.report.report_data import build_report_context, overview_figure


def _make_sample_png(path: str, w: int = 80, h: int = 30, color=(0.1, 0.3, 0.6)) -> str:
    arr = np.ones((h, w, 3), dtype=float)
    arr[:, :] = color
    plt.imsave(path, arr)
    return path


def _make_study(dur_s: int = 3 * 3600):
    t = np.arange(dur_s * 2, dtype=float) / 2.0
    sigs = {
        "Flow": Signal("Flow", np.sin(2 * np.pi * 0.25 * t), 2.0, "Pa"),
        "SpO2": Signal("SpO2", np.full(dur_s, 95.0), 1.0, "%"),
        "Thorax": Signal("Thorax", np.sin(2 * np.pi * 0.25 * t + 0.2), 2.0, "kHz"),
    }
    mapping = {"flow": "Flow", "spo2": "SpO2", "thorax": "Thorax"}
    rec = Recording(sigs, dt.datetime(2026, 12, 29, 22, 0, 0), "case001.edf")
    evs = [
        Event("Obstructive Apnea", 120.0, 18.0, "Flow", {"reduction": 95.0}),
        Event("Hypopnea", 300.0, 22.0, "Flow", {"reduction": 45.0}),
        Event("Desaturation", 315.0, 15.0, "SpO2"),
    ]
    trends = {
        "SpO2": (np.arange(dur_s, dtype=float), np.full(dur_s, 95.0)),
        "心率": (np.arange(dur_s, dtype=float), np.full(dur_s, 68.0)),
        "体位": (np.arange(dur_s, dtype=float), np.zeros(dur_s)),
    }
    metrics = {
        "duration_h": dur_s / 3600.0,
        "index_hours": dur_s / 3600.0,
        "rule": "3A",
        "index_basis": "REI",
        "ahi": 8.0,
        "severity": "Mild",
        "odi": 7.5,
        "odi_n": 10,
        "spo2_mean": 95.0,
        "spo2_min": 88.0,
        "spo2_max": 98.0,
        "hr_mean": 68.0,
        "hr_min": 56.0,
        "hr_max": 86.0,
        "snore_index": 12.0,
        "patient": {
            "id": "P-1001",
            "name": "Test Patient",
            "sex": "M",
            "age": "45",
            "height": "175",
            "weight": "80",
            "bmi": "26.1",
            "neck": "41",
            "ess_total": 11,
            "stopbang_total": 4,
            "diagnosis": "Suspected OSA",
            "referrer": "Dr. Zhang",
            "meds": "None",
        },
        "reliability_detail": {
            "score": 100,
            "level": "high",
            "overlap_h": 3.0,
            "overlap_pct": 100.0,
            "reasons": [],
            "advice": "High confidence",
        },
    }
    res = AnalysisResult(None, None, evs, trends, metrics, mapping, False)
    return rec, res


def test_template_crud_and_import_export(tmp_path):
    tdir = str(tmp_path / "templates")
    tpls = list_templates(tdir)
    assert [t["id"] for t in tpls] == ["psg", "respiratory", "mslt", "titration"]

    # 覆盖内置模板 + 恢复默认
    resp = get_template("respiratory", tdir)
    resp["accent_color"] = "#14532D"
    resp["department"] = "Pulmonary Lab"
    save_template(resp, tdir)
    reloaded = get_template("respiratory", tdir)
    assert reloaded["customized"] is True
    assert reloaded["accent_color"] == "#14532D"
    assert reloaded["department"] == "Pulmonary Lab"

    assert delete_template("respiratory", tdir) is True
    reset = get_template("respiratory", tdir)
    assert reset["customized"] is False
    assert reset["accent_color"] == "#1B365D"

    # 复制新建自定义模板
    dup = duplicate_template("respiratory", "Clinic Short", tdir)
    assert dup["builtin"] is False
    assert dup["id"].startswith("custom_")
    assert dup["name"] == "Clinic Short"
    assert any(t["id"] == dup["id"] for t in list_templates(tdir))

    # 导出 & 导入（含内置 ID 防撞）
    exp_path = str(tmp_path / "export_builtin.json")
    export_template_file(get_template("psg", tdir), exp_path)
    imp = import_template_file(exp_path, tdir)
    assert imp["builtin"] is False
    assert imp["id"] not in ("psg", "respiratory", "mslt", "titration")

    assert delete_template(dup["id"], tdir) is True
    assert delete_template(imp["id"], tdir) is True


def test_phrases_draft_and_version_paths(tmp_path):
    phr_file = str(tmp_path / "phrases.json")
    defaults = load_comment_phrases(phr_file)
    assert len(defaults) >= 6

    custom = [{"title": "Follow-up", "text": "Repeat HSAT in 3 months."}]
    save_comment_phrases(custom, phr_file)
    assert load_comment_phrases(phr_file) == custom

    # 空列表保存不应被默认覆盖
    save_comment_phrases([], phr_file)
    assert load_comment_phrases(phr_file) == []

    # 全局偏好兼容扩展
    cfg_file = str(tmp_path / "settings.json")
    set_report_prefs("City Hospital", "Dr. A", cfg_file, department="Sleep Dept", reviewer="Dr. B", report_format="both")
    prefs = get_report_prefs(cfg_file)
    assert prefs == {
        "clinic": "City Hospital",
        "department": "Sleep Dept",
        "doctor": "Dr. A",
        "reviewer": "Dr. B",
        "report_format": "both",
    }

    # 单份草稿
    rec_path = str(tmp_path / "study1.edf")
    with open(rec_path, "wb") as f:
        f.write(b"x")
    save_report_draft(rec_path, {"comments": "Mild OSA noted.", "template_id": "respiratory"})
    draft = load_report_draft(rec_path)
    assert draft["comments"] == "Mild OSA noted."
    assert draft["template_id"] == "respiratory"

    # 版本解析：both 共享版本号 + overwrite 复用
    p1 = resolve_report_paths(rec_path, "both", mode="new")
    assert p1["pdf"].endswith("study1_report_v1.pdf")
    assert p1["docx"].endswith("study1_report_v1.docx")
    for p in p1.values():
        with open(p, "wb") as f:
            f.write(b"stub")

    p_ov = resolve_report_paths(rec_path, "both", mode="overwrite", last_pdf=p1["pdf"], last_docx=p1["docx"])
    assert p_ov == p1

    p2 = resolve_report_paths(rec_path, "docx", mode="new")
    assert p2["docx"].endswith("study1_report_v2.docx")


def test_single_trend_panel_figure_does_not_crash():
    rec, res = _make_study(1800)
    fig = overview_figure(rec, res, panels=["spo2"])
    assert fig is not None
    plt.close(fig)


def test_custom_template_pdf_and_docx_rendering(tmp_path):
    assert is_docx_available() is True
    import docx

    rec, res = _make_study()
    logo_p = _make_sample_png(str(tmp_path / "logo.png"), 90, 30, (0.1, 0.4, 0.3))
    sig_p = _make_sample_png(str(tmp_path / "sig.png"), 80, 24, (0.05, 0.05, 0.2))

    tpl_cfg = {
        "id": "custom_clinic",
        "name": "Custom Clinic",
        "base": "respiratory",
        "builtin": False,
        "title": "Home Sleep Apnea Summary",
        "clinic": "Example Medical Center",
        "department": "Respiratory & Sleep Dept",
        "logo_path": logo_p,
        "accent_color": "#14532D",
        "footer_text": "Internal Test Footer",
        "show_reviewer": True,
        "default_reviewer": "Dr. Chief",
        "signature_path": sig_p,
        "show_kpi_cards": False,
        "patient_fields": ["diagnosis"],
        "sections": [
            {"id": "signal_quality", "enabled": True},
            {"id": "resp_events", "enabled": True},
            {"id": "comments_sign", "enabled": True},
            {"id": "overview_trends", "enabled": True},
            {"id": "event_list", "enabled": False},
        ],
        "reliability_mode": "abnormal_only",
        "trend_page_break": True,
        "trend_panels": ["spo2"],
        "max_event_rows": 20,
    }

    # 验证 context 过滤逻辑：high + abnormal_only -> 隐藏可信度表；关闭 KPI 与 event_list
    ctx = build_report_context(rec, res, template_cfg=tpl_cfg, doctor="Dr. Wang", comments="Test conclusion")
    assert ctx["kpi_cards"] == []
    sec_ids = [s["id"] for s in ctx["sections"]]
    assert "event_list" not in sec_ids
    sq_sec = next(s for s in ctx["sections"] if s["id"] == "signal_quality")
    assert len(sq_sec["blocks"]) == 1  # 仅通道表，不含可信度表

    # PDF 输出
    pdf_out = str(tmp_path / "custom_report_v1.pdf")
    build_report(pdf_out, rec, res, doctor="Dr. Wang", comments="Test conclusion", template_cfg=tpl_cfg)
    assert os.path.isfile(pdf_out)
    with open(pdf_out, "rb") as f:
        assert f.read(5) == b"%PDF-"

    # DOCX 输出与结构校验
    docx_out = str(tmp_path / "custom_report_v1.docx")
    build_docx_report(docx_out, rec, res, doctor="Dr. Wang", comments="Test conclusion", template_cfg=tpl_cfg)
    assert os.path.isfile(docx_out)
    d = docx.Document(docx_out)
    all_text = "\n".join(p.text for p in d.paragraphs)
    for tbl in d.tables:
        for row in tbl.rows:
            for cell in row.cells:
                all_text += "\n" + cell.text
    assert "Example Medical Center" in all_text
    assert "Respiratory & Sleep Dept" in all_text
    assert "Home Sleep Apnea Summary" in all_text
    assert "Dr. Chief" in all_text
    assert "Test conclusion" in all_text
    assert "Respiratory Event List" not in all_text
    assert "Internal Test Footer" in d.sections[0].first_page_footer.paragraphs[0].text
    # 内嵌图片：Logo + 电子签名 + 趋势图 = 3 张
    assert len(d.inline_shapes) >= 3


def test_study_library_detects_docx_as_reported(tmp_path):
    rec_dir = tmp_path / "studies"
    rec_dir.mkdir()
    edf = rec_dir / "patientA.edf"
    edf.write_bytes(b"edf")
    (rec_dir / "patientA_report_v1.docx").write_bytes(b"docx")
    entries = scan_data_directory(str(rec_dir), history_items=[])
    row = next(e for e in entries if e["display_name"] == "patientA.edf")
    assert row["status"] == "Reported"


def test_headless_report_and_template_dialogs(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6 import QtWidgets
    from sleepscope.gui.dialogs import ReportDialog
    from sleepscope.gui.report_template_dialog import CommentPhrasesDialog, ReportTemplateDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert app is not None
    set_language("zh")
    try:
        tdir = str(tmp_path / "tpls")
        tdlg = ReportTemplateDialog(initial_template_id="respiratory", templates_dir=tdir)
        tdlg.ed_clinic.setText("Demo Hospital")
        tdlg._on_save()
        assert get_template("respiratory", tdir)["clinic"] == "Demo Hospital"

        phr_file = str(tmp_path / "phrases.json")
        pdlg = CommentPhrasesDialog(phrases_path=phr_file)
        pdlg._add_phrase()
        pdlg.ed_title.setText("Custom Tag")
        pdlg.ed_text.setPlainText("Custom note body")
        pdlg._on_save()
        assert any(p["title"] == "Custom Tag" for p in load_comment_phrases(phr_file))

        rdlg = ReportDialog(
            default_template="respiratory",
            clinic="Demo Hospital",
            doctor="Dr. Li",
            reviewer="Dr. Chen",
            output_format="both",
            has_existing_report=True,
            rec_path=str(tmp_path / "case.edf"),
        )
        rdlg._insert_phrase()
        vals = rdlg.values()
        assert vals["clinic"] == "Demo Hospital"
        assert vals["output_format"] == "both"
        assert vals["comments"].strip() != ""
        rdlg.close()
    finally:
        set_language("en")
