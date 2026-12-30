"""SleepScreen V1 USB 复合设备探测、自动校时与挂载目录扫描（纯标准库）。

SleepScreen V1 USB CDC 二进制帧协议：
  | 55 AA | len(2 LE) | cmd(1) | seq(1) | payload | crc16(2 LE) |
"""
from __future__ import annotations

import datetime as dt
import glob
import json
import os
import re
import select
import shutil
import struct
import subprocess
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
CMD_ERASE_REC = 0x52
ERASE_MAGIC = 0x45524153  # "ERAS"
STATUS_UNSUPPORTED = 0xFF

STATE_NAMES = {0: "BOOT", 1: "IDLE", 2: "RECORD", 3: "USB", 4: "SHUTDOWN"}
SENSOR_NAMES = ("RIP", "FLOW", "IMU", "SPO2", "MIC", "BATT")
_SKIP_VOLUMES = {"Macintosh HD", "Recovery", "STLINKV2-1"}
_NON_DEVICE_TTL_S = 30.0
_NON_SLEEPSCREEN_PORTS: dict[str, tuple[float, float]] = {}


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


def _should_skip_port(port: str, now: Optional[float] = None) -> bool:
    """缓存已知非 SleepScreen 串口（如 ST-Link VCP），设备节点未重建且未过期时跳过探测。"""
    entry = _NON_SLEEPSCREEN_PORTS.get(port)
    if entry is None:
        return False
    prev_mtime, checked_at = entry
    cur_t = time.monotonic() if now is None else now
    if cur_t - checked_at >= _NON_DEVICE_TTL_S:
        return False
    try:
        cur_mtime = os.stat(port).st_mtime
    except OSError:
        _NON_SLEEPSCREEN_PORTS.pop(port, None)
        return False
    return cur_mtime == prev_mtime


def _mark_non_sleepscreen_port(port: str, now: Optional[float] = None) -> None:
    try:
        cur_mtime = os.stat(port).st_mtime
    except OSError:
        _NON_SLEEPSCREEN_PORTS.pop(port, None)
        return
    _NON_SLEEPSCREEN_PORTS[port] = (cur_mtime, time.monotonic() if now is None else now)


def _parse_macos_local_mounts(mount_output: str) -> list[str]:
    """从 `/sbin/mount` 输出中仅提取 /Volumes 下的本地可见卷，跳过 SMB/NFS 等网络盘。"""
    mounts: list[str] = []
    for line in mount_output.splitlines():
        if " on /Volumes/" not in line or " (" not in line or not line.endswith(")"):
            continue
        _, rest = line.split(" on ", 1)
        mp, opts_part = rest.rsplit(" (", 1)
        opts = {o.strip() for o in opts_part[:-1].split(",")}
        if "local" not in opts or "nobrowse" in opts:
            continue
        name = os.path.basename(mp.rstrip("/"))
        if not name or name.startswith(".") or name in _SKIP_VOLUMES or name.upper().startswith("STLINK"):
            continue
        if mp not in mounts:
            mounts.append(mp)
    return sorted(mounts)


def _local_volume_mounts() -> Optional[list[str]]:
    """读取 macOS 本地挂载卷列表（不触发网络盘 I/O）；异常时返回 None 以回退。"""
    try:
        res = subprocess.run(
            ["/sbin/mount"], capture_output=True, text=True, timeout=1.5, check=False,
        )
        if res.returncode != 0:
            return None
        return _parse_macos_local_mounts(res.stdout)
    except (OSError, subprocess.SubprocessError):
        return None


def find_sleepscreen_mount() -> tuple[Optional[str], list[tuple[str, str, int, float]]]:
    """查找挂载的 SleepScreen V1 U 盘及 `REC/` 下的 `.ssr` 文件列表。"""
    if sys.platform != "darwin":
        return None, []
    mounts = _local_volume_mounts()
    if mounts is None:
        try:
            vols = sorted(os.listdir("/Volumes"))
        except OSError:
            return None, []
        mounts = [
            os.path.join("/Volumes", vol)
            for vol in vols
            if vol not in _SKIP_VOLUMES and not vol.startswith(".") and not vol.upper().startswith("STLINK")
        ]

    fallback: tuple[Optional[str], list[tuple[str, str, int, float]]] = (None, [])
    for mount in mounts:
        vol = os.path.basename(mount.rstrip("/"))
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
        if port != port_hint and _should_skip_port(port):
            continue
        info = probe_port(port, timeout=0.25)
        if info is not None:
            _NON_SLEEPSCREEN_PORTS.pop(port, None)
            matched_port = port
            break
        _mark_non_sleepscreen_port(port)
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


# ------------------------------------------------------------ 本地下载目录管理
def app_root_dir() -> str:
    """返回软件根目录（源码运行时为 run.py 所在目录，打包时为可执行文件所在目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def default_download_dir() -> str:
    """默认设备数据下载目录：<software_root>/downloads。"""
    return os.path.join(app_root_dir(), "downloads")


def _fallback_download_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".sleepscope", "downloads")


def _settings_path(settings_path: Optional[str] = None) -> str:
    return settings_path or os.path.join(os.path.expanduser("~"), ".sleepscope", "settings.json")


def _load_settings(settings_path: Optional[str] = None) -> dict:
    p = _settings_path(settings_path)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_settings(data: dict, settings_path: Optional[str] = None) -> None:
    p = _settings_path(settings_path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def get_download_dir(settings_path: Optional[str] = None) -> str:
    """返回当前生效的设备数据下载目录；未设置时返回 `<software_root>/downloads`。"""
    data = _load_settings(settings_path)
    raw = data.get("download_dir")
    if isinstance(raw, str) and raw.strip():
        return os.path.abspath(os.path.expanduser(raw.strip()))
    return default_download_dir()


def set_download_dir(path: Optional[str], settings_path: Optional[str] = None) -> str:
    """设置自定义下载目录；传 None/空/默认路径时清除覆盖并恢复默认值。"""
    data = _load_settings(settings_path)
    default_dir = os.path.abspath(default_download_dir())
    if path and path.strip():
        norm = os.path.abspath(os.path.expanduser(path.strip()))
        if norm == default_dir:
            data.pop("download_dir", None)
        else:
            data["download_dir"] = norm
    else:
        data.pop("download_dir", None)
    _save_settings(data, settings_path)
    return get_download_dir(settings_path)


def ensure_download_dir(dst_dir: Optional[str] = None, settings_path: Optional[str] = None) -> str:
    """确保下载目录存在并返回实际可用路径；仅默认目录不可写时回退到 `~/.sleepscope/downloads`。"""
    target = os.path.abspath(os.path.expanduser(dst_dir)) if dst_dir else get_download_dir(settings_path)
    try:
        os.makedirs(target, exist_ok=True)
        return target
    except OSError:
        if not dst_dir and target == os.path.abspath(default_download_dir()):
            fb = _fallback_download_dir()
            os.makedirs(fb, exist_ok=True)
            return fb
        raise


def download_ssr_file(src_path: str, dst_dir: Optional[str] = None,
                      settings_path: Optional[str] = None) -> str:
    """将设备 `.ssr` 文件安全复制到本地下载目录，返回本地路径。

    同名冲突策略：
    - 若源与目标为同一文件，直接返回。
    - 若已存在同名文件且大小相同、mtime 接近（≤2s）或内容一致（≤4MB 时校验），直接覆盖复用，避免重复副本。
    - 否则自动追加 `_1`, `_2`, ... 后缀，避免静默覆盖历史记录。
    """
    target_dir = ensure_download_dir(dst_dir, settings_path=settings_path)
    name = os.path.basename(src_path)
    dst = os.path.join(target_dir, name)
    if os.path.abspath(src_path) == os.path.abspath(dst):
        return dst

    if os.path.exists(dst):
        src_st = os.stat(src_path)
        dst_st = os.stat(dst)
        same_file = False
        if src_st.st_size == dst_st.st_size:
            if abs(src_st.st_mtime - dst_st.st_mtime) <= 2.0:
                same_file = True
            elif src_st.st_size <= 4 * 1024 * 1024:
                with open(src_path, "rb") as fs, open(dst, "rb") as fd:
                    same_file = fs.read() == fd.read()
        if not same_file:
            stem, ext = os.path.splitext(name)
            idx = 1
            while True:
                cand = os.path.join(target_dir, f"{stem}_{idx}{ext}")
                if not os.path.exists(cand):
                    dst = cand
                    break
                idx += 1

    shutil.copy2(src_path, dst)
    return dst


# ------------------------------------------------------------ 按次归档（方案 B）与安全擦除
PATIENT_META_FILE = "patient.json"
_UNSAFE_PATH_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _sanitize_folder_part(text: str) -> str:
    cleaned = _UNSAFE_PATH_RE.sub("_", (text or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._ ")
    return cleaned


def build_study_dir_name(patient_id: str, src_name: str, patient_name: str = "") -> str:
    """生成方案 B 研究文件夹名：`<病历号>_<姓名>_<文件主名>`（姓名留空时为 `<病历号>_<文件主名>`）。"""
    pid = _sanitize_folder_part(patient_id)
    if not pid:
        raise ValueError("Medical Record ID is required")
    stem = _sanitize_folder_part(os.path.splitext(os.path.basename(src_name))[0]) or "study"
    pname = _sanitize_folder_part(patient_name)
    parts = [pid]
    if pname:
        parts.append(pname)
    parts.append(stem)
    return "_".join(parts)


def study_patient_path(ssr_path: str) -> str:
    return os.path.join(os.path.dirname(ssr_path), PATIENT_META_FILE)


def load_study_meta(ssr_path: str) -> Optional[dict]:
    p = study_patient_path(ssr_path)
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def load_study_patient(ssr_path: str) -> Optional[dict]:
    meta = load_study_meta(ssr_path)
    if not meta:
        return None
    if isinstance(meta.get("patient"), dict):
        return dict(meta["patient"])
    return dict(meta)


def parse_start_time_override(value: Optional[str]) -> Optional[dt.datetime]:
    """解析用户手动校准的记录开始时间字符串；无效或为空时返回 None。"""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return dt.datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return dt.datetime.fromisoformat(text)
    except ValueError:
        return None


def save_study_meta(ssr_path: str, patient: dict, source: Optional[dict] = None) -> str:
    """原子保存研究目录下的 `patient.json`，保留已有 `source` 元数据。"""
    p = study_patient_path(ssr_path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    existing = load_study_meta(ssr_path) or {}
    merged_patient = dict(existing.get("patient")) if isinstance(existing.get("patient"), dict) else {}
    merged_patient.update(patient or {})
    merged_source = dict(existing.get("source")) if isinstance(existing.get("source"), dict) else {}
    if source is not None:
        merged_source.update(source)
    payload = {
        "format": "sleepscope-study-1",
        "patient": merged_patient,
        "source": merged_source,
    }
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise
    return p


def _iter_local_ssr_files(root_dir: str) -> list[str]:
    """扫描下载根目录自身及一级子研究目录下的 `.ssr` 文件。"""
    found: list[str] = []
    if not root_dir or not os.path.isdir(root_dir):
        return found
    try:
        entries = sorted(os.scandir(root_dir), key=lambda e: e.name)
    except OSError:
        return found
    for ent in entries:
        try:
            if ent.is_file() and ent.name.lower().endswith(".ssr") and not ent.name.startswith("._"):
                found.append(ent.path)
            elif ent.is_dir() and not ent.name.startswith("."):
                for sub in sorted(os.scandir(ent.path), key=lambda e: e.name):
                    if sub.is_file() and sub.name.lower().endswith(".ssr") and not sub.name.startswith("._"):
                        found.append(sub.path)
        except OSError:
            continue
    return found


def find_local_study_matches(root_dir: str, src_name: str, src_size: int,
                             device_sn: str = "", start_unix: int = 0) -> dict:
    """在本地下载目录中检索指定设备录音是否已下载或存在同名冲突。"""
    exact: list[dict] = []
    name_conflict: list[dict] = []
    src_base = os.path.basename(src_name)
    for local_ssr in _iter_local_ssr_files(root_dir):
        try:
            local_size = os.path.getsize(local_ssr)
        except OSError:
            continue
        local_base = os.path.basename(local_ssr)
        meta = load_study_meta(local_ssr)
        src_meta = meta.get("source") if isinstance(meta, dict) and isinstance(meta.get("source"), dict) else None
        entry = {
            "ssr_path": local_ssr,
            "study_dir": os.path.dirname(local_ssr),
            "meta": meta,
        }
        if src_meta:
            m_file = str(src_meta.get("file", ""))
            m_size = int(src_meta.get("size", -1) or -1)
            m_sn = str(src_meta.get("sn", ""))
            m_start = int(src_meta.get("start_unix", 0) or 0)
            same_file = m_file == src_base
            if not same_file and local_base != src_base:
                continue
            sn_ok = (not device_sn) or (not m_sn) or (m_sn == device_sn)
            start_ok = (not start_unix) or (not m_start) or (m_start == int(start_unix))
            if same_file and m_size == int(src_size) and sn_ok and start_ok:
                exact.append(entry)
            else:
                name_conflict.append(entry)
        else:
            if local_base != src_base:
                continue
            if local_size == int(src_size):
                exact.append(entry)
            else:
                name_conflict.append(entry)
    return {"exact": exact, "name_conflict": name_conflict}


def find_studies_by_patient_id(root_dir: str, patient_id: str) -> list[dict]:
    """按病历号（Patient ID）检索本地下载目录下已有的研究记录，按下载/修改时间倒序排列。"""
    pid = (patient_id or "").strip()
    if not pid:
        return []
    found: list[tuple[str, float, dict]] = []
    for local_ssr in _iter_local_ssr_files(root_dir):
        meta = load_study_meta(local_ssr)
        if not isinstance(meta, dict):
            continue
        pat = meta.get("patient") if isinstance(meta.get("patient"), dict) else None
        if not pat:
            continue
        if str(pat.get("id", "")).strip() != pid:
            continue
        src_meta = meta.get("source") if isinstance(meta.get("source"), dict) else {}
        dl_at = str(src_meta.get("downloaded_at", "") or "")
        try:
            mtime = os.path.getmtime(local_ssr)
        except OSError:
            mtime = 0.0
        found.append((dl_at, mtime, {
            "ssr_path": local_ssr,
            "study_dir": os.path.dirname(local_ssr),
            "meta": meta,
            "patient": dict(pat),
        }))
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in found]


def find_patient_id_name_conflict(
    root_dir: str,
    patient_id: str,
    patient_name: str,
    *,
    exclude_ssr_path: Optional[str] = None,
) -> Optional[dict]:
    """检查同一病历号在本地记录中是否已关联了不同姓名（防张冠李戴）。"""
    name = (patient_name or "").strip()
    if not name:
        return None
    excl = os.path.abspath(exclude_ssr_path) if exclude_ssr_path else None
    for entry in find_studies_by_patient_id(root_dir, patient_id):
        if excl and os.path.abspath(entry["ssr_path"]) == excl:
            continue
        existing_name = str(entry["patient"].get("name", "")).strip()
        if existing_name and existing_name != name:
            return entry
    return None


def exact_match_for_patient(exact_matches: list[dict], patient_id: str) -> Optional[dict]:
    """在精确匹配的本地录音列表中查找归属同一病历号的副本。"""
    pid = (patient_id or "").strip()
    if not pid:
        return None
    safe_prefix = _sanitize_folder_part(pid) + "_"
    for entry in exact_matches or []:
        meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else None
        pat = meta.get("patient") if isinstance(meta, dict) and isinstance(meta.get("patient"), dict) else None
        if pat and str(pat.get("id", "")).strip():
            if str(pat.get("id", "")).strip() == pid:
                return entry
            continue
        folder = os.path.basename(entry.get("study_dir") or os.path.dirname(entry.get("ssr_path", "")))
        if safe_prefix != "_" and folder.startswith(safe_prefix):
            return entry
    return None


def download_ssr_to_study(
    src_path: str,
    patient: dict,
    *,
    dst_root: Optional[str] = None,
    overwrite_ssr_path: Optional[str] = None,
    allow_duplicate_same_patient: bool = False,
    device_sn: str = "",
    start_unix: int = 0,
    progress_cb=None,
    cancel_event=None,
    chunk_size: int = 262144,
    settings_path: Optional[str] = None,
) -> str:
    """按方案 B 将设备 `.ssr` 分块下载到本地研究文件夹并写入 `patient.json`。

    方案 A（病历号作为 Patient ID）：同一患者可下载多份不同录音；但同一份录音默认不允许
    用同一病历号重复另存为 `_1` 冗余副本（如需覆盖请传 `overwrite_ssr_path`）。
    """
    pid = str((patient or {}).get("id", "")).strip()
    if not pid:
        raise ValueError("Medical Record ID is required")

    src_name = os.path.basename(src_path)
    total = os.path.getsize(src_path)
    created_new_dir = False
    if overwrite_ssr_path:
        dst = os.path.abspath(overwrite_ssr_path)
        study_dir = os.path.dirname(dst)
        os.makedirs(study_dir, exist_ok=True)
    else:
        target_root = ensure_download_dir(dst_root, settings_path=settings_path)
        if not allow_duplicate_same_patient:
            matches = find_local_study_matches(
                target_root, src_name, total, device_sn=device_sn, start_unix=start_unix,
            )
            dup = exact_match_for_patient(matches["exact"], pid)
            if dup is not None:
                raise FileExistsError(
                    f"Recording already downloaded for Medical Record ID '{pid}': {dup['ssr_path']}"
                )
        base_folder = build_study_dir_name(pid, src_name, str((patient or {}).get("name", "")))
        study_dir = os.path.join(target_root, base_folder)
        idx = 1
        while os.path.exists(study_dir):
            study_dir = os.path.join(target_root, f"{base_folder}_{idx}")
            idx += 1
        os.makedirs(study_dir, exist_ok=False)
        created_new_dir = True
        dst = os.path.join(study_dir, src_name)

    if os.path.abspath(src_path) == os.path.abspath(dst):
        if progress_cb is not None:
            progress_cb(total, total)
        save_study_meta(dst, patient, source={
            "sn": device_sn,
            "file": src_name,
            "size": int(total),
            "start_unix": int(start_unix),
            "downloaded_at": dt.datetime.now().isoformat(timespec="seconds"),
        })
        return dst

    part = dst + ".part"
    copied = 0
    try:
        with open(src_path, "rb") as fs, open(part, "wb") as fd:
            if progress_cb is not None:
                progress_cb(0, total)
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Download cancelled")
                buf = fs.read(chunk_size)
                if not buf:
                    break
                fd.write(buf)
                copied += len(buf)
                if progress_cb is not None:
                    progress_cb(copied, total)
            fd.flush()
            os.fsync(fd.fileno())
        try:
            shutil.copystat(src_path, part)
        except OSError:
            pass
        os.replace(part, dst)
    except Exception:
        try:
            if os.path.exists(part):
                os.remove(part)
        except OSError:
            pass
        if created_new_dir:
            try:
                if os.path.isdir(study_dir) and not os.listdir(study_dir):
                    os.rmdir(study_dir)
            except OSError:
                pass
        raise

    save_study_meta(dst, patient, source={
        "sn": device_sn,
        "file": src_name,
        "size": int(total),
        "start_unix": int(start_unix),
        "downloaded_at": dt.datetime.now().isoformat(timespec="seconds"),
    })
    return dst


def _is_safe_ssr_filename(fn: str) -> bool:
    return bool(
        fn
        and os.path.basename(fn) == fn
        and not fn.startswith(".")
        and "/" not in fn
        and "\\" not in fn
        and ":" not in fn
        and fn.lower().endswith(".ssr")
    )


def erase_sd_via_cdc(
    port: str,
    filenames: Optional[list[str]] = None,
    *,
    reattach: bool = True,
    timeout: float = 4.0,
) -> tuple[int, list[str], int]:
    """通过 USB CDC 指令让 MCU 本地安全擦除 `REC/*.ssr`（配合只读 MSC 单写入者架构）。

    若固件不支持 `CMD_ERASE_REC`（返回 `STATUS_UNSUPPORTED`），抛出 `NotImplementedError`。
    返回 `(deleted_count, errors, free_mb)`。
    """
    if not port or not os.path.exists(port):
        raise OSError(f"Serial port not available: {port}")

    targets: list[str] | None
    if filenames is None:
        targets = None
    else:
        targets = []
        for fn in filenames:
            if not _is_safe_ssr_filename(fn):
                raise ValueError(f"Unsafe filename: {fn}")
            targets.append(fn)
        if not targets:
            return 0, [], 0

    fd = _open_cdc(port)
    seq = 1
    total_deleted = 0
    errors: list[str] = []
    last_free_mb = 0
    try:
        if targets is None:
            payload = struct.pack("<IB", ERASE_MAGIC, 1 if reattach else 0)
            st, pl = _transact(fd, CMD_ERASE_REC, seq, payload, timeout=timeout)
            if st == STATUS_UNSUPPORTED:
                raise NotImplementedError("Device firmware does not support CDC erase")
            if st != 0:
                errors.append(f"erase_all failed (status={st})")
            elif len(pl) >= 6:
                d_cnt, last_free_mb = struct.unpack("<HI", pl[:6])
                total_deleted += int(d_cnt)
        else:
            for idx, name in enumerate(targets):
                do_reattach = reattach and (idx == len(targets) - 1)
                name_b = name.encode("ascii")
                payload = struct.pack("<IB", ERASE_MAGIC, 1 if do_reattach else 0) + name_b
                st, pl = _transact(fd, CMD_ERASE_REC, seq, payload, timeout=timeout)
                seq = (seq + 1) & 0xFF
                if st == STATUS_UNSUPPORTED:
                    raise NotImplementedError("Device firmware does not support CDC erase")
                if st != 0:
                    errors.append(f"{name}: status={st}")
                elif len(pl) >= 6:
                    d_cnt, last_free_mb = struct.unpack("<HI", pl[:6])
                    total_deleted += int(d_cnt)
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    return total_deleted, errors, last_free_mb


def erase_device_recordings(
    port: Optional[str],
    mount_dir: Optional[str],
    filenames: Optional[list[str]] = None,
) -> tuple[int, list[str], bool]:
    """统一擦除入口：优先走 CDC 单写入者擦除；旧固件或无串口时自动回退文件删除。

    返回 `(deleted_count, errors, used_cdc)`。
    """
    if port:
        try:
            deleted, errs, _free_mb = erase_sd_via_cdc(port, filenames=filenames, reattach=True)
            return deleted, errs, True
        except NotImplementedError:
            pass
    if not mount_dir:
        return 0, ["No device mount directory available"], False
    deleted, errs = erase_sd_recordings(mount_dir, filenames=filenames)
    return deleted, errs, False


def erase_sd_recordings(mount_dir: str, filenames: Optional[list[str]] = None) -> tuple[int, list[str]]:
    """安全擦除设备 U 盘 `REC/` 目录下的 `.ssr` 文件（绝不删除非 `.ssr` 文件或 `REC/` 目录本身）。"""
    if not mount_dir or not os.path.isdir(mount_dir):
        raise ValueError(f"Invalid mount directory: {mount_dir}")
    rec_dir = os.path.join(mount_dir, "REC")
    if not os.path.isdir(rec_dir):
        raise ValueError(f"REC directory not found: {rec_dir}")

    targets: list[str] = []
    if filenames is None:
        try:
            names = sorted(os.listdir(rec_dir))
        except OSError as ex:
            return 0, [str(ex)]
        for name in names:
            if name.lower().endswith(".ssr") and not name.startswith("._"):
                targets.append(name)
    else:
        for fn in filenames:
            if os.path.basename(fn) != fn or not fn.lower().endswith(".ssr") or fn.startswith("._"):
                raise ValueError(f"Unsafe filename: {fn}")
            targets.append(fn)

    deleted = 0
    errors: list[str] = []
    for name in targets:
        full = os.path.join(rec_dir, name)
        if not os.path.isfile(full):
            continue
        try:
            os.remove(full)
            deleted += 1
        except OSError as ex:
            errors.append(f"{name}: {ex}")
            continue
        apple_double = os.path.join(rec_dir, f"._{name}")
        if os.path.isfile(apple_double):
            try:
                os.remove(apple_double)
            except OSError:
                pass
    return deleted, errors
