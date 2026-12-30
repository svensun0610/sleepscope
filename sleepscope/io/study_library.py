"""统一数据打开/病例记录库后端：目录扫描、历史记录、整夹拷贝、回收站前校验与 CSV 汇总导出。"""
from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import os
import shutil
from typing import Optional

from .compumedics import is_compumedics_dir
from .nox import is_nox_dir
from .philips import is_philips_dir
from .sleepscreen_usb import load_study_meta, parse_start_time_override
from .ssr import quick_ssr_summary

_log = logging.getLogger(__name__)

DB_FILE = os.path.join(os.path.expanduser("~"), ".sleepscope", "studies.json")
_SKIP_DIR_NAMES = {"reports", "__pycache__"}
_SINGLE_FILE_EXTS = (".ssr", ".edf", ".rml")


def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _dir_size_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                continue
    return total


def _safe_float(val) -> Optional[float]:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        fv = float(val)
    except (TypeError, ValueError):
        return None
    if fv != fv:  # NaN
        return None
    return fv


def load_study_history(db_file: str = DB_FILE) -> list[dict]:
    """读取历史打开/分析记录列表。"""
    if not db_file or not os.path.isfile(db_file):
        return []
    try:
        with open(db_file, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, list):
            return []
        return [it for it in raw if isinstance(it, dict)]
    except (OSError, ValueError) as ex:
        _log.warning("Failed to load study history from %s: %s", db_file, ex)
        return []


def save_study_history(items: list[dict], db_file: str = DB_FILE) -> None:
    """原子保存历史记录 JSON（`.tmp` + `flush` + `fsync` + `os.replace`）。"""
    out_path = os.path.abspath(db_file)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp_path = out_path + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, out_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def record_study_history(entry: dict, db_file: str = DB_FILE) -> None:
    """记录或更新一条打开/分析过的记录（忽略 `demo` 与空路径）。

    若已存在同一路径且本次未传入 `ahi`/`odi`/`spo2_min`，保留原有分析指标，避免重新打开时清空。
    """
    raw_path = str((entry or {}).get("path", "") or "").strip()
    if not raw_path or raw_path == "demo":
        return
    abs_path = os.path.abspath(raw_path)
    key = _norm_path(abs_path)
    items = load_study_history(db_file)

    prev: dict = {}
    kept: list[dict] = []
    for it in items:
        it_p = str(it.get("path", "") or "").strip()
        if it_p and _norm_path(it_p) == key:
            prev = it
            continue
        kept.append(it)

    merged = dict(prev)
    merged["path"] = abs_path
    merged["opened_at"] = dt.datetime.now().isoformat(timespec="seconds")

    for k in ("date", "name", "id", "sex", "age", "diagnosis", "format"):
        val = entry.get(k)
        if val is not None and str(val).strip() != "":
            merged[k] = val
    for mk in ("ahi", "odi", "spo2_min"):
        if mk in entry and entry.get(mk) is not None:
            fv = _safe_float(entry.get(mk))
            if fv is not None:
                merged[mk] = fv

    save_study_history([merged] + kept, db_file=db_file)


def remove_history_paths(paths: list[str], db_file: str = DB_FILE) -> int:
    """移除匹配路径（或位于被删文件夹内）的历史条目，返回删除数量。"""
    if not paths:
        return 0
    norm_targets = [_norm_path(p) for p in paths if p]
    if not norm_targets:
        return 0
    items = load_study_history(db_file)
    kept: list[dict] = []
    removed = 0
    for it in items:
        p = str(it.get("path", "") or "").strip()
        if not p or p == "demo":
            kept.append(it)
            continue
        np_item = _norm_path(p)
        hit = False
        for nt in norm_targets:
            if np_item == nt or np_item.startswith(nt + os.sep):
                hit = True
                break
        if hit:
            removed += 1
        else:
            kept.append(it)
    if removed:
        save_study_history(kept, db_file=db_file)
    return removed


def prune_missing_history(db_file: str = DB_FILE) -> int:
    """清理磁盘上已不存在的历史记录条目，返回删除数量。"""
    items = load_study_history(db_file)
    kept: list[dict] = []
    removed = 0
    for it in items:
        p = str(it.get("path", "") or "").strip()
        if p and os.path.exists(p):
            kept.append(it)
        else:
            removed += 1
    if removed:
        save_study_history(kept, db_file=db_file)
    return removed


def _merge_history_index(history_items: Optional[list[dict]]) -> dict[str, dict]:
    idx: dict[str, dict] = {}
    for it in history_items or []:
        p = str(it.get("path", "") or "").strip()
        if p and p != "demo":
            idx[_norm_path(p)] = it
    return idx


def _build_ssr_entry(
    ssr_path: str,
    manage_path: str,
    is_folder: bool,
    hist_map: dict[str, dict],
) -> dict:
    meta = load_study_meta(ssr_path) or {}
    pat = meta.get("patient") if isinstance(meta.get("patient"), dict) else {}
    src = meta.get("source") if isinstance(meta.get("source"), dict) else {}
    summary = quick_ssr_summary(ssr_path)
    hist = hist_map.get(_norm_path(ssr_path), {})

    ov_dt = parse_start_time_override(str(pat.get("start_time_override", "") or ""))
    start_unix = int(summary["start_unix"]) if summary.get("time_valid") and summary.get("start_unix") else 0
    if not start_unix:
        start_unix = int(src.get("start_unix", 0) or 0)
    try:
        mtime = os.path.getmtime(ssr_path)
    except OSError:
        mtime = 0.0

    if ov_dt is not None:
        sort_ts = ov_dt.timestamp()
        date_str = ov_dt.strftime("%Y-%m-%d %H:%M:%S")
    elif start_unix > 0:
        sort_ts = float(start_unix)
        date_str = dt.datetime.fromtimestamp(start_unix).strftime("%Y-%m-%d %H:%M:%S")
    else:
        sort_ts = mtime
        date_str = dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S") if mtime > 0 else ""

    has_report = False
    has_scoring = False
    if is_folder and os.path.isdir(manage_path):
        try:
            for fn in os.listdir(manage_path):
                low = fn.lower()
                if "_report_v" in low and low.endswith((".pdf", ".docx")):
                    has_report = True
                elif low.endswith(".sscore.json"):
                    has_scoring = True
        except OSError:
            pass
        size_bytes = _dir_size_bytes(manage_path)
    else:
        parent = os.path.dirname(ssr_path)
        stem = os.path.splitext(os.path.basename(ssr_path))[0].lower()
        if os.path.isdir(parent):
            try:
                for fn in os.listdir(parent):
                    low = fn.lower()
                    if low.startswith(stem + "_report_v") and low.endswith((".pdf", ".docx")):
                        has_report = True
                    elif low == stem + ".sscore.json":
                        has_scoring = True
            except OSError:
                pass
        try:
            size_bytes = os.path.getsize(ssr_path)
        except OSError:
            size_bytes = 0

    ahi = _safe_float(hist.get("ahi"))
    odi = _safe_float(hist.get("odi"))
    spo2_min = _safe_float(hist.get("spo2_min"))
    if has_report:
        status = "Reported"
    elif ahi is not None or has_scoring:
        status = "Analyzed"
    else:
        status = "Not Analyzed"

    display_name = os.path.basename(manage_path) if is_folder else os.path.basename(ssr_path)
    return {
        "open_path": ssr_path,
        "manage_path": manage_path,
        "is_folder": is_folder,
        "display_name": display_name,
        "format": "SSR",
        "id": str(pat.get("id", "") or hist.get("id", "") or "").strip(),
        "name": str(pat.get("name", "") or hist.get("name", "") or "").strip(),
        "sex": str(pat.get("sex", "") or hist.get("sex", "") or "").strip(),
        "age": str(pat.get("age", "") or hist.get("age", "") or "").strip(),
        "diagnosis": str(pat.get("diagnosis", "") or hist.get("diagnosis", "") or "").strip(),
        "date": date_str,
        "sort_ts": float(sort_ts),
        "size_bytes": int(size_bytes),
        "status": status,
        "has_report": has_report,
        "has_scoring": has_scoring,
        "ahi": ahi,
        "odi": odi,
        "spo2_min": spo2_min,
    }


def _build_generic_entry(
    open_path: str,
    manage_path: str,
    is_folder: bool,
    fmt: str,
    hist_map: dict[str, dict],
) -> dict:
    hist = hist_map.get(_norm_path(open_path), {})
    try:
        mtime = os.path.getmtime(open_path)
    except OSError:
        mtime = 0.0
    size_bytes = _dir_size_bytes(manage_path) if is_folder else (
        os.path.getsize(open_path) if os.path.isfile(open_path) else 0
    )
    date_str = str(hist.get("date", "") or "").strip()
    if not date_str and mtime > 0:
        date_str = dt.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S")
    ahi = _safe_float(hist.get("ahi"))
    odi = _safe_float(hist.get("odi"))
    spo2_min = _safe_float(hist.get("spo2_min"))
    has_report = False
    if is_folder and os.path.isdir(manage_path):
        try:
            has_report = any(
                fn.lower().endswith((".pdf", ".docx")) and "_report_v" in fn.lower()
                for fn in os.listdir(manage_path)
            )
        except OSError:
            pass
    else:
        parent = os.path.dirname(open_path)
        stem = os.path.splitext(os.path.basename(open_path))[0].lower()
        if os.path.isdir(parent):
            try:
                has_report = any(
                    fn.lower().startswith(stem + "_report_v") and fn.lower().endswith((".pdf", ".docx"))
                    for fn in os.listdir(parent)
                )
            except OSError:
                pass
    if has_report:
        status = "Reported"
    elif ahi is not None:
        status = "Analyzed"
    else:
        status = "Not Analyzed"
    return {
        "open_path": open_path,
        "manage_path": manage_path,
        "is_folder": is_folder,
        "display_name": os.path.basename(manage_path),
        "format": fmt,
        "id": str(hist.get("id", "") or "").strip(),
        "name": str(hist.get("name", "") or "").strip(),
        "sex": str(hist.get("sex", "") or "").strip(),
        "age": str(hist.get("age", "") or "").strip(),
        "diagnosis": str(hist.get("diagnosis", "") or "").strip(),
        "date": date_str,
        "sort_ts": float(mtime),
        "size_bytes": int(size_bytes),
        "status": status,
        "has_report": has_report,
        "has_scoring": False,
        "ahi": ahi,
        "odi": odi,
        "spo2_min": spo2_min,
    }


def scan_data_directory(root_dir: str, history_items: Optional[list[dict]] = None) -> list[dict]:
    """扫描当前数据目录，返回规范化病例条目列表（默认按录制/修改时间倒序）。"""
    if not root_dir or not os.path.isdir(root_dir):
        return []
    hist_map = _merge_history_index(history_items)
    rows: list[dict] = []

    try:
        entries = sorted(os.scandir(root_dir), key=lambda e: e.name)
    except OSError as ex:
        _log.warning("Failed to scan data directory %s: %s", root_dir, ex)
        return []

    for ent in entries:
        name = ent.name
        if name.startswith(".") or name.startswith("._"):
            continue
        try:
            if ent.is_dir():
                if name.lower() in _SKIP_DIR_NAMES:
                    continue
                sub_dir = ent.path
                ssrs = sorted(
                    os.path.join(sub_dir, fn)
                    for fn in os.listdir(sub_dir)
                    if fn.lower().endswith(".ssr")
                    and not fn.startswith("._")
                    and os.path.isfile(os.path.join(sub_dir, fn))
                )
                if ssrs:
                    if len(ssrs) == 1:
                        rows.append(_build_ssr_entry(ssrs[0], sub_dir, True, hist_map))
                    else:
                        for sp in ssrs:
                            rows.append(_build_ssr_entry(sp, sp, False, hist_map))
                elif is_philips_dir(sub_dir):
                    rows.append(_build_generic_entry(sub_dir, sub_dir, True, "Philips", hist_map))
                elif is_compumedics_dir(sub_dir):
                    rows.append(_build_generic_entry(sub_dir, sub_dir, True, "Compumedics", hist_map))
                elif is_nox_dir(sub_dir):
                    rows.append(_build_generic_entry(sub_dir, sub_dir, True, "Nox", hist_map))
            elif ent.is_file():
                low = name.lower()
                if not low.endswith(_SINGLE_FILE_EXTS) or "hypnogram" in low:
                    continue
                if low.endswith(".ssr"):
                    rows.append(_build_ssr_entry(ent.path, ent.path, False, hist_map))
                elif low.endswith(".rml"):
                    rows.append(_build_generic_entry(ent.path, ent.path, False, "Philips", hist_map))
                else:
                    rows.append(_build_generic_entry(ent.path, ent.path, False, "EDF", hist_map))
        except OSError as ex:
            _log.debug("Skipping entry %s during scan: %s", ent.path, ex)
            continue

    rows.sort(key=lambda r: (r["sort_ts"], r["display_name"]), reverse=True)
    return rows


def copy_study_entries(entries: list[dict], dst_dir: str) -> tuple[int, list[str]]:
    """批量拷贝病例条目（研究文件夹整夹拷贝，单文件直接复制）。目标同名时自动追加 `_1` 后缀。"""
    if not dst_dir:
        return 0, ["Destination folder is empty"]
    dst_abs = os.path.abspath(dst_dir)
    os.makedirs(dst_abs, exist_ok=True)
    copied = 0
    errors: list[str] = []

    for ent in entries:
        src = str(ent.get("manage_path") or ent.get("open_path") or "")
        if not src or not os.path.exists(src):
            errors.append(f"{src}: not found")
            continue
        src_abs = os.path.abspath(src)
        is_dir = os.path.isdir(src_abs)
        if is_dir and (dst_abs == src_abs or dst_abs.startswith(src_abs + os.sep)):
            errors.append(f"{os.path.basename(src_abs)}: cannot copy a folder into itself")
            continue

        base = os.path.basename(src_abs)
        target = os.path.join(dst_abs, base)
        if os.path.exists(target):
            stem, ext = ("", "") if is_dir else os.path.splitext(base)
            name_stem = base if is_dir else stem
            idx = 1
            while True:
                cand = os.path.join(dst_abs, f"{name_stem}_{idx}{ext}")
                if not os.path.exists(cand):
                    target = cand
                    break
                idx += 1

        try:
            if is_dir:
                shutil.copytree(src_abs, target)
            else:
                shutil.copy2(src_abs, target)
            copied += 1
        except OSError as ex:
            errors.append(f"{base}: {ex}")
    return copied, errors


def export_studies_csv(out_path: str, rows: list[dict]) -> int:
    """以 UTF-8 BOM 格式导出病例汇总 CSV（Windows Excel 直接打开中文不乱码）。"""
    abs_out = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(abs_out), exist_ok=True)
    tmp_path = abs_out + ".tmp"
    headers = [
        "Medical Record ID", "Name", "Sex", "Age", "Recording Date",
        "Format", "Size (MB)", "Status", "AHI", "ODI", "Lowest SpO2",
        "Diagnosis", "Path",
    ]

    def _fmt_num(v, nd=1) -> str:
        fv = _safe_float(v)
        return "" if fv is None else f"{fv:.{nd}f}"

    try:
        with open(tmp_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            for r in rows:
                sz_b = r.get("size_bytes")
                sz_mb = f"{float(sz_b) / (1024 * 1024):.2f}" if isinstance(sz_b, (int, float)) else ""
                writer.writerow([
                    r.get("id", ""),
                    r.get("name", ""),
                    r.get("sex", ""),
                    r.get("age", ""),
                    r.get("date", ""),
                    r.get("format", ""),
                    sz_mb,
                    r.get("status", ""),
                    _fmt_num(r.get("ahi")),
                    _fmt_num(r.get("odi")),
                    _fmt_num(r.get("spo2_min")),
                    r.get("diagnosis", ""),
                    r.get("open_path") or r.get("path") or "",
                ])
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, abs_out)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
    return len(rows)
