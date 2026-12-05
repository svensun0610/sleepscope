"""PDF 报告生成：指标表 + 睡眠图 + SpO2/心率/事件趋势图（matplotlib + reportlab）。"""
from __future__ import annotations

import io
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from ..i18n import get_language, tr  # noqa: E402
from ..model import EPOCH, RESP_TYPES, event_color, event_name  # noqa: E402

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Arial Unicode MS", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

STAGE_Y = {0: 4, 4: 3, 1: 2, 2: 1, 3: 0}  # 显示顺序：W, R, N1, N2, N3


def _cn_font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for p in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simsun.ttc",
              "/System/Library/Fonts/PingFang.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"):
        if os.path.exists(p):
            try:
                pdfmetrics.registerFont(TTFont("CN", p, subfontIndex=0) if p.endswith(".ttc") else TTFont("CN", p))
                return "CN"
            except Exception:
                continue
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def overview_figure(rec, result, width=10):
    """总览图：睡眠图 / 呼吸事件 / 氧减 / SpO2 / 心率 / 体位。"""
    hours = rec.duration / 3600
    rows = [(tr("Sleep Stage"), 1.3), (tr("Resp. Events"), 0.7), ("SpO2 (%)", 1.1),
            (tr("Heart Rate (bpm)"), 0.9), (tr("Position"), 0.6)]
    fig, axes = plt.subplots(len(rows), 1, figsize=(width, 6.2), sharex=True,
                             gridspec_kw={"height_ratios": [r[1] for r in rows]})
    # 睡眠图
    ax = axes[0]
    hyp = result.hypnogram
    if hyp is not None:
        t = np.arange(len(hyp) + 1) * EPOCH / 3600
        y = np.array([STAGE_Y.get(int(s), np.nan) for s in hyp])
        ax.step(t[:-1], y, where="post", color="#1f3b73", lw=1)
        rem = hyp == 4
        for i in np.where(rem)[0]:
            ax.plot([t[i], t[i + 1]], [3, 3], color="#d62728", lw=3, solid_capstyle="butt")
        ax.set_yticks([0, 1, 2, 3, 4], ["N3", "N2", "N1", "REM", "W"])
        ax.set_ylim(-0.5, 4.5)
    # 呼吸事件
    ax = axes[1]
    kinds = ["Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Hypopnea", "Desaturation"]
    for j, k in enumerate(kinds):
        evs = [e for e in result.events if e.type == k]
        if evs:
            ax.broken_barh([(e.start / 3600, max(e.duration, 10) / 3600) for e in evs], (j - 0.4, 0.8),
                           color=np.array(event_color(k)) / 255)
    ax.set_yticks(range(len(kinds)), ["OA", "CA", "MA", "H", "Desat"], fontsize=7)
    ax.set_ylim(-0.6, len(kinds) - 0.4)
    # SpO2
    ax = axes[2]
    if "SpO2" in result.trends:
        t, v = result.trends["SpO2"]
        ax.plot(t / 3600, v, color="#1f77b4", lw=0.6)
        ax.axhline(90, color="#d62728", lw=0.6, ls="--")
        finite = v[np.isfinite(v)]
        ax.set_ylim(max(60, float(finite.min()) - 2) if finite.size else 60, 100.5)
    # 心率（trends 字典的 key 固定用中文"心率"，这是内部数据键名非界面文字，不受语言切换影响）
    ax = axes[3]
    if "心率" in result.trends:
        t, v = result.trends["心率"]
        ax.plot(t / 3600, v, color="#c2185b", lw=0.6)
    # 体位
    ax = axes[4]
    if "体位" in result.trends:
        t, v = result.trends["体位"]
        ax.step(t / 3600, v, where="post", color="#555", lw=1)
        pos_labels = ["Sup", "Left", "Right", "Prone", "Up"] if get_language() == "en" else ["仰", "左", "右", "俯", "立"]
        ax.set_yticks(range(5), pos_labels, fontsize=7)
        ax.set_ylim(-0.5, 4.5)
    for ax, (lab, _) in zip(axes, rows):
        ax.set_ylabel(lab, fontsize=8, rotation=0, ha="right", va="center")
        ax.grid(alpha=0.25)
        ax.tick_params(labelsize=7)
    axes[-1].set_xlim(0, hours)
    st = rec.start_time
    if st is not None:
        ticks = np.arange(0, hours + 1e-9, 1)
        axes[-1].set_xticks(ticks, [f"{(st.hour + int(h)) % 24:02d}:{st.minute:02d}" for h in ticks])
    else:
        axes[-1].set_xlabel(tr("Hours"))
    fig.tight_layout(h_pad=0.3)
    return fig


def _fig_png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    buf.seek(0)
    return buf


def _f(v, nd=1, unit=""):
    if v is None or (isinstance(v, float) and not np.isfinite(v)):
        return "—"
    if isinstance(v, (int, np.integer)):
        return f"{v}{unit}"
    return f"{v:.{nd}f}{unit}"


def build_report(path, rec, result, clinic=None, doctor="", comments=""):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    if clinic is None:
        clinic = tr("Sleep Center")
    font = _cn_font()
    H1 = ParagraphStyle("h1", fontName=font, fontSize=16, leading=22, spaceAfter=6)
    H2 = ParagraphStyle("h2", fontName=font, fontSize=11.5, leading=16, spaceBefore=8, spaceAfter=4,
                        textColor=colors.HexColor("#1f3b73"))
    P = ParagraphStyle("p", fontName=font, fontSize=9, leading=13)
    m = result.metrics

    def table(rows, widths=None):
        t = Table(rows, colWidths=widths)
        t.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), font), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef8")),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#b0b8c8")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        return t

    story = [Paragraph(f"{clinic} — {tr('Sleep Study Report')}", H1)]
    st = rec.start_time.strftime("%Y-%m-%d %H:%M") if rec.start_time else "—"
    staging_labels = {"annotation": tr("Manual/Imported"), "dl": tr("Auto (Deep Learning)"), "ml": tr("Auto (ML)"),
                      "rule": tr("Auto (Rule-based)"), "demo_truth": tr("Demo Ground Truth"), "none": tr("None")}
    story.append(table([[tr("Patient"), rec.patient or "—", tr("Record Start"), st],
                        [tr("Duration"), _f(m.get("duration_h"), 2, " h"), tr("Scoring Rule"), m.get("rule", "")],
                        [tr("Staging Method"), staging_labels.get(m.get("staging_method"), "—"),
                         tr("Index Basis"), m.get("index_basis", "")]],
                       [25 * mm, 55 * mm, 25 * mm, 65 * mm]))

    story.append(Paragraph(tr("1. Summary"), H2))
    story.append(Paragraph(
        tr("AHI {ahi} /h ({sev}), ODI {odi} /h, lowest SpO2 {spo2min}, SpO2&lt;90% time {t90} min.",
           ahi=_f(m.get('ahi')), sev=m.get('severity', '—'), odi=_f(m.get('odi')),
           spo2min=_f(m.get('spo2_min'), 0, '%'), t90=_f(m.get('t90_min')))
        + (tr(" Suggests positional OSA.") if m.get("positional_osa") else ""), P))

    story.append(Paragraph(tr("2. Sleep Architecture"), H2))
    story.append(table([
        [tr("Time in Bed"), _f(m.get("tib_min"), 1, " min"), tr("Total Sleep Time (TST)"), _f(m.get("tst_min"), 1, " min")],
        [tr("Sleep Efficiency"), _f(m.get("sleep_efficiency"), 1, "%"), tr("Sleep Latency"), _f(m.get("sleep_latency_min"), 1, " min")],
        [tr("REM Latency"), _f(m.get("rem_latency_min"), 1, " min"), tr("WASO"), _f(m.get("waso_min"), 1, " min")],
    ]))
    story.append(Spacer(1, 4))
    story.append(table([[tr("Stage"), "N1", "N2", "N3", "REM"],
                        [tr("Time (min)")] + [_f(m.get(k + "_min")) for k in ("n1", "n2", "n3", "rem")],
                        [tr("% of TST")] + [_f(m.get(k + "_pct")) for k in ("n1", "n2", "n3", "rem")]]))

    story.append(Paragraph(tr("3. Respiratory Events"), H2))
    story.append(table([
        [tr("Metric"), tr("Count"), tr("Index (/h)"), tr("Metric"), tr("Count"), tr("Index (/h)")],
        ["AHI", _f(m.get("ahi_n")), _f(m.get("ahi")), "RDI", _f(m.get("rdi_n")), _f(m.get("rdi"))],
        [tr("Obstructive Apnea"), _f(m.get("oai_n")), _f(m.get("oai")), tr("Central Apnea"), _f(m.get("cai_n")), _f(m.get("cai"))],
        [tr("Mixed Apnea"), _f(m.get("mai_n")), _f(m.get("mai")), tr("Hypopnea"), _f(m.get("hi_n")), _f(m.get("hi"))],
        ["REM AHI", "", _f(m.get("ahi_rem")), "NREM AHI", "", _f(m.get("ahi_nrem"))],
        [tr("Mean Event Duration"), "", _f(m.get("resp_dur_mean"), 1, " s"), tr("Max Event Duration"), "", _f(m.get("resp_dur_max"), 1, " s")],
    ]))
    bp = m.get("by_position") or {}
    if bp:
        story.append(Spacer(1, 4))
        story.append(table([[tr("Position"), tr("Sleep Time (h)"), tr("Events"), "AHI"]] +
                           [[k, _f(v["hours"], 2), v["n"], _f(v["ahi"])] for k, v in bp.items()]))

    story.append(Paragraph(tr("4. Oxygenation"), H2))
    story.append(table([
        ["ODI", _f(m.get("odi")), tr("Mean SpO2"), _f(m.get("spo2_mean"), 1, "%"), tr("Lowest SpO2"), _f(m.get("spo2_min"), 0, "%")],
        ["T90", _f(m.get("t90_min"), 1, " min"), "T90 %", _f(m.get("t90_pct"), 1, "%"), tr("Hypoxic Burden"), _f(m.get("hypoxic_burden"), 1, " %·min/h")],
        ["T88", _f(m.get("t88_min"), 1, " min"), "T85", _f(m.get("t85_min"), 1, " min"), "T80", _f(m.get("t80_min"), 1, " min")],
    ]))

    story.append(Paragraph(tr("5. Arousal / Limb Movement / Snore / Heart Rate"), H2))
    story.append(table([
        [tr("Arousal Index"), _f(m.get("arousal_index")), tr("PLM Index"), _f(m.get("plmi")), tr("Snore Index"), _f(m.get("snore_index"))],
        [tr("Mean HR"), _f(m.get("hr_mean"), 0, " bpm"), tr("Min / Max"), f"{_f(m.get('hr_min'), 0)} / {_f(m.get('hr_max'), 0)}",
         "SDNN / RMSSD", f"{_f(m.get('sdnn_ms'), 0)} / {_f(m.get('rmssd_ms'), 0)} ms"],
    ]))

    if comments or doctor:
        story.append(Paragraph(tr("6. Physician's Comments"), H2))
        story.append(Paragraph(comments.replace("\n", "<br/>") or "—", P))
        story.append(Paragraph(tr("Scoring Physician: {doctor}", doctor=doctor), P))

    story.append(Paragraph(tr("Extended Analysis"), H2))
    story.append(table([
        [tr("Obstructive AHI"), _f(m.get("oahi")), tr("Central AHI"), _f(m.get("cahi")), tr("AHI (desat only)"), _f(m.get("ahi_desat_only"))],
        [tr("Ventilatory Burden"), _f(m.get("ventilatory_burden")), tr("Cheyne-Stokes (min)"), _f(m.get("csr_min")), tr("Thoraco-Abd. Phase Angle (°)"), _f(m.get("phase_angle_mean"))],
        [tr("Max CO2"), _f(m.get("co2_max")), "CO2>50 (min)", _f(m.get("co2_gt50_min")), tr("Hypoventilation"), tr("Yes") if m.get("hypoventilation") else tr("No")],
        [tr("Autonomic Arousal Index"), _f(m.get("autonomic_arousal_index")), "PTT (ms)", _f(m.get("ptt_mean_ms"), 0), "LF/HF", _f(m.get("lf_hf"), 2)],
        [tr("Suspected AFib (min)"), _f(m.get("af_suspect_min")), tr("Asystole Events"), _f(m.get("asystole_n")), tr("Bruxism Index"), _f(m.get("bruxism_index"))],
        ["RSWA " + tr("Phasic") + " (%)", _f(m.get("rswa_phasic_pct")), "RSWA " + tr("Tonic") + " (%)", _f(m.get("rswa_tonic_pct")), tr("CAP Rate (%)"), _f(m.get("cap_rate_pct"))],
    ]))
    pt = m.get("patient") or {}
    if pt:
        story.append(Spacer(1, 4))
        story.append(table([["BMI", pt.get("bmi", "—"), tr("Neck"), pt.get("neck", "—"), "ESS", pt.get("ess_total", "—"),
                             "STOP-Bang", pt.get("stopbang_total", "—")]]))
    if m.get("pap_table"):
        story.append(Paragraph(tr("PAP Titration"), H2))
        story.append(table([[tr("Pressure"), tr("Time (min)"), "AHI", "CAI", tr("Arousal Index"), tr("Mean SpO2"), tr("Lowest SpO2")]] +
                           [[_f(r["pressure"]), _f(r["minutes"]), _f(r["ahi"]), _f(r["cai"]), _f(r["arousal_index"]),
                             _f(r.get("spo2_mean")), _f(r.get("spo2_min"))] for r in m["pap_table"]]))
        story.append(Paragraph(tr("Optimal Pressure: {p}", p=m.get('pap_optimal') or tr('Not reached')), P))
    if m.get("split_night"):
        story.append(Paragraph(tr("Split-Night Comparison"), H2))
        story.append(table([[tr("Segment"), "TST", tr("Sleep Efficiency"), "AHI", "CAI", "ODI", tr("Arousal Index")]] +
                           [[k, _f(v.get("tst_min")), _f(v.get("sleep_efficiency")), _f(v.get("ahi")), _f(v.get("cai")),
                             _f(v.get("odi")), _f(v.get("arousal_index"))] for k, v in m["split_night"].items()]))
    if m.get("mslt"):
        ms = m["mslt"]
        story.append(Paragraph(tr("{mode} Results", mode=ms.get('mode', 'MSLT')), H2))
        story.append(table([[tr("Nap"), tr("Latency (min)"), tr("Slept"), tr("REM Latency"), "SOREMP"]] +
                           [[i + 1, _f(n["latency_min"]), tr("Yes") if n["slept"] else tr("No"), _f(n["rem_latency_min"]),
                             tr("Yes") if n["soremp"] else ""] for i, n in enumerate(ms["naps"])]))
        story.append(Paragraph(tr("Mean sleep latency {lat} min, SOREMP {n} times",
                                   lat=_f(ms['mean_latency_min']), n=ms['n_soremp']), P))

    story.append(PageBreak())
    story.append(Paragraph(tr("Overnight Trends"), H2))
    story.append(Image(_fig_png(overview_figure(rec, result)), width=180 * mm, height=112 * mm))

    resp = [e for e in result.events if e.type in RESP_TYPES and not e.info.get("excluded")][:60]
    if resp:
        story.append(Paragraph(tr("Respiratory Event List (first 60)"), H2))
        from ..utils import fmt_hms
        rows = [["#", tr("Type"), tr("Start"), tr("Duration (s)"), tr("Reduction (%)")]]
        for i, e in enumerate(resp, 1):
            rows.append([i, event_name(e.type), fmt_hms(e.start), _f(e.duration),
                         _f(e.info.get("reduction"), 0)])
        story.append(table(rows, [12 * mm, 45 * mm, 30 * mm, 25 * mm, 25 * mm]))

    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=14 * mm, bottomMargin=14 * mm, title=tr("Sleep Study Report"))
    doc.build(story)
    return path
