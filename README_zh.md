[English](README.md)

# SleepScope 睡眠监测分析软件

桌面端 PSG / HSAT 睡眠监测数据浏览与人工判读工具：支持标准 EDF/EDF+ 及可扩展的外部睡眠/
呼吸设备数据导入、多通道波形浏览、手动判读、PDF 报告生成，支持通过标准插件接口接入自动
判读算法。

内置一个基础分析器（公开标准方法：SpO2 ODI 定义、简单心率估计），可直接跑通"打开数据→
自动分析→生成报告"的完整流程；如需更高精度的判读算法（呼吸事件检测、睡眠分期等），可以
接入遵循同一接口的扩展分析插件（见下文"分析插件接口"一节）。

![总览图与多通道波形浏览](docs/screenshot_overview_waveform.png)

## 安装与运行

支持 Windows / macOS / Linux（GUI 基于 PySide6/Qt，跨平台）。

```bash
git clone https://github.com/svensun0610/sleepscope.git
cd sleepscope
python -m venv .venv
# Windows: .venv\Scripts\activate　|　macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

```bash
python run.py --demo         # 打开界面并加载演示数据
python run.py 某文件.edf      # 打开真实数据
```

打包成 exe（Windows）：`pip install pyinstaller` → `pyinstaller -w -n SleepScope run.py`

开发/贡献前建议先跑一遍测试：
```bash
pip install -e ".[dev]"
pytest tests/ -v
```

## 功能

| 模块 | 内容 |
|---|---|
| 数据 | EDF/EDF+ 读写（纯 numpy 实现，支持 EDF+ 注释），自动识别通道角色，可手动映射；支持直接读取 Nox (T3/A1) 原始记录文件夹并转换为 EDF+ |
| 波形 | 多通道同步浏览，窗口 10 s–30 min，min/max 降采样保证大文件也流畅，显示滤波（带通 + 50 Hz 陷波），增益调节，30 s 帧分隔线 |
| 总览 | 整夜睡眠图（彩色分期）、事件栅格、SpO2、心率，点击跳转，当前窗口高亮 |
| 事件编辑 | 拖拽波形新增事件、右键删除/改类型、事件列表双击跳转，修改后指标实时重算 |
| 人工分期 | 按 W/1/2/3/R 键逐帧判读，自动前进 |
| 报告 | PDF：睡眠结构、呼吸、血氧、体位、觉醒/PLM/鼾声/心率、趋势总览图、事件列表、医师意见；判读结果 JSON 保存/加载；事件 CSV 导出 |

## 支持的数据格式与设备（Supported Formats & Devices）

| 格式 / 设备类别 | 状态 | 说明 |
|---|---|---|
| EDF / EDF+（国际通用标准） | ✅ 已支持 | 纯 numpy 读写，兼容绝大多数 PSG/HSAT 导出文件 |
| Nox (T3 / A1) | ✅ 已支持 | 第三方数据互通导入 & 导出标准 EDF+ |
| ResMed CPAP (EDF+) | 🚧 计划中 | 家用呼吸机 SD 卡导入与多晚趋势 |
| 血氧仪 / 穿戴设备 (CSV) | 🚧 计划中 | 通用 CSV 血氧/心率同轴叠加 |
| Compumedics / Philips / SOMNOmedics / Embla / BMC | 🙋 欢迎 PR | 前四家已在 `sleepscope/io/devices.py` 预留插件接口，BMC 同样欢迎贡献 |

## 分析插件接口

具体判读算法（呼吸事件检测、睡眠分期、血氧分析、觉醒/腿动/鼾声/心率/体位检测等）通过
`sleepscope/analysis/backend.py` 定义的插件接口加载，接口稳定、边界清晰，扩展分析插件
可以独立迭代、独立发版，不影响本仓库。

未安装扩展分析插件时，软件界面、数据读写、手动判读、报告生成等功能均可正常使用；执行
"自动分析"时会使用内置的基础分析器（见下），或提示安装扩展插件以获得更高精度的判读结果。

## 内置基础分析器

`sleepscope/basic_analyzer.py` 实现了不依赖任何外部插件的基础判读：
- 血氧：均值/最低值统计，标准 ODI 定义（下降 ≥3% 后回升，持续 ≥10s）
- 心率：ECG 用简单峰值检测估计 R-R 间期；Pulse（已是数值心率的通道）直接取生理范围内统计

这些都是公开发表的标准方法，适合快速验证、教学演示和框架自测，不代表专门针对人工判读
数据调参、验证过的检测精度。

## 验证建议

1. 用自己的 PSG/HSAT 数据或标准数据集（如 PhysioNet Sleep-EDF、UCDDB）验证分期/事件检测效果。
2. 对比人工判读结果，关注 Bland–Altman 一致性分析和事件级 F1。

> 本软件处于研发阶段，仅供个人参考与科研使用，**不是医疗器械，不可用于临床诊断**。
> 临床使用需要通过医疗器械注册（NMPA/FDA）并完成相应的临床验证流程。
>
> "Nox"、"Noxturnal" 为 Nox Medical 的商标。本项目对 Nox 原始记录格式的读取是独立实现的
> 第三方数据互通工具，与 Nox Medical 无任何官方关联或授权。

## License

详见 [LICENSE](LICENSE)。
