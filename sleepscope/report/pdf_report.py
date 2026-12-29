"""PDF 报告生成：参照医用睡眠软件（Noxturnal / Sleepware G3 / ProFusion / Sleep Fairy）标准排版。"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from ..i18n import get_language, tr  # noqa: E402
from ..model import APNEA_TYPES, EPOCH, N1, N2, N3, REM, RESP_TYPES, event_color, event_name  # noqa: E402

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei", "SimHei", "Hiragino Sans GB", "STHeiti",
    "PingFang SC", "Noto Sans CJK SC", "Arial Unicode MS", "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False

STAGE_Y = {0: 4, 4: 3, 1: 2, 2: 1, 3: 0}  # 显示顺序：W, R, N1, N2, N3

REPORT_TEMPLATES = {
    "psg": "PSG Full Report",
    "respiratory": "Respiratory / HSAT Report",
    "mslt": "MSLT / MWT Nap Report",
    "titration": "PAP Titration Report",
}

# 配色（克制的医疗深蓝系）
_NAVY = "#1B365D"
_NAVY_LIGHT = "#EBF0F7"
_LABEL_BG = "#F2F5F9"
_ALT_BG = "#F8FAFC"
_GRID = "#C8D1DC"
_BORDER = "#8FA0B5"
_TEXT = "#1F2937"
_MUTED = "#5F6C7B"
_GREEN = "#157347"
_AMBER = "#B45309"
_RED = "#B42318"
_BLUE = "#1D4ED8"

_PAGE_CONTENT_MM = 180.0  # A4 210mm - 15mm*2


def suggest_report_template(rec, result, mapping, study=None) -> str:
    """根据当前检查类型、分析结果与通道映射自动推荐默认报告模板。"""
    metrics = result.metrics if result and isinstance(result.metrics, dict) else {}
    if metrics.get("mslt") or (study and study.get("naps")):
        return "mslt"
    if metrics.get("pap_table") or (mapping and "cpap" in mapping and "eeg" not in mapping):
        return "titration"
    if not (mapping and "eeg" in mapping):
        return "respiratory"
    return "psg"


def _settings_path(settings_path: str | None = None) -> str:
    return settings_path or os.path.join(os.path.expanduser("~"), ".sleepscope", "settings.json")


def get_report_prefs(settings_path: str | None = None) -> dict:
    """读取上次保存的报告机构名称与判读医生（保留其余配置项）。"""
    p = _settings_path(settings_path)
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
            if isinstance(raw, dict):
                return {
                    "clinic": str(raw.get("report_clinic", "") or ""),
                    "doctor": str(raw.get("report_doctor", "") or ""),
                }
    except (OSError, ValueError):
        pass
    return {"clinic": "", "doctor": ""}


def set_report_prefs(clinic: str, doctor: str, settings_path: str | None = None) -> None:
    """保存报告机构名称与判读医生到 `~/.sleepscope/settings.json`。"""
    p = _settings_path(settings_path)
    data = {}
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
            if isinstance(raw, dict):
                data = raw
    except (OSError, ValueError):
        data = {}
    data["report_clinic"] = (clinic or "").strip()
    data["report_doctor"] = (doctor or "").strip()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def next_report_path(rec_path: str | None, fallback_dir: str | None = None) -> str:
    """按方案 1（递增版本号 `_report_v1.pdf`, `_report_v2.pdf`, ...）计算自动保存路径。"""
    target_dir = None
    if rec_path:
        cand = os.path.dirname(os.path.abspath(rec_path))
        if cand and os.path.isdir(cand) and os.access(cand, os.W_OK):
            target_dir = cand
    if target_dir is None:
        if fallback_dir is None:
            from ..io.sleepscreen_usb import default_download_dir
            fallback_dir = default_download_dir()
        target_dir = os.path.join(os.path.abspath(fallback_dir), "reports")
    stem = os.path.splitext(os.path.basename(rec_path))[0] if rec_path else "sleep_study"
    pat = re.compile(rf"^{re.escape(stem)}_report_v(\d+)\.pdf$", re.IGNORECASE)
    max_v = 0
    if os.path.isdir(target_dir):
        try:
            for name in os.listdir(target_dir):
                m_re = pat.match(name)
                if m_re:
                    max_v = max(max_v, int(m_re.group(1)))
        except OSError:
            pass
    return os.path.join(target_dir, f"{stem}_report_v{max_v + 1}.pdf")


def _register_cn_fonts() -> tuple[str, str]:
    """注册常规体与粗体中文字体，避免缺字和黑三角乱码。"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    pairs = [
        # Windows
        (r"C:\Windows\Fonts\msyh.ttc", 0, r"C:\Windows\Fonts\msyhbd.ttc", 0),
        (r"C:\Windows\Fonts\simhei.ttf", None, r"C:\Windows\Fonts\simhei.ttf", None),
        (r"C:\Windows\Fonts\simsun.ttc", 0, r"C:\Windows\Fonts\simsun.ttc", 0),
        # macOS (STHeiti 无黑三角缺字，常规/中黑清晰锐利)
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


def overview_figure(rec, result, width=10, template="psg"):
    """总览图：睡眠图 / 呼吸事件 / SpO2 / 心率 / 体位（呼吸模板无分期时省去空行）。"""
    hours = max(rec.duration / 3600, 1e-3)
    show_stage = not (template == "respiratory" and result.hypnogram is None)
    rows = []
    if show_stage:
        rows.append((tr("Sleep Stage"), 1.3))
    rows.extend([
        (tr("Resp. Events"), 0.75),
        ("SpO2 (%)", 1.05),
        (tr("Heart Rate (bpm)"), 0.9),
        (tr("Position"), 0.65),
    ])
    fig_h = 6.2 if show_stage else 5.0
    fig, axes = plt.subplots(len(rows), 1, figsize=(width, fig_h), sharex=True,
                             gridspec_kw={"height_ratios": [r[1] for r in rows]})
    idx = 0
    if show_stage:
        ax = axes[idx]
        idx += 1
        hyp = result.hypnogram
        if hyp is not None:
            t = np.arange(len(hyp) + 1) * EPOCH / 3600
            y = np.array([STAGE_Y.get(int(s), np.nan) for s in hyp])
            ax.step(t[:-1], y, where="post", color=_NAVY, lw=1.0)
            rem = hyp == 4
            for i in np.where(rem)[0]:
                ax.plot([t[i], t[i + 1]], [3, 3], color="#d62728", lw=3, solid_capstyle="butt")
            ax.set_yticks([0, 1, 2, 3, 4], ["N3", "N2", "N1", "REM", "W"])
            ax.set_ylim(-0.5, 4.5)
    # 呼吸事件
    ax = axes[idx]
    idx += 1
    kinds = ["Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Hypopnea", "Desaturation"]
    for j, k in enumerate(kinds):
        evs = [e for e in result.events if e.type == k and not e.info.get("excluded")]
        if evs:
            ax.broken_barh([(e.start / 3600, max(e.duration, 10) / 3600) for e in evs], (j - 0.4, 0.8),
                           color=np.array(event_color(k)) / 255)
    ax.set_yticks(range(len(kinds)), ["OA", "CA", "MA", "H", "Desat"], fontsize=7)
    ax.set_ylim(-0.6, len(kinds) - 0.4)
    # SpO2
    ax = axes[idx]
    idx += 1
    if "SpO2" in result.trends:
        t, v = result.trends["SpO2"]
        v = np.asarray(v, float)
        finite = v[np.isfinite(v) & (v >= 50.0) & (v <= 100.0)]
        if finite.size:
            ax.plot(t / 3600, np.where((v >= 50.0) & (v <= 100.0), v, np.nan), color="#1f77b4", lw=0.7)
            ax.axhline(90, color="#d62728", lw=0.6, ls="--")
            ax.set_ylim(max(60, float(finite.min()) - 2), 100.5)
        else:
            ax.text(0.5, 0.5, tr("No valid SpO2 signal detected"), transform=ax.transAxes,
                    ha="center", va="center", fontsize=8, color=_MUTED)
            ax.set_ylim(60, 100.5)
    else:
        ax.text(0.5, 0.5, tr("No valid SpO2 signal detected"), transform=ax.transAxes,
                ha="center", va="center", fontsize=8, color=_MUTED)
        ax.set_ylim(60, 100.5)
    # 心率（trends 字典 key 固定为内部键 "心率"）
    ax = axes[idx]
    idx += 1
    if "心率" in result.trends:
        t, v = result.trends["心率"]
        v = np.asarray(v, float)
        finite = v[np.isfinite(v)]
        if finite.size:
            ax.plot(t / 3600, v, color="#c2185b", lw=0.7)
        else:
            ax.set_yticks([])
            ax.text(0.5, 0.5, tr("No Signal"), transform=ax.transAxes,
                    ha="center", va="center", fontsize=8, color=_MUTED)
    else:
        ax.set_yticks([])
        ax.text(0.5, 0.5, tr("No Signal"), transform=ax.transAxes,
                ha="center", va="center", fontsize=8, color=_MUTED)
    # 体位
    ax = axes[idx]
    if "体位" in result.trends:
        t, v = result.trends["体位"]
        v = np.asarray(v, float)
        if np.any(np.isfinite(v)):
            ax.step(t / 3600, v, where="post", color="#475569", lw=1.0)
            pos_labels = ["Sup", "Left", "Right", "Prone", "Up"] if get_language() == "en" else ["仰", "左", "右", "俯", "立"]
            ax.set_yticks(range(5), pos_labels, fontsize=7)
            ax.set_ylim(-0.5, 4.5)
        else:
            ax.set_yticks([])
            ax.text(0.5, 0.5, tr("No Signal"), transform=ax.transAxes,
                    ha="center", va="center", fontsize=8, color=_MUTED)
    else:
        ax.set_yticks([])
        ax.text(0.5, 0.5, tr("No Signal"), transform=ax.transAxes,
                ha="center", va="center", fontsize=8, color=_MUTED)
    for ax, (lab, _) in zip(axes, rows):
        ax.set_ylabel(lab, fontsize=8, rotation=0, ha="right", va="center", labelpad=8)
        ax.grid(alpha=0.25, linestyle="--", linewidth=0.5)
        ax.tick_params(labelsize=7)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
    axes[-1].set_xlim(0, hours)
    st = rec.start_time
    if st is not None:
        step_h = max(0.5, 1.0 if hours > 2 else 0.5)
        if hours > 8:
            step_h = 2.0
        ticks = np.arange(0, hours + 1e-9, step_h)
        labels = []
        base_min = st.hour * 60 + st.minute
        for h in ticks:
            tot_m = int(round(base_min + h * 60)) % (24 * 60)
            labels.append(f"{tot_m // 60:02d}:{tot_m % 60:02d}")
        axes[-1].set_xticks(ticks, labels)
    else:
        axes[-1].set_xlabel(tr("Hours"), fontsize=8)
    fig.tight_layout(h_pad=0.35)
    return fig


def _fig_png(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)
    buf.seek(0)
    return buf


def _f(v, nd=1, unit=""):
    if v is None:
        return "—"
    try:
        fv = float(v)
        if not np.isfinite(fv):
            return "—"
    except (TypeError, ValueError):
        return str(v) if str(v) != "" else "—"
    if isinstance(v, (int, np.integer)):
        return f"{int(v)}{unit}"
    return f"{fv:.{nd}f}{unit}"


def _has_valid_spo2(rec, result, mapping) -> bool:
    """判断本次记录是否真正存在有效血氧信号（防止无探头时误报 0% / T90% 100%）。"""
    sp_name = (mapping or {}).get("spo2")
    if sp_name and rec is not None and sp_name in rec.signals:
        arr = np.asarray(rec.signals[sp_name].data, float)
        return bool(np.any(np.isfinite(arr) & (arr >= 50.0) & (arr <= 100.0)))
    if result is not None and "SpO2" in (result.trends or {}):
        arr = np.asarray(result.trends["SpO2"][1], float)
        return bool(np.any(np.isfinite(arr) & (arr >= 50.0) & (arr <= 100.0)))
    m = result.metrics if result and isinstance(result.metrics, dict) else {}
    sp_mean = m.get("spo2_mean")
    try:
        return sp_mean is not None and np.isfinite(float(sp_mean)) and float(sp_mean) >= 50.0
    except (TypeError, ValueError):
        return False


def _compute_signal_quality(rec, mapping, template: str) -> list[tuple[str, str, float | None]]:
    """计算各通道有效信号占比 (%)。返回 [(通道角色显示名, 原始通道名, 有效百分比)]。"""
    items = [
        ("flow", tr("Airflow")),
        ("thorax", tr("Thorax RIP")),
        ("abdomen", tr("Abdomen RIP")),
        ("spo2", "SpO2"),
        ("pulse", tr("Pulse / HR")),
        ("snore", tr("Snore")),
    ]
    if template in ("psg", "mslt"):
        items.insert(0, ("eeg", "EEG"))
    out = []
    for role, label in items:
        sig_name = (mapping or {}).get(role)
        if not sig_name or rec is None or sig_name not in rec.signals:
            continue
        arr = np.asarray(rec.signals[sig_name].data, float)
        if arr.size == 0:
            pct = 0.0
        elif role == "spo2":
            pct = 100.0 * float(np.sum(np.isfinite(arr) & (arr >= 50.0) & (arr <= 100.0))) / arr.size
        elif role == "pulse":
            pct = 100.0 * float(np.sum(np.isfinite(arr) & (arr >= 25.0) & (arr <= 250.0))) / arr.size
        else:
            pct = 100.0 * float(np.sum(np.isfinite(arr))) / arr.size
        out.append((label, sig_name, pct))
    return out


def _compute_resp_breakdown(result, is_psg: bool) -> list[tuple[str, int, float, float | None, float | None, float | None, float | None]]:
    """计算呼吸事件明细表。
    返回 [(label, count, idx_total, col3_idx, col4_idx, mean_dur_s, max_dur_s)]。
    - is_psg=True: col3=REM(/h), col4=NREM(/h)
    - is_psg=False: col3=Supine(/h), col4=Non-Supine(/h)
    """
    m = result.metrics if result and isinstance(result.metrics, dict) else {}
    evs = [e for e in (result.events if result else []) if not e.info.get("excluded")]
    total_h = float(m.get("index_hours") or 0.0)
    if total_h <= 0:
        if is_psg and m.get("tst_min"):
            total_h = float(m["tst_min"]) / 60.0
        elif m.get("duration_h"):
            total_h = float(m["duration_h"])

    hyp = getattr(result, "hypnogram_analysis", None)
    if hyp is None:
        hyp = getattr(result, "hypnogram", None)
    pos_raw = (getattr(result, "trends_raw", None) or {}).get("体位", (None, None))[1]
    if pos_raw is None:
        pos_raw = (getattr(result, "trends", None) or {}).get("体位", (None, None))[1]

    rem_h = nrem_h = None
    if is_psg and hyp is not None:
        hyp_a = np.asarray(hyp)
        rem_h = float(np.sum(hyp_a == REM) * EPOCH / 3600.0)
        nrem_h = float(np.sum(np.isin(hyp_a, (N1, N2, N3))) * EPOCH / 3600.0)

    sup_h = nonsup_h = None
    if not is_psg and pos_raw is not None:
        pa = np.asarray(pos_raw, float)
        valid_p = np.isfinite(pa)
        if valid_p.any():
            sup_h = float(np.sum(valid_p & (np.round(pa) == 0)) / 3600.0)
            nonsup_h = float(np.sum(valid_p & (np.round(pa) != 0)) / 3600.0)

    specs = [
        (tr("Apneas + Hypopneas"), APNEA_TYPES + ("Hypopnea",)),
        (tr("All Apneas"), APNEA_TYPES),
        (tr("Obstructive Apnea"), ("Obstructive Apnea",)),
        (tr("Central Apnea"), ("Central Apnea",)),
        (tr("Mixed Apnea"), ("Mixed Apnea",)),
        (tr("Hypopnea"), ("Hypopnea",)),
        ("RDI (A+H+RERA)", APNEA_TYPES + ("Hypopnea", "RERA")),
    ]
    rows = []
    for label, types in specs:
        sub = [e for e in evs if e.type in types]
        cnt = len(sub)
        idx_tot = (cnt / total_h) if total_h > 0 else 0.0
        mean_d = float(np.mean([e.duration for e in sub])) if sub else None
        max_d = float(np.max([e.duration for e in sub])) if sub else None
        c3 = c4 = None
        if is_psg and hyp is not None:
            hyp_a = np.asarray(hyp)
            if rem_h and rem_h > 0:
                nr = sum(1 for e in sub if 0 <= int(e.start // EPOCH) < len(hyp_a) and hyp_a[int(e.start // EPOCH)] == REM)
                c3 = nr / rem_h
            if nrem_h and nrem_h > 0:
                nn = sum(1 for e in sub if 0 <= int(e.start // EPOCH) < len(hyp_a) and hyp_a[int(e.start // EPOCH)] in (N1, N2, N3))
                c4 = nn / nrem_h
        elif not is_psg and pos_raw is not None:
            pa = np.asarray(pos_raw, float)
            if sup_h and sup_h > 0:
                ns = sum(1 for e in sub if 0 <= int(e.start) < len(pa) and np.isfinite(pa[int(e.start)]) and int(round(pa[int(e.start)])) == 0)
                c3 = ns / sup_h
            if nonsup_h and nonsup_h > 0:
                nn = sum(1 for e in sub if 0 <= int(e.start) < len(pa) and np.isfinite(pa[int(e.start)]) and int(round(pa[int(e.start)])) != 0)
                c4 = nn / nonsup_h
        rows.append((label, cnt, idx_tot, c3, c4, mean_d, max_d))
    return rows


def _compute_spo2_bands(result, has_spo2: bool) -> list[tuple[str, float | None, float | None]]:
    """计算血氧分段耗时（分钟 / 占有效时间%）。"""
    if not has_spo2:
        return [
            ("< 90% (T90)", None, None),
            ("<= 88% (T88)", None, None),
            ("< 85% (T85)", None, None),
            ("< 80% (T80)", None, None),
        ]
    arr = (getattr(result, "trends", None) or {}).get("SpO2", (None, None))[1]
    if arr is not None:
        v = np.asarray(arr, float)
        ok = np.isfinite(v) & (v >= 50.0) & (v <= 100.0)
        n_ok = int(ok.sum())
        if n_ok > 0:
            vv = v[ok]
            out = []
            for label, mask in (
                ("< 90% (T90)", vv < 90.0),
                ("<= 88% (T88)", vv <= 88.0),
                ("< 85% (T85)", vv < 85.0),
                ("< 80% (T80)", vv < 80.0),
            ):
                mins = float(mask.sum()) / 60.0
                pct = 100.0 * float(mask.sum()) / n_ok
                out.append((label, mins, pct))
            return out
    m = result.metrics if result and isinstance(result.metrics, dict) else {}
    return [
        ("< 90% (T90)", m.get("t90_min"), m.get("t90_pct")),
        ("<= 88% (T88)", m.get("t88_min"), None),
        ("< 85% (T85)", m.get("t85_min"), None),
        ("< 80% (T80)", m.get("t80_min"), None),
    ]


def _compute_hr_extras(result) -> tuple[float | None, float | None]:
    """计算心率 <50 bpm 与 >100 bpm 的累计分钟数。"""
    arr = (getattr(result, "trends", None) or {}).get("心率", (None, None))[1]
    if arr is None:
        return None, None
    v = np.asarray(arr, float)
    ok = np.isfinite(v) & (v >= 25.0) & (v <= 250.0)
    if not ok.any():
        return None, None
    vv = v[ok]
    return float(np.sum(vv < 50.0)) / 60.0, float(np.sum(vv > 100.0)) / 60.0


def _sev_color(ahi_val) -> str:
    try:
        a = float(ahi_val)
        if not np.isfinite(a):
            return _MUTED
    except (TypeError, ValueError):
        return _MUTED
    if a < 5:
        return _GREEN
    if a < 15:
        return _AMBER
    if a < 30:
        return "#C2410C"
    return _RED


def build_report(path, rec, result, clinic=None, doctor="", comments="", template="psg"):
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

    if template not in REPORT_TEMPLATES:
        template = "psg"
    if clinic is None:
        clinic = tr("Sleep Center")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    font_reg, font_bold = _register_cn_fonts()
    m = result.metrics if result and isinstance(result.metrics, dict) else {}
    pt = m.get("patient") or {}
    mapping = result.mapping if result and isinstance(result.mapping, dict) else {}
    W = _PAGE_CONTENT_MM * mm
    today_str = dt.date.today().strftime("%Y-%m-%d")

    title_map = {
        "psg": tr("Sleep Study Report"),
        "respiratory": tr("Respiratory / HSAT Report"),
        "mslt": tr("MSLT / MWT Nap Report"),
        "titration": tr("PAP Titration Report"),
    }
    report_title = title_map[template]
    p_name = str(pt.get("name") or rec.patient or "—")
    p_id = str(pt.get("id") or "—")
    id_tag = "  ".join(x for x in (p_id if p_id != "—" else "", p_name if p_name != "—" else "") if x)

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
            # 第 2 页起显示简洁页眉
            if self._pageNumber > 1:
                self.setFont(font_reg, 7.5)
                self.setFillColor(colors.HexColor(_MUTED))
                self.drawString(15 * mm, ph - 9 * mm, f"{clinic} — {report_title}")
                if id_tag:
                    self.drawRightString(pw - 15 * mm, ph - 9 * mm, id_tag)
                self.setStrokeColor(colors.HexColor(_GRID))
                self.setLineWidth(0.5)
                self.line(15 * mm, ph - 11 * mm, pw - 15 * mm, ph - 11 * mm)
            # 每页页脚
            self.setStrokeColor(colors.HexColor(_GRID))
            self.setLineWidth(0.4)
            self.line(15 * mm, 11.5 * mm, pw - 15 * mm, 11.5 * mm)
            self.setFont(font_reg, 7.2)
            self.setFillColor(colors.HexColor(_MUTED))
            self.drawString(15 * mm, 7.5 * mm, tr("For clinical reference only; must be reviewed by a qualified physician."))
            self.drawRightString(pw - 15 * mm, 7.5 * mm, tr("Page {p} / {n}", p=self._pageNumber, n=total_pages))
            self.restoreState()

    # 样式
    s_clinic = ParagraphStyle("clinic", fontName=font_bold, fontSize=14.5, leading=19, textColor=colors.HexColor(_NAVY))
    s_sub = ParagraphStyle("sub", fontName=font_reg, fontSize=10, leading=13, textColor=colors.HexColor(_MUTED))
    s_date = ParagraphStyle("date", fontName=font_reg, fontSize=8, leading=11, alignment=2, textColor=colors.HexColor(_MUTED))
    s_sec = ParagraphStyle("sec", fontName=font_bold, fontSize=9.6, leading=12.5, spaceBefore=5, spaceAfter=1.5, textColor=colors.HexColor(_NAVY))
    s_p = ParagraphStyle("p", fontName=font_reg, fontSize=8.2, leading=11.8, textColor=colors.HexColor(_TEXT))
    s_note = ParagraphStyle("note", fontName=font_reg, fontSize=7.5, leading=10, textColor=colors.HexColor(_MUTED))
    s_kpi_lbl = ParagraphStyle("kl", fontName=font_reg, fontSize=7.2, leading=9.5, textColor=colors.HexColor(_MUTED))
    s_kpi_sub = ParagraphStyle("ks", fontName=font_reg, fontSize=7.0, leading=9, textColor=colors.HexColor(_MUTED))

    def section(num: int, title: str):
        return [
            Paragraph(f"{num}. {title}", s_sec),
            HRFlowable(width=W, thickness=0.9, color=colors.HexColor(_NAVY), spaceBefore=0, spaceAfter=2.5),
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
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(_NAVY)),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor(_TEXT)),
            ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor(_GRID)),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(_NAVY)),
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
        """cards: [(title, value, subtitle, accent_hex)] 共 4 项，总宽严格 180mm。"""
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

    # ---- 数据预计算
    has_spo2 = _has_valid_spo2(rec, result, mapping)
    is_psg = template == "psg"
    sex_age = " / ".join(x for x in (str(pt.get("sex", "")).strip(), str(pt.get("age", "")).strip()) if x) or "—"
    hw_bmi_parts = []
    if pt.get("height"):
        hw_bmi_parts.append(f"{pt['height']} cm")
    if pt.get("weight"):
        hw_bmi_parts.append(f"{pt['weight']} kg")
    if pt.get("bmi"):
        hw_bmi_parts.append(f"BMI {pt['bmi']}")
    hw_bmi = " / ".join(hw_bmi_parts) or "—"

    st_dt = rec.start_time
    rec_date = st_dt.strftime("%Y-%m-%d") if st_dt else "—"
    if st_dt is not None:
        end_dt = st_dt + dt.timedelta(seconds=float(rec.duration or 0.0))
        start_end = f"{st_dt.strftime('%H:%M')} – {end_dt.strftime('%H:%M')}"
    else:
        start_end = "—"
    trt_h = float(m.get("duration_h") or (rec.duration / 3600.0 if rec else 0.0))
    idx_h = float(m.get("index_hours") or (float(m["tst_min"]) / 60.0 if (is_psg and m.get("tst_min")) else trt_h))
    staging_labels = {
        "annotation": tr("Manual/Imported"), "dl": tr("Auto (Deep Learning)"),
        "ml": tr("Auto (ML)"), "rule": tr("Auto (Rule-based)"),
        "demo_truth": tr("Demo Ground Truth"), "none": tr("None"),
    }

    story = []

    # ---- 顶部抬头横幅
    banner = Table(
        [[Paragraph(clinic, s_clinic), Paragraph(f"{tr('Report Date')}: {today_str}", s_date)],
         [Paragraph(report_title, s_sub), Paragraph(f"{tr('Medical Record ID')}: {p_id}", s_date)]],
        colWidths=[W * 0.72, W * 0.28],
        hAlign="LEFT",
    )
    banner.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("LINEBELOW", (0, 1), (-1, 1), 1.8, colors.HexColor(_NAVY)),
    ]))
    story.append(banner)
    story.append(Spacer(1, 5))

    # ---- 患者与记录信息（满宽 180mm，标签灰底 + 数值白底）
    extra_parts = []
    if pt.get("neck"):
        extra_parts.append(f"{tr('Neck')}: {pt['neck']} cm")
    if pt.get("ess_total") not in (None, ""):
        extra_parts.append(f"ESS: {pt['ess_total']}")
    if pt.get("stopbang_total") not in (None, ""):
        extra_parts.append(f"STOP-Bang: {pt['stopbang_total']}")
    if pt.get("diagnosis"):
        extra_parts.append(str(pt["diagnosis"]))
    info_rows = [
        [tr("Medical Record ID"), p_id, tr("Record Date"), rec_date],
        [tr("Patient"), p_name, tr("Start – End"), start_end],
        [tr("Sex / Age"), sex_age, tr("Total Recording Time"), _f(trt_h, 2, " h")],
        [tr("Height / Weight / BMI"), hw_bmi, tr("Analysis Time"), _f(idx_h, 2, " h")],
        [
            tr("Scoring Rule"), m.get("rule") or "—",
            tr("Staging Method") if template in ("psg", "mslt") else tr("Index Basis"),
            staging_labels.get(m.get("staging_method"), "—") if template in ("psg", "mslt") else (m.get("index_basis") or "—"),
        ],
    ]
    if extra_parts:
        info_rows.append([tr("Clinical Notes"), "  |  ".join(extra_parts), tr("Template"), report_title])
    story.append(kv_table(info_rows, (0.18, 0.32, 0.18, 0.32)))
    story.append(Spacer(1, 6))

    # ---- 4 格核心结论卡片
    ahi_val = m.get("ahi")
    sev_txt = str(m.get("severity") or "—")
    spo2_min_txt = _f(m.get("spo2_min"), 0, "%") if has_spo2 else "—"
    spo2_avg_txt = _f(m.get("spo2_mean"), 1, "%") if has_spo2 else "—"
    odi_txt = _f(m.get("odi"), 1) if has_spo2 else "—"
    t90_sub = f"T90: {_f(m.get('t90_min'), 1, ' min')}" if has_spo2 else tr("No Signal")

    if template == "mslt" and m.get("mslt"):
        ms = m["mslt"]
        cards = [
            (tr("Mean Sleep Latency"), _f(ms.get("mean_latency_min"), 1, " min"), tr("All Naps"), _BLUE),
            ("SOREMP", str(ms.get("n_soremp", 0)), tr("Episodes"), _AMBER if ms.get("n_soremp", 0) >= 2 else _GREEN),
            (tr("Total Sleep Time (TST)"), _f(m.get("tst_min"), 1, " min"), tr("Preceding Study"), _NAVY),
            (tr("Sleep Efficiency"), _f(m.get("sleep_efficiency"), 1, "%"), f"WASO: {_f(m.get('waso_min'), 1, ' min')}", _NAVY),
        ]
    elif template == "titration":
        cards = [
            (tr("Optimal Pressure"), str(m.get("pap_optimal") or tr("Not reached")), tr("Suggested PAP"), _BLUE),
            ("AHI / REI", _f(ahi_val, 1, " /h"), sev_txt, _sev_color(ahi_val)),
            (tr("Lowest SpO2"), spo2_min_txt, f"{tr('Mean SpO2')}: {spo2_avg_txt}", _BLUE if has_spo2 else _MUTED),
            (tr("Arousal Index"), _f(m.get("arousal_index"), 1, " /h"), f"ODI: {odi_txt}", _NAVY),
        ]
    elif is_psg:
        cards = [
            ("AHI", _f(ahi_val, 1, " /h"), sev_txt, _sev_color(ahi_val)),
            (tr("Total Sleep Time (TST)"), _f(m.get("tst_min"), 1, " min"), f"{tr('Sleep Efficiency')}: {_f(m.get('sleep_efficiency'), 1, '%')}", _NAVY),
            (tr("Lowest SpO2"), spo2_min_txt, f"{tr('Mean SpO2')}: {spo2_avg_txt}", _BLUE if has_spo2 else _MUTED),
            (tr("Arousal Index"), _f(m.get("arousal_index"), 1, " /h"), f"PLMI: {_f(m.get('plmi'), 1)}", _NAVY),
        ]
    else:
        cards = [
            ("REI / AHI", _f(ahi_val, 1, " /h"), sev_txt, _sev_color(ahi_val)),
            ("ODI", f"{odi_txt} /h" if has_spo2 else "—", t90_sub, _BLUE if has_spo2 else _MUTED),
            (tr("Lowest SpO2"), spo2_min_txt, f"{tr('Mean SpO2')}: {spo2_avg_txt}", _BLUE if has_spo2 else _MUTED),
            (tr("Snore Index"), _f(m.get("snore_index"), 1, " /h"), f"{tr('Mean HR')}: {_f(m.get('hr_mean'), 0, ' bpm')}", _NAVY),
        ]
    story.append(kpi_cards(cards))

    # ---- 可复用章节块
    sec = 1

    def add_signal_quality():
        nonlocal sec
        sq = _compute_signal_quality(rec, mapping, template)
        if not sq:
            return
        rows = []
        for label, sig_name, pct in sq:
            if pct is None:
                st_txt = "—"
            elif pct >= 80:
                st_txt = tr("Good")
            elif pct > 0:
                st_txt = tr("Low")
            else:
                st_txt = tr("No Signal")
            rows.append([label, sig_name, _f(pct, 1, "%"), st_txt])
        blk = section(sec, tr("Signal Quality"))
        blk.append(data_table(
            [tr("Channel"), tr("Signal Name"), tr("Valid (%)"), tr("Status")],
            rows,
            (0.26, 0.34, 0.20, 0.20),
            right_cols=(2,),
        ))
        rel = m.get("reliability_detail")
        if not isinstance(rel, dict):
            from ..analysis.reliability import assess_reliability
            rel = assess_reliability(rec, result, mapping)
        if isinstance(rel, dict):
            lvl_map = {"high": tr("High"), "medium": tr("Moderate"), "low": tr("Low")}
            lvl_txt = lvl_map.get(rel.get("level", ""), "—")
            ov_txt = (
                f"{_f(rel.get('overlap_h'), 2, ' h')} ({_f(rel.get('overlap_pct'), 1, '%')})"
                if rel.get("overlap_pct") is not None else "—"
            )
            reasons = rel.get("reasons") or []
            note_txt = "；".join(reasons) if reasons else str(rel.get("advice", ""))
            blk.append(Spacer(1, 3.5))
            blk.append(kv_table([
                [
                    tr("Scoring Confidence"), f"{rel.get('score', '—')} / 100 ({lvl_txt})",
                    tr("Airflow & SpO2 Overlap"), ov_txt,
                ],
                [
                    tr("QC Notes"), note_txt or "—",
                    tr("Recommendation"), str(rel.get("advice", "—")),
                ],
            ], (0.20, 0.30, 0.20, 0.30)))
        story.append(KeepTogether(blk))
        sec += 1

    def add_sleep_arch():
        nonlocal sec
        story.extend(section(sec, tr("Sleep Architecture")))
        story.append(kv_table([
            [tr("Time in Bed"), _f(m.get("tib_min"), 1, " min"), tr("Total Sleep Time (TST)"), _f(m.get("tst_min"), 1, " min")],
            [tr("Sleep Efficiency"), _f(m.get("sleep_efficiency"), 1, "%"), tr("Sleep Latency"), _f(m.get("sleep_latency_min"), 1, " min")],
            [tr("REM Latency"), _f(m.get("rem_latency_min"), 1, " min"), tr("WASO"), _f(m.get("waso_min"), 1, " min")],
        ]))
        story.append(Spacer(1, 3.5))
        story.append(data_table(
            [tr("Stage"), "N1", "N2", "N3", "REM"],
            [
                [tr("Time (min)")] + [_f(m.get(k + "_min"), 1) for k in ("n1", "n2", "n3", "rem")],
                [tr("% of TST")] + [_f(m.get(k + "_pct"), 1, "%") for k in ("n1", "n2", "n3", "rem")],
            ],
            (0.28, 0.18, 0.18, 0.18, 0.18),
            right_cols=(1, 2, 3, 4),
        ))
        sec += 1

    def add_resp_section():
        nonlocal sec
        story.extend(section(sec, tr("Respiratory Events")))
        bd = _compute_resp_breakdown(result, is_psg=is_psg)
        c3_hdr = tr("REM (/h)") if is_psg else tr("Supine (/h)")
        c4_hdr = tr("NREM (/h)") if is_psg else tr("Non-Supine (/h)")
        rows = [
            [lbl, str(cnt), _f(tot, 1), _f(c3, 1), _f(c4, 1), _f(md, 1), _f(xd, 1)]
            for lbl, cnt, tot, c3, c4, md, xd in bd
        ]
        story.append(data_table(
            [tr("Event Type"), tr("Count"), tr("Index (/h)"), c3_hdr, c4_hdr, tr("Mean Dur (s)"), tr("Max Dur (s)")],
            rows,
            (0.28, 0.10, 0.12, 0.12, 0.14, 0.12, 0.12),
            right_cols=(1, 2, 3, 4, 5, 6),
        ))
        extra_resp = []
        if m.get("oahi") is not None or m.get("cahi") is not None:
            extra_resp.append([tr("Obstructive AHI"), _f(m.get("oahi"), 1, " /h"), tr("Central AHI"), _f(m.get("cahi"), 1, " /h")])
        if m.get("csr_min") is not None or m.get("phase_angle_mean") is not None:
            extra_resp.append([tr("Cheyne-Stokes (min)"), _f(m.get("csr_min"), 1, " min"), tr("Thoraco-Abd. Phase Angle (°)"), _f(m.get("phase_angle_mean"), 1)])
        if extra_resp:
            story.append(Spacer(1, 3))
            story.append(kv_table(extra_resp))

        bp = m.get("by_position") or {}
        if bp:
            story.append(Spacer(1, 3.5))
            tot_pos_h = sum(float(v.get("hours") or 0.0) for v in bp.values())
            pos_rows = [
                [
                    k,
                    _f(float(v.get("hours") or 0.0) * 60.0, 1),
                    _f(100.0 * float(v.get("hours") or 0.0) / tot_pos_h, 1, "%") if tot_pos_h > 0 else "—",
                    str(v.get("n", 0)),
                    _f(v.get("ahi"), 1),
                ]
                for k, v in bp.items()
            ]
            story.append(data_table(
                [tr("Position"), tr("Duration (min)"), tr("Duration (%)"), tr("Events"), "AHI (/h)"],
                pos_rows,
                (0.24, 0.20, 0.20, 0.16, 0.20),
                right_cols=(1, 2, 3, 4),
            ))
            if m.get("positional_osa"):
                story.append(Paragraph("• " + tr("Suggests positional OSA."), s_note))
        sec += 1

    def add_oxygen_section():
        nonlocal sec
        blk = section(sec, tr("Oxygenation"))
        if not has_spo2:
            blk.append(Paragraph(tr("No valid SpO2 signal detected") + " — " + tr("check sensor connection."), s_note))
            blk.append(Spacer(1, 2))
        blk.append(kv_table([
            ["ODI", _f(m.get("odi"), 1, " /h") if has_spo2 else "—", tr("Desat Count"), _f(m.get("odi_n"), 0) if has_spo2 else "—"],
            [tr("Mean SpO2"), spo2_avg_txt, tr("Lowest SpO2"), spo2_min_txt],
            [tr("Highest SpO2"), _f(m.get("spo2_max"), 0, "%") if has_spo2 else "—", tr("Hypoxic Burden"), _f(m.get("hypoxic_burden"), 1, " % min/h") if has_spo2 else "—"],
        ]))
        blk.append(Spacer(1, 3))
        bands = _compute_spo2_bands(result, has_spo2)
        blk.append(data_table(
            [tr("SpO2 Band"), tr("Duration (min)"), tr("% Valid Time")],
            [[lbl, _f(mins, 1), _f(pct, 1, "%")] for lbl, mins, pct in bands],
            (0.40, 0.30, 0.30),
            right_cols=(1, 2),
        ))
        story.append(KeepTogether(blk))
        sec += 1

    def add_hr_snore_section(include_arousal: bool = False):
        nonlocal sec
        title = tr("Arousal / Limb Movement / Snore / Heart Rate") if include_arousal else tr("Snore / Heart Rate")
        blk = section(sec, title)
        hr_lt50, hr_gt100 = _compute_hr_extras(result)
        rows = [
            [tr("Mean HR"), _f(m.get("hr_mean"), 0, " bpm"), tr("Min / Max"), f"{_f(m.get('hr_min'), 0)} / {_f(m.get('hr_max'), 0)} bpm"],
            [tr("HR <50 bpm"), _f(hr_lt50, 1, " min"), tr("HR >100 bpm"), _f(hr_gt100, 1, " min")],
            [tr("Snore Index"), _f(m.get("snore_index"), 1, " /h"), "SDNN / RMSSD", f"{_f(m.get('sdnn_ms'), 0)} / {_f(m.get('rmssd_ms'), 0)} ms"],
        ]
        if include_arousal:
            rows.insert(0, [tr("Arousal Index"), _f(m.get("arousal_index"), 1, " /h"), tr("PLM Index"), _f(m.get("plmi"), 1, " /h")])
        blk.append(kv_table(rows))
        story.append(KeepTogether(blk))
        sec += 1

    def add_extended_psg():
        nonlocal sec
        blk = section(sec, tr("Extended Analysis"))
        blk.append(kv_table([
            [tr("Ventilatory Burden"), _f(m.get("ventilatory_burden"), 1), tr("Max CO2"), _f(m.get("co2_max"), 1, " mmHg")],
            ["CO2>50 (min)", _f(m.get("co2_gt50_min"), 1), tr("Autonomic Arousal Index"), _f(m.get("autonomic_arousal_index"), 1)],
            ["PTT (ms)", _f(m.get("ptt_mean_ms"), 0), "LF/HF", _f(m.get("lf_hf"), 2)],
            [tr("Suspected AFib (min)"), _f(m.get("af_suspect_min"), 1), tr("Asystole Events"), _f(m.get("asystole_n"), 0)],
            [tr("Bruxism Index"), _f(m.get("bruxism_index"), 1), tr("CAP Rate (%)"), _f(m.get("cap_rate_pct"), 1, "%")],
        ]))
        story.append(KeepTogether(blk))
        sec += 1

    def add_pap_section():
        nonlocal sec
        if m.get("pap_table"):
            story.extend(section(sec, tr("PAP Titration")))
            story.append(data_table(
                [tr("Pressure"), tr("Time (min)"), "AHI", "CAI", tr("Arousal Index"), tr("Mean SpO2"), tr("Lowest SpO2")],
                [[_f(r["pressure"]), _f(r["minutes"]), _f(r["ahi"]), _f(r["cai"]), _f(r["arousal_index"]),
                  _f(r.get("spo2_mean")), _f(r.get("spo2_min"), 0)] for r in m["pap_table"]],
                (0.16, 0.14, 0.12, 0.12, 0.16, 0.15, 0.15),
                right_cols=(0, 1, 2, 3, 4, 5, 6),
            ))
            story.append(Paragraph(tr("Optimal Pressure: {p}", p=m.get("pap_optimal") or tr("Not reached")), s_note))
            sec += 1
        elif template == "titration":
            story.extend(section(sec, tr("PAP Titration")))
            story.append(Paragraph(tr("No PAP pressure channel found, or not yet analyzed"), s_note))
            sec += 1

    def add_mslt_section():
        nonlocal sec
        if m.get("mslt"):
            ms = m["mslt"]
            story.extend(section(sec, tr("{mode} Results", mode=ms.get("mode", "MSLT"))))
            story.append(data_table(
                [tr("Nap"), tr("Latency (min)"), tr("Slept"), tr("REM Latency"), "SOREMP"],
                [[str(i + 1), _f(n["latency_min"]), tr("Yes") if n["slept"] else tr("No"),
                  _f(n["rem_latency_min"]), tr("Yes") if n["soremp"] else "—"] for i, n in enumerate(ms["naps"])],
                (0.14, 0.24, 0.18, 0.24, 0.20),
                right_cols=(1, 3),
            ))
            story.append(Paragraph(tr("Mean sleep latency {lat} min, SOREMP {n} times",
                                      lat=_f(ms.get("mean_latency_min")), n=ms.get("n_soremp", 0)), s_note))
            sec += 1
        elif template == "mslt":
            story.extend(section(sec, tr("MSLT / MWT Results")))
            story.append(Paragraph(tr("Please select MSLT/MWT under Analysis → Study Type and analyze first"), s_note))
            sec += 1

    def add_comments_and_sign():
        nonlocal sec
        block = section(sec, tr("Physician's Comments & Signature"))
        body_html = (comments or "").strip().replace("\n", "<br/>") or "&nbsp;<br/>&nbsp;"
        cbox = Table([[Paragraph(body_html, s_p)]], colWidths=[W], hAlign="LEFT")
        cbox.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.white),
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(_BORDER)),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ]))
        block.append(cbox)
        block.append(Spacer(1, 7))
        doc_txt = doctor.strip() if doctor and doctor.strip() else "________________"
        sign_tbl = Table(
            [[
                Paragraph(f"{tr('Scoring Physician')}: {doc_txt}", s_p),
                Paragraph(f"{tr('Reviewed By')}: ________________", s_p),
                Paragraph(f"{tr('Report Date')}: {today_str}", ParagraphStyle("sr", parent=s_p, alignment=2)),
            ]],
            colWidths=[W * 0.36, W * 0.36, W * 0.28],
            hAlign="LEFT",
        )
        sign_tbl.setStyle(TableStyle([
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ]))
        block.append(sign_tbl)
        story.append(KeepTogether(block))
        sec += 1

    # ---- 按模板组装第 1 页内容
    if template == "respiratory":
        add_signal_quality()
        add_resp_section()
        add_oxygen_section()
        add_hr_snore_section(include_arousal=False)
        add_comments_and_sign()
    elif template == "mslt":
        add_mslt_section()
        add_sleep_arch()
        add_signal_quality()
        add_comments_and_sign()
    elif template == "titration":
        add_pap_section()
        add_resp_section()
        add_oxygen_section()
        add_hr_snore_section(include_arousal=False)
        add_comments_and_sign()
    else:
        add_sleep_arch()
        add_resp_section()
        add_oxygen_section()
        add_hr_snore_section(include_arousal=True)
        add_signal_quality()
        add_extended_psg()
        if m.get("pap_table"):
            add_pap_section()
        if m.get("split_night"):
            story.extend(section(sec, tr("Split-Night Comparison")))
            story.append(data_table(
                [tr("Segment"), "TST", tr("Sleep Efficiency"), "AHI", "CAI", "ODI", tr("Arousal Index")],
                [[k, _f(v.get("tst_min")), _f(v.get("sleep_efficiency")), _f(v.get("ahi")), _f(v.get("cai")),
                  _f(v.get("odi")), _f(v.get("arousal_index"))] for k, v in m["split_night"].items()],
                (0.22, 0.13, 0.15, 0.12, 0.12, 0.12, 0.14),
                right_cols=(1, 2, 3, 4, 5, 6),
            ))
            sec += 1
        if m.get("mslt"):
            add_mslt_section()
        add_comments_and_sign()

    # ---- 第 2 页：整夜综合趋势图 + 呼吸事件明细
    story.append(PageBreak())
    story.extend(section(sec, tr("Overnight Trends")))
    fig_h_mm = 112 if not (template == "respiratory" and result.hypnogram is None) else 94
    story.append(Image(_fig_png(overview_figure(rec, result, template=template)), width=W, height=fig_h_mm * mm))
    sec += 1

    if template != "mslt":
        resp = [e for e in result.events if e.type in RESP_TYPES and not e.info.get("excluded")][:60]
        if resp:
            story.append(Spacer(1, 5))
            story.extend(section(sec, tr("Respiratory Event List (first 60)")))
            from ..utils import fmt_hms
            rows = [
                [str(i), event_name(e.type), fmt_hms(e.start), _f(e.duration, 1), _f(e.info.get("reduction"), 0)]
                for i, e in enumerate(resp, 1)
            ]
            story.append(data_table(
                ["#", tr("Type"), tr("Start"), tr("Duration (s)"), tr("Reduction (%)")],
                rows,
                (0.08, 0.36, 0.20, 0.18, 0.18),
                right_cols=(0, 3, 4),
            ))

    doc = SimpleDocTemplate(
        path, pagesize=A4,
        leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=14 * mm, bottomMargin=15 * mm,
        title=report_title,
    )
    doc.build(story, canvasmaker=_NumberedCanvas)
    return path
