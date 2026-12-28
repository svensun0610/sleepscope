"""
外部设备数据导入注册表：统一的"检测 + 读取"接口，替代单独的"打开 Nox 记录"按钮。

每个设备项：
    detect(path) -> bool      判断给定路径是否是该设备的记录（目录或文件）
    read(path)   -> Recording 读取并返回 Recording

已实现的设备用真实的 detect/read 函数；尚未实现的厂商先占位（detect/read 为 None），
在界面上置灰显示"暂不支持"，方便社区贡献者认领实现——详见 README 的 Roadmap。
"""
from __future__ import annotations

from . import compumedics, nox, philips, ssr


def _nox_detect(path):
    return nox.is_nox_dir(path)


def _nox_read(path):
    return nox.read_nox(path)


def _ssr_detect(path):
    return ssr.is_ssr_file(path)


def _ssr_read(path):
    return ssr.read_ssr(path)


def _compumedics_detect(path):
    return compumedics.is_compumedics_dir(path)


def _compumedics_read(path):
    return compumedics.read_compumedics(path)


def _philips_detect(path):
    return philips.is_philips_dir(path)


def _philips_read(path):
    return philips.read_philips(path)


DEVICE_IMPORTERS = {
    "sleepscreen": {
        "label": "SleepScreen V1 (.ssr)",
        "detect": _ssr_detect,
        "read": _ssr_read,
        "picks_folder": False,
    },
    "nox": {
        "label": "Nox (T3 / A1)",
        "detect": _nox_detect,
        "read": _nox_read,
        "picks_folder": True,
    },
    "compumedics": {
        "label": "Compumedics (ProFusion EDF + XML)",
        "detect": _compumedics_detect,
        "read": _compumedics_read,
        "picks_folder": True,
    },
    "philips": {
        "label": "Philips Respironics (.rml + .edf)",
        "detect": _philips_detect,
        "read": _philips_read,
        "picks_folder": True,
    },
    "somnomedics": {
        "label": "SOMNOmedics",
        "detect": None,
        "read": None,
        "picks_folder": True,
    },
    "embla": {
        "label": "Embla / Natus",
        "detect": None,
        "read": None,
        "picks_folder": True,
    },
}


def is_implemented(device_id: str) -> bool:
    item = DEVICE_IMPORTERS.get(device_id)
    return bool(item and item.get("detect") and item.get("read"))


def implemented_devices() -> dict:
    return {k: v for k, v in DEVICE_IMPORTERS.items() if is_implemented(k)}
