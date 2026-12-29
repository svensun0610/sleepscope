"""EDF/EDF+ 读写往返测试。"""
import datetime as dt

import numpy as np
import pytest

from sleepscope.io.edf import read_edf, write_edf
from sleepscope.model import Recording, Signal


def test_write_read_roundtrip(tmp_path):
    """写入一个简单的双通道记录，再读回来，数值应该在量化精度内一致。"""
    fs1, fs2, dur = 10.0, 1.0, 20
    t1 = np.linspace(0, 2 * np.pi * 3, int(fs1 * dur))
    sig1 = Signal("EEG", (50 * np.sin(t1)).astype(float), fs1, "uV")
    sig2 = Signal("SpO2", np.full(int(fs2 * dur), 96.0), fs2, "%")
    rec = Recording({"EEG": sig1, "SpO2": sig2}, dt.datetime(2026, 1, 1, 22, 0, 0), patient="test")

    p = tmp_path / "out.edf"
    write_edf(str(p), rec)
    assert p.exists()

    back = read_edf(str(p))
    assert set(back.signals) == {"EEG", "SpO2"}
    assert back.signals["EEG"].fs == pytest.approx(fs1)
    assert back.signals["SpO2"].fs == pytest.approx(fs2)
    # 量化误差应该很小（原始信号幅度范围内）
    n = min(len(sig1.data), len(back.signals["EEG"].data))
    err = np.abs(sig1.data[:n] - back.signals["EEG"].data[:n])
    assert err.max() < 1.0  # 16-bit 量化在 ±50uV 范围内的误差应远小于 1uV


def test_write_read_constant_signal_no_zero_division(tmp_path):
    """全平信号（physical min == max）写入不应该抛 ZeroDivisionError。"""
    sig = Signal("Flat", np.full(100, 5.0), 10.0, "uV")
    rec = Recording({"Flat": sig}, dt.datetime(2026, 1, 1))
    p = tmp_path / "flat.edf"
    write_edf(str(p), rec)  # 不应抛异常
    back = read_edf(str(p))
    assert "Flat" in back.signals


def test_read_edf_missing_file_raises():
    with pytest.raises(Exception):
        read_edf("this_file_does_not_exist_12345.edf")


def test_write_edf_atomic_preserves_existing_on_failure(tmp_path, monkeypatch):
    """写入中途失败时应保留原有 EDF 文件并清理临时 .tmp 文件；正常写入不应残留 .tmp。"""
    sig = Signal("EEG", np.linspace(-10.0, 10.0, 200), 10.0, "uV")
    rec = Recording({"EEG": sig}, dt.datetime(2026, 1, 1, 22, 0, 0), patient="orig")
    p = tmp_path / "atomic.edf"
    write_edf(str(p), rec)
    assert not (tmp_path / "atomic.edf.tmp").exists()
    original_bytes = p.read_bytes()

    import sleepscope.io.edf as edf_mod

    def _boom_hstack(*args, **kwargs):
        raise OSError("simulated disk full")

    monkeypatch.setattr(edf_mod.np, "hstack", _boom_hstack)
    with pytest.raises(OSError, match="simulated disk full"):
        write_edf(str(p), rec)
    assert p.read_bytes() == original_bytes
    assert not (tmp_path / "atomic.edf.tmp").exists()
