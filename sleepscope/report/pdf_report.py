"""PDF 报告生成：基于共享 report_data 上下文渲染，支持可视化模板配置与原子写入。"""
from __future__ import annotations

import io
import logging
import os

from ..i18n import tr
from .report_data import (  # noqa: F401
    _compute_hr_extras,
    _compute_resp_breakdown,
    _compute_signal_quality,
    _compute_spo2_bands,
    _f,
    _fig_png,
    _has_valid_spo2,
    _sev_color,
    build_report_context,
    overview_figure,
    suggest_report_template,
)
from .templates import (  # noqa: F401
    REPORT_TEMPLATES,
    get_report_prefs,
    resolve_report_paths,
    set_report_prefs,
)

logger = logging.getLogger(__name__)

# 配色（默认医疗深蓝系，具体渲染时由模板 accent_color 驱动）
_LABEL_BG = "#F2F5F9"
_ALT_BG = "#F8FAFC"
_GRID = "#C8D1DC"
_BORDER = "#8FA0B5"
_TEXT = "#1F2937"
_MUTED = "#5F6C7B"

_PAGE_CONTENT_MM = 180.0  # A4 210mm - 15mm*2


def next_report_path(rec_path: str | None, fallback_dir: str | None = None) -> str:
    """按方案 1（递增版本号 `_report_v1.pdf`, `_report_v2.pdf`, ...）计算自动保存路径。"""
    return resolve_report_paths(rec_path, "pdf", mode="new", fallback_dir=fallback_dir)["pdf"]


def _register_cn_fonts() -> tuple[str, str]:
    """注册常规体与粗体中文字体，避免缺字和黑三角乱码。"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    pairs = [
        # Windows
        (r"C:\Windows\Fonts\msyh.ttc", 0, r"C:\Windows\Fonts\msyhbd.ttc", 0),
        (r"C:\Windows\Fonts\simhei.ttf", None, r"C:\Windows\Fonts\simhei.ttf", None),
        (r"C:\Windows\Fonts\simsun.ttc", 0, r"C:\Windows\Fonts\simsun.ttc", 0),
        # macOS
        ("/System/Library/Fonts/STHeiti Light.ttc", 0, "/System/Library/Fonts/STHeiti Medium.ttc", 0),
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0, "/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
        ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", None, "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", None),
        # Linux
        ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0, "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
        ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 0, "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 0),
    ]
    for reg_p, reg_i, bold_p, bold_i in pairs:
        if os.path.exists(reg_p):
            try:
                pdfmetrics.registerFont(
                    TTFont("CN", reg_p, subfontIndex=reg_i) if reg_i is not None else TTFont("CN", reg_p)
                )
                if os.path.exists(bold_p):
                    pdfmetrics.registerFont(
                        TTFont("CN-Bold", bold_p, subfontIndex=bold_i) if bold_i is not None else TTFont("CN-Bold", bold_p)
                    )
                    return "CN", "CN-Bold"
                return "CN", "CN"
            except Exception:
                continue
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light", "STSong-Light"


def _load_scaled_image(path: str, max_w_mm: float, max_h_mm: float):
    """按比例加载 Logo / 电子签名图片，路径无效或损坏时记录告警并返回 None。"""
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image

    if not path or not os.path.isfile(path):
        return None
    try:
        reader = ImageReader(path)
        iw, ih = reader.getSize()
        if iw <= 0 or ih <= 0:
            return None
        scale = min((max_w_mm * mm) / iw, (max_h_mm * mm) / ih)
        return Image(path, width=iw * scale, height=ih * scale)
    except Exception as ex:
        logger.warning("Failed to load report image %s: %s", path, ex)
        return None


def build_report(
    path,
    rec,
    result,
    clinic=None,
    doctor="",
    comments="",
    template="psg",
    *,
    reviewer="",
    department="",
    report_date="",
    template_cfg=None,
):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as pdf_canvas
    from reportlab.platypus import (
        HRFlowable,
        Image,
        KeepTogether,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    ctx = build_report_context(
        rec,
        result,
        template=template,
        template_cfg=template_cfg,
        clinic=clinic,
        department=department,
        doctor=doctor,
        reviewer=reviewer,
        comments=comments,
        report_date=report_date,
    )
    meta = ctx["meta"]
    accent_hex = meta["accent_color"]
    accent_col = colors.HexColor(accent_hex)
    report_title = meta["report_title"]
    eff_clinic = meta["clinic"]
    eff_dept = meta["department"]
    id_tag = meta["id_tag"]
    footer_text = meta["footer_text"]
    today_str = meta["report_date"]
    p_id = meta["patient_id"]

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    font_reg, font_bold = _register_cn_fonts()
    W = _PAGE_CONTENT_MM * mm

    class _NumberedCanvas(pdf_canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_page_states = []

        def showPage(self):
            self._saved_page_states.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total_pages = len(self._saved_page_states)
            for state in self._saved_page_states:
                self.__dict__.update(state)
                self._draw_chrome(total_pages)
                super().showPage()
            super().save()

        def _draw_chrome(self, total_pages: int):
            pw, ph = A4
            self.saveState()
            if self._pageNumber > 1:
                self.setFont(font_reg, 7.5)
                self.setFillColor(colors.HexColor(_MUTED))
                self.drawString(15 * mm, ph - 9 * mm, f"{eff_clinic} — {report_title}")
                if id_tag:
                    self.drawRightString(pw - 15 * mm, ph - 9 * mm, id_tag)
                self.setStrokeColor(colors.HexColor(_GRID))
                self.setLineWidth(0.5)
                self.line(15 * mm, ph - 11 * mm, pw - 15 * mm, ph - 11 * mm)
            self.setStrokeColor(colors.HexColor(_GRID))
            self.setLineWidth(0.4)
            self.line(15 * mm, 11.5 * mm, pw - 15 * mm, 11.5 * mm)
            self.setFont(font_reg, 7.2)
            self.setFillColor(colors.HexColor(_MUTED))
            self.drawString(15 * mm, 7.5 * mm, footer_text)
            self.drawRightString(pw - 15 * mm, 7.5 * mm, tr("Page {p} / {n}", p=self._pageNumber, n=total_pages))
            self.restoreState()

    s_clinic = ParagraphStyle("clinic", fontName=font_bold, fontSize=14.5, leading=19, textColor=accent_col)
    s_dept = ParagraphStyle("dept", fontName=font_reg, fontSize=9.0, leading=12, textColor=colors.HexColor(_TEXT))
    s_sub = ParagraphStyle("sub", fontName=font_reg, fontSize=10, leading=13, textColor=colors.HexColor(_MUTED))
    s_date = ParagraphStyle("date", fontName=font_reg, fontSize=8, leading=11, alignment=2, textColor=colors.HexColor(_MUTED))
    s_sec = ParagraphStyle("sec", fontName=font_bold, fontSize=9.6, leading=12.5, spaceBefore=5, spaceAfter=1.5, textColor=accent_col)
    s_p = ParagraphStyle("p", fontName=font_reg, fontSize=8.2, leading=11.8, textColor=colors.HexColor(_TEXT))
    s_note = ParagraphStyle("note", fontName=font_reg, fontSize=7.5, leading=10, textColor=colors.HexColor(_MUTED))
    s_kpi_lbl = ParagraphStyle("kl", fontName=font_reg, fontSize=7.2, leading=9.5, textColor=colors.HexColor(_MUTED))
    s_kpi_sub = ParagraphStyle("ks", fontName=font_reg, fontSize=7.0, leading=9, textColor=colors.HexColor(_MUTED))

    def section(num: int, title: str):
        return [
            Paragraph(f"{num}. {title}", s_sec),
            HRFlowable(width=W, thickness=0.9, color=accent_col, spaceBefore=0, spaceAfter=2.5),
        ]

    def kv_table(rows, col_fracs=(0.17, 0.33, 0.17, 0.33)):
        widths = [W * f for f in col_fracs]
        t = Table(rows, colWidths=widths, hAlign="LEFT")
        cmds = [
            ("FONTNAME", (0, 0), (-1, -1), font_reg),
            ("FONTSIZE", (0, 0), (-1, -1), 7.9),
            ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor(_TEXT)),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor(_GRID)),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(_BORDER)),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 2.4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4),
        ]
        for c in range(0, len(col_fracs), 2):
            cmds.append(("BACKGROUND", (c, 0), (c, -1), colors.HexColor(_LABEL_BG)))
            cmds.append(("FONTNAME", (c, 0), (c, -1), font_bold))
            cmds.append(("TEXTCOLOR", (c, 0), (c, -1), colors.HexColor("#334155")))
        for c in range(1, len(col_fracs), 2):
            cmds.append(("BACKGROUND", (c, 0), (c, -1), colors.white))
        t.setStyle(TableStyle(cmds))
        return t

    def data_table(headers, rows, col_fracs, right_cols=()):
        widths = [W * f for f in col_fracs]
        t = Table([headers] + rows, colWidths=widths, hAlign="LEFT", repeatRows=1)
        cmds = [
            ("FONTNAME", (0, 0), (-1, 0), font_bold),
            ("FONTNAME", (0, 1), (-1, -1), font_reg),
            ("FONTSIZE", (0, 0), (-1, -1), 7.8),
            ("BACKGROUND", (0, 0), (-1, 0), accent_col),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor(_TEXT)),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor(_GRID)),
            ("BOX", (0, 0), (-1, -1), 0.6, accent_col),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4.5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4.5),
            ("TOPPADDING", (0, 0), (-1, -1), 2.3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.3),
            ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ]
        for r_i in range(1, len(rows) + 1):
            bg = colors.white if r_i % 2 == 1 else colors.HexColor(_ALT_BG)
            cmds.append(("BACKGROUND", (0, r_i), (-1, r_i), bg))
        for c in right_cols:
            cmds.append(("ALIGN", (c, 1), (c, -1), "RIGHT"))
        t.setStyle(TableStyle(cmds))
        return t

    def kpi_cards(cards):
        gap = 3.0 * mm
        cw = (W - 3 * gap) / 4.0
        cells = []
        row_widths = []
        for i, (ttl, val, sub, accent) in enumerate(cards):
            s_val = ParagraphStyle(f"kv{i}", fontName=font_bold, fontSize=13.5, leading=17, textColor=colors.HexColor(accent))
            inner = Table(
                [[Paragraph(ttl, s_kpi_lbl)], [Paragraph(val, s_val)], [Paragraph(sub or "&nbsp;", s_kpi_sub)]],
                colWidths=[cw],
            )
            inner.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(_ALT_BG)),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor(_GRID)),
                ("LINEABOVE", (0, 0), (-1, 0), 2.4, colors.HexColor(accent)),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                ("TOPPADDING", (0, 0), (-1, 0), 5),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 4),
                ("TOPPADDING", (0, 1), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -2), 1),
            ]))
            cells.append(inner)
            row_widths.append(cw)
            if i < 3:
                cells.append("")
                row_widths.append(gap)
        outer = Table([cells], colWidths=row_widths, hAlign="LEFT")
        outer.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return outer

    story = []

    # ---- 顶部抬头横幅（可选左侧 Logo + 科室副标题）
    title_lines = [Paragraph(eff_clinic, s_clinic)]
    if eff_dept:
        title_lines.append(Paragraph(eff_dept, s_dept))
    title_lines.append(Paragraph(report_title, s_sub))
    right_lines = [
        Paragraph(f"{tr('Report Date')}: {today_str}", s_date),
        Paragraph(f"{tr('Medical Record ID')}: {p_id}", s_date),
    ]
    logo_img = _load_scaled_image(meta["logo_path"], max_w_mm=36.0, max_h_mm=14.0)
    if logo_img is not None:
        logo_w = 38.0 * mm
        mid_w = W * 0.72 - logo_w
        banner = Table([[logo_img, title_lines, right_lines]], colWidths=[logo_w, mid_w, W * 0.28], hAlign="LEFT")
    else:
        banner = Table([[title_lines, right_lines]], colWidths=[W * 0.72, W * 0.28], hAlign="LEFT")
    banner.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LINEBELOW", (0, 0), (-1, 0), 1.8, accent_col),
    ]))
    story.append(banner)
    story.append(Spacer(1, 5))

    # ---- 患者信息表
    story.append(kv_table(ctx["patient_rows"], (0.18, 0.32, 0.18, 0.32)))
    story.append(Spacer(1, 6))

    # ---- 4 格核心结论卡片
    if ctx["kpi_cards"]:
        story.append(kpi_cards(ctx["kpi_cards"]))

    # ---- 逐章渲染
    for sec in ctx["sections"]:
        if sec.get("page_break_before"):
            story.append(PageBreak())
        blk_list = section(sec["num"], sec["title"])
        for b_idx, blk in enumerate(sec["blocks"]):
            if b_idx > 0:
                blk_list.append(Spacer(1, 3.5))
            btype = blk["type"]
            if btype == "kv_table":
                blk_list.append(kv_table(blk["rows"], blk.get("col_fracs", (0.17, 0.33, 0.17, 0.33))))
            elif btype == "data_table":
                blk_list.append(data_table(blk["headers"], blk["rows"], blk["col_fracs"], blk.get("right_cols", ())))
            elif btype == "note":
                blk_list.append(Paragraph(blk["text"], s_note))
            elif btype == "trend_image":
                blk_list.append(Image(io.BytesIO(blk["png_bytes"]), width=W, height=float(blk["height_mm"]) * mm))
            elif btype == "comments_sign":
                body_html = (blk["comments"] or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")
                if not body_html:
                    body_html = "&nbsp;<br/>&nbsp;"
                cbox = Table([[Paragraph(body_html, s_p)]], colWidths=[W], hAlign="LEFT")
                cbox.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                    ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(_BORDER)),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]))
                blk_list.append(cbox)
                blk_list.append(Spacer(1, 7))

                sig_img = _load_scaled_image(blk.get("signature_path", ""), max_w_mm=28.0, max_h_mm=10.0)
                doc_txt = blk["doctor"] or "________________"
                doc_cell = [Paragraph(f"{tr('Scoring Physician')}: {doc_txt}", s_p)]
                if sig_img is not None:
                    doc_cell = [
                        Table(
                            [[Paragraph(f"{tr('Scoring Physician')}:", s_p), sig_img]],
                            colWidths=[22 * mm, 30 * mm],
                        ),
                    ]
                    if blk["doctor"]:
                        doc_cell.append(Paragraph(blk["doctor"], s_note))
                if blk.get("show_reviewer", True):
                    rev_txt = blk["reviewer"] or "________________"
                    sign_tbl = Table(
                        [[
                            doc_cell,
                            Paragraph(f"{tr('Reviewed By')}: {rev_txt}", s_p),
                            Paragraph(f"{tr('Report Date')}: {blk['report_date']}", ParagraphStyle("sr", parent=s_p, alignment=2)),
                        ]],
                        colWidths=[W * 0.38, W * 0.34, W * 0.28],
                        hAlign="LEFT",
                    )
                else:
                    sign_tbl = Table(
                        [[
                            doc_cell,
                            Paragraph(f"{tr('Report Date')}: {blk['report_date']}", ParagraphStyle("sr", parent=s_p, alignment=2)),
                        ]],
                        colWidths=[W * 0.62, W * 0.38],
                        hAlign="LEFT",
                    )
                sign_tbl.setStyle(TableStyle([
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ]))
                blk_list.append(sign_tbl)

        if sec.get("keep_together"):
            story.append(KeepTogether(blk_list))
        else:
            story.extend(blk_list)

    # 原子写入临时文件再替换
    tmp_path = f"{path}.tmp.{os.getpid()}"
    try:
        doc = SimpleDocTemplate(
            tmp_path, pagesize=A4,
            leftMargin=15 * mm, rightMargin=15 * mm,
            topMargin=14 * mm, bottomMargin=15 * mm,
            title=report_title,
        )
        doc.build(story, canvasmaker=_NumberedCanvas)
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
    return path
