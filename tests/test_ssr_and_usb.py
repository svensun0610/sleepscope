"""SleepScreen V1 `.ssr` v1 解析器、滤波边界及 USB CDC 协议单元测试。"""
from __future__ import annotations

import os
import struct
import zlib

import numpy as np
import pytest

from sleepscope.channels import auto_map
from sleepscope.dsp.filters import bandpass, display_filter
from sleepscope.io.edf import write_edf
from sleepscope.io.sleepscreen_usb import (
    CMD_GET_STATUS,
    SYNC0,
    SYNC1,
    build_frame,
    crc16_ccitt,
    parse_response_frame,
)
from sleepscope.io.ssr import (
    CH_EVENT,
    CH_FLOW,
    CH_IMU,
    CH_MIC_ENV,
    CH_OXI_PLETH,
    CH_OXI_VAL,
    CH_RIP_ABD,
    CH_RIP_CHEST,
    CH_SYS,
    OXI_FLAG_ARTIFACT,
    OXI_FLAG_FINGER_OUT,
    OXI_FLAG_VALID,
    SSR_BLK_MAGIC,
    is_ssr_file,
    parse_ssr_header,
    quick_ssr_summary,
    read_ssr,
)

REAL_SSR_PATH = os.environ.get("SLEEPSCREEN_TEST_SSR", "")
REAL_SSR_MULTI_PATH = os.environ.get("SLEEPSCREEN_TEST_SSR_MULTI", "")


def _seal_block(body508: bytes) -> bytes:
    assert len(body508) == 508
    return body508 + struct.pack("<I", zlib.crc32(body508) & 0xFFFFFFFF)


def _make_header(
    *,
    start_unix=1798292000,
    time_valid=1,
    enc_algo=0,
    flow_sensor=1,
    oxi_proto=2,
    flow_scale=240,
    flow_fs=100,
    rip_fs=25,
    imu_fs=52,
    pleth_fs=75,
    pleth_width=1,
    mic_fs=10,
    clkdiv=0x2002,
    id0=18,
    id1=20,
) -> bytes:
    hdr = struct.pack(
        "<4sHHIBBHII16sBB16sBBHHHHHHHBBHHHBB",
        b"SSR1", 1, 512, start_unix, time_valid, 1, 1, 0x00010000, 7,
        b"TESTSN0001\x00".ljust(16, b"\x00"),
        enc_algo, 0, b"\x00" * 16,
        flow_sensor, oxi_proto, flow_scale, flow_fs, rip_fs,
        imu_fs, 61, 4375, pleth_fs, pleth_width, mic_fs,
        0x2000, 0x0100, clkdiv, id0, id1,
    )
    return _seal_block(hdr.ljust(508, b"\x00"))


def _make_data_block(seq: int, t0_ms: int, records: list[tuple[int, int, int, bytes]]) -> bytes:
    payload = bytearray()
    for ch, count, t_rel, raw in records:
        payload += struct.pack("<BBH", ch, count, t_rel) + raw
    hdr = struct.pack("<HIIH", SSR_BLK_MAGIC, seq, t0_ms, len(payload))
    return _seal_block((hdr + bytes(payload)).ljust(508, b"\x00"))


def _make_footer(total_blocks: int, duration_ms: int, end_unix: int, dropped: int = 0, werr: int = 0) -> bytes:
    body = struct.pack("<4sIIIII", b"SSRE", total_blocks, duration_ms, end_unix, dropped, werr)
    return _seal_block(body.ljust(508, b"\x00"))


def _write_synthetic_ssr(path, *, pleth_width=1, include_footer=True, corrupt_second=False, time_valid=1, enc_algo=0):
    hdr = _make_header(
        time_valid=time_valid,
        enc_algo=enc_algo,
        pleth_width=pleth_width,
        oxi_proto=3 if pleth_width == 2 else 2,
    )
    recs0 = [
        (CH_FLOW, 4, 0, struct.pack("<4h", 240, 480, -240, 0)),
        (CH_RIP_CHEST, 2, 0, struct.pack("<2I", 0x02000000, 0xE2000000)),  # 第 2 点带错误位 -> NaN
        (CH_RIP_ABD, 2, 0, struct.pack("<2I", 0x03000000, 0x03001000)),
        (CH_IMU, 2, 0, struct.pack("<12h", 1000, -500, 16384, 100, -200, 300, 1000, -500, 16384, 100, -200, 300)),
        (CH_OXI_VAL, 1, 0, struct.pack("<BHBBB", 98, 72, 255, OXI_FLAG_VALID, 2)),
        (CH_MIC_ENV, 2, 0, struct.pack("<4h", -450, -300, -400, -250)),
        (CH_SYS, 1, 0, struct.pack("<HBBhhI", 4120, 92, 1, 265, 250, 3)),
        (CH_EVENT, 1, 500, struct.pack("<B3xI", 1, 42)),
    ]
    pleth_raw = struct.pack("<4H", 1000, 2000, 3000, 4000) if pleth_width == 2 else struct.pack("<4B", 10, 20, 30, 40)
    recs0.append((CH_OXI_PLETH, 4, 0, pleth_raw))

    recs1 = [
        (CH_OXI_VAL, 1, 0, struct.pack("<BHBBB", 255, 65535, 255, OXI_FLAG_VALID | OXI_FLAG_FINGER_OUT | OXI_FLAG_ARTIFACT, 2)),
        (CH_OXI_VAL, 1, 1000, struct.pack("<BHBBB", 97, 70, 255, OXI_FLAG_VALID, 2)),
    ]

    blk0 = _make_data_block(0, 1000, recs0)
    blk1 = _make_data_block(1, 2000, recs1)
    if corrupt_second:
        b = bytearray(blk1)
        b[20] ^= 0xFF
        blk1 = bytes(b)

    data = hdr + blk0 + blk1
    if include_footer:
        data += _make_footer(3, 3000, 1798292003, dropped=3, werr=0)
    with open(path, "wb") as f:
        f.write(data)


def test_synthetic_all_channels_and_scaling(tmp_path):
    p = tmp_path / "synth.ssr"
    _write_synthetic_ssr(p, pleth_width=1)
    assert is_ssr_file(str(p))

    rec = read_ssr(str(p))
    assert rec.start_time is not None
    assert rec.ssr_meta["has_footer"] is True
    assert rec.ssr_meta["corrupt_blocks"] == 0
    assert rec.ssr_meta["footer"]["dropped_samples"] == 3

    expected_names = {
        "Nasal Pressure", "Thorax RIP", "Abdomen RIP",
        "Accel X", "Accel Y", "Accel Z",
        "Gyro X", "Gyro Y", "Gyro Z",
        "SpO2", "Pulse", "Pleth", "Snore dB", "Position", "Mic Peak dB",
    }
    assert expected_names.issubset(rec.signals.keys())
    # 占位体位通道：1 Hz，Accel Z≈+1g -> 0.0 (仰卧)
    assert rec.signals["Position"].fs == pytest.approx(1.0)
    assert rec.signals["Position"].data[0] == pytest.approx(0.0)
    assert set(rec.ssr_meta["default_hidden_channels"]) == {
        "Accel X", "Accel Y", "Accel Z", "Gyro X", "Gyro Y", "Gyro Z",
    }

    # FLOW: raw=240 / scale=240 -> 1.0 Pa
    assert rec.signals["Nasal Pressure"].data[0] == pytest.approx(1.0, abs=1e-6)
    assert rec.signals["Nasal Pressure"].unit == "Pa"

    # RIP: CH0 error bit 0xE0000000 -> NaN
    assert np.isfinite(rec.signals["Thorax RIP"].data[0])
    assert np.isnan(rec.signals["Thorax RIP"].data[1])

    # IMU: Accel Z = 16384 * 61e-6 = 0.999424 g; Gyro X = 100 * 4375e-6 = 0.4375 dps
    assert rec.signals["Accel Z"].data[0] == pytest.approx(16384 * 61e-6, abs=1e-6)
    assert rec.signals["Gyro X"].data[0] == pytest.approx(100 * 4375e-6, abs=1e-6)

    # SpO2 脱落点为 NaN 并产生 Artifact 事件 + Manual 按键事件
    assert rec.signals["SpO2"].data[0] == pytest.approx(98.0)
    assert np.isnan(rec.signals["SpO2"].data[1])
    assert rec.signals["SpO2"].data[2] == pytest.approx(97.0)
    types = [e.type for e in rec.annotations]
    assert "Manual" in types
    assert "Artifact" in types

    # MIC 包络 & SYS 元数据
    assert rec.signals["Snore dB"].data[0] == pytest.approx(-45.0)
    assert len(rec.ssr_meta["sys_samples"]) == 1
    assert rec.ssr_meta["sys_samples"][0]["bat_mv"] == 4120

    # 自动角色映射
    m = auto_map(list(rec.signals))
    assert m["flow"] == "Nasal Pressure"
    assert m["thorax"] == "Thorax RIP"
    assert m["abdomen"] == "Abdomen RIP"
    assert m["spo2"] == "SpO2"
    assert m["pulse"] == "Pulse"
    assert m["pleth"] == "Pleth"
    assert m["snore"] == "Snore dB"
    assert m["position"] == "Position"


def test_ssr_default_channels_hide_imu_show_position(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from sleepscope.gui.main_window import MainWindow

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    p = tmp_path / "default_ch.ssr"
    _write_synthetic_ssr(p, pleth_width=1)
    rec = read_ssr(str(p))

    w = MainWindow()
    w._dev_timer.stop()
    w.load_recording(rec)
    visible_names = [n for n, _ in w.wave.channels]
    assert "Position" in visible_names
    for ch in ("Accel X", "Accel Y", "Accel Z", "Gyro X", "Gyro Y", "Gyro Z"):
        assert ch not in visible_names
        assert ch in w.wave.channel_full_order
    w.close()


def test_pleth_16bit_fmt7(tmp_path):
    p = tmp_path / "fmt7.ssr"
    _write_synthetic_ssr(p, pleth_width=2)
    rec = read_ssr(str(p))
    assert rec.signals["Pleth"].data[0] == pytest.approx(1000.0)


def test_missing_footer_corrupt_block_and_unsynced_time(tmp_path):
    p = tmp_path / "recover.ssr"
    _write_synthetic_ssr(p, include_footer=False, corrupt_second=True, time_valid=0)
    rec = read_ssr(str(p))
    assert rec.start_time is None
    assert rec.ssr_meta["has_footer"] is False
    assert rec.ssr_meta["corrupt_blocks"] == 1
    assert rec.ssr_meta["data_blocks"] == 1
    assert "Nasal Pressure" in rec.signals


def test_encrypted_ssr_rejected(tmp_path):
    p = tmp_path / "enc.ssr"
    _write_synthetic_ssr(p, enc_algo=1)
    with pytest.raises(ValueError, match="加密"):
        read_ssr(str(p))


def test_filters_nan_and_low_fs_snore_safe():
    x = np.sin(np.linspace(0, 10, 200))
    x[50] = np.nan
    y = bandpass(x, 50.0, 0.3, 5.0, order=2)
    assert np.isnan(y[50])
    assert np.isfinite(y[10]) and np.isfinite(y[150])

    snore_10hz = np.full(100, -50.0)
    out = display_filter(snore_10hz, 10.0, "snore")
    assert len(out) == len(snore_10hz)
    assert np.all(np.isfinite(out))


def test_usb_cdc_framing_roundtrip():
    payload = struct.pack("<BHHBBIB", 3, 0x05, 4167, 97, 1, 30416, 1)
    body = bytes([CMD_GET_STATUS | 0x80, 9, 0]) + payload
    hdr = struct.pack("<BBH", SYNC0, SYNC1, len(body))
    crc = crc16_ccitt(hdr + body)
    resp = b"\x00junk" + hdr + body + struct.pack("<H", crc)

    buf = bytearray(resp)
    res = parse_response_frame(buf, CMD_GET_STATUS, 9)
    assert res == (0, payload)

    req = build_frame(CMD_GET_STATUS, 9)
    assert req[:2] == bytes([SYNC0, SYNC1])
    assert struct.unpack_from("<H", req, 2)[0] == 2


@pytest.mark.skipif(not REAL_SSR_PATH or not os.path.exists(REAL_SSR_PATH), reason="real capture U00001_01.ssr not present")
def test_real_capture_u00001_01(tmp_path):
    rec = read_ssr(REAL_SSR_PATH)
    assert rec.ssr_meta["corrupt_blocks"] == 0
    assert rec.ssr_meta["has_footer"] is True
    assert rec.ssr_meta["header"]["ldc_idrive0"] == 30
    assert 8.5 <= rec.duration <= 10.5
    assert len(rec.signals) == 14
    assert "Nasal Pressure" in rec.signals and np.isnan(rec.signals["Nasal Pressure"].data).all()
    assert "Abdomen RIP" in rec.signals and np.isnan(rec.signals["Abdomen RIP"].data).all()
    assert "SpO2" in rec.signals and np.isnan(rec.signals["SpO2"].data).all()
    assert "Pulse" in rec.signals and np.isnan(rec.signals["Pulse"].data).all()
    assert "Pleth" in rec.signals and np.isnan(rec.signals["Pleth"].data).all()
    assert "Thorax RIP" in rec.ssr_meta["present_channels"]
    assert "Snore dB" in rec.ssr_meta["present_channels"]
    assert "Nasal Pressure" not in rec.ssr_meta["present_channels"]

    summ = quick_ssr_summary(REAL_SSR_PATH)
    assert summ["has_footer"] is True
    assert 8.5 <= summ["duration_s"] <= 10.5

    m = auto_map(list(rec.signals))
    assert m["flow"] == "Nasal Pressure"
    assert m["thorax"] == "Thorax RIP"
    assert m["abdomen"] == "Abdomen RIP"
    assert m["spo2"] == "SpO2"
    assert m["pulse"] == "Pulse"
    assert m["pleth"] == "Pleth"
    assert m["snore"] == "Snore dB"
    assert m["position"] == "Position"

    for name, sig in rec.signals.items():
        role = next((r for r, ch in m.items() if ch == name), "")
        y = display_filter(sig.data, sig.fs, role)
        assert len(y) == len(sig.data)

    out_edf = tmp_path / "u00001.edf"
    write_edf(str(out_edf), rec)
    assert out_edf.exists() and out_edf.stat().st_size > 256


def test_waveform_no_signal_baseline_and_spo2_zero(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import pyqtgraph as pg
    from sleepscope.gui.waveform import WaveformView

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    _ = app
    pg.setConfigOptions(antialias=False, useOpenGL=False)

    # 1) 真实 U00001_01.ssr：未接入通道画归零基线虚线 + 标题标 [No Signal] + SpO2/Pulse 标 0，底层仍为 NaN
    if REAL_SSR_PATH and os.path.exists(REAL_SSR_PATH):
        rec = read_ssr(REAL_SSR_PATH)
        m = auto_map(list(rec.signals))
        rev = {v: k for k, v in m.items()}
        wv = WaveformView()
        wv.set_recording(rec, [(n, rev.get(n, "")) for n in rec.signals])
        wv.set_window(0, 10)
        wv.refresh()
        by_name = {p._name: p for p in wv.plots}
        for nm in ("Nasal Pressure", "Abdomen RIP", "SpO2", "Pulse", "Pleth"):
            assert np.isnan(rec.signals[nm].data).all()
            xd, yd = by_name[nm]._curve.getData()
            assert len(xd) == 2 and np.all(np.isfinite(yd))
            assert "[No Signal]" in by_name[nm]._title.toPlainText()
        zero_labels = [it.toPlainText() for it in wv._items if isinstance(it, pg.TextItem) and it.toPlainText() == "0"]
        assert len(zero_labels) >= 2

    # 2) 合成含 98% -> 脱落 -> 97% 的文件：脱落点落到底部零线且标出 98 / 0 / 97；无信号通道画归零基线并标 [No Signal]
    p = tmp_path / "spo2_drop.ssr"
    _write_synthetic_ssr(p, pleth_width=1)
    rec2 = read_ssr(str(p))
    rec2.signals["Nasal Pressure"].data[:] = np.nan
    m2 = auto_map(list(rec2.signals))
    rev2 = {v: k for k, v in m2.items()}
    wv2 = WaveformView()
    wv2.set_recording(rec2, [("Nasal Pressure", "flow"), ("SpO2", rev2.get("SpO2", "spo2"))])
    wv2.set_window(0, 3)
    wv2.refresh()
    by_name2 = {pl._name: pl for pl in wv2.plots}
    assert np.isnan(rec2.signals["Nasal Pressure"].data).all()
    xd_flow, yd_flow = by_name2["Nasal Pressure"]._curve.getData()
    assert len(xd_flow) == 2 and np.all(np.isfinite(yd_flow))
    assert "[No Signal]" in by_name2["Nasal Pressure"]._title.toPlainText()
    sp = by_name2["SpO2"]
    zero_y = sp.slot_lo + 0.08 * (sp.slot_hi - sp.slot_lo)
    _xd, yd = sp._curve.getData()
    assert np.all(np.isfinite(yd))
    assert np.any(np.isclose(yd, zero_y, atol=1e-6))
    labs = {it.toPlainText() for it in wv2._items if isinstance(it, pg.TextItem)}
    assert {"98", "0", "97"}.issubset(labs)


@pytest.mark.skipif(not REAL_SSR_MULTI_PATH or not os.path.exists(REAL_SSR_MULTI_PATH), reason="real capture 20261226_144258.ssr not present")
def test_real_capture_20261226_144258_spo2_and_local_time():
    import datetime as dt

    rec = read_ssr(REAL_SSR_MULTI_PATH)
    assert rec.start_time == dt.datetime.fromtimestamp(1798296178)
    assert rec.start_time.hour == 22 and rec.start_time.minute == 42

    spo2 = rec.signals["SpO2"].data
    pulse = rec.signals["Pulse"].data
    spo2_ok = spo2[np.isfinite(spo2)]
    pr_ok = pulse[np.isfinite(pulse)]
    assert len(spo2_ok) >= 60
    assert 90.0 <= float(spo2_ok.min()) and float(spo2_ok.max()) <= 100.0
    assert len(pr_ok) >= 50
    assert 40.0 <= float(pr_ok.min()) and float(pr_ok.max()) <= 150.0


def test_download_dir_and_copy(tmp_path):
    from sleepscope.io.sleepscreen_usb import (
        app_root_dir,
        default_download_dir,
        download_ssr_file,
        get_download_dir,
        set_download_dir,
    )

    root = os.path.abspath(app_root_dir())
    assert os.path.isfile(os.path.join(root, "run.py"))
    assert default_download_dir() == os.path.join(root, "downloads")

    settings = str(tmp_path / "settings.json")
    assert get_download_dir(settings_path=settings) == default_download_dir()

    custom = tmp_path / "my_recordings"
    assert set_download_dir(str(custom), settings_path=settings) == os.path.abspath(str(custom))
    assert get_download_dir(settings_path=settings) == os.path.abspath(str(custom))

    assert set_download_dir(None, settings_path=settings) == default_download_dir()
    assert get_download_dir(settings_path=settings) == default_download_dir()

    # 复制、同名同内容复用、同名不同大小自动加后缀
    src_dir = tmp_path / "usb_rec"
    src_dir.mkdir()
    src = src_dir / "U00001_01.ssr"
    src.write_bytes(b"A" * 512)

    dst1 = download_ssr_file(str(src), dst_dir=str(custom))
    assert dst1 == str(custom / "U00001_01.ssr")
    assert open(dst1, "rb").read() == b"A" * 512

    # 同文件重复下载 -> 不产生副本
    dst2 = download_ssr_file(str(src), dst_dir=str(custom))
    assert dst2 == dst1
    assert not (custom / "U00001_01_1.ssr").exists()

    # 同名但不同大小 -> 追加 _1 后缀，不覆盖历史记录
    src.write_bytes(b"B" * 1024)
    dst3 = download_ssr_file(str(src), dst_dir=str(custom))
    assert dst3 == str(custom / "U00001_01_1.ssr")
    assert open(dst1, "rb").read() == b"A" * 512
    assert open(dst3, "rb").read() == b"B" * 1024

    # 源与目标完全相同时直接返回
    assert download_ssr_file(dst1, dst_dir=str(custom)) == dst1


def test_study_download_duplicates_and_erase_sd(tmp_path):
    import threading

    from sleepscope.io.sleepscreen_usb import (
        download_ssr_to_study,
        erase_sd_recordings,
        exact_match_for_patient,
        find_local_study_matches,
        find_patient_id_name_conflict,
        find_studies_by_patient_id,
        load_study_meta,
        load_study_patient,
        save_study_meta,
    )

    mount = tmp_path / "sd"
    rec_dir = mount / "REC"
    rec_dir.mkdir(parents=True)
    src1 = rec_dir / "20261228_095547.ssr"
    src2 = rec_dir / "20261228_110000.ssr"
    keep_txt = rec_dir / "readme.txt"
    src1.write_bytes(b"X" * 600000)
    src2.write_bytes(b"Y" * 1024)
    (rec_dir / "._20261228_095547.ssr").write_bytes(b"mac")
    keep_txt.write_text("keep", encoding="utf-8")

    dl_root = tmp_path / "downloads"

    # 1) 病历号必填
    with pytest.raises(ValueError):
        download_ssr_to_study(str(src1), {"id": "   ", "name": "Alice"}, dst_root=str(dl_root))

    # 2) 按方案 B 创建研究文件夹 + 进度回调 + patient.json
    ticks = []
    dst1 = download_ssr_to_study(
        str(src1),
        {"id": "P001", "name": "张三", "sex": "男", "age": "45"},
        dst_root=str(dl_root),
        device_sn="SN123",
        start_unix=1798422947,
        progress_cb=lambda c, t: ticks.append((c, t)),
    )
    assert os.path.basename(os.path.dirname(dst1)) == "P001_张三_20261228_095547"
    assert os.path.isfile(dst1)
    assert not os.path.exists(dst1 + ".part")
    assert ticks and ticks[-1] == (600000, 600000)

    pat = load_study_patient(dst1)
    assert pat["id"] == "P001" and pat["name"] == "张三"
    # 修改患者信息后仍保留 source 元数据
    save_study_meta(dst1, {"diagnosis": "OSA"})
    meta = load_study_meta(dst1)
    assert meta["patient"]["id"] == "P001" and meta["patient"]["diagnosis"] == "OSA"
    assert meta["source"]["sn"] == "SN123" and meta["source"]["size"] == 600000

    # 3) 重复检测（精确命中）与同名冲突检测
    m_exact = find_local_study_matches(str(dl_root), "20261228_095547.ssr", 600000, "SN123", 1798422947)
    assert len(m_exact["exact"]) == 1 and m_exact["exact"][0]["ssr_path"] == dst1
    m_conf = find_local_study_matches(str(dl_root), "20261228_095547.ssr", 999999, "SN123", 1798422947)
    assert not m_conf["exact"] and len(m_conf["name_conflict"]) == 1

    # 4) 方案 A：同一录音 + 同一病历号禁止重复另存 _1 副本
    assert exact_match_for_patient(m_exact["exact"], "P001") is not None
    assert exact_match_for_patient(m_exact["exact"], "P009") is None
    with pytest.raises(FileExistsError):
        download_ssr_to_study(
            str(src1), {"id": "P001", "name": "张三"}, dst_root=str(dl_root), device_sn="SN123", start_unix=1798422947,
        )
    assert not (dl_root / "P001_张三_20261228_095547_1").exists()

    # 同一录音改用不同病历号允许另存
    dst1_other = download_ssr_to_study(
        str(src1), {"id": "P009", "name": "李四"}, dst_root=str(dl_root), device_sn="SN123", start_unix=1798422947,
    )
    assert os.path.basename(os.path.dirname(dst1_other)) == "P009_李四_20261228_095547"

    # 同一患者多次监测（不同录音 + 同一病历号）允许新建研究目录
    dst2_same_pid = download_ssr_to_study(
        str(src2), {"id": "P001", "name": "张三"}, dst_root=str(dl_root), device_sn="SN123", start_unix=1798426800,
    )
    assert os.path.basename(os.path.dirname(dst2_same_pid)) == "P001_张三_20261228_110000"
    studies_p001 = find_studies_by_patient_id(str(dl_root), "P001")
    assert len(studies_p001) == 2

    # 病历号与姓名一致性检查（同姓名/空姓名不报冲突，不同姓名报冲突，exclude 排除自身）
    assert find_patient_id_name_conflict(str(dl_root), "P001", "张三") is None
    assert find_patient_id_name_conflict(str(dl_root), "P001", "") is None
    conf = find_patient_id_name_conflict(str(dl_root), "P001", "王五")
    assert conf is not None and conf["patient"]["name"] == "张三"
    assert find_patient_id_name_conflict(str(dl_root), "P009", "王五", exclude_ssr_path=dst1_other) is None

    # 5) 取消下载 -> 清理 .part 和新建空目录
    ev = threading.Event()
    ev.set()
    with pytest.raises(InterruptedError):
        download_ssr_to_study(
            str(src2), {"id": "P002"}, dst_root=str(dl_root), cancel_event=ev,
        )
    assert not (dl_root / "P002_20261228_110000").exists()

    # 6) 安全擦除 SD 卡：只删指定已下载 .ssr 及其 ._ 文件，保留未下载与非 .ssr
    deleted, errs = erase_sd_recordings(str(mount), filenames=["20261228_095547.ssr"])
    assert deleted == 1 and not errs
    assert not src1.exists() and not (rec_dir / "._20261228_095547.ssr").exists()
    assert src2.exists() and keep_txt.exists()

    # 非法路径/文件名被拒绝
    with pytest.raises(ValueError):
        erase_sd_recordings(str(mount), filenames=["../evil.ssr"])
    with pytest.raises(ValueError):
        erase_sd_recordings(str(tmp_path / "no_rec"))


def test_waveform_no_extra_hscroll_and_dynamic_seconds():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    import pyqtgraph as pg
    from sleepscope.gui.waveform import WaveformView
    from sleepscope.model import Recording, Signal

    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    pg.setConfigOptions(antialias=False, useOpenGL=False)

    rec = Recording(
        path="synth.ssr",
        signals={"Flow": Signal("Flow", np.sin(np.linspace(0, 20, 12000)), 100.0, "Pa")},
        start_time=None,
    )
    wv = WaveformView()
    wv.set_recording(rec, [("Flow", "flow")])
    wv.resize(600, 400)
    wv.show()
    _app.processEvents()
    wv.set_window(0, 30)
    _app.processEvents()

    assert wv.vscroll.horizontalScrollBarPolicy() == QtCore.Qt.ScrollBarAlwaysOff
    assert wv.glw.width() <= wv.vscroll.viewport().width()
    vis_narrow = wv._visible_secs()
    xr_narrow = wv.shared_plot.vb.viewRange()[0]
    assert np.isclose(xr_narrow[1] - xr_narrow[0], vis_narrow, atol=0.05)

    wv.resize(1200, 400)
    _app.processEvents()
    assert wv.glw.width() <= wv.vscroll.viewport().width()
    vis_wide = wv._visible_secs()
    xr_wide = wv.shared_plot.vb.viewRange()[0]
    assert np.isclose(xr_wide[1] - xr_wide[0], vis_wide, atol=0.05)
    assert vis_wide > vis_narrow
    assert vis_wide <= 30.0

    # 分页页码角标：窗口固定角标隐藏，每个可见 30s 分页右上角标注 "k/N"
    assert wv.page_badge.isHidden()
    wv.set_window(15, 30)
    _app.processEvents()
    vis_span = wv._visible_secs()
    if 15.0 + vis_span > 35.0:
        badges = {
            it.toPlainText().strip(): it.pos().x()
            for it in wv._items
            if isinstance(it, pg.TextItem) and "/" in it.toPlainText()
        }
        assert "1/4" in badges and "2/4" in badges
        assert np.isclose(badges["1/4"], 30.0, atol=0.1)
        assert np.isclose(badges["2/4"], 15.0 + vis_span, atol=0.1)
    wv.close()


def test_waveform_scroll_under_30s():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import pyqtgraph as pg
    from sleepscope.gui.waveform import WaveformView
    from sleepscope.model import Recording, Signal

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    pg.setConfigOptions(antialias=False, useOpenGL=False)

    rec = Recording(
        path="scroll.ssr",
        signals={"Flow": Signal("Flow", np.zeros(12000), 100.0, "Pa")},
        start_time=None,
    )
    wv = WaveformView()
    wv.set_recording(rec, [("Flow", "flow")])
    wv.resize(1200, 400)
    wv.show()
    app.processEvents()

    for win in (5, 10, 15):
        wv.set_window(0, win)
        app.processEvents()
        step = wv._visible_secs()
        wv.page(1)
        app.processEvents()
        assert np.isclose(wv.t0, step, atol=1e-6), f"win={win}: failed to scroll forward from 0"
        # 连续向后翻页能越过 30s 边界
        for _ in range(int(35 // step) + 1):
            prev = wv.t0
            wv.page(1)
            app.processEvents()
            assert wv.t0 > prev
        assert wv.t0 > 30.0
        cur = wv.t0
        wv.page(-1)
        app.processEvents()
        assert np.isclose(wv.t0, cur - step, atol=1e-6)

    # 15s 窗口下分页页码标注：单页内 [0, 15] -> 1/4 在 15s；跨边界 [20, 35] -> 1/4 在 30s, 2/4 在 35s
    wv.set_window(0, 15)
    app.processEvents()
    b0 = {
        it.toPlainText().strip(): it.pos().x()
        for it in wv._items
        if isinstance(it, pg.TextItem) and "/" in it.toPlainText()
    }
    assert "1/4" in b0 and np.isclose(b0["1/4"], wv._visible_secs(), atol=0.1)

    wv.set_window(20, 15)
    app.processEvents()
    vis = wv._visible_secs()
    if 20.0 + vis >= 32.0:
        b1 = {
            it.toPlainText().strip(): it.pos().x()
            for it in wv._items
            if isinstance(it, pg.TextItem) and "/" in it.toPlainText()
        }
        assert "1/4" in b1 and np.isclose(b1["1/4"], 30.0, atol=0.1)
        assert "2/4" in b1 and np.isclose(b1["2/4"], 20.0 + vis, atol=0.1)
    wv.close()


def test_report_templates_and_auto_versioning(tmp_path):
    from sleepscope.model import AnalysisResult, Event, Recording, Signal
    from sleepscope.report import (
        REPORT_TEMPLATES,
        build_report,
        get_report_prefs,
        next_report_path,
        set_report_prefs,
        suggest_report_template,
    )

    study = tmp_path / "P001_study"
    study.mkdir()
    rec_path = str(study / "20261228_095547.ssr")
    open(rec_path, "wb").close()

    # 方案 1：递增版本号 _report_v1.pdf -> _v2.pdf -> _v3.pdf
    p1 = next_report_path(rec_path)
    assert p1 == str(study / "20261228_095547_report_v1.pdf")
    open(p1, "wb").write(b"%PDF-1.4")
    p2 = next_report_path(rec_path)
    assert p2 == str(study / "20261228_095547_report_v2.pdf")
    open(p2, "wb").write(b"%PDF-1.4")
    assert next_report_path(rec_path) == str(study / "20261228_095547_report_v3.pdf")

    # 无文件路径时退回到 <fallback_dir>/reports/
    fb = next_report_path(None, fallback_dir=str(tmp_path / "dl"))
    assert fb == str(tmp_path / "dl" / "reports" / "sleep_study_report_v1.pdf")

    # 偏好记忆
    cfg = str(tmp_path / "settings.json")
    set_report_prefs("Test Clinic", "Dr. Lin", settings_path=cfg)
    assert get_report_prefs(settings_path=cfg) == {
        "clinic": "Test Clinic",
        "department": "",
        "doctor": "Dr. Lin",
        "reviewer": "",
        "report_format": "pdf",
    }

    # 模板推荐
    rec = Recording(
        path=rec_path,
        signals={
            "Flow": Signal("Flow", np.sin(np.linspace(0, 10, 600)), 10.0, "Pa"),
            "SpO2": Signal("SpO2", np.full(60, 96.0), 1.0, "%"),
        },
        start_time=None,
    )
    res = AnalysisResult(
        None, None, [Event("Obstructive Apnea", 5.0, 12.0, "flow", {"reduction": 90.0})],
        {"SpO2": (np.arange(60, dtype=float), np.full(60, 96.0))},
        {
            "duration_h": 1.0, "rule": "3A", "index_basis": "TRT",
            "ahi": 1.0, "ahi_n": 1, "severity": "Normal", "odi": 0.0, "spo2_min": 95.0,
            "spo2_mean": 96.0, "t90_min": 0.0, "patient": {"id": "P001", "name": "Test"},
        },
        {"flow": "Flow", "spo2": "SpO2"}, False,
    )
    assert suggest_report_template(rec, res, {"flow": "Flow"}) == "respiratory"
    assert suggest_report_template(rec, res, {"eeg": "C3-M2"}) == "psg"
    res.metrics["pap_table"] = [{"pressure": 6.0, "minutes": 30.0, "ahi": 1.2, "cai": 0.0, "arousal_index": 2.0}]
    assert suggest_report_template(rec, res, {"flow": "Flow"}) == "titration"
    res.metrics["mslt"] = {"mode": "MSLT", "mean_latency_min": 8.5, "n_soremp": 1,
                           "naps": [{"latency_min": 8.5, "slept": True, "rem_latency_min": 5.0, "soremp": True}]}
    assert suggest_report_template(rec, res, {"eeg": "C3-M2"}) == "mslt"

    # 4 种模板全部能正常生成有效 PDF（中英文双语）
    from sleepscope.i18n import set_language
    try:
        for lang in ("en", "zh"):
            set_language(lang)
            for tpl in REPORT_TEMPLATES:
                out = str(tmp_path / f"tpl_{lang}_{tpl}.pdf")
                build_report(out, rec, res, clinic="Test Clinic", doctor="Dr. Lin", comments="OK", template=tpl)
                assert os.path.isfile(out)
                with open(out, "rb") as f:
                    assert f.read(5) == b"%PDF-"
    finally:
        set_language("en")

    # 无血氧信号时：has_valid_spo2 必须为 False，apply_exclusions 不得伪造 0% / T90% 100%
    from sleepscope.analysis.pipeline import apply_exclusions
    from sleepscope.report.pdf_report import _has_valid_spo2

    rec_empty = Recording(
        path=rec_path,
        signals={"SpO2": Signal("SpO2", np.full(60, np.nan), 1.0, "%")},
        start_time=None,
    )
    res_empty = AnalysisResult(
        None, None, [],
        {"SpO2": (np.arange(60, dtype=float), np.full(60, np.nan))},
        {"spo2_mean": 0.0, "t90_pct": 100.0},
        {"spo2": "SpO2"}, False,
    )
    assert _has_valid_spo2(rec_empty, res_empty, {"spo2": "SpO2"}) is False
    apply_exclusions(rec_empty, res_empty)
    assert np.isnan(res_empty.metrics["spo2_mean"])
    assert np.isnan(res_empty.metrics["t90_pct"])


def test_parse_ssr_header_rejects_unsupported_version():
    for bad_ver in (0, 2):
        hdr = struct.pack(
            "<4sHHIBBHII16sBB16sBBHHHHHHHBBHHHBB",
            b"SSR1", bad_ver, 512, 1798292000, 1, 1, 1, 0x00010000, 1,
            b"TESTSN0001\x00".ljust(16, b"\x00"),
            0, 0, b"\x00" * 16,
            1, 2, 240, 100, 25,
            52, 61, 4375, 75, 1, 10,
            0x2000, 0x0100, 0x2002, 18, 20,
        )
        with pytest.raises(ValueError, match="版本"):
            parse_ssr_header(_seal_block(hdr.ljust(508, b"\x00")))


def test_start_time_override_parse_and_study_meta_roundtrip(tmp_path):
    import datetime as dt
    from sleepscope.io.sleepscreen_usb import (
        load_study_patient,
        parse_start_time_override,
        save_study_meta,
    )

    assert parse_start_time_override("2026-12-28 22:30:15") == dt.datetime(2026, 12, 28, 22, 30, 15)
    assert parse_start_time_override("2026-12-28T22:30:15") == dt.datetime(2026, 12, 28, 22, 30, 15)
    assert parse_start_time_override("") is None
    assert parse_start_time_override("   ") is None
    assert parse_start_time_override(None) is None
    assert parse_start_time_override("not-a-date") is None

    study_dir = tmp_path / "P009_demo"
    study_dir.mkdir()
    ssr_path = study_dir / "U00001_01.ssr"
    _write_synthetic_ssr(ssr_path, time_valid=0)
    raw_before = ssr_path.read_bytes()

    save_study_meta(str(ssr_path), {"id": "P009", "start_time_override": "2026-12-28 22:30:00"})
    pat = load_study_patient(str(ssr_path))
    assert pat is not None
    assert pat["start_time_override"] == "2026-12-28 22:30:00"
    assert parse_start_time_override(pat["start_time_override"]) == dt.datetime(2026, 12, 28, 22, 30, 0)

    # 取消勾选后写空字符串清除校准，原始 .ssr 文件字节保持完全不变
    save_study_meta(str(ssr_path), {"id": "P009", "start_time_override": ""})
    pat2 = load_study_patient(str(ssr_path))
    assert pat2 is not None
    assert pat2["start_time_override"] == ""
    assert parse_start_time_override(pat2["start_time_override"]) is None
    assert ssr_path.read_bytes() == raw_before


def test_download_dialog_format_helpers():
    import datetime as dt
    from sleepscope.gui.dialogs import _format_duration, _format_local_status, _format_recording_time
    from sleepscope.i18n import set_language

    assert _format_duration(None) == "—"
    assert _format_duration(0.4) == "00:00:00"
    assert _format_duration(5.2) == "00:00:05"
    assert _format_duration(843.9) == "00:14:04"

    st_same = int(dt.datetime(2026, 12, 30, 10, 0, 0).timestamp())
    assert _format_recording_time(st_same, 3600.0, st_same) == "2026-12-30 10:00 – 11:00"

    st_over = int(dt.datetime(2026, 12, 29, 22, 42, 24).timestamp())
    assert _format_recording_time(st_over, 12 * 3600 + 4 * 60, st_over) == "2026-12-29 22:42 – 12-30 10:46"

    assert _format_recording_time(st_same, 0.5, st_same) == "2026-12-30 10:00:00"
    assert _format_recording_time(0, 100.0, st_same) == "2026-12-30 10:00:00"

    set_language("zh")
    try:
        assert _format_local_status({"exact": []}) == (False, "未下载")
        assert _format_local_status({"exact": [{"meta": {"patient": {"id": "P101", "name": "Alice"}}}]}) == (
            True, "已下载（P101 Alice）",
        )
        assert _format_local_status({"exact": [{"meta": {"patient": {"id": "P102", "name": ""}}}]}) == (
            True, "已下载（P102）",
        )
        assert _format_local_status({"exact": [{"meta": {}}]}) == (True, "已下载")
    finally:
        set_language("en")


def test_usb_local_mount_filter_and_non_device_port_cache(tmp_path):
    from sleepscope.io.sleepscreen_usb import (
        _NON_SLEEPSCREEN_PORTS,
        _mark_non_sleepscreen_port,
        _parse_macos_local_mounts,
        _should_skip_port,
    )

    mount_sample = "\n".join([
        "/dev/disk3s3 on /Volumes/Recovery (apfs, local, journaled, nobrowse)",
        "//GUEST@host/Nas on /Volumes/Nas (smbfs, nodev, nosuid, noowners)",
        "/dev/disk4 on /Volumes/STLINKV2-1 (msdos, local, nodev, nosuid, noowners)",
        "/dev/disk7 on /Volumes/NO NAME (msdos, local, nodev, nosuid, noowners)",
        "/dev/disk8 on /Volumes/SleepScreen (msdos, local, nodev, nosuid)",
    ])
    assert _parse_macos_local_mounts(mount_sample) == ["/Volumes/NO NAME", "/Volumes/SleepScreen"]

    fake_port = tmp_path / "cu.usbmodem_fake"
    fake_port.write_bytes(b"")
    fp = str(fake_port)
    _NON_SLEEPSCREEN_PORTS.pop(fp, None)
    try:
        assert _should_skip_port(fp, now=100.0) is False
        _mark_non_sleepscreen_port(fp, now=100.0)
        assert _should_skip_port(fp, now=110.0) is True
        assert _should_skip_port(fp, now=131.0) is False
        # mtime 改变（设备节点重新枚举）立即失效重探
        st = os.stat(fp)
        os.utime(fp, (st.st_atime, st.st_mtime + 10.0))
        assert _should_skip_port(fp, now=105.0) is False
    finally:
        _NON_SLEEPSCREEN_PORTS.pop(fp, None)


def test_cdc_erase_recordings_and_legacy_fallback(tmp_path, monkeypatch):
    from sleepscope.io import sleepscreen_usb as su

    sent = []

    def fake_open(port):
        return 42

    def fake_close(fd):
        pass

    def fake_transact_ok(fd, cmd, seq, payload=b"", timeout=4.0):
        sent.append((cmd, payload))
        return 0, struct.pack("<HI", 1, 30400)

    monkeypatch.setattr(su.os.path, "exists", lambda p: True)
    monkeypatch.setattr(su, "_open_cdc", fake_open)
    monkeypatch.setattr(su.os, "close", fake_close)
    monkeypatch.setattr(su, "_transact", fake_transact_ok)

    # 校验安全文件名拒绝路径穿越
    with pytest.raises(ValueError, match="Unsafe"):
        su.erase_sd_via_cdc("/dev/fake", filenames=["../evil.ssr"])

    # 指定多文件擦除：只有最后一个带 reattach=1
    deleted, errs, used_cdc = su.erase_device_recordings(
        "/dev/fake", None, filenames=["a.ssr", "b.ssr"],
    )
    assert used_cdc is True and deleted == 2 and errs == []
    assert len(sent) == 2
    assert sent[0] == (su.CMD_ERASE_REC, struct.pack("<IB", su.ERASE_MAGIC, 0) + b"a.ssr")
    assert sent[1] == (su.CMD_ERASE_REC, struct.pack("<IB", su.ERASE_MAGIC, 1) + b"b.ssr")

    # 旧固件返回 STATUS_UNSUPPORTED (0xFF) -> 自动回退文件删除
    rec_dir = tmp_path / "REC"
    rec_dir.mkdir()
    f1 = rec_dir / "old.ssr"
    f1.write_bytes(b"data")

    def fake_transact_unsup(fd, cmd, seq, payload=b"", timeout=4.0):
        return su.STATUS_UNSUPPORTED, b""

    monkeypatch.setattr(su, "_transact", fake_transact_unsup)
    deleted2, errs2, used_cdc2 = su.erase_device_recordings("/dev/fake", str(tmp_path), filenames=None)
    assert used_cdc2 is False and deleted2 == 1 and errs2 == []
    assert not f1.exists()





