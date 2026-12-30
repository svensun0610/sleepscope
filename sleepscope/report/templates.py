"""报告模板配置、常用临床结论短语库、单份病例报告草稿与输出版本号解析。"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
from typing import Any

from ..i18n import get_language, tr

BUILTIN_TEMPLATE_IDS = ("psg", "respiratory", "mslt", "titration")

REPORT_TEMPLATES = {
    "psg": "PSG Full Report",
    "respiratory": "Respiratory / HSAT Report",
    "mslt": "MSLT / MWT Nap Report",
    "titration": "PAP Titration Report",
}

ACCENT_PRESETS: tuple[tuple[str, str], ...] = (
    ("Medical Navy", "#1B365D"),
    ("Clinical Forest", "#14532D"),
    ("Slate Gray", "#334155"),
    ("Deep Indigo", "#3730A3"),
)

ALL_SECTIONS: tuple[tuple[str, str], ...] = (
    ("signal_quality", "Signal Quality"),
    ("sleep_arch", "Sleep Architecture"),
    ("resp_events", "Respiratory Events"),
    ("oxygenation", "Oxygenation"),
    ("hr_snore", "Snore / Heart Rate"),
    ("extended_psg", "Extended Analysis"),
    ("pap_titration", "PAP Titration"),
    ("mslt_results", "MSLT / MWT Results"),
    ("split_night", "Split-Night Comparison"),
    ("comments_sign", "Physician's Comments & Signature"),
    ("overview_trends", "Overnight Trends"),
    ("event_list", "Respiratory Event List"),
)

ALL_SECTION_IDS: tuple[str, ...] = tuple(sid for sid, _ in ALL_SECTIONS)
SECTION_LABELS: dict[str, str] = dict(ALL_SECTIONS)

ALL_PATIENT_FIELDS: tuple[tuple[str, str], ...] = (
    ("hw_bmi", "Height / Weight / BMI"),
    ("neck", "Neck Circumference"),
    ("ess", "ESS Score"),
    ("stopbang", "STOP-Bang Score"),
    ("diagnosis", "Clinical Diagnosis"),
    ("referrer", "Referring Physician"),
    ("meds", "Medications"),
)
ALL_PATIENT_FIELD_IDS: tuple[str, ...] = tuple(fid for fid, _ in ALL_PATIENT_FIELDS)

ALL_TREND_PANELS: tuple[tuple[str, str], ...] = (
    ("stage", "Sleep Stage"),
    ("events", "Resp. Events"),
    ("spo2", "SpO2 (%)"),
    ("hr", "Heart Rate (bpm)"),
    ("position", "Position"),
)
ALL_TREND_PANEL_IDS: tuple[str, ...] = tuple(pid for pid, _ in ALL_TREND_PANELS)

RELIABILITY_MODES: tuple[str, ...] = ("always", "abnormal_only", "hidden")
REPORT_FORMATS: tuple[str, ...] = ("pdf", "docx", "both")

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")

_DEFAULT_ENABLED_SECTIONS: dict[str, tuple[str, ...]] = {
    "psg": (
        "sleep_arch",
        "resp_events",
        "oxygenation",
        "hr_snore",
        "signal_quality",
        "extended_psg",
        "pap_titration",
        "split_night",
        "mslt_results",
        "comments_sign",
        "overview_trends",
        "event_list",
    ),
    "respiratory": (
        "signal_quality",
        "resp_events",
        "oxygenation",
        "hr_snore",
        "comments_sign",
        "overview_trends",
        "event_list",
    ),
    "mslt": (
        "mslt_results",
        "sleep_arch",
        "signal_quality",
        "comments_sign",
        "overview_trends",
    ),
    "titration": (
        "pap_titration",
        "resp_events",
        "oxygenation",
        "hr_snore",
        "comments_sign",
        "overview_trends",
        "event_list",
    ),
}

_BUILTIN_TITLES: dict[str, str] = {
    "psg": "Sleep Study Report",
    "respiratory": "Respiratory / HSAT Report",
    "mslt": "MSLT / MWT Nap Report",
    "titration": "PAP Titration Report",
}


def _atomic_write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def _read_json(path: str) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _settings_path(settings_path: str | None = None) -> str:
    return settings_path or os.path.join(os.path.expanduser("~"), ".sleepscope", "settings.json")


def default_templates_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".sleepscope", "templates")


def default_phrases_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".sleepscope", "report_phrases.json")


def _sanitize_id(raw_id: str, fallback: str = "custom_tpl") -> str:
    cleaned = _SAFE_ID_RE.sub("_", str(raw_id or "").strip()).strip("_-")
    return cleaned or fallback


def builtin_template(tpl_id: str) -> dict[str, Any]:
    """返回内置模板的默认配置字典（全新副本）。"""
    tid = tpl_id if tpl_id in BUILTIN_TEMPLATE_IDS else "psg"
    enabled_order = _DEFAULT_ENABLED_SECTIONS[tid]
    sections: list[dict[str, Any]] = [{"id": sid, "enabled": True} for sid in enabled_order]
    for sid in ALL_SECTION_IDS:
        if sid not in enabled_order:
            sections.append({"id": sid, "enabled": False})
    return {
        "id": tid,
        "name": REPORT_TEMPLATES[tid],
        "base": tid,
        "builtin": True,
        "customized": False,
        "title": _BUILTIN_TITLES[tid],
        "clinic": "",
        "department": "",
        "logo_path": "",
        "accent_color": "#1B365D",
        "footer_text": "",
        "show_reviewer": True,
        "default_reviewer": "",
        "signature_path": "",
        "show_kpi_cards": True,
        "patient_fields": list(ALL_PATIENT_FIELD_IDS),
        "sections": sections,
        "reliability_mode": "always",
        "trend_page_break": True,
        "trend_panels": list(ALL_TREND_PANEL_IDS),
        "max_event_rows": 60,
    }


def normalize_template(raw: dict[str, Any] | None, fallback_id: str = "psg") -> dict[str, Any]:
    """校验并补全模板配置字典。"""
    src = raw if isinstance(raw, dict) else {}
    raw_id = _sanitize_id(str(src.get("id") or fallback_id), fallback=fallback_id)
    base = str(src.get("base") or raw_id)
    if base not in BUILTIN_TEMPLATE_IDS:
        base = fallback_id if fallback_id in BUILTIN_TEMPLATE_IDS else "psg"

    default_tpl = builtin_template(base)
    is_builtin = raw_id in BUILTIN_TEMPLATE_IDS

    accent = str(src.get("accent_color") or default_tpl["accent_color"]).strip()
    if not _HEX_COLOR_RE.match(accent):
        accent = "#1B365D"

    rel_mode = str(src.get("reliability_mode") or "always").strip()
    if rel_mode not in RELIABILITY_MODES:
        rel_mode = "always"

    # 患者字段
    if isinstance(src.get("patient_fields"), list):
        pfields = [str(f) for f in src["patient_fields"] if str(f) in ALL_PATIENT_FIELD_IDS]
        # 去重并保序
        seen_pf: set[str] = set()
        patient_fields = [f for f in pfields if not (f in seen_pf or seen_pf.add(f))]
    else:
        patient_fields = list(default_tpl["patient_fields"])

    # 趋势子图
    if isinstance(src.get("trend_panels"), list):
        panels_raw = [str(p) for p in src["trend_panels"] if str(p) in ALL_TREND_PANEL_IDS]
        seen_tp: set[str] = set()
        trend_panels = [p for p in panels_raw if not (p in seen_tp or seen_tp.add(p))]
    else:
        trend_panels = list(default_tpl["trend_panels"])

    # 章节列表：保留已有合法章节并补齐缺失章节为 enabled=False
    sections: list[dict[str, Any]] = []
    seen_sec: set[str] = set()
    raw_secs = src.get("sections")
    if isinstance(raw_secs, list) and raw_secs:
        for item in raw_secs:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or "")
            if sid in ALL_SECTION_IDS and sid not in seen_sec:
                seen_sec.add(sid)
                sections.append({"id": sid, "enabled": bool(item.get("enabled", True))})
        for sid in ALL_SECTION_IDS:
            if sid not in seen_sec:
                sections.append({"id": sid, "enabled": False})
    else:
        sections = copy.deepcopy(default_tpl["sections"])

    try:
        max_rows = int(src.get("max_event_rows", 60))
    except (TypeError, ValueError):
        max_rows = 60
    max_rows = max(0, min(500, max_rows))

    name = str(src.get("name") or "").strip() or REPORT_TEMPLATES.get(raw_id, raw_id)
    title = str(src.get("title") or "").strip() or _BUILTIN_TITLES[base]

    return {
        "id": raw_id,
        "name": name,
        "base": base,
        "builtin": is_builtin,
        "customized": bool(src.get("customized", False)) if is_builtin else False,
        "title": title,
        "clinic": str(src.get("clinic") or "").strip(),
        "department": str(src.get("department") or "").strip(),
        "logo_path": str(src.get("logo_path") or "").strip(),
        "accent_color": accent.upper(),
        "footer_text": str(src.get("footer_text") or "").strip(),
        "show_reviewer": bool(src.get("show_reviewer", True)),
        "default_reviewer": str(src.get("default_reviewer") or "").strip(),
        "signature_path": str(src.get("signature_path") or "").strip(),
        "show_kpi_cards": bool(src.get("show_kpi_cards", True)),
        "patient_fields": patient_fields,
        "sections": sections,
        "reliability_mode": rel_mode,
        "trend_page_break": bool(src.get("trend_page_break", True)),
        "trend_panels": trend_panels,
        "max_event_rows": max_rows,
    }


def _tpl_file_path(tpl_id: str, templates_dir: str | None = None) -> str:
    d = templates_dir or default_templates_dir()
    safe_id = _sanitize_id(tpl_id)
    return os.path.join(d, f"{safe_id}.json")


def list_templates(templates_dir: str | None = None) -> list[dict[str, Any]]:
    """列出全部可用模板：4 套内置模板（叠加本地覆盖）+ 自定义模板（按名称排序）。"""
    d = templates_dir or default_templates_dir()
    builtins: list[dict[str, Any]] = []
    for tid in BUILTIN_TEMPLATE_IDS:
        override = _read_json(_tpl_file_path(tid, d))
        if isinstance(override, dict):
            merged = dict(override)
            merged["id"] = tid
            merged["base"] = tid
            merged["builtin"] = True
            merged["customized"] = True
            builtins.append(normalize_template(merged, fallback_id=tid))
        else:
            builtins.append(builtin_template(tid))

    customs: list[dict[str, Any]] = []
    if os.path.isdir(d):
        try:
            for fn in os.listdir(d):
                if not fn.lower().endswith(".json"):
                    continue
                stem = os.path.splitext(fn)[0]
                if stem in BUILTIN_TEMPLATE_IDS:
                    continue
                raw = _read_json(os.path.join(d, fn))
                if not isinstance(raw, dict):
                    continue
                raw_copy = dict(raw)
                raw_copy["id"] = _sanitize_id(stem)
                raw_copy["builtin"] = False
                customs.append(normalize_template(raw_copy, fallback_id=str(raw.get("base") or "psg")))
        except OSError:
            pass
    customs.sort(key=lambda t: t["name"].lower())
    return builtins + customs


def get_template(tpl_id: str, templates_dir: str | None = None) -> dict[str, Any]:
    """根据 ID 获取模板配置；不存在时回退至 psg。"""
    tid = str(tpl_id or "psg").strip()
    for tpl in list_templates(templates_dir):
        if tpl["id"] == tid:
            return tpl
    return builtin_template("psg")


def save_template(tpl: dict[str, Any], templates_dir: str | None = None) -> dict[str, Any]:
    """校验并原子保存模板到 JSON 文件。"""
    norm = normalize_template(tpl)
    if norm["id"] in BUILTIN_TEMPLATE_IDS:
        norm["builtin"] = True
        norm["customized"] = True
    else:
        norm["builtin"] = False
        norm["customized"] = False
    path = _tpl_file_path(norm["id"], templates_dir)
    _atomic_write_json(path, norm)
    return norm


def delete_template(tpl_id: str, templates_dir: str | None = None) -> bool:
    """删除自定义模板文件，或清除内置模板的本地覆盖（恢复默认）。"""
    path = _tpl_file_path(tpl_id, templates_dir)
    if os.path.isfile(path):
        try:
            os.remove(path)
            return True
        except OSError:
            return False
    return False


def _generate_custom_id(name_or_src: str, existing_ids: set[str]) -> str:
    slug = _SAFE_ID_RE.sub("_", name_or_src.lower()).strip("_-")[:28]
    if not slug:
        slug = "tpl"
    base_id = slug if slug.startswith("custom_") else f"custom_{slug}"
    if base_id not in existing_ids and base_id not in BUILTIN_TEMPLATE_IDS:
        return base_id
    n = 2
    while f"{base_id}_{n}" in existing_ids or f"{base_id}_{n}" in BUILTIN_TEMPLATE_IDS:
        n += 1
    return f"{base_id}_{n}"


def duplicate_template(src_id: str, new_name: str, templates_dir: str | None = None) -> dict[str, Any]:
    """复制已有模板并创建新的自定义模板。"""
    src = get_template(src_id, templates_dir)
    existing = {t["id"] for t in list_templates(templates_dir)}
    clean_name = (new_name or "").strip() or f"{src['name']} (Copy)"
    new_id = _generate_custom_id(clean_name if clean_name.isascii() else src["id"], existing)
    new_tpl = copy.deepcopy(src)
    new_tpl["id"] = new_id
    new_tpl["name"] = clean_name
    new_tpl["builtin"] = False
    new_tpl["customized"] = False
    return save_template(new_tpl, templates_dir)


def export_template_file(tpl: dict[str, Any], dst_path: str) -> str:
    """将模板配置导出到指定 JSON 文件。"""
    norm = normalize_template(tpl)
    _atomic_write_json(dst_path, norm)
    return dst_path


def import_template_file(src_path: str, templates_dir: str | None = None) -> dict[str, Any]:
    """导入 JSON 模板文件；若 ID 冲突或撞上内置 ID，则自动分配新的 custom_ ID。"""
    with open(src_path, encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise ValueError(tr("Invalid template file format."))
    norm = normalize_template(raw, fallback_id=str(raw.get("base") or "psg"))
    existing = {t["id"] for t in list_templates(templates_dir)}
    if norm["id"] in BUILTIN_TEMPLATE_IDS or norm["id"] in existing:
        seed = norm["id"] if norm["id"] not in BUILTIN_TEMPLATE_IDS else norm["base"]
        norm["id"] = _generate_custom_id(seed, existing)
    norm["builtin"] = False
    norm["customized"] = False
    return save_template(norm, templates_dir)


# ------------------------------------------------------------------ 常用结论短语库
def default_comment_phrases(lang: str | None = None) -> list[dict[str, str]]:
    """返回内置默认常用临床结论短语。"""
    eff_lang = lang or get_language()
    if eff_lang == "zh":
        return [
            {
                "title": "正常参考结论",
                "text": "整夜监测未见明显阻塞性睡眠呼吸暂停表现，夜间血氧维持良好，建议保持规律作息。",
            },
            {
                "title": "轻度 OSA",
                "text": "符合轻度阻塞性睡眠呼吸暂停（OSA）表现。建议减重、侧卧位睡眠、避免饮酒及镇静药物，必要时结合临床症状随访评估。",
            },
            {
                "title": "中度 OSA",
                "text": "符合中度阻塞性睡眠呼吸暂停（OSA）表现。建议完善气道及合并症评估，可考虑无创正压通气（PAP）、口腔矫治器或体位治疗，并定期复查。",
            },
            {
                "title": "重度 OSA",
                "text": "符合重度阻塞性睡眠呼吸暂停（OSA）表现，伴夜间间歇性低氧。建议尽快行无创正压通气（CPAP/APAP）压力滴定及规范治疗，并关注心脑血管风险。",
            },
            {
                "title": "体位相关性 OSA",
                "text": "呼吸事件呈明显体位依赖性，仰卧位事件指数显著高于非仰卧位。建议加强侧卧位睡眠干预并结合体重管理。",
            },
            {
                "title": "夜间低氧提示",
                "text": "监测期间可见明显夜间血氧饱和度下降（最低 SpO2 偏低或 T90 延长），建议结合肺功能、心功能及临床症状综合评估。",
            },
            {
                "title": "信号质量欠佳复查建议",
                "text": "部分监测时段信号质量欠佳或有效重叠时长不足，结果仅供参考，必要时建议人工复核波形或重新监测。",
            },
        ]
    return [
        {
            "title": "Normal Study",
            "text": "No significant obstructive sleep apnea observed overnight. Oxygen saturation remained within the expected range. Maintain healthy sleep hygiene.",
        },
        {
            "title": "Mild OSA",
            "text": "Findings are consistent with mild obstructive sleep apnea (OSA). Conservative measures such as weight management, lateral sleeping position, and avoiding alcohol/sedatives are recommended.",
        },
        {
            "title": "Moderate OSA",
            "text": "Findings are consistent with moderate obstructive sleep apnea (OSA). Consider PAP therapy, oral appliance therapy, or positional therapy based on clinical symptoms and comorbidities.",
        },
        {
            "title": "Severe OSA",
            "text": "Findings are consistent with severe obstructive sleep apnea (OSA) with intermittent nocturnal hypoxemia. Prompt PAP titration/therapy and cardiovascular risk assessment are recommended.",
        },
        {
            "title": "Positional OSA",
            "text": "Respiratory events demonstrate marked positional predominance (supine index significantly higher than non-supine). Consider positional therapy alongside weight management.",
        },
        {
            "title": "Nocturnal Hypoxemia",
            "text": "Significant nocturnal oxygen desaturation was observed. Correlate clinically and evaluate cardiopulmonary contributors as indicated.",
        },
        {
            "title": "Limited Signal Quality",
            "text": "Portions of the recording show reduced signal quality or limited valid channel overlap. Interpret with caution; manual waveform review or repeat testing may be considered.",
        },
    ]


def load_comment_phrases(phrases_path: str | None = None) -> list[dict[str, str]]:
    """读取用户常用结论短语库；仅在文件不存在或内容损坏时回退至默认列表。"""
    p = phrases_path or default_phrases_path()
    if not os.path.isfile(p):
        return default_comment_phrases()
    raw = _read_json(p)
    if not isinstance(raw, list):
        return default_comment_phrases()
    out: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            text = str(item.get("text") or "").strip()
            if title or text:
                out.append({"title": title or text[:16], "text": text})
    return out


def save_comment_phrases(phrases: list[dict[str, str]], phrases_path: str | None = None) -> None:
    """原子保存常用结论短语库。"""
    p = phrases_path or default_phrases_path()
    cleaned: list[dict[str, str]] = []
    for item in phrases:
        if isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            text = str(item.get("text") or "").strip()
            if title or text:
                cleaned.append({"title": title or text[:16], "text": text})
    _atomic_write_json(p, cleaned)


# ------------------------------------------------------------------ 单份病例报告草稿
def report_draft_path(rec_path: str | None) -> str | None:
    """返回单份病例报告草稿 JSON 路径；目录不可写时返回 None。"""
    if not rec_path:
        return None
    abs_p = os.path.abspath(rec_path)
    parent = os.path.dirname(abs_p)
    if not parent or not os.path.isdir(parent) or not os.access(parent, os.W_OK):
        return None
    stem = os.path.splitext(os.path.basename(abs_p))[0]
    return os.path.join(parent, f"{stem}_report_draft.json")


def load_report_draft(rec_path: str | None) -> dict[str, Any]:
    """读取单份病例报告草稿，不存在或损坏时返回空字典。"""
    dp = report_draft_path(rec_path)
    if not dp or not os.path.isfile(dp):
        return {}
    raw = _read_json(dp)
    return dict(raw) if isinstance(raw, dict) else {}


def save_report_draft(rec_path: str | None, draft: dict[str, Any]) -> str | None:
    """原子保存单份病例报告草稿，返回保存路径。"""
    dp = report_draft_path(rec_path)
    if not dp:
        return None
    payload = dict(draft or {})
    payload["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    _atomic_write_json(dp, payload)
    return dp


# ------------------------------------------------------------------ 全局偏好与版本路径解析
def get_report_prefs(settings_path: str | None = None) -> dict[str, str]:
    """读取上次保存的报告全局偏好（保留其余配置项）。"""
    p = _settings_path(settings_path)
    raw = _read_json(p)
    if isinstance(raw, dict):
        fmt = str(raw.get("report_format", "pdf") or "pdf").lower()
        if fmt not in REPORT_FORMATS:
            fmt = "pdf"
        return {
            "clinic": str(raw.get("report_clinic", "") or ""),
            "department": str(raw.get("report_department", "") or ""),
            "doctor": str(raw.get("report_doctor", "") or ""),
            "reviewer": str(raw.get("report_reviewer", "") or ""),
            "report_format": fmt,
        }
    return {"clinic": "", "department": "", "doctor": "", "reviewer": "", "report_format": "pdf"}


def set_report_prefs(
    clinic: str,
    doctor: str,
    settings_path: str | None = None,
    *,
    department: str | None = None,
    reviewer: str | None = None,
    report_format: str | None = None,
) -> None:
    """保存报告机构名称、科室、判读/审核医生与输出格式偏好。"""
    p = _settings_path(settings_path)
    raw = _read_json(p)
    data = dict(raw) if isinstance(raw, dict) else {}
    data["report_clinic"] = (clinic or "").strip()
    data["report_doctor"] = (doctor or "").strip()
    if department is not None:
        data["report_department"] = department.strip()
    if reviewer is not None:
        data["report_reviewer"] = reviewer.strip()
    if report_format is not None and report_format in REPORT_FORMATS:
        data["report_format"] = report_format
    _atomic_write_json(p, data)


def _target_report_dir_and_stem(rec_path: str | None, fallback_dir: str | None = None) -> tuple[str, str]:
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
    return target_dir, stem


def resolve_report_paths(
    rec_path: str | None,
    output_format: str = "pdf",
    *,
    mode: str = "new",
    last_pdf: str = "",
    last_docx: str = "",
    fallback_dir: str | None = None,
) -> dict[str, str]:
    """解析 PDF / DOCX 输出路径（`both` 模式下共享同一个版本号）。"""
    fmt = output_format if output_format in REPORT_FORMATS else "pdf"
    target_dir, stem = _target_report_dir_and_stem(rec_path, fallback_dir=fallback_dir)
    pat = re.compile(rf"^{re.escape(stem)}_report_v(\d+)\.(pdf|docx)$", re.IGNORECASE)
    max_v = 0
    if os.path.isdir(target_dir):
        try:
            for name in os.listdir(target_dir):
                m_re = pat.match(name)
                if m_re:
                    max_v = max(max_v, int(m_re.group(1)))
        except OSError:
            pass

    target_dir_abs = os.path.abspath(target_dir)

    def _same_dir_existing(p: str) -> str:
        if not p:
            return ""
        ap = os.path.abspath(p)
        if os.path.dirname(ap) == target_dir_abs and os.path.isfile(ap):
            return ap
        return ""

    out: dict[str, str] = {}
    if mode == "overwrite":
        ver = max_v if max_v > 0 else 1
        lp = _same_dir_existing(last_pdf)
        ld = _same_dir_existing(last_docx)
        if fmt == "both":
            # 若已有同版本文件则优先复用上次版本号，保证 pdf/docx 保持同步
            for cand in (lp, ld):
                if cand:
                    m_re = pat.match(os.path.basename(cand))
                    if m_re:
                        ver = int(m_re.group(1))
                        break
            out["pdf"] = os.path.join(target_dir, f"{stem}_report_v{ver}.pdf")
            out["docx"] = os.path.join(target_dir, f"{stem}_report_v{ver}.docx")
        elif fmt == "pdf":
            out["pdf"] = lp or os.path.join(target_dir, f"{stem}_report_v{ver}.pdf")
        else:
            out["docx"] = ld or os.path.join(target_dir, f"{stem}_report_v{ver}.docx")
        return out

    next_v = max_v + 1
    if fmt in ("pdf", "both"):
        out["pdf"] = os.path.join(target_dir, f"{stem}_report_v{next_v}.pdf")
    if fmt in ("docx", "both"):
        out["docx"] = os.path.join(target_dir, f"{stem}_report_v{next_v}.docx")
    return out
