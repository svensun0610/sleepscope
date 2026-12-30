"""Word (.docx) 报告生成：与 PDF 共享 report_data 上下文，方便医生直接用 Word/WPS 微调。"""
from __future__ import annotations

import io
import logging
import os

from ..i18n import tr
from .report_data import build_report_context

logger = logging.getLogger(__name__)

_LABEL_BG = "F2F5F9"
_ALT_BG = "F8FAFC"
_GRID = "C8D1DC"
_BORDER = "8FA0B5"
_TEXT = "1F2937"
_MUTED = "5F6C7B"
_CONTENT_MM = 180.0
_FONT_NAME = "Microsoft YaHei"


def is_docx_available() -> bool:
    """检查当前环境是否安装了 python-docx。"""
    try:
        import docx  # noqa: F401
        return True
    except ImportError:
        return False


def _hex(color_str: str, default: str = "1B365D") -> str:
    s = str(color_str or "").strip().lstrip("#")
    return s.upper() if len(s) == 6 else default


def _set_run_font(run, size_pt: float = 8.5, *, bold: bool = False, color_hex: str = _TEXT, font_name: str = _FONT_NAME):
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.bold = bold
    c = _hex(color_hex, _TEXT)
    run.font.color.rgb = RGBColor(int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    rpr = run._r.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:ascii"), font_name)
    rfonts.set(qn("w:hAnsi"), font_name)
    rfonts.set(qn("w:eastAsia"), font_name)
    rfonts.set(qn("w:cs"), font_name)


def _set_cell_shading(cell, fill_hex: str):
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    tc_pr = cell._tc.get_or_add_tcPr()
    for child in list(tc_pr):
        if child.tag.endswith("}shd"):
            tc_pr.remove(child)
    tc_pr.append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{_hex(fill_hex)}"/>'))


def _set_cell_margins(cell, top_dxa: int = 55, bottom_dxa: int = 55, left_dxa: int = 90, right_dxa: int = 90):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    for child in list(tc_pr):
        if child.tag.endswith("}tcMar"):
            tc_pr.remove(child)
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top_dxa), ("bottom", bottom_dxa), ("left", left_dxa), ("right", right_dxa)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def _set_cell_borders(cell, *, top=None, bottom=None, left=None, right=None):
    """每个边框为 (val, sz_eighths_pt, color_hex) 或 None（跳过），'none' 表示无边框。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    for child in list(tc_pr):
        if child.tag.endswith("}tcBorders"):
            tc_pr.remove(child)
    tc_borders = OxmlElement("w:tcBorders")
    for side, spec in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        if spec is None:
            continue
        val, sz, col = spec
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:val"), val)
        if val != "none":
            el.set(qn("w:sz"), str(sz))
            el.set(qn("w:space"), "0")
            el.set(qn("w:color"), _hex(col))
        tc_borders.append(el)
    tc_pr.append(tc_borders)


def _set_cell_width_mm(cell, width_mm: float):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm

    cell.width = Mm(width_mm)
    tc_pr = cell._tc.get_or_add_tcPr()
    for child in list(tc_pr):
        if child.tag.endswith("}tcW"):
            tc_pr.remove(child)
    tc_w = OxmlElement("w:tcW")
    tc_w.set(qn("w:w"), str(int(round(width_mm * 56.6929))))
    tc_w.set(qn("w:type"), "dxa")
    tc_pr.append(tc_w)


def _set_table_fixed_layout(table, total_mm: float, col_widths_mm: list[float]):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    for tag in ("w:tblW", "w:tblLayout", "w:tblBorders"):
        for child in list(tbl_pr):
            if child.tag == qn(tag):
                tbl_pr.remove(child)
    tbl_w = OxmlElement("w:tblW")
    tbl_w.set(qn("w:w"), str(int(round(total_mm * 56.6929))))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_pr.append(tbl_w)

    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tbl_pr.append(layout)

    # 重设 tblGrid
    old_grid = table._tbl.find(qn("w:tblGrid"))
    if old_grid is not None:
        table._tbl.remove(old_grid)
    grid = OxmlElement("w:tblGrid")
    for w_mm in col_widths_mm:
        gc = OxmlElement("w:gridCol")
        gc.set(qn("w:w"), str(int(round(w_mm * 56.6929))))
        grid.append(gc)
    tbl_pr.addnext(grid)


def _set_row_cant_split(row):
    from docx.oxml import OxmlElement

    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))


def _set_row_header(row):
    from docx.oxml import OxmlElement

    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))


def _set_para_bottom_border(paragraph, color_hex: str, sz: int = 8):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    p_pr = paragraph._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(sz))
    bottom.set(qn("w:space"), "2")
    bottom.set(qn("w:color"), _hex(color_hex))
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def _cell_text(cell, text: str, *, size_pt=8.0, bold=False, color_hex=_TEXT, align=None, space_after=0):
    from docx.shared import Pt

    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space_after)
    if align is not None:
        p.alignment = align
    run = p.add_run(str(text))
    _set_run_font(run, size_pt, bold=bold, color_hex=color_hex)
    return p


def _try_add_picture(paragraph, img_path: str, max_w_mm: float, max_h_mm: float) -> bool:
    from docx.shared import Mm

    if not img_path or not os.path.isfile(img_path):
        return False
    try:
        from PIL import Image as PILImage
        with PILImage.open(img_path) as im:
            iw, ih = im.size
        if iw <= 0 or ih <= 0:
            return False
        scale = min(max_w_mm / iw, max_h_mm / ih)
        paragraph.add_run().add_picture(img_path, width=Mm(iw * scale), height=Mm(ih * scale))
        return True
    except ImportError:
        try:
            paragraph.add_run().add_picture(img_path, height=Mm(max_h_mm))
            return True
        except Exception as ex:
            logger.warning("Failed to embed image %s in docx: %s", img_path, ex)
            return False
    except Exception as ex:
        logger.warning("Failed to embed image %s in docx: %s", img_path, ex)
        return False


def build_docx_report(
    path: str,
    rec,
    result,
    clinic: str | None = None,
    doctor: str = "",
    comments: str = "",
    template: str = "psg",
    *,
    reviewer: str = "",
    department: str = "",
    report_date: str = "",
    template_cfg: dict | None = None,
) -> str:
    """生成排版规整、可直接用 Word/WPS 修改的 .docx 报告。"""
    try:
        import docx
        from docx.enum.table import WD_ALIGN_VERTICAL
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Mm, Pt
    except ImportError as ex:
        raise RuntimeError(tr("python-docx is not installed; Word (.docx) export is unavailable.")) from ex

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
    accent = _hex(meta["accent_color"])
    eff_clinic = meta["clinic"]
    eff_dept = meta["department"]
    report_title = meta["report_title"]
    today_str = meta["report_date"]
    p_id = meta["patient_id"]
    id_tag = meta["id_tag"]
    footer_text = meta["footer_text"]

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    doc = docx.Document()

    # A4 页面与边距
    sec = doc.sections[0]
    sec.page_width = Mm(210)
    sec.page_height = Mm(297)
    sec.left_margin = Mm(15)
    sec.right_margin = Mm(15)
    sec.top_margin = Mm(14)
    sec.bottom_margin = Mm(15)
    sec.header_distance = Mm(7)
    sec.footer_distance = Mm(7)
    sec.different_first_page_header_footer = True

    # 常规样式默认字体
    normal = doc.styles["Normal"]
    normal.font.name = _FONT_NAME
    normal.font.size = Pt(8.5)

    # 第 2 页起页眉
    hdr = sec.header
    hp = hdr.paragraphs[0]
    hp.paragraph_format.space_after = Pt(2)
    hrun = hp.add_run(f"{eff_clinic} — {report_title}" + (f"    {id_tag}" if id_tag else ""))
    _set_run_font(hrun, 7.5, color_hex=_MUTED)
    _set_para_bottom_border(hp, _GRID, sz=4)

    # 首页与后续页页脚
    for ftr in (sec.first_page_footer, sec.footer):
        fp = ftr.paragraphs[0]
        fp.paragraph_format.space_before = Pt(2)
        fp.alignment = WD_ALIGN_PARAGRAPH.LEFT
        frun = fp.add_run(footer_text)
        _set_run_font(frun, 7.2, color_hex=_MUTED)

    def add_kv_table(rows: list[list[str]], col_fracs=(0.17, 0.33, 0.17, 0.33)):
        widths = [_CONTENT_MM * f for f in col_fracs]
        tbl = doc.add_table(rows=len(rows), cols=len(col_fracs))
        tbl.autofit = False
        _set_table_fixed_layout(tbl, _CONTENT_MM, widths)
        for r_i, row_data in enumerate(rows):
            row = tbl.rows[r_i]
            _set_row_cant_split(row)
            for c_i, txt in enumerate(row_data):
                cell = row.cells[c_i]
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                _set_cell_width_mm(cell, widths[c_i])
                _set_cell_margins(cell, 45, 45, 75, 75)
                is_label = c_i % 2 == 0
                _set_cell_shading(cell, _LABEL_BG if is_label else "FFFFFF")
                b_edge = ("single", 3, _GRID)
                _set_cell_borders(
                    cell,
                    top=("single", 5, _BORDER) if r_i == 0 else b_edge,
                    bottom=("single", 5, _BORDER) if r_i == len(rows) - 1 else b_edge,
                    left=("single", 5, _BORDER) if c_i == 0 else b_edge,
                    right=("single", 5, _BORDER) if c_i == len(col_fracs) - 1 else b_edge,
                )
                _cell_text(cell, txt, size_pt=7.9, bold=is_label, color_hex="334155" if is_label else _TEXT)
        return tbl

    def add_data_table(headers: list[str], rows: list[list[str]], col_fracs, right_cols=()):
        widths = [_CONTENT_MM * f for f in col_fracs]
        tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
        tbl.autofit = False
        _set_table_fixed_layout(tbl, _CONTENT_MM, widths)

        hrow = tbl.rows[0]
        _set_row_cant_split(hrow)
        _set_row_header(hrow)
        for c_i, htxt in enumerate(headers):
            cell = hrow.cells[c_i]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            _set_cell_width_mm(cell, widths[c_i])
            _set_cell_margins(cell, 48, 48, 70, 70)
            _set_cell_shading(cell, accent)
            _set_cell_borders(
                cell,
                top=("single", 5, accent),
                bottom=("single", 5, accent),
                left=("single", 3, _GRID),
                right=("single", 3, _GRID),
            )
            _cell_text(cell, htxt, size_pt=7.8, bold=True, color_hex="FFFFFF", align=WD_ALIGN_PARAGRAPH.CENTER)

        for r_i, row_data in enumerate(rows, 1):
            row = tbl.rows[r_i]
            _set_row_cant_split(row)
            bg = "FFFFFF" if r_i % 2 == 1 else _ALT_BG
            for c_i, val in enumerate(row_data):
                cell = row.cells[c_i]
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                _set_cell_width_mm(cell, widths[c_i])
                _set_cell_margins(cell, 42, 42, 70, 70)
                _set_cell_shading(cell, bg)
                b_edge = ("single", 3, _GRID)
                _set_cell_borders(
                    cell,
                    top=b_edge,
                    bottom=("single", 5, accent) if r_i == len(rows) else b_edge,
                    left=("single", 5, accent) if c_i == 0 else b_edge,
                    right=("single", 5, accent) if c_i == len(headers) - 1 else b_edge,
                )
                al = WD_ALIGN_PARAGRAPH.RIGHT if c_i in right_cols else WD_ALIGN_PARAGRAPH.LEFT
                _cell_text(cell, val, size_pt=7.8, color_hex=_TEXT, align=al)
        return tbl

    def add_spacer(pt: float = 4.0):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(pt)
        r = p.add_run("")
        r.font.size = Pt(1)

    # ---- 顶部抬头横幅
    logo_path = meta["logo_path"]
    has_logo = bool(logo_path and os.path.isfile(logo_path))
    b_widths = [36.0, 94.0, 50.0] if has_logo else [128.0, 52.0]
    btbl = doc.add_table(rows=1, cols=len(b_widths))
    btbl.autofit = False
    _set_table_fixed_layout(btbl, _CONTENT_MM, b_widths)
    _set_row_cant_split(btbl.rows[0])
    no_b = ("none", 0, "FFFFFF")
    bot_accent = ("single", 14, accent)

    col_idx = 0
    if has_logo:
        lc = btbl.rows[0].cells[0]
        lc.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _set_cell_width_mm(lc, b_widths[0])
        _set_cell_margins(lc, 20, 60, 0, 60)
        _set_cell_borders(lc, top=no_b, left=no_b, right=no_b, bottom=bot_accent)
        lp = lc.paragraphs[0]
        lp.paragraph_format.space_after = Pt(0)
        _try_add_picture(lp, logo_path, max_w_mm=34.0, max_h_mm=14.0)
        col_idx = 1

    tc = btbl.rows[0].cells[col_idx]
    tc.vertical_alignment = WD_ALIGN_VERTICAL.BOTTOM
    _set_cell_width_mm(tc, b_widths[col_idx])
    _set_cell_margins(tc, 20, 60, 0, 40)
    _set_cell_borders(tc, top=no_b, left=no_b, right=no_b, bottom=bot_accent)
    tp = tc.paragraphs[0]
    tp.paragraph_format.space_after = Pt(1.5)
    _set_run_font(tp.add_run(eff_clinic), 14.0, bold=True, color_hex=accent)
    if eff_dept:
        dp = tc.add_paragraph()
        dp.paragraph_format.space_before = Pt(0)
        dp.paragraph_format.space_after = Pt(1.0)
        _set_run_font(dp.add_run(eff_dept), 9.0, color_hex=_TEXT)
    sp = tc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(0)
    _set_run_font(sp.add_run(report_title), 10.0, color_hex=_MUTED)

    rc = btbl.rows[0].cells[col_idx + 1]
    rc.vertical_alignment = WD_ALIGN_VERTICAL.BOTTOM
    _set_cell_width_mm(rc, b_widths[col_idx + 1])
    _set_cell_margins(rc, 20, 60, 20, 0)
    _set_cell_borders(rc, top=no_b, left=no_b, right=no_b, bottom=bot_accent)
    rp1 = rc.paragraphs[0]
    rp1.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    rp1.paragraph_format.space_after = Pt(1.5)
    _set_run_font(rp1.add_run(f"{tr('Report Date')}: {today_str}"), 8.0, color_hex=_MUTED)
    rp2 = rc.add_paragraph()
    rp2.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    rp2.paragraph_format.space_after = Pt(0)
    _set_run_font(rp2.add_run(f"{tr('Medical Record ID')}: {p_id}"), 8.0, color_hex=_MUTED)

    add_spacer(4)
    add_kv_table(ctx["patient_rows"], (0.18, 0.32, 0.18, 0.32))

    # ---- KPI 4 格卡片
    if ctx["kpi_cards"]:
        add_spacer(5)
        gap_mm = 3.0
        cw = (_CONTENT_MM - 3 * gap_mm) / 4.0
        k_widths = [cw, gap_mm, cw, gap_mm, cw, gap_mm, cw]
        ktbl = doc.add_table(rows=1, cols=7)
        ktbl.autofit = False
        _set_table_fixed_layout(ktbl, _CONTENT_MM, k_widths)
        _set_row_cant_split(ktbl.rows[0])
        for i, (ttl, val, sub, card_accent) in enumerate(ctx["kpi_cards"]):
            cell = ktbl.rows[0].cells[i * 2]
            _set_cell_width_mm(cell, cw)
            _set_cell_shading(cell, _ALT_BG)
            _set_cell_margins(cell, 70, 60, 90, 70)
            _set_cell_borders(
                cell,
                top=("single", 18, card_accent),
                bottom=("single", 4, _GRID),
                left=("single", 4, _GRID),
                right=("single", 4, _GRID),
            )
            p1 = cell.paragraphs[0]
            p1.paragraph_format.space_after = Pt(1)
            _set_run_font(p1.add_run(ttl), 7.2, color_hex=_MUTED)
            p2 = cell.add_paragraph()
            p2.paragraph_format.space_before = Pt(0)
            p2.paragraph_format.space_after = Pt(1)
            _set_run_font(p2.add_run(val), 13.0, bold=True, color_hex=card_accent)
            p3 = cell.add_paragraph()
            p3.paragraph_format.space_before = Pt(0)
            p3.paragraph_format.space_after = Pt(0)
            _set_run_font(p3.add_run(sub or " "), 7.0, color_hex=_MUTED)
            if i < 3:
                gap_cell = ktbl.rows[0].cells[i * 2 + 1]
                _set_cell_width_mm(gap_cell, gap_mm)
                _set_cell_borders(gap_cell, top=no_b, bottom=no_b, left=no_b, right=no_b)
                _cell_text(gap_cell, "", size_pt=1)

    # ---- 章节
    for s_obj in ctx["sections"]:
        if s_obj.get("page_break_before"):
            doc.add_page_break()
        hp = doc.add_paragraph()
        hp.paragraph_format.space_before = Pt(8)
        hp.paragraph_format.space_after = Pt(3)
        hp.paragraph_format.keep_with_next = True
        _set_run_font(hp.add_run(f"{s_obj['num']}. {s_obj['title']}"), 9.6, bold=True, color_hex=accent)
        _set_para_bottom_border(hp, accent, sz=8)

        for b_idx, blk in enumerate(s_obj["blocks"]):
            if b_idx > 0:
                add_spacer(3)
            btype = blk["type"]
            if btype == "kv_table":
                add_kv_table(blk["rows"], blk.get("col_fracs", (0.17, 0.33, 0.17, 0.33)))
            elif btype == "data_table":
                add_data_table(blk["headers"], blk["rows"], blk["col_fracs"], blk.get("right_cols", ()))
            elif btype == "note":
                np_p = doc.add_paragraph()
                np_p.paragraph_format.space_before = Pt(2)
                np_p.paragraph_format.space_after = Pt(2)
                _set_run_font(np_p.add_run(blk["text"]), 7.5, color_hex=_MUTED)
            elif btype == "trend_image":
                ip = doc.add_paragraph()
                ip.alignment = WD_ALIGN_PARAGRAPH.CENTER
                ip.paragraph_format.space_before = Pt(2)
                ip.paragraph_format.space_after = Pt(2)
                ip.add_run().add_picture(io.BytesIO(blk["png_bytes"]), width=Mm(178.0))
            elif btype == "comments_sign":
                ctbl = doc.add_table(rows=1, cols=1)
                ctbl.autofit = False
                _set_table_fixed_layout(ctbl, _CONTENT_MM, [_CONTENT_MM])
                _set_row_cant_split(ctbl.rows[0])
                cc = ctbl.rows[0].cells[0]
                _set_cell_width_mm(cc, _CONTENT_MM)
                _set_cell_margins(cc, 90, 110, 120, 120)
                _set_cell_borders(
                    cc,
                    top=("single", 5, _BORDER),
                    bottom=("single", 5, _BORDER),
                    left=("single", 5, _BORDER),
                    right=("single", 5, _BORDER),
                )
                body = (blk["comments"] or "").strip() or " \n "
                cp = cc.paragraphs[0]
                cp.paragraph_format.space_after = Pt(0)
                _set_run_font(cp.add_run(body), 8.2, color_hex=_TEXT)

                add_spacer(6)
                show_rev = bool(blk.get("show_reviewer", True))
                sw = [_CONTENT_MM * 0.38, _CONTENT_MM * 0.34, _CONTENT_MM * 0.28] if show_rev else [_CONTENT_MM * 0.62, _CONTENT_MM * 0.38]
                stbl = doc.add_table(rows=1, cols=len(sw))
                stbl.autofit = False
                _set_table_fixed_layout(stbl, _CONTENT_MM, sw)
                _set_row_cant_split(stbl.rows[0])

                dc = stbl.rows[0].cells[0]
                dc.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                _set_cell_width_mm(dc, sw[0])
                _set_cell_margins(dc, 20, 20, 0, 20)
                _set_cell_borders(dc, top=no_b, bottom=no_b, left=no_b, right=no_b)
                dp = dc.paragraphs[0]
                dp.paragraph_format.space_after = Pt(0)
                sig_path = blk.get("signature_path", "")
                if sig_path and os.path.isfile(sig_path):
                    _set_run_font(dp.add_run(f"{tr('Scoring Physician')}: "), 8.2, color_hex=_TEXT)
                    _try_add_picture(dp, sig_path, max_w_mm=28.0, max_h_mm=10.0)
                    if blk["doctor"]:
                        _set_run_font(dp.add_run(f" ({blk['doctor']})"), 7.6, color_hex=_MUTED)
                else:
                    doc_txt = blk["doctor"] or "________________"
                    _set_run_font(dp.add_run(f"{tr('Scoring Physician')}: {doc_txt}"), 8.2, color_hex=_TEXT)

                date_idx = 2 if show_rev else 1
                if show_rev:
                    rvc = stbl.rows[0].cells[1]
                    rvc.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                    _set_cell_width_mm(rvc, sw[1])
                    _set_cell_margins(rvc, 20, 20, 20, 20)
                    _set_cell_borders(rvc, top=no_b, bottom=no_b, left=no_b, right=no_b)
                    rev_txt = blk["reviewer"] or "________________"
                    _cell_text(rvc, f"{tr('Reviewed By')}: {rev_txt}", size_pt=8.2, color_hex=_TEXT)

                dtc = stbl.rows[0].cells[date_idx]
                dtc.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                _set_cell_width_mm(dtc, sw[date_idx])
                _set_cell_margins(dtc, 20, 20, 20, 0)
                _set_cell_borders(dtc, top=no_b, bottom=no_b, left=no_b, right=no_b)
                _cell_text(dtc, f"{tr('Report Date')}: {blk['report_date']}", size_pt=8.2, color_hex=_TEXT, align=WD_ALIGN_PARAGRAPH.RIGHT)

    tmp_path = f"{path}.tmp.{os.getpid()}"
    try:
        doc.save(tmp_path)
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
    return path
