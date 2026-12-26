"""SleepScreen V1 USB 复合设备探测、自动校时与挂载目录扫描（纯标准库）。

SleepScreen V1 USB CDC 二进制帧协议：
  | 55 AA | len(2 LE) | cmd(1) | seq(1) | payload | crc16(2 LE) |
"""
from __future__ import annotations

import glob
import os
import select
import struct
import sys
import time
from dataclasses import dataclass, field
from typing import Optional

try:
    import termios
except ImportError:  # pragma: no cover - Windows
    termios = None

SYNC0, SYNC1 = 0x55, 0xAA
CMD_PING = 0x01
CMD_GET_INFO = 0x02
CMD_GET_STATUS = 0x03
CMD_SET_TIME = 0x10
CMD_GET_TIME = 0x11
CMD_GET_FAULT = 0x50

STATE_NAMES = {0: "BOOT", 1: "IDLE", 2: "RECORD", 3: "USB", 4: "SHUTDOWN"}
SENSOR_NAMES = ("RIP", "FLOW", "IMU", "SPO2", "MIC", "BATT")
_SKIP_VOLUMES = {"Macintosh HD", "Recovery", "STLINKV2-1"}


def crc16_ccitt(data: bytes, init: int = 0xFFFF) -> int:
    crc = init
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def build_frame(cmd: int, seq: int, payload: bytes = b"") -> bytes:
    body = bytes([cmd & 0xFF, seq & 0xFF]) + payload
    hdr = struct.pack("<BBH", SYNC0, SYNC1, len(body))
    crc = crc16_ccitt(hdr + body)
    return hdr + body + struct.pack("<H", crc)


def parse_response_frame(buf: bytearray, expected_cmd: int, expected_seq: int) -> Optional[tuple[int, bytes]]:
    """从字节缓冲中尝试解析目标应答帧；就绪返回 `(status, payload)`，不足返回 `None`。"""
    while len(buf) >= 6:
        idx = buf.find(bytes([SYNC0, SYNC1]))
        if idx < 0:
            buf.clear()
            return None
        if idx > 0:
            del buf[:idx]
        if len(buf) < 4:
            return None
        body_len = struct.unpack_from("<H", buf, 2)[0]
        if body_len < 3 or body_len > 260:
            del buf[:2]
            continue
        total = 4 + body_len + 2
        if len(buf) < total:
            return None
        frame = bytes(buf[:total])
        del buf[:total]
        rx_crc = struct.unpack_from("<H", frame, 4 + body_len)[0]
        if rx_crc != crc16_ccitt(frame[: 4 + body_len]):
            continue
        rcmd, rseq, status = frame[4], frame[5], frame[6]
        if rcmd == ((expected_cmd | 0x80) & 0xFF) and rseq == (expected_seq & 0xFF):
            return status, frame[7: 4 + body_len]
    return None


@dataclass
class DeviceSnapshot:
    port: str
    sn: str
    hw_rev: int
    fw_version: int
    app_state: int
    state_name: str
    sensor_health: int
    bat_mv: int
    bat_pct: int
    usb_present: bool
    sd_free_mb: int
    rtc_valid: bool
    unix_time: int
    fault_code: int
    fault_info: int
    boot_count: int
    synced_just_now: bool = False
    mount_dir: Optional[str] = None
    ssr_files: list[tuple[str, str, int, float]] = field(default_factory=list)


def list_candidate_ports() -> list[str]:
    if sys.platform == "darwin":
        return sorted(glob.glob("/dev/cu.usbmodem*"))
    if sys.platform.startswith("linux"):
        return sorted(glob.glob("/dev/ttyACM*"))
    return []


def _open_cdc(port: str) -> int:
    if termios is None:
        raise OSError("当前平台暂不支持 termios 串口")
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0
        attrs[1] = 0
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0
        attrs[4] = termios.B115200
        attrs[5] = termios.B115200
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIOFLUSH)
        return fd
    except Exception:
        os.close(fd)
        raise


def _transact(fd: int, cmd: int, seq: int, payload: bytes = b"", timeout: float = 0.35) -> tuple[int, bytes]:
    os.write(fd, build_frame(cmd, seq, payload))
    buf = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = max(0.01, deadline - time.monotonic())
        r, _, _ = select.select([fd], [], [], rem)
        if r:
            try:
                chunk = os.read(fd, 512)
            except BlockingIOError:
                chunk = b""
            if chunk:
                buf.extend(chunk)
        parsed = parse_response_frame(buf, cmd, seq)
        if parsed is not None:
            return parsed
    raise TimeoutError(f"命令 0x{cmd:02X} 等待应答超时")


def probe_port(port: str, timeout: float = 0.25) -> Optional[dict]:
    """探测单个串口是否为 SleepScreen V1（安全跳过 ST-Link VCP 等其他设备）。"""
    if termios is None or not os.path.exists(port):
        return None
    fd = None
    try:
        fd = _open_cdc(port)
        st, pl = _transact(fd, CMD_GET_INFO, 1, timeout=timeout)
        if st != 0 or len(pl) < 22:
            return None
        sn, hw_rev, fw_ver, variant = struct.unpack("<16sBIB", pl[:22])
        return {
            "sn": sn.rstrip(b"\x00").decode("ascii", errors="replace"),
            "hw_rev": int(hw_rev),
            "fw_version": int(fw_ver),
            "variant": int(variant),
        }
    except Exception:
        return None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _list_ssr_in_rec(rec_dir: str) -> list[tuple[str, str, int, float]]:
    entries: list[tuple[str, str, int, float]] = []
    try:
        names = os.listdir(rec_dir)
    except OSError:
        return entries
    for name in names:
        if not name.lower().endswith(".ssr") or name.startswith("._"):
            continue
        full = os.path.join(rec_dir, name)
        try:
            st = os.stat(full)
        except OSError:
            continue
        if st.st_size >= 512:
            entries.append((full, name, int(st.st_size), float(st.st_mtime)))
    entries.sort(key=lambda e: (e[3], e[2], e[1]), reverse=True)
    return entries


def find_sleepscreen_mount() -> tuple[Optional[str], list[tuple[str, str, int, float]]]:
    """查找挂载的 SleepScreen V1 U 盘及 `REC/` 下的 `.ssr` 文件列表。"""
    if sys.platform != "darwin":
        return None, []
    try:
        vols = sorted(os.listdir("/Volumes"))
    except OSError:
        return None, []

    fallback: tuple[Optional[str], list[tuple[str, str, int, float]]] = (None, [])
    for vol in vols:
        if vol in _SKIP_VOLUMES or vol.startswith("."):
            continue
        mount = os.path.join("/Volumes", vol)
        rec_dir = os.path.join(mount, "REC")
        try:
            if not os.path.isdir(rec_dir):
                continue
        except OSError:
            continue
        files = _list_ssr_in_rec(rec_dir)
        if files:
            return mount, files
        if vol.upper() in ("SLEEPSCREEN", "NO NAME") and fallback[0] is None:
            fallback = (mount, [])
    return fallback


def probe_and_sync_device(auto_sync: bool = True, max_drift_s: int = 5,
                          port_hint: Optional[str] = None) -> Optional[DeviceSnapshot]:
    """自动发现 SleepScreen V1，读取状态/故障/时间并在必要时自动校时。"""
    candidates = []
    if port_hint and os.path.exists(port_hint):
        candidates.append(port_hint)
    for p in list_candidate_ports():
        if p not in candidates:
            candidates.append(p)

    matched_port = None
    info = None
    for port in candidates:
        info = probe_port(port, timeout=0.25)
        if info is not None:
            matched_port = port
            break
    if matched_port is None or info is None:
        return None

    fd = None
    synced = False
    try:
        fd = _open_cdc(matched_port)
        seq = 2
        st, pl = _transact(fd, CMD_GET_STATUS, seq, timeout=0.4); seq += 1
        if st != 0 or len(pl) < 12:
            return None
        app_st, health, bat_mv, bat_pct, usb_pres, sd_free_mb, rtc_ok = struct.unpack("<BHHBBIB", pl[:12])

        st, pl = _transact(fd, CMD_GET_TIME, seq, timeout=0.4); seq += 1
        if st == 0 and len(pl) >= 5:
            unix_t, rtc_valid_b = struct.unpack("<IB", pl[:5])
            rtc_valid = bool(rtc_valid_b)
        else:
            unix_t, rtc_valid = 0, bool(rtc_ok)

        now_unix = int(time.time())
        tz_min = _local_tz_offset_min()
        if auto_sync and (not rtc_valid or abs(int(unix_t) - now_unix) > max_drift_s):
            st, _ = _transact(fd, CMD_SET_TIME, seq, struct.pack("<Ih", now_unix, tz_min), timeout=0.4); seq += 1
            if st == 0:
                st2, pl2 = _transact(fd, CMD_GET_TIME, seq, timeout=0.4); seq += 1
                if st2 == 0 and len(pl2) >= 5:
                    unix_t, rtc_valid_b = struct.unpack("<IB", pl2[:5])
                    rtc_valid = bool(rtc_valid_b)
                    synced = rtc_valid

        st, pl = _transact(fd, CMD_GET_FAULT, seq, timeout=0.4)
        if st == 0 and len(pl) >= 10:
            fault_code, fault_info, boot_count = struct.unpack("<HII", pl[:10])
        else:
            fault_code, fault_info, boot_count = 0, 0, 0
    except Exception:
        return None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    mount_dir, ssr_files = find_sleepscreen_mount()
    return DeviceSnapshot(
        port=matched_port,
        sn=info["sn"],
        hw_rev=info["hw_rev"],
        fw_version=info["fw_version"],
        app_state=int(app_st),
        state_name=STATE_NAMES.get(int(app_st), str(app_st)),
        sensor_health=int(health),
        bat_mv=int(bat_mv),
        bat_pct=int(bat_pct),
        usb_present=bool(usb_pres),
        sd_free_mb=int(sd_free_mb),
        rtc_valid=rtc_valid,
        unix_time=int(unix_t),
        fault_code=int(fault_code),
        fault_info=int(fault_info),
        boot_count=int(boot_count),
        synced_just_now=synced,
        mount_dir=mount_dir,
        ssr_files=ssr_files,
    )


def _local_tz_offset_min() -> int:
    offset_s = -time.altzone if (time.localtime().tm_isdst > 0) else -time.timezone
    return max(-720, min(840, int(round(offset_s / 60.0))))


def sync_device_time(port: str) -> tuple[bool, int]:
    """手动将主机当前 UTC Unix 时间与本地时区偏移写入设备 RTC 并回读确认。"""
    if termios is None or not os.path.exists(port):
        return False, 0
    fd = None
    try:
        fd = _open_cdc(port)
        now_unix = int(time.time())
        tz_min = _local_tz_offset_min()
        st, _ = _transact(fd, CMD_SET_TIME, 1, struct.pack("<Ih", now_unix, tz_min), timeout=0.5)
        if st != 0:
            return False, 0
        st2, pl2 = _transact(fd, CMD_GET_TIME, 2, timeout=0.5)
        if st2 == 0 and len(pl2) >= 5:
            unix_t, valid_b = struct.unpack("<IB", pl2[:5])
            return bool(valid_b), int(unix_t)
        return False, 0
    except Exception:
        return False, 0
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
