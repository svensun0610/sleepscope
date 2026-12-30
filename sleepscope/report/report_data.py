"""PDF 与 Word (.docx) 报告共享的数据计算、绘图与章节上下文构建层。"""
from __future__ import annotations

import datetime as dt
import io
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from ..i18n import get_language, tr  # noqa: E402
from ..model import APNEA_TYPES, EPOCH, N1, N2, N3, REM, RESP_TYPES, event_color, event_name  # noqa: E402
from ..utils import fmt_hms  # noqa: E402
from .templates import (  # noqa: E402
    ALL_TREND_PANEL_IDS,
    BUILTIN_TEMPLATE_IDS,
    get_template,
    normalize_template,
)

plt.rcParams["font.sans-serif"] = [
    "Microsoft YaHei", "SimHei", "Hiragino Sans GB", "STHeiti",
    "PingFang SC", "Noto Sans CJK SC", "Arial Unicode MS", "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False

STAGE_Y = {0: 4, 4: 3, 1: 2, 2: 1, 3: 0}  # 显示顺序：W, R, N1, N2, N3

# 配色（克制的医疗深蓝系）
_NAVY = "#1B365D"
_MUTED = "#5F6C7B"
_GREEN = "#157347"
_AMBER = "#B45309"
_RED = "#B42318"
_BLUE = "#1D4ED8"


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


def overview_figure(
    rec,
    result,
    width: float = 10,
    template: str = "psg",
    panels: list[str] | tuple[str, ...] | None = None,
):
    """总览图：支持按 panels 子集自定义（睡眠图 / 呼吸事件 / SpO2 / 心率 / 体位）。"""
    hours = max((rec.duration if rec else 0.0) / 3600.0, 1e-3)
    if panels is None:
        show_stage = not (template == "respiratory" and result.hypnogram is None)
        active_panels = [p for p in ALL_TREND_PANEL_IDS if show_stage or p != "stage"]
    else:
        active_panels = [p for p in ALL_TREND_PANEL_IDS if p in panels]
        if not active_panels:
            active_panels = ["events"]

    panel_specs = {
        "stage": (tr("Sleep Stage"), 1.3),
        "events": (tr("Resp. Events"), 0.75),
        "spo2": ("SpO2 (%)", 1.05),
        "hr": (tr("Heart Rate (bpm)"), 0.9),
        "position": (tr("Position"), 0.65),
    }
    rows = [panel_specs[p] for p in active_panels]
    fig_h = max(2.2, sum(r[1] for r in rows) * 1.28)
    fig, raw_axes = plt.subplots(
        len(rows), 1,
        figsize=(width, fig_h),
        sharex=True,
        gridspec_kw={"height_ratios": [r[1] for r in rows]},
    )
    axes = np.atleast_1d(raw_axes).ravel()

    for ax, pid in zip(axes, active_panels):
        if pid == "stage":
            hyp = result.hypnogram
            if hyp is not None:
                t = np.arange(len(hyp) + 1) * EPOCH / 3600.0
                y = np.array([STAGE_Y.get(int(s), np.nan) for s in hyp])
                ax.step(t[:-1], y, where="post", color=_NAVY, lw=1.0)
                rem = hyp == 4
                for i in np.where(rem)[0]:
                    ax.plot([t[i], t[i + 1]], [3, 3], color="#d62728", lw=3, solid_capstyle="butt")
                ax.set_yticks([0, 1, 2, 3, 4], ["N3", "N2", "N1", "REM", "W"])
                ax.set_ylim(-0.5, 4.5)
            else:
                ax.set_yticks([])
                ax.text(0.5, 0.5, tr("No Signal"), transform=ax.transAxes,
                        ha="center", va="center", fontsize=8, color=_MUTED)
        elif pid == "events":
            kinds = ["Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Hypopnea", "Desaturation"]
            for j, k in enumerate(kinds):
                evs = [e for e in result.events if e.type == k and not e.info.get("excluded")]
                if evs:
                    ax.broken_barh(
                        [(e.start / 3600.0, max(e.duration, 10) / 3600.0) for e in evs],
                        (j - 0.4, 0.8),
                        color=np.array(event_color(k)) / 255.0,
                    )
            ax.set_yticks(range(len(kinds)), ["OA", "CA", "MA", "H", "Desat"], fontsize=7)
            ax.set_ylim(-0.6, len(kinds) - 0.4)
        elif pid == "spo2":
            if "SpO2" in result.trends:
                t, v = result.trends["SpO2"]
                v = np.asarray(v, float)
                finite = v[np.isfinite(v) & (v >= 50.0) & (v <= 100.0)]
                if finite.size:
                    ax.plot(t / 3600.0, np.where((v >= 50.0) & (v <= 100.0), v, np.nan), color="#1f77b4", lw=0.7)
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
        elif pid == "hr":
            if "心率" in result.trends:
                t, v = result.trends["心率"]
                v = np.asarray(v, float)
                finite = v[np.isfinite(v)]
                if finite.size:
                    ax.plot(t / 3600.0, v, color="#c2185b", lw=0.7)
                else:
                    ax.set_yticks([])
                    ax.text(0.5, 0.5, tr("No Signal"), transform=ax.transAxes,
                            ha="center", va="center", fontsize=8, color=_MUTED)
            else:
                ax.set_yticks([])
                ax.text(0.5, 0.5, tr("No Signal"), transform=ax.transAxes,
                        ha="center", va="center", fontsize=8, color=_MUTED)
        elif pid == "position":
            if "体位" in result.trends:
                t, v = result.trends["体位"]
                v = np.asarray(v, float)
                if np.any(np.isfinite(v)):
                    ax.step(t / 3600.0, v, where="post", color="#475569", lw=1.0)
                    pos_labels = (
                        ["Sup", "Left", "Right", "Prone", "Up"]
                        if get_language() == "en"
                        else ["仰", "左", "右", "俯", "立"]
                    )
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

        lab = panel_specs[pid][0]
        ax.set_ylabel(lab, fontsize=8, rotation=0, ha="right", va="center", labelpad=8)
        ax.grid(alpha=0.25, linestyle="--", linewidth=0.5)
        ax.tick_params(labelsize=7)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    axes[-1].set_xlim(0, hours)
    st = rec.start_time if rec is not None else None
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


def _fig_png(fig) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=160, bbox_inches="tight", pad_inches=0.08)
    plt.close(fig)
    buf.seek(0)
    return buf


def _f(v, nd: int = 1, unit: str = "") -> str:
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


def _compute_resp_breakdown(
    result,
    is_psg: bool,
) -> list[tuple[str, int, float, float | None, float | None, float | None, float | None]]:
    """计算呼吸事件明细表。"""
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
                nr = sum(
                    1 for e in sub
                    if 0 <= int(e.start // EPOCH) < len(hyp_a) and hyp_a[int(e.start // EPOCH)] == REM
                )
                c3 = nr / rem_h
            if nrem_h and nrem_h > 0:
                nn = sum(
                    1 for e in sub
                    if 0 <= int(e.start // EPOCH) < len(hyp_a) and hyp_a[int(e.start // EPOCH)] in (N1, N2, N3)
                )
                c4 = nn / nrem_h
        elif not is_psg and pos_raw is not None:
            pa = np.asarray(pos_raw, float)
            if sup_h and sup_h > 0:
                ns = sum(
                    1 for e in sub
                    if 0 <= int(e.start) < len(pa)
                    and np.isfinite(pa[int(e.start)])
                    and int(round(pa[int(e.start)])) == 0
                )
                c3 = ns / sup_h
            if nonsup_h and nonsup_h > 0:
                nn = sum(
                    1 for e in sub
                    if 0 <= int(e.start) < len(pa)
                    and np.isfinite(pa[int(e.start)])
                    and int(round(pa[int(e.start)])) != 0
                )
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


def build_report_context(
    rec,
    result,
    *,
    template: str = "psg",
    template_cfg: dict[str, Any] | None = None,
    clinic: str | None = None,
    department: str = "",
    doctor: str = "",
    reviewer: str = "",
    comments: str = "",
    report_date: str = "",
) -> dict[str, Any]:
    """构建 PDF 与 DOCX 渲染器共用的结构化报告上下文。"""
    if template_cfg is not None:
        tpl = normalize_template(template_cfg, fallback_id=template if template in BUILTIN_TEMPLATE_IDS else "psg")
    else:
        tpl = get_template(template)

    base = tpl["base"]
    is_psg = base == "psg"
    accent = tpl["accent_color"]
    m = result.metrics if result and isinstance(result.metrics, dict) else {}
    pt = m.get("patient") or {}
    mapping = result.mapping if result and isinstance(result.mapping, dict) else {}

    eff_clinic = (clinic or "").strip() or tpl["clinic"] or tr("Sleep Center")
    eff_dept = (department or "").strip() or tpl["department"]
    eff_doctor = (doctor or "").strip()
    eff_reviewer = (reviewer or "").strip() or tpl["default_reviewer"]
    eff_date = (report_date or "").strip() or dt.date.today().strftime("%Y-%m-%d")
    eff_footer = tpl["footer_text"] or tr("For clinical reference only; must be reviewed by a qualified physician.")
    report_title = tr(tpl["title"])

    p_name = str(pt.get("name") or (rec.patient if rec else "") or "—")
    p_id = str(pt.get("id") or "—")
    id_tag = "  ".join(x for x in (p_id if p_id != "—" else "", p_name if p_name != "—" else "") if x)

    has_spo2 = _has_valid_spo2(rec, result, mapping)
    sex_age = " / ".join(x for x in (str(pt.get("sex", "")).strip(), str(pt.get("age", "")).strip()) if x) or "—"
    hw_bmi_parts = []
    if pt.get("height"):
        hw_bmi_parts.append(f"{pt['height']} cm")
    if pt.get("weight"):
        hw_bmi_parts.append(f"{pt['weight']} kg")
    if pt.get("bmi"):
        hw_bmi_parts.append(f"BMI {pt['bmi']}")
    hw_bmi = " / ".join(hw_bmi_parts) or "—"

    st_dt = rec.start_time if rec is not None else None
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

    pfields = set(tpl["patient_fields"])
    patient_rows: list[list[str]] = [
        [tr("Medical Record ID"), p_id, tr("Record Date"), rec_date],
        [tr("Patient"), p_name, tr("Start – End"), start_end],
    ]
    if "hw_bmi" in pfields:
        patient_rows.append([tr("Sex / Age"), sex_age, tr("Total Recording Time"), _f(trt_h, 2, " h")])
        patient_rows.append([tr("Height / Weight / BMI"), hw_bmi, tr("Analysis Time"), _f(idx_h, 2, " h")])
    else:
        patient_rows.append([tr("Sex / Age"), sex_age, tr("Total Recording Time"), _f(trt_h, 2, " h")])
        patient_rows.append([tr("Analysis Time"), _f(idx_h, 2, " h"), tr("Template"), tr(tpl["name"])])

    patient_rows.append([
        tr("Scoring Rule"), m.get("rule") or "—",
        tr("Staging Method") if base in ("psg", "mslt") else tr("Index Basis"),
        staging_labels.get(m.get("staging_method"), "—") if base in ("psg", "mslt") else (m.get("index_basis") or "—"),
    ])

    extra_parts = []
    if "neck" in pfields and pt.get("neck"):
        extra_parts.append(f"{tr('Neck')}: {pt['neck']} cm")
    if "ess" in pfields and pt.get("ess_total") not in (None, ""):
        extra_parts.append(f"ESS: {pt['ess_total']}")
    if "stopbang" in pfields and pt.get("stopbang_total") not in (None, ""):
        extra_parts.append(f"STOP-Bang: {pt['stopbang_total']}")
    if "referrer" in pfields and pt.get("referrer"):
        extra_parts.append(f"{tr('Referring Physician')}: {pt['referrer']}")
    if "meds" in pfields and pt.get("meds"):
        extra_parts.append(f"{tr('Medications')}: {pt['meds']}")
    if "diagnosis" in pfields and pt.get("diagnosis"):
        extra_parts.append(str(pt["diagnosis"]))
    if extra_parts:
        patient_rows.append([tr("Clinical Notes"), "  |  ".join(extra_parts), tr("Template"), report_title])

    # KPI 卡片
    ahi_val = m.get("ahi")
    sev_txt = str(m.get("severity") or "—")
    spo2_min_txt = _f(m.get("spo2_min"), 0, "%") if has_spo2 else "—"
    spo2_avg_txt = _f(m.get("spo2_mean"), 1, "%") if has_spo2 else "—"
    odi_txt = _f(m.get("odi"), 1) if has_spo2 else "—"
    t90_sub = f"T90: {_f(m.get('t90_min'), 1, ' min')}" if has_spo2 else tr("No Signal")

    kpi_cards: list[tuple[str, str, str, str]] = []
    if tpl["show_kpi_cards"]:
        if base == "mslt" and m.get("mslt"):
            ms = m["mslt"]
            kpi_cards = [
                (tr("Mean Sleep Latency"), _f(ms.get("mean_latency_min"), 1, " min"), tr("All Naps"), _BLUE),
                ("SOREMP", str(ms.get("n_soremp", 0)), tr("Episodes"), _AMBER if ms.get("n_soremp", 0) >= 2 else _GREEN),
                (tr("Total Sleep Time (TST)"), _f(m.get("tst_min"), 1, " min"), tr("Preceding Study"), accent),
                (tr("Sleep Efficiency"), _f(m.get("sleep_efficiency"), 1, "%"), f"WASO: {_f(m.get('waso_min'), 1, ' min')}", accent),
            ]
        elif base == "titration":
            kpi_cards = [
                (tr("Optimal Pressure"), str(m.get("pap_optimal") or tr("Not reached")), tr("Suggested PAP"), _BLUE),
                ("AHI / REI", _f(ahi_val, 1, " /h"), sev_txt, _sev_color(ahi_val)),
                (tr("Lowest SpO2"), spo2_min_txt, f"{tr('Mean SpO2')}: {spo2_avg_txt}", _BLUE if has_spo2 else _MUTED),
                (tr("Arousal Index"), _f(m.get("arousal_index"), 1, " /h"), f"ODI: {odi_txt}", accent),
            ]
        elif is_psg:
            kpi_cards = [
                ("AHI", _f(ahi_val, 1, " /h"), sev_txt, _sev_color(ahi_val)),
                (tr("Total Sleep Time (TST)"), _f(m.get("tst_min"), 1, " min"), f"{tr('Sleep Efficiency')}: {_f(m.get('sleep_efficiency'), 1, '%')}", accent),
                (tr("Lowest SpO2"), spo2_min_txt, f"{tr('Mean SpO2')}: {spo2_avg_txt}", _BLUE if has_spo2 else _MUTED),
                (tr("Arousal Index"), _f(m.get("arousal_index"), 1, " /h"), f"PLMI: {_f(m.get('plmi'), 1)}", accent),
            ]
        else:
            kpi_cards = [
                ("REI / AHI", _f(ahi_val, 1, " /h"), sev_txt, _sev_color(ahi_val)),
                ("ODI", f"{odi_txt} /h" if has_spo2 else "—", t90_sub, _BLUE if has_spo2 else _MUTED),
                (tr("Lowest SpO2"), spo2_min_txt, f"{tr('Mean SpO2')}: {spo2_avg_txt}", _BLUE if has_spo2 else _MUTED),
                (tr("Snore Index"), _f(m.get("snore_index"), 1, " /h"), f"{tr('Mean HR')}: {_f(m.get('hr_mean'), 0, ' bpm')}", accent),
            ]

    # 按模板顺序和开关组装章节
    sections_out: list[dict[str, Any]] = []
    sec_num = 1
    rel_mode = tpl["reliability_mode"]
    trend_panels = [p for p in ALL_TREND_PANEL_IDS if p in tpl["trend_panels"]]
    if base == "respiratory" and result.hypnogram is None and tpl.get("builtin") and not tpl.get("customized"):
        # 呼吸筛查默认且无分期时省去空分期行，保持与旧版一致
        trend_panels = [p for p in trend_panels if p != "stage"]

    for item in tpl["sections"]:
        sid = item["id"]
        if not item.get("enabled", False):
            continue

        if sid == "signal_quality":
            sq = _compute_signal_quality(rec, mapping, base)
            if not sq:
                continue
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
            blocks: list[dict[str, Any]] = [{
                "type": "data_table",
                "headers": [tr("Channel"), tr("Signal Name"), tr("Valid (%)"), tr("Status")],
                "rows": rows,
                "col_fracs": (0.26, 0.34, 0.20, 0.20),
                "right_cols": (2,),
            }]
            if rel_mode != "hidden":
                rel = m.get("reliability_detail")
                if not isinstance(rel, dict):
                    from ..analysis.reliability import assess_reliability
                    rel = assess_reliability(rec, result, mapping)
                if isinstance(rel, dict) and (rel_mode == "always" or rel.get("level") != "high"):
                    lvl_map = {"high": tr("High"), "medium": tr("Moderate"), "low": tr("Low")}
                    lvl_txt = lvl_map.get(rel.get("level", ""), "—")
                    ov_txt = (
                        f"{_f(rel.get('overlap_h'), 2, ' h')} ({_f(rel.get('overlap_pct'), 1, '%')})"
                        if rel.get("overlap_pct") is not None else "—"
                    )
                    reasons = rel.get("reasons") or []
                    note_txt = "；".join(reasons) if reasons else str(rel.get("advice", ""))
                    blocks.append({
                        "type": "kv_table",
                        "rows": [
                            [
                                tr("Scoring Confidence"), f"{rel.get('score', '—')} / 100 ({lvl_txt})",
                                tr("Airflow & SpO2 Overlap"), ov_txt,
                            ],
                            [
                                tr("QC Notes"), note_txt or "—",
                                tr("Recommendation"), str(rel.get("advice", "—")),
                            ],
                        ],
                        "col_fracs": (0.20, 0.30, 0.20, 0.30),
                    })
            sections_out.append({
                "id": sid, "num": sec_num, "title": tr("Signal Quality"),
                "page_break_before": False, "keep_together": True, "blocks": blocks,
            })
            sec_num += 1

        elif sid == "sleep_arch":
            blocks = [
                {
                    "type": "kv_table",
                    "rows": [
                        [tr("Time in Bed"), _f(m.get("tib_min"), 1, " min"), tr("Total Sleep Time (TST)"), _f(m.get("tst_min"), 1, " min")],
                        [tr("Sleep Efficiency"), _f(m.get("sleep_efficiency"), 1, "%"), tr("Sleep Latency"), _f(m.get("sleep_latency_min"), 1, " min")],
                        [tr("REM Latency"), _f(m.get("rem_latency_min"), 1, " min"), tr("WASO"), _f(m.get("waso_min"), 1, " min")],
                    ],
                    "col_fracs": (0.17, 0.33, 0.17, 0.33),
                },
                {
                    "type": "data_table",
                    "headers": [tr("Stage"), "N1", "N2", "N3", "REM"],
                    "rows": [
                        [tr("Time (min)")] + [_f(m.get(k + "_min"), 1) for k in ("n1", "n2", "n3", "rem")],
                        [tr("% of TST")] + [_f(m.get(k + "_pct"), 1, "%") for k in ("n1", "n2", "n3", "rem")],
                    ],
                    "col_fracs": (0.28, 0.18, 0.18, 0.18, 0.18),
                    "right_cols": (1, 2, 3, 4),
                },
            ]
            sections_out.append({
                "id": sid, "num": sec_num, "title": tr("Sleep Architecture"),
                "page_break_before": False, "keep_together": False, "blocks": blocks,
            })
            sec_num += 1

        elif sid == "resp_events":
            bd = _compute_resp_breakdown(result, is_psg=is_psg)
            c3_hdr = tr("REM (/h)") if is_psg else tr("Supine (/h)")
            c4_hdr = tr("NREM (/h)") if is_psg else tr("Non-Supine (/h)")
            rows = [
                [lbl, str(cnt), _f(tot, 1), _f(c3, 1), _f(c4, 1), _f(md, 1), _f(xd, 1)]
                for lbl, cnt, tot, c3, c4, md, xd in bd
            ]
            blocks = [{
                "type": "data_table",
                "headers": [tr("Event Type"), tr("Count"), tr("Index (/h)"), c3_hdr, c4_hdr, tr("Mean Dur (s)"), tr("Max Dur (s)")],
                "rows": rows,
                "col_fracs": (0.28, 0.10, 0.12, 0.12, 0.14, 0.12, 0.12),
                "right_cols": (1, 2, 3, 4, 5, 6),
            }]
            extra_resp = []
            if m.get("oahi") is not None or m.get("cahi") is not None:
                extra_resp.append([tr("Obstructive AHI"), _f(m.get("oahi"), 1, " /h"), tr("Central AHI"), _f(m.get("cahi"), 1, " /h")])
            if m.get("csr_min") is not None or m.get("phase_angle_mean") is not None:
                extra_resp.append([tr("Cheyne-Stokes (min)"), _f(m.get("csr_min"), 1, " min"), tr("Thoraco-Abd. Phase Angle (°)"), _f(m.get("phase_angle_mean"), 1)])
            if extra_resp:
                blocks.append({"type": "kv_table", "rows": extra_resp, "col_fracs": (0.17, 0.33, 0.17, 0.33)})

            bp = m.get("by_position") or {}
            if bp:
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
                blocks.append({
                    "type": "data_table",
                    "headers": [tr("Position"), tr("Duration (min)"), tr("Duration (%)"), tr("Events"), "AHI (/h)"],
                    "rows": pos_rows,
                    "col_fracs": (0.24, 0.20, 0.20, 0.16, 0.20),
                    "right_cols": (1, 2, 3, 4),
                })
                if m.get("positional_osa"):
                    blocks.append({"type": "note", "text": "• " + tr("Suggests positional OSA.")})
            sections_out.append({
                "id": sid, "num": sec_num, "title": tr("Respiratory Events"),
                "page_break_before": False, "keep_together": False, "blocks": blocks,
            })
            sec_num += 1

        elif sid == "oxygenation":
            blocks = []
            if not has_spo2:
                blocks.append({"type": "note", "text": tr("No valid SpO2 signal detected") + " — " + tr("check sensor connection.")})
            blocks.append({
                "type": "kv_table",
                "rows": [
                    ["ODI", _f(m.get("odi"), 1, " /h") if has_spo2 else "—", tr("Desat Count"), _f(m.get("odi_n"), 0) if has_spo2 else "—"],
                    [tr("Mean SpO2"), spo2_avg_txt, tr("Lowest SpO2"), spo2_min_txt],
                    [tr("Highest SpO2"), _f(m.get("spo2_max"), 0, "%") if has_spo2 else "—", tr("Hypoxic Burden"), _f(m.get("hypoxic_burden"), 1, " % min/h") if has_spo2 else "—"],
                ],
                "col_fracs": (0.17, 0.33, 0.17, 0.33),
            })
            bands = _compute_spo2_bands(result, has_spo2)
            blocks.append({
                "type": "data_table",
                "headers": [tr("SpO2 Band"), tr("Duration (min)"), tr("% Valid Time")],
                "rows": [[lbl, _f(mins, 1), _f(pct, 1, "%")] for lbl, mins, pct in bands],
                "col_fracs": (0.40, 0.30, 0.30),
                "right_cols": (1, 2),
            })
            sections_out.append({
                "id": sid, "num": sec_num, "title": tr("Oxygenation"),
                "page_break_before": False, "keep_together": True, "blocks": blocks,
            })
            sec_num += 1

        elif sid == "hr_snore":
            title = tr("Arousal / Limb Movement / Snore / Heart Rate") if is_psg else tr("Snore / Heart Rate")
            hr_lt50, hr_gt100 = _compute_hr_extras(result)
            rows = [
                [tr("Mean HR"), _f(m.get("hr_mean"), 0, " bpm"), tr("Min / Max"), f"{_f(m.get('hr_min'), 0)} / {_f(m.get('hr_max'), 0)} bpm"],
                [tr("HR <50 bpm"), _f(hr_lt50, 1, " min"), tr("HR >100 bpm"), _f(hr_gt100, 1, " min")],
                [tr("Snore Index"), _f(m.get("snore_index"), 1, " /h"), "SDNN / RMSSD", f"{_f(m.get('sdnn_ms'), 0)} / {_f(m.get('rmssd_ms'), 0)} ms"],
            ]
            if is_psg:
                rows.insert(0, [tr("Arousal Index"), _f(m.get("arousal_index"), 1, " /h"), tr("PLM Index"), _f(m.get("plmi"), 1, " /h")])
            sections_out.append({
                "id": sid, "num": sec_num, "title": title,
                "page_break_before": False, "keep_together": True,
                "blocks": [{"type": "kv_table", "rows": rows, "col_fracs": (0.17, 0.33, 0.17, 0.33)}],
            })
            sec_num += 1

        elif sid == "extended_psg":
            sections_out.append({
                "id": sid, "num": sec_num, "title": tr("Extended Analysis"),
                "page_break_before": False, "keep_together": True,
                "blocks": [{
                    "type": "kv_table",
                    "rows": [
                        [tr("Ventilatory Burden"), _f(m.get("ventilatory_burden"), 1), tr("Max CO2"), _f(m.get("co2_max"), 1, " mmHg")],
                        ["CO2>50 (min)", _f(m.get("co2_gt50_min"), 1), tr("Autonomic Arousal Index"), _f(m.get("autonomic_arousal_index"), 1)],
                        ["PTT (ms)", _f(m.get("ptt_mean_ms"), 0), "LF/HF", _f(m.get("lf_hf"), 2)],
                        [tr("Suspected AFib (min)"), _f(m.get("af_suspect_min"), 1), tr("Asystole Events"), _f(m.get("asystole_n"), 0)],
                        [tr("Bruxism Index"), _f(m.get("bruxism_index"), 1), tr("CAP Rate (%)"), _f(m.get("cap_rate_pct"), 1, "%")],
                    ],
                    "col_fracs": (0.17, 0.33, 0.17, 0.33),
                }],
            })
            sec_num += 1

        elif sid == "pap_titration":
            if m.get("pap_table"):
                blocks = [
                    {
                        "type": "data_table",
                        "headers": [tr("Pressure"), tr("Time (min)"), "AHI", "CAI", tr("Arousal Index"), tr("Mean SpO2"), tr("Lowest SpO2")],
                        "rows": [
                            [_f(r["pressure"]), _f(r["minutes"]), _f(r["ahi"]), _f(r["cai"]), _f(r["arousal_index"]),
                             _f(r.get("spo2_mean")), _f(r.get("spo2_min"), 0)]
                            for r in m["pap_table"]
                        ],
                        "col_fracs": (0.16, 0.14, 0.12, 0.12, 0.16, 0.15, 0.15),
                        "right_cols": (0, 1, 2, 3, 4, 5, 6),
                    },
                    {"type": "note", "text": tr("Optimal Pressure: {p}", p=m.get("pap_optimal") or tr("Not reached"))},
                ]
                sections_out.append({
                    "id": sid, "num": sec_num, "title": tr("PAP Titration"),
                    "page_break_before": False, "keep_together": False, "blocks": blocks,
                })
                sec_num += 1
            elif base == "titration":
                sections_out.append({
                    "id": sid, "num": sec_num, "title": tr("PAP Titration"),
                    "page_break_before": False, "keep_together": True,
                    "blocks": [{"type": "note", "text": tr("No PAP pressure channel found, or not yet analyzed")}],
                })
                sec_num += 1

        elif sid == "mslt_results":
            if m.get("mslt"):
                ms = m["mslt"]
                blocks = [
                    {
                        "type": "data_table",
                        "headers": [tr("Nap"), tr("Latency (min)"), tr("Slept"), tr("REM Latency"), "SOREMP"],
                        "rows": [
                            [str(i + 1), _f(n["latency_min"]), tr("Yes") if n["slept"] else tr("No"),
                             _f(n["rem_latency_min"]), tr("Yes") if n["soremp"] else "—"]
                            for i, n in enumerate(ms["naps"])
                        ],
                        "col_fracs": (0.14, 0.24, 0.18, 0.24, 0.20),
                        "right_cols": (1, 3),
                    },
                    {
                        "type": "note",
                        "text": tr("Mean sleep latency {lat} min, SOREMP {n} times",
                                   lat=_f(ms.get("mean_latency_min")), n=ms.get("n_soremp", 0)),
                    },
                ]
                sections_out.append({
                    "id": sid, "num": sec_num, "title": tr("{mode} Results", mode=ms.get("mode", "MSLT")),
                    "page_break_before": False, "keep_together": False, "blocks": blocks,
                })
                sec_num += 1
            elif base == "mslt":
                sections_out.append({
                    "id": sid, "num": sec_num, "title": tr("MSLT / MWT Results"),
                    "page_break_before": False, "keep_together": True,
                    "blocks": [{"type": "note", "text": tr("Please select MSLT/MWT under Analysis → Study Type and analyze first")}],
                })
                sec_num += 1

        elif sid == "split_night":
            if m.get("split_night"):
                sections_out.append({
                    "id": sid, "num": sec_num, "title": tr("Split-Night Comparison"),
                    "page_break_before": False, "keep_together": False,
                    "blocks": [{
                        "type": "data_table",
                        "headers": [tr("Segment"), "TST", tr("Sleep Efficiency"), "AHI", "CAI", "ODI", tr("Arousal Index")],
                        "rows": [
                            [k, _f(v.get("tst_min")), _f(v.get("sleep_efficiency")), _f(v.get("ahi")), _f(v.get("cai")),
                             _f(v.get("odi")), _f(v.get("arousal_index"))]
                            for k, v in m["split_night"].items()
                        ],
                        "col_fracs": (0.22, 0.13, 0.15, 0.12, 0.12, 0.12, 0.14),
                        "right_cols": (1, 2, 3, 4, 5, 6),
                    }],
                })
                sec_num += 1

        elif sid == "comments_sign":
            sections_out.append({
                "id": sid, "num": sec_num, "title": tr("Physician's Comments & Signature"),
                "page_break_before": False, "keep_together": True,
                "blocks": [{
                    "type": "comments_sign",
                    "comments": (comments or "").strip(),
                    "doctor": eff_doctor,
                    "reviewer": eff_reviewer,
                    "show_reviewer": bool(tpl["show_reviewer"]),
                    "report_date": eff_date,
                    "signature_path": tpl["signature_path"],
                }],
            })
            sec_num += 1

        elif sid == "overview_trends":
            if not trend_panels:
                continue
            fig = overview_figure(rec, result, template=base, panels=trend_panels)
            png_bytes = _fig_png(fig).getvalue()
            # 根据子图个数等比估算在 A4 里的高度
            panel_h_map = {"stage": 27.0, "events": 17.0, "spo2": 23.0, "hr": 20.0, "position": 16.0}
            fig_h_mm = min(130.0, max(38.0, sum(panel_h_map[p] for p in trend_panels) + 9.0))
            sections_out.append({
                "id": sid, "num": sec_num, "title": tr("Overnight Trends"),
                "page_break_before": bool(tpl["trend_page_break"]), "keep_together": False,
                "blocks": [{"type": "trend_image", "png_bytes": png_bytes, "height_mm": fig_h_mm}],
            })
            sec_num += 1

        elif sid == "event_list":
            max_rows = int(tpl["max_event_rows"])
            all_resp = [e for e in (result.events if result else []) if e.type in RESP_TYPES and not e.info.get("excluded")]
            resp = all_resp if max_rows <= 0 else all_resp[:max_rows]
            if not resp:
                continue
            if max_rows <= 0:
                title = tr("Respiratory Event List ({n})", n=len(resp))
            elif max_rows == 60:
                title = tr("Respiratory Event List (first 60)")
            else:
                title = tr("Respiratory Event List (first {n})", n=max_rows)
            rows = [
                [str(i), event_name(e.type), fmt_hms(e.start), _f(e.duration, 1), _f(e.info.get("reduction"), 0)]
                for i, e in enumerate(resp, 1)
            ]
            sections_out.append({
                "id": sid, "num": sec_num, "title": title,
                "page_break_before": False, "keep_together": False,
                "blocks": [{
                    "type": "data_table",
                    "headers": ["#", tr("Type"), tr("Start"), tr("Duration (s)"), tr("Reduction (%)")],
                    "rows": rows,
                    "col_fracs": (0.08, 0.36, 0.20, 0.18, 0.18),
                    "right_cols": (0, 3, 4),
                }],
            })
            sec_num += 1

    return {
        "meta": {
            "template_id": tpl["id"],
            "template_name": tpl["name"],
            "base": base,
            "clinic": eff_clinic,
            "department": eff_dept,
            "report_title": report_title,
            "report_date": eff_date,
            "doctor": eff_doctor,
            "reviewer": eff_reviewer,
            "show_reviewer": bool(tpl["show_reviewer"]),
            "patient_id": p_id,
            "patient_name": p_name,
            "id_tag": id_tag,
            "accent_color": accent,
            "logo_path": tpl["logo_path"],
            "signature_path": tpl["signature_path"],
            "footer_text": eff_footer,
        },
        "patient_rows": patient_rows,
        "kpi_cards": kpi_cards,
        "sections": sections_out,
        "template": tpl,
    }
