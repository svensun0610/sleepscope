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
    SSR_BLK_SIZE,
    is_ssr_file,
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
        "SpO2", "Pulse", "Pleth", "Snore dB", "Mic Peak dB",
    }
    assert expected_names.issubset(rec.signals.keys())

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


