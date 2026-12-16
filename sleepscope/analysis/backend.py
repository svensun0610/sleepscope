"""
算法插件接口：开源框架通过这里加载可选的扩展分析插件（如 sleepscope_algo），
两者之间只通过本模块暴露的函数/模块对象交互。

设计目的：扩展分析插件（respiratory/staging/oximetry/events_misc/advanced/engines）
可以独立迭代、独立发版，只要不破坏这里引用的函数签名，框架这边完全不用跟着改。

未安装扩展分析插件时，load_backend() 抛出 BackendNotAvailable，
上层（GUI/pipeline）应捕获并提示用户改用内置基础分析器或安装扩展插件，而不是让程序崩溃。
"""
from __future__ import annotations

import importlib


class BackendNotAvailable(RuntimeError):
    """扩展分析插件（sleepscope_algo）未安装或加载失败时抛出。"""


_cache = {}


def load_backend():
    """加载并返回扩展分析插件的子模块集合。结果会被缓存，只加载一次。"""
    if "backend" in _cache:
        return _cache["backend"]
    try:
        algo = importlib.import_module("sleepscope_algo")
    except ImportError as ex:
        raise BackendNotAvailable(
            "未找到 sleepscope_algo（扩展分析插件）。本开源版本内置数据读写、"
            "界面、报告框架和基础分析器；呼吸事件/睡眠分期/血氧等更高精度的判读算法"
            "可以通过独立的扩展分析插件接入，需要单独安装才能使用。"
        ) from ex
    _cache["backend"] = algo
    return algo


def is_available() -> bool:
    try:
        load_backend()
        return True
    except BackendNotAvailable:
        return False
