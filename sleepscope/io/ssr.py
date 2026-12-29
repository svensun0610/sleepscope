"""SleepScreen V1 `.ssr` v1 原始记录文件直读解析器。

格式规范（SleepScreen V1 `.ssr` v1 封装）：
- 严格 512 B 小端 packed 扇区对齐：SSR1 会话头 + 0xA55A 数据块 × N + SSRE 会话尾（掉电可缺失）
- 每个块尾部 4 B 为 IEEE CRC32（覆盖前 508 B）
- 支持多样本打包记录 `ch(u8) | count(u8) | t_first_rel_ms(u16) | count × elem`
- 直读还原物理量 float64 数组，保留 LDC1612 28-bit 精度与血氧状态/脱落伪迹标记
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import struct
import zlib

import numpy as np

from ..model import Event, Recording, Signal

_log = logging.getLogger(__name__)

SSR_HDR_MAGIC = b"SSR1"
SSR_END_MAGIC = b"SSRE"
SSR_SUPPORTED_VERSION = 1
SSR_BLK_MAGIC = 0xA55A
SSR_BLK_SIZE = 512
SSR_BLK_HDR_SIZE = 12
SSR_BLK_CRC_OFF = 508

# 通道 ID
CH_FLOW = 0x01
CH_RIP_CHEST = 0x02
CH_RIP_ABD = 0x03
CH_IMU = 0x04
CH_OXI_VAL = 0x05
CH_OXI_PLETH = 0x06
CH_MIC_ENV = 0x07
CH_SYS = 0x08
CH_EVENT = 0xF0

# 血氧状态位掩码
OXI_FLAG_FINGER_OUT = 0x01
OXI_FLAG_ARTIFACT = 0x02
OXI_FLAG_OUT_OF_TRACK = 0x04
OXI_FLAG_LOW_PERF = 0x08
OXI_FLAG_PROBE_ERR = 0x10
OXI_FLAG_VALID = 0x20

OXI_BAD_ARTIFACT_MASK = OXI_FLAG_FINGER_OUT | OXI_FLAG_PROBE_ERR | OXI_FLAG_ARTIFACT
OXI_BAD_VALUE_MASK = OXI_FLAG_FINGER_OUT | OXI_FLAG_PROBE_ERR

_HDR_FMT = "<4sHHIBBHII16sBB16sBBHHHHHHHBBHHHBB"
_FTR_FMT = "<4sIIIII"
_BLK_FMT = "<HIIH"
_OXI_VAL_FMT = "<BHBBB"
_SYS_FMT = "<HBBhhI"
_EVENT_FMT = "<B3xI"


def _check_crc32(blk: bytes) -> bool:
    if len(blk) != SSR_BLK_SIZE:
        return False
    expected = struct.unpack_from("<I", blk, SSR_BLK_CRC_OFF)[0]
    actual = zlib.crc32(blk[:SSR_BLK_CRC_OFF]) & 0xFFFFFFFF
    return actual == expected


def is_ssr_file(path: str) -> bool:
    """判断给定路径是否为 `.ssr` v1 文件（魔数 `SSR1` 且至少 512 B）。"""
    if not path or not os.path.isfile(path):
        return False
    try:
        if os.path.getsize(path) < SSR_BLK_SIZE:
            return False
        with open(path, "rb") as f:
            return f.read(4) == SSR_HDR_MAGIC
    except OSError:
        return False


def parse_ssr_header(blk: bytes) -> dict:
    """解析 512 B `SSR1` 会话头并校验 CRC32。"""
    if len(blk) != SSR_BLK_SIZE or blk[:4] != SSR_HDR_MAGIC:
        raise ValueError("不是有效的 SSR1 会话头")
    if not _check_crc32(blk):
        raise ValueError("SSR1 会话头 CRC32 校验失败")

    vals = struct.unpack_from(_HDR_FMT, blk, 0)
    (
        _magic, version, hdr_size, start_unix, time_valid, hw_rev, session_seq,
        fw_version, boot_count, device_sn, enc_algo, enc_flags, nonce,
        flow_sensor, oxi_proto, flow_scale_factor, flow_fs_hz, rip_fs_hz,
        imu_fs_hz, imu_acc_ug_per_lsb, imu_gyro_mdps_per_lsb_x1000,
        oxi_pleth_fs_hz, oxi_pleth_width, mic_fs_hz,
        ldc_rcount, ldc_settle, ldc_clkdiv, ldc_idrive0, ldc_idrive1,
    ) = vals

    if version < 1 or version > SSR_SUPPORTED_VERSION:
        raise ValueError(f"不支持的 .ssr 格式版本（v{version}，当前仅支持 v{SSR_SUPPORTED_VERSION}）")
    if enc_algo != 0:
        raise ValueError(f"暂不支持加密的 .ssr 文件（enc_algo={enc_algo}）")

    return {
        "version": version,
        "hdr_size": hdr_size,
        "start_unix": start_unix,
        "time_valid": time_valid,
        "hw_rev": hw_rev,
        "session_seq": session_seq,
        "fw_version": fw_version,
        "boot_count": boot_count,
        "device_sn": device_sn.rstrip(b"\x00").decode("ascii", errors="replace"),
        "enc_algo": enc_algo,
        "enc_flags": enc_flags,
        "nonce": nonce,
        "flow_sensor": flow_sensor,
        "oxi_proto": oxi_proto,
        "flow_scale_factor": flow_scale_factor,
        "flow_fs_hz": flow_fs_hz or 100,
        "rip_fs_hz": rip_fs_hz or 25,
        "imu_fs_hz": imu_fs_hz or 52,
        "imu_acc_ug_per_lsb": imu_acc_ug_per_lsb or 61,
        "imu_gyro_mdps_per_lsb_x1000": imu_gyro_mdps_per_lsb_x1000 or 4375,
        "oxi_pleth_fs_hz": oxi_pleth_fs_hz or 75,
        "oxi_pleth_width": oxi_pleth_width if oxi_pleth_width in (1, 2) else 1,
        "mic_fs_hz": mic_fs_hz or 10,
        "ldc_rcount": ldc_rcount,
        "ldc_settle": ldc_settle,
        "ldc_clkdiv": ldc_clkdiv,
        "ldc_idrive0": ldc_idrive0,
        "ldc_idrive1": ldc_idrive1,
    }


def parse_ssr_footer(blk: bytes) -> dict:
    """解析 512 B `SSRE` 会话尾并校验 CRC32。"""
    if len(blk) != SSR_BLK_SIZE or blk[:4] != SSR_END_MAGIC:
        raise ValueError("不是有效的 SSRE 会话尾")
    if not _check_crc32(blk):
        raise ValueError("SSRE 会话尾 CRC32 校验失败")
    _magic, total_blocks, duration_ms, end_unix, dropped_samples, write_err = struct.unpack_from(_FTR_FMT, blk, 0)
    return {
        "total_blocks": total_blocks,
        "duration_ms": duration_ms,
        "end_unix": end_unix,
        "dropped_samples": dropped_samples,
        "write_err": write_err,
    }


def quick_ssr_summary(path: str) -> dict:
    """快速读取 `.ssr` 文件头与尾块摘要（仅读最多 1 KB），供设备弹窗展示录制时长。"""
    out = {"duration_s": None, "time_valid": False, "has_footer": False, "start_unix": 0}
    try:
        sz = os.path.getsize(path)
        if sz < SSR_BLK_SIZE:
            return out
        with open(path, "rb") as f:
            hdr_blk = f.read(SSR_BLK_SIZE)
            hdr = parse_ssr_header(hdr_blk)
            out["time_valid"] = bool(hdr["time_valid"])
            out["start_unix"] = int(hdr["start_unix"])
            if sz >= SSR_BLK_SIZE * 2:
                f.seek(sz - SSR_BLK_SIZE)
                ftr_blk = f.read(SSR_BLK_SIZE)
                if ftr_blk[:4] == SSR_END_MAGIC and _check_crc32(ftr_blk):
                    ftr = parse_ssr_footer(ftr_blk)
                    out["has_footer"] = True
                    out["duration_s"] = ftr["duration_ms"] / 1000.0
    except (OSError, ValueError, struct.error) as ex:
        _log.debug("Failed to read SSR summary for %s: %s", path, ex)
    return out


def _expand_record_stream(recs: list[tuple[int, int, list]], fs: float) -> tuple[np.ndarray, list]:
    """按记录起始时间展开样本时间戳（单位：ms），自适应小幅轮询抖动避免假 NaN 孔洞。"""
    recs.sort(key=lambda r: r[0])
    nominal_dt_ms = 1000.0 / float(fs) if fs > 0 else 1000.0
    t_list: list[float] = []
    v_list: list = []
    n_recs = len(recs)
    for idx, (t_first, count, vals) in enumerate(recs):
        step_ms = nominal_dt_ms
        if idx + 1 < n_recs and count > 0:
            delta = recs[idx + 1][0] - t_first
            if 0 < delta <= 3.0 * count * nominal_dt_ms:
                step_ms = float(delta) / float(count)
        for i, val in enumerate(vals):
            t_list.append(float(t_first) + i * step_ms)
            v_list.append(val)
    return np.asarray(t_list, dtype=np.float64), v_list


def _resample_uniform(t_sec: np.ndarray, values: np.ndarray, duration: float, fs: float,
                      nearest: bool = False) -> np.ndarray:
    """把带时间戳样本重建为 [0, duration] 的均匀网格，真实断流空隙填 NaN。"""
    n_out = max(1, int(np.ceil(duration * fs)))
    out = np.full(n_out, np.nan, dtype=np.float64)
    if len(t_sec) == 0:
        return out

    order = np.argsort(t_sec, kind="mergesort")
    ts = t_sec[order]
    vs = values[order]

    # 去重完全相同的时间戳（保留最后一条）
    keep = np.empty(len(ts), dtype=bool)
    keep[-1] = True
    keep[:-1] = ts[:-1] != ts[1:]
    ts = ts[keep]
    vs = vs[keep]
    if len(ts) == 0:
        return out

    gap_thr = max(0.5, 4.0 / float(fs)) if fs > 0 else 2.0
    split_idx = np.where(np.diff(ts) > gap_thr)[0] + 1
    seg_starts = np.concatenate(([0], split_idx))
    seg_ends = np.concatenate((split_idx, [len(ts)]))

    for s, e in zip(seg_starts, seg_ends):
        t_seg = ts[s:e]
        v_seg = vs[s:e]
        i0 = max(0, int(np.floor(t_seg[0] * fs)))
        i1 = min(n_out, int(np.ceil(t_seg[-1] * fs)) + 1)
        if i1 <= i0:
            continue
        grid = np.arange(i0, i1, dtype=np.float64) / float(fs)
        if len(t_seg) == 1:
            out[i0:i1] = v_seg[0]
        elif nearest:
            pos = np.searchsorted(t_seg, grid, side="left")
            pos = np.clip(pos, 0, len(t_seg) - 1)
            prev = np.clip(pos - 1, 0, len(t_seg) - 1)
            choose_prev = np.abs(t_seg[prev] - grid) <= np.abs(t_seg[pos] - grid)
            pick = np.where(choose_prev, prev, pos)
            out[i0:i1] = v_seg[pick]
        else:
            valid = np.isfinite(v_seg)
            if valid.all():
                out[i0:i1] = np.interp(grid, t_seg, v_seg)
            elif valid.any():
                # 仅在有效点上插值，并把原本 NaN 样本附近的网格点还原为 NaN
                interp_v = np.interp(grid, t_seg[valid], v_seg[valid])
                bad_mask = np.interp(grid, t_seg, (~valid).astype(np.float64)) > 0.5
                interp_v[bad_mask] = np.nan
                out[i0:i1] = interp_v
    return out


def _ldc_raw32_to_khz(raw32: int, clkdiv: int) -> float:
    if (raw32 & 0xE0000000) != 0:
        return np.nan
    data28 = raw32 & 0x0FFFFFFF
    if data28 == 0:
        return np.nan
    fin_div = ((clkdiv >> 12) & 0x0F) or 2
    fref_div = (clkdiv & 0x03FF) or 2
    fref_khz = 40000.0 / float(fref_div)
    return (float(fin_div) * fref_khz * float(data28)) / float(1 << 28)


DEFAULT_HIDDEN_IMU_CHANNELS = (
    "Accel X", "Accel Y", "Accel Z", "Gyro X", "Gyro Y", "Gyro Z",
)


def _derive_position_from_acc(
    ax: np.ndarray, ay: np.ndarray, az: np.ndarray, fs_imu: float, max_t_sec: float
) -> np.ndarray:
    """由三轴加速度计估算 1 Hz 体位编码（占位算法，待装盒实戴标定坐标系后替换）。

    编码与 SleepScope 标准 `POSITIONS` 一致：
      0=仰卧 (Supine), 1=左侧 (Left), 2=右侧 (Right), 3=俯卧 (Prone), 4=直立 (Upright)
    无有效加速度样本的秒填 NaN。
    """
    n_sec = max(1, int(np.ceil(max_t_sec)))
    out = np.full(n_sec, np.nan, dtype=np.float64)
    if fs_imu <= 0 or len(ax) == 0:
        return out
    n_samp = min(len(ax), len(ay), len(az))
    for s in range(n_sec):
        i0 = int(round(s * fs_imu))
        i1 = int(round((s + 1) * fs_imu))
        if i0 >= n_samp:
            break
        i1 = min(i1, n_samp)
        if i1 <= i0:
            i1 = min(i0 + 1, n_samp)
        sx, sy, sz = ax[i0:i1], ay[i0:i1], az[i0:i1]
        ok = np.isfinite(sx) & np.isfinite(sy) & np.isfinite(sz)
        if not ok.any():
            continue
        mx = float(np.median(sx[ok]))
        my = float(np.median(sy[ok]))
        mz = float(np.median(sz[ok]))
        if abs(my) >= 0.7:
            out[s] = 4.0  # 直立（占位）
        elif mz >= 0.5:
            out[s] = 0.0  # 仰卧
        elif mz <= -0.5:
            out[s] = 3.0  # 俯卧
        elif mx >= 0.0:
            out[s] = 1.0  # 左侧
        else:
            out[s] = 2.0  # 右侧
    return out


def _merge_flag_artifacts(t_sec: np.ndarray, flags: np.ndarray, spo2_bad: np.ndarray, fs: float) -> list[Event]:
    if len(t_sec) == 0:
        return []
    bad = spo2_bad | ((flags & (OXI_FLAG_PROBE_ERR | OXI_FLAG_ARTIFACT)) != 0)
    if not bad.any():
        return []
    step = 1.0 / float(fs) if fs > 0 else 1.0
    events: list[Event] = []
    start_idx = None
    for i, is_bad in enumerate(bad):
        if is_bad and start_idx is None:
            start_idx = i
        elif not is_bad and start_idx is not None:
            t0 = float(t_sec[start_idx])
            dur = max(step, float(t_sec[i - 1] - t0 + step))
            events.append(Event("Artifact", t0, dur, "spo2", {"source": "ssr_oxi_flags"}))
            start_idx = None
    if start_idx is not None:
        t0 = float(t_sec[start_idx])
        dur = max(step, float(t_sec[-1] - t0 + step))
        events.append(Event("Artifact", t0, dur, "spo2", {"source": "ssr_oxi_flags"}))
    return events


def read_ssr(path: str) -> Recording:
    """读取 `.ssr` v1 文件并返回 `Recording` 对象（附带 `rec.ssr_meta`）。"""
    with open(path, "rb") as f:
        raw = f.read()

    if len(raw) < SSR_BLK_SIZE:
        raise ValueError(f"文件过短（{len(raw)} B），不是有效的 .ssr 文件")

    hdr = parse_ssr_header(raw[:SSR_BLK_SIZE])
    pleth_width = hdr["oxi_pleth_width"]
    elem_sizes = {
        CH_FLOW: 2,
        CH_RIP_CHEST: 4,
        CH_RIP_ABD: 4,
        CH_IMU: 12,
        CH_OXI_VAL: 6,
        CH_OXI_PLETH: pleth_width,
        CH_MIC_ENV: 4,
        CH_SYS: 12,
        CH_EVENT: 8,
    }

    recs_by_ch: dict[int, list[tuple[int, int, list]]] = {ch: [] for ch in elem_sizes}
    footer = None
    data_blocks = 0
    corrupt_blocks = 0
    min_t_ms: int | None = None
    max_t_ms: int | None = None

    n_full_blocks = len(raw) // SSR_BLK_SIZE
    for bi in range(1, n_full_blocks):
        blk = raw[bi * SSR_BLK_SIZE: (bi + 1) * SSR_BLK_SIZE]
        if blk[:4] == SSR_END_MAGIC:
            if _check_crc32(blk):
                footer = parse_ssr_footer(blk)
            else:
                corrupt_blocks += 1
            continue
        magic, _seq, t0_ms, used = struct.unpack_from(_BLK_FMT, blk, 0)
        if magic != SSR_BLK_MAGIC or used > (SSR_BLK_CRC_OFF - SSR_BLK_HDR_SIZE) or not _check_crc32(blk):
            corrupt_blocks += 1
            continue

        data_blocks += 1
        pos = SSR_BLK_HDR_SIZE
        end = SSR_BLK_HDR_SIZE + used
        while pos + 4 <= end:
            ch, count, t_rel = struct.unpack_from("<BBH", blk, pos)
            pos += 4
            es = elem_sizes.get(ch)
            if es is None or count == 0:
                break
            payload_len = count * es
            if pos + payload_len > end:
                break

            t_first = t0_ms + t_rel
            vals = []
            if ch == CH_FLOW:
                vals = list(struct.unpack_from(f"<{count}h", blk, pos))
            elif ch in (CH_RIP_CHEST, CH_RIP_ABD):
                vals = list(struct.unpack_from(f"<{count}I", blk, pos))
            elif ch == CH_IMU:
                vals = [struct.unpack_from("<6h", blk, pos + k * 12) for k in range(count)]
            elif ch == CH_OXI_VAL:
                vals = [struct.unpack_from(_OXI_VAL_FMT, blk, pos + k * 6) for k in range(count)]
            elif ch == CH_OXI_PLETH:
                if es == 2:
                    vals = list(struct.unpack_from(f"<{count}H", blk, pos))
                else:
                    vals = list(struct.unpack_from(f"<{count}B", blk, pos))
            elif ch == CH_MIC_ENV:
                vals = [struct.unpack_from("<2h", blk, pos + k * 4) for k in range(count)]
            elif ch == CH_SYS:
                vals = [struct.unpack_from(_SYS_FMT, blk, pos + k * 12) for k in range(count)]
            elif ch == CH_EVENT:
                vals = [struct.unpack_from(_EVENT_FMT, blk, pos + k * 8) for k in range(count)]

            pos += payload_len
            recs_by_ch[ch].append((t_first, count, vals))
            if min_t_ms is None or t_first < min_t_ms:
                min_t_ms = t_first
            if max_t_ms is None or t_first > max_t_ms:
                max_t_ms = t_first

    # 预展开时间戳，计算总时长
    ch_fs = {
        CH_FLOW: float(hdr["flow_fs_hz"]),
        CH_RIP_CHEST: float(hdr["rip_fs_hz"]),
        CH_RIP_ABD: float(hdr["rip_fs_hz"]),
        CH_IMU: float(hdr["imu_fs_hz"]),
        CH_OXI_VAL: 1.0,
        CH_OXI_PLETH: float(hdr["oxi_pleth_fs_hz"]),
        CH_MIC_ENV: float(hdr["mic_fs_hz"]),
        CH_SYS: 1.0 / 60.0,
        CH_EVENT: 1.0,
    }
    expanded: dict[int, tuple[np.ndarray, list]] = {}
    t_origin_ms = float(min_t_ms) if min_t_ms is not None else 0.0
    max_t_sec = 0.0
    for ch, recs in recs_by_ch.items():
        if not recs:
            continue
        ts_ms, vals = _expand_record_stream(recs, ch_fs[ch])
        ts_sec = (ts_ms - t_origin_ms) / 1000.0
        expanded[ch] = (ts_sec, vals)
        if len(ts_sec):
            end_sec = float(ts_sec[-1])
            if end_sec > max_t_sec:
                max_t_sec = end_sec

    if footer is not None and footer["duration_ms"] > 0:
        max_t_sec = max(max_t_sec, footer["duration_ms"] / 1000.0)

    signals: dict[str, Signal] = {}
    annotations: list[Event] = []
    sys_samples: list[dict] = []

    def _empty(fs: float) -> np.ndarray:
        return np.full(max(1, int(np.ceil(max_t_sec * fs))), np.nan, dtype=np.float64)

    # 始终按临床顺序创建 SleepScreen V1 全套 14 路标准通道；未接入/无信号的通道填全 NaN
    # 0x01 FLOW -> Nasal Pressure
    fs_flow = ch_fs[CH_FLOW]
    if hdr["flow_sensor"] == 1:
        flow_unit = "Pa"
    elif hdr["flow_sensor"] == 2:
        flow_unit = "Pa"
    else:
        flow_unit = "cnt"
    if CH_FLOW in expanded:
        ts, vals = expanded[CH_FLOW]
        arr = np.asarray(vals, dtype=np.float64)
        if hdr["flow_sensor"] == 1:
            arr = arr / float(hdr["flow_scale_factor"] or 60)
        elif hdr["flow_sensor"] == 2:
            arr = arr / 10.0
        flow_data = _resample_uniform(ts, arr, max_t_sec, fs_flow)
    else:
        flow_data = _empty(fs_flow)
    signals["Nasal Pressure"] = Signal("Nasal Pressure", flow_data, fs_flow, flow_unit)

    # 0x02 / 0x03 RIP -> Thorax RIP / Abdomen RIP
    clkdiv = hdr["ldc_clkdiv"]
    fs_rip = ch_fs[CH_RIP_CHEST]
    for ch, name in ((CH_RIP_CHEST, "Thorax RIP"), (CH_RIP_ABD, "Abdomen RIP")):
        if ch in expanded:
            ts, vals = expanded[ch]
            arr = np.asarray([_ldc_raw32_to_khz(v, clkdiv) for v in vals], dtype=np.float64)
            rip_data = _resample_uniform(ts, arr, max_t_sec, fs_rip)
        else:
            rip_data = _empty(fs_rip)
        signals[name] = Signal(name, rip_data, fs_rip, "kHz")

    # 0x05 OXI_VAL -> SpO2 / Pulse（以数值哨兵为准，避免旧版固件 GPRF 误标覆盖有效值）
    if CH_OXI_VAL in expanded:
        ts, vals = expanded[CH_OXI_VAL]
        spo2 = np.asarray([v[0] for v in vals], dtype=np.float64)
        pr = np.asarray([v[1] for v in vals], dtype=np.float64)
        flags = np.asarray([v[3] for v in vals], dtype=np.uint8)
        spo2_bad = (spo2 == 255) | (spo2 > 100)
        pr_bad = (pr == 65535) | (pr == 0)
        spo2[spo2_bad] = np.nan
        pr[pr_bad] = np.nan
        spo2_data = _resample_uniform(ts, spo2, max_t_sec, 1.0, nearest=True)
        pulse_data = _resample_uniform(ts, pr, max_t_sec, 1.0, nearest=True)
        annotations.extend(_merge_flag_artifacts(ts, flags, spo2_bad, 1.0))
    else:
        spo2_data = _empty(1.0)
        pulse_data = _empty(1.0)
    signals["SpO2"] = Signal("SpO2", spo2_data, 1.0, "%")
    signals["Pulse"] = Signal("Pulse", pulse_data, 1.0, "bpm")

    # 0x06 OXI_PLETH -> Pleth
    fs_p = ch_fs[CH_OXI_PLETH]
    if CH_OXI_PLETH in expanded:
        ts, vals = expanded[CH_OXI_PLETH]
        arr = np.asarray(vals, dtype=np.float64)
        pleth_data = _resample_uniform(ts, arr, max_t_sec, fs_p)
    else:
        pleth_data = _empty(fs_p)
    signals["Pleth"] = Signal("Pleth", pleth_data, fs_p, "")

    # 0x07 MIC_ENV (主通道 Snore dB)
    fs_m = ch_fs[CH_MIC_ENV]
    if CH_MIC_ENV in expanded:
        ts, vals = expanded[CH_MIC_ENV]
        mat = np.asarray(vals, dtype=np.float64)
        snore_data = _resample_uniform(ts, mat[:, 0] / 10.0, max_t_sec, fs_m)
        mic_peak_data = _resample_uniform(ts, mat[:, 1] / 10.0, max_t_sec, fs_m)
    else:
        snore_data = _empty(fs_m)
        mic_peak_data = _empty(fs_m)
    signals["Snore dB"] = Signal("Snore dB", snore_data, fs_m, "dBFS")

    # 0x04 IMU (原始 LSB 无损换算) + 占位 1 Hz 体位通道
    fs_imu = ch_fs[CH_IMU]
    imu_sigs: dict[str, Signal] = {}
    if CH_IMU in expanded:
        ts, vals = expanded[CH_IMU]
        mat = np.asarray(vals, dtype=np.float64)
        acc_scale = float(hdr["imu_acc_ug_per_lsb"]) * 1e-6
        gyro_scale = float(hdr["imu_gyro_mdps_per_lsb_x1000"]) * 1e-6
        acc_arrs = []
        for idx, axis in enumerate(("X", "Y", "Z")):
            nm = f"Accel {axis}"
            a = _resample_uniform(ts, mat[:, idx] * acc_scale, max_t_sec, fs_imu)
            acc_arrs.append(a)
            imu_sigs[nm] = Signal(nm, a, fs_imu, "g")
        for idx, axis in enumerate(("X", "Y", "Z")):
            nm = f"Gyro {axis}"
            imu_sigs[nm] = Signal(nm, _resample_uniform(ts, mat[:, 3 + idx] * gyro_scale, max_t_sec, fs_imu), fs_imu, "dps")
        pos_data = _derive_position_from_acc(acc_arrs[0], acc_arrs[1], acc_arrs[2], fs_imu, max_t_sec)
    else:
        for axis in ("X", "Y", "Z"):
            nm = f"Accel {axis}"
            imu_sigs[nm] = Signal(nm, _empty(fs_imu), fs_imu, "g")
        for axis in ("X", "Y", "Z"):
            nm = f"Gyro {axis}"
            imu_sigs[nm] = Signal(nm, _empty(fs_imu), fs_imu, "dps")
        pos_data = _empty(1.0)

    signals["Position"] = Signal("Position", pos_data, 1.0, "code")
    signals.update(imu_sigs)
    signals["Mic Peak dB"] = Signal("Mic Peak dB", mic_peak_data, fs_m, "dBFS")

    present_channels = [name for name, sig in signals.items() if np.any(np.isfinite(sig.data))]

    # 0x08 SYS（放入元数据，不污染波形画布）
    if CH_SYS in expanded:
        ts, vals = expanded[CH_SYS]
        for t_s, v in zip(ts, vals):
            bat_mv, bat_soc, chg_flags, imu_temp10, flow_temp10, dropped = v
            sys_samples.append({
                "t_s": float(t_s),
                "bat_mv": int(bat_mv),
                "bat_soc": int(bat_soc),
                "chg_flags": int(chg_flags),
                "imu_temp_c": None if imu_temp10 == 0x7FFF else imu_temp10 / 10.0,
                "flow_temp_c": None if flow_temp10 == 0x7FFF else flow_temp10 / 10.0,
                "dropped_samples": int(dropped),
            })

    # 0xF0 EVENT
    if CH_EVENT in expanded:
        ts, vals = expanded[CH_EVENT]
        for t_s, (code, arg) in zip(ts, vals):
            annotations.append(Event("Manual", float(t_s), 1.0, "", {"code": int(code), "arg": int(arg)}))

    annotations.sort(key=lambda e: e.start)

    start_time = None
    if hdr["time_valid"] == 1 and hdr["start_unix"] > 0:
        start_time = dt.datetime.fromtimestamp(hdr["start_unix"])

    rec = Recording(signals, start_time, path, annotations, patient="")
    rec.ssr_meta = {
        "header": hdr,
        "footer": footer,
        "has_footer": footer is not None,
        "corrupt_blocks": corrupt_blocks,
        "data_blocks": data_blocks,
        "time_valid": bool(hdr["time_valid"]),
        "sys_samples": sys_samples,
        "present_channels": present_channels,
        "default_hidden_channels": list(DEFAULT_HIDDEN_IMU_CHANNELS),
    }
    return rec
