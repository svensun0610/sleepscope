"""统一打开 / 病例记录库模块单元测试。"""
from __future__ import annotations

import csv
import os
import struct
import zlib

import pytest

from sleepscope.io.sleepscreen_usb import save_study_meta
from sleepscope.io.study_library import (
    copy_study_entries,
    export_studies_csv,
    load_study_history,
    prune_missing_history,
    record_study_history,
    remove_history_paths,
    scan_data_directory,
)


def _seal_block(body508: bytes) -> bytes:
    return body508 + struct.pack("<I", zlib.crc32(body508) & 0xFFFFFFFF)


def _write_min_ssr(path, start_unix: int = 1798422947, time_valid: int = 1) -> None:
    hdr = struct.pack(
        "<4sHHIBBHII16sBB16sBBHHHHHHHBBHHHBB",
        b"SSR1", 1, 512, start_unix, time_valid, 1, 1, 0x00010000, 1,
        b"SNTEST\x00".ljust(16, b"\x00"),
        0, 0, b"\x00" * 16,
        1, 2, 240, 100, 25,
        52, 61, 4375, 75, 1, 10,
        0x2000, 0x0100, 0x2002, 18, 20,
    )
    path.write_bytes(_seal_block(hdr.ljust(508, b"\x00")))


def test_history_merge_remove_and_prune(tmp_path):
    db = str(tmp_path / "studies.json")
    f1 = tmp_path / "a.ssr"
    f2 = tmp_path / "b.edf"
    d_study = tmp_path / "P001_study"
    d_study.mkdir()
    f_in_dir = d_study / "rec.ssr"
    f1.write_bytes(b"1")
    f_in_dir.write_bytes(b"2")

    # demo 与空路径忽略
    record_study_history({"path": "demo", "ahi": 12.0}, db_file=db)
    record_study_history({"path": ""}, db_file=db)
    assert load_study_history(db) == []

    # 首次分析写入 AHI/ODI
    record_study_history({"path": str(f1), "id": "P001", "name": "Alice", "ahi": 18.5, "odi": 12.0, "spo2_min": 85.0}, db)
    # 再次打开但不传指标 -> 保留已有 AHI/ODI/最低SpO2
    record_study_history({"path": str(f1), "id": "P001", "name": "Alice"}, db)
    items = load_study_history(db)
    assert len(items) == 1
    assert items[0]["ahi"] == pytest.approx(18.5)
    assert items[0]["odi"] == pytest.approx(12.0)

    # 放入研究目录内的记录 + 一个已失效路径
    record_study_history({"path": str(f_in_dir), "id": "P001"}, db)
    record_study_history({"path": str(f2), "id": "P002"}, db)
    assert len(load_study_history(db)) == 3

    # 按研究目录移除会联动删除目录内的记录
    assert remove_history_paths([str(d_study)], db) == 1
    assert len(load_study_history(db)) == 2

    # 清理磁盘上不存在的路径
    assert prune_missing_history(db) == 1
    rem = load_study_history(db)
    assert len(rem) == 1 and rem[0]["path"] == os.path.abspath(str(f1))


def test_scan_data_directory_and_merge_status(tmp_path):
    dl = tmp_path / "downloads"
    dl.mkdir()

    # 1) 方案 B 研究文件夹（有报告 + 历史分析）
    s1_dir = dl / "P001_Alice_20261228_095547"
    s1_dir.mkdir()
    s1 = s1_dir / "20261228_095547.ssr"
    _write_min_ssr(s1, start_unix=1798422947)
    save_study_meta(str(s1), {"id": "P001", "name": "Alice", "sex": "女", "age": "36", "diagnosis": "OSA"})
    (s1_dir / "20261228_095547_report_v1.pdf").write_bytes(b"%PDF-1.4")

    # 2) 另一研究文件夹（仅有判读，未出报告）
    s2_dir = dl / "P002_Bob_20261229_095547"
    s2_dir.mkdir()
    s2 = s2_dir / "20261229_095547.ssr"
    _write_min_ssr(s2, start_unix=1798509347)
    save_study_meta(str(s2), {"id": "P002", "name": "Bob", "start_time_override": "2026-12-29 22:00:00"})
    (s2_dir / "20261229_095547.sscore.json").write_text("{}", encoding="utf-8")

    # 3) 根目录散放 EDF 与应忽略的 reports 目录
    edf = dl / "loose.edf"
    edf.write_bytes(b"0" * 512)
    os.utime(edf, (1798400000, 1798400000))
    (dl / "reports").mkdir()

    hist = [{"path": str(s1), "ahi": 22.4, "odi": 19.0, "spo2_min": 82.0}]
    rows = scan_data_directory(str(dl), hist)
    assert len(rows) == 3

    by_id = {r["display_name"]: r for r in rows}
    r1 = by_id["P001_Alice_20261228_095547"]
    assert r1["is_folder"] is True and r1["manage_path"] == str(s1_dir)
    assert r1["status"] == "Reported" and r1["ahi"] == pytest.approx(22.4)
    assert r1["diagnosis"] == "OSA"

    r2 = by_id["P002_Bob_20261229_095547"]
    assert r2["status"] == "Analyzed"
    assert r2["date"] == "2026-12-29 22:00:00"
    assert rows[0]["display_name"] == "P002_Bob_20261229_095547"  # 默认按录制时间倒序

    r3 = by_id["loose.edf"]
    assert r3["is_folder"] is False and r3["format"] == "EDF" and r3["status"] == "Not Analyzed"


def test_copy_study_entries_and_export_csv(tmp_path):
    src_dir = tmp_path / "downloads" / "P001_study"
    src_dir.mkdir(parents=True)
    ssr = src_dir / "a.ssr"
    ssr.write_bytes(b"DATA")
    (src_dir / "patient.json").write_text("{}", encoding="utf-8")
    loose = tmp_path / "downloads" / "loose.edf"
    loose.write_bytes(b"EDF")

    dst = tmp_path / "backup"
    entries = [
        {"manage_path": str(src_dir), "open_path": str(ssr)},
        {"manage_path": str(loose), "open_path": str(loose)},
    ]
    copied, errs = copy_study_entries(entries, str(dst))
    assert copied == 2 and not errs
    assert (dst / "P001_study" / "patient.json").is_file()
    assert (dst / "loose.edf").is_file()

    # 第二次拷贝同名自动追加 _1
    copied2, errs2 = copy_study_entries(entries, str(dst))
    assert copied2 == 2 and not errs2
    assert (dst / "P001_study_1").is_dir()
    assert (dst / "loose_1.edf").is_file()

    # 阻止拷贝到自身子目录
    copied3, errs3 = copy_study_entries([{"manage_path": str(src_dir)}], str(src_dir / "sub"))
    assert copied3 == 0 and len(errs3) == 1

    # 导出 UTF-8 BOM CSV
    csv_path = tmp_path / "summary.csv"
    rows = [{
        "id": "P001", "name": "张三", "sex": "男", "age": "45", "date": "2026-12-28 22:00:00",
        "format": "SSR", "size_bytes": 2 * 1024 * 1024, "status": "Reported",
        "ahi": 15.2, "odi": 11.0, "spo2_min": 86.0, "diagnosis": "OSA", "open_path": str(ssr),
    }]
    n = export_studies_csv(str(csv_path), rows)
    assert n == 1
    raw = csv_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        parsed = list(csv.reader(f))
    assert parsed[0][0] == "Medical Record ID"
    assert parsed[1][0] == "P001" and parsed[1][1] == "张三" and parsed[1][8] == "15.2"


def test_database_dialog_tabs_filter_and_sort(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets

    import sleepscope.gui.tools_windows as tw
    import sleepscope.io.sleepscreen_usb as usb

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dl = tmp_path / "downloads"
    dl.mkdir()
    d1 = dl / "P001_Alice_old"
    d1.mkdir()
    s1 = d1 / "old.ssr"
    _write_min_ssr(s1, start_unix=1798422947)
    save_study_meta(str(s1), {"id": "P001", "name": "Alice"})

    d2 = dl / "P002_Bob_new"
    d2.mkdir()
    s2 = d2 / "new.ssr"
    _write_min_ssr(s2, start_unix=1798509347)
    save_study_meta(str(s2), {"id": "P002", "name": "Bob"})

    db = str(tmp_path / "studies.json")
    record_study_history({"path": str(s1), "id": "P001", "name": "Alice", "ahi": 8.0, "odi": 5.0, "spo2_min": 90.0}, db)
    record_study_history({"path": str(s2), "id": "P002", "name": "Bob", "ahi": 32.0, "odi": 25.0, "spo2_min": 79.0}, db)

    monkeypatch.setattr(tw, "DB_FILE", db)
    monkeypatch.setattr(usb, "get_download_dir", lambda: str(dl))

    dlg = tw.DatabaseDialog(active_path=str(s1), on_browse_file=lambda: None, on_open_external=lambda: None)
    assert dlg.tabs.count() == 2
    assert dlg.cur_table.rowCount() == 2
    assert dlg.hist_table.rowCount() == 2

    # 数值筛选 ahi>20
    dlg.q.setText("ahi>20")
    assert dlg.cur_table.rowCount() == 1
    assert dlg.cur_table.item(0, 1).text() == "P002"
    dlg.q.setText("")

    # 按 AHI 升序排序（真实数值比较：8.0 < 32.0）
    from PySide6 import QtCore
    dlg.cur_table.sortItems(6, QtCore.Qt.AscendingOrder)
    assert dlg.cur_table.item(0, 1).text() == "P001"
    assert dlg.cur_table.item(1, 1).text() == "P002"

    # 尝试删除正在打开的 s1 应被拦截弹窗提示（不删除文件）
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **kw: None)
    for r in range(dlg.cur_table.rowCount()):
        if dlg.cur_table.item(r, 1).text() == "P001":
            dlg.cur_table.item(r, 0).setCheckState(QtCore.Qt.Checked)
    dlg._trash_selected()
    assert s1.is_file()
    dlg.close()
