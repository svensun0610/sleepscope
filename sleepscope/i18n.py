"""
轻量字典式界面多语言支持（不依赖 Qt Linguist 工具链）。

用法：
    from .i18n import tr, set_language, get_language
    tb.addAction(tr("Open"), self.open_file)

设计：
- 所有界面字符串用【英文原文本身】做 key，而不是抽象代码（如 "menu.open"）——
  这样即使某个翻译缺失，界面上退化显示的也是看得懂的英文，不会出现裸 key。
- 默认语言是英文（English-first，适配开源发布后的国际贡献者）。
- 新增一种语言：在 TRANSLATIONS 里加一个 "<lang_code>": {...} 字典，
  把左边的英文 key 翻译成对应语言的值即可，不需要任何额外工具或编译步骤。
- 字符串若带占位符，用 Python str.format 风格，如 "Loaded {n} channels"。
"""
from __future__ import annotations

_current_lang = "en"

TRANSLATIONS = {
    "en": {},  # 英文本身就是 key，不需要翻译表
    "zh": {
        # ---- 工具栏 ----
        "Open": "打开",
        "Open External Device Data…": "打开外部设备数据…",
        "not supported yet": "暂不支持",
        "Demo Data": "演示数据",
        "Auto Analyze": "自动分析",
        "Generate Report": "生成报告",
        "◀ Prev Page": "◀ 上一页",
        "Next Page ▶": "下一页 ▶",
        " Window: ": " 窗口: ",
        "  Frame: ": "  帧: ",
        "Show Filter": "显示滤波",
        "Main Toolbar": "主工具栏",
        "Navigation": "浏览导航",
        # ---- 菜单：文件 ----
        "File": "文件",
        "Open EDF…": "打开 EDF…",
        "Open Demo Data": "打开演示数据",
        "Save Scoring…": "保存判读结果…",
        "Load Scoring…": "加载判读结果…",
        "Export Events CSV…": "导出事件 CSV…",
        "Export EDF…": "导出 EDF…",
        "Close Data": "关闭数据",
        "Exit": "退出",
        "Close current data (Ctrl+W)": "关闭当前数据 (Ctrl+W)",
        # ---- 菜单：分析 ----
        "Analysis": "分析",
        "Channel Mapping…": "通道映射…",
        "Study Type (Diagnostic/Split/Titration/HSAT/MSLT/MWT/Pediatric)…":
            "检查类型（诊断/分夜/滴定/HSAT/MSLT/MWT/儿童）…",
        "Auto Analyze…": "自动分析…",
        "Recompute Metrics": "重新计算指标",
        "Spectrum Analysis (FFT / Spectrogram)…": "频谱分析 (FFT / 时频图)…",
        "Overnight Trends…": "整夜趋势…",
        "PAP Titration Table…": "PAP 滴定表…",
        "MSLT / MWT Results…": "MSLT / MWT 结果…",
        "Split-Night Comparison…": "分夜对比…",
        "Load Reference Scoring (another scorer)…": "加载对比判读 (另一判读者)…",
        "Inter-Scorer Agreement / κ…": "判读一致性 / κ…",
        "Generate PDF Report…": "生成 PDF 报告…",
        # ---- 菜单：患者 ----
        "Patient": "患者",
        "Patient Info / Questionnaires (ESS, STOP-Bang)…": "患者信息 / 问卷 (ESS, STOP-Bang)…",
        "Study Database…": "检查记录库…",
        # ---- 菜单：事件 ----
        "Events": "事件",
        "Custom Event Types…": "自定义事件类型…",
        "Repeat Last Event Type (default on drag)": "重复上一个事件类型 (拖拽时默认)",
        # ---- 菜单：视图 ----
        "View": "视图",
        "Choose Visible Channels…": "选择显示通道…",
        # ---- 通道管理器弹窗 ----
        "▲▼ to reorder · check \"Show\" to display · set type/gain/filter per channel":
            "▲▼ 调整顺序 · 勾选\"显示\"控制是否显示 · 可逐通道设置类型/增益/滤波",
        "Show": "显示",
        "Type": "类型",
        "Channel Name": "通道名称",
        "Gain": "增益",
        "Invert": "反相",
        "High-pass (Hz)": "高通 (Hz)",
        "Low-pass (Hz)": "低通 (Hz)",
        "Notch": "陷波",
        "Reset": "重置",
        "Select All": "全选",
        "Select None": "全不选",
        "▲ Move Selected Up": "▲ 上移选中项",
        "▼ Move Selected Down": "▼ 下移选中项",
        "(Unassigned)": "（未分配）",
        "Please keep at least one channel visible": "请至少保留一个通道显示",
        # ---- 菜单：帮助 ----
        "Help": "帮助",
        "Shortcuts": "快捷键",
        # ---- 设置/语言 ----
        "Settings": "设置",
        "Language": "语言",
        "English": "English",
        "简体中文": "简体中文",
        "Restart required for language change to fully apply to all text.":
            "切换语言后需要重启软件才能完全生效。",
        # ---- 外部设备导入 ----
        "Select Nox recording folder (containing .ndf files)": "选择 Nox 记录文件夹（含 .ndf 文件）",
        "No .ndf channel files found in that folder": "该文件夹中没有 .ndf 通道文件",
        "Read Failed": "读取失败",
        "Opened Nox recording: {n} channels, {m} Nox-scored events (set as reference scoring)":
            "已打开 Nox 记录：{n} 通道，{m} 个 Nox 判读事件（已设为对比判读）",
        "New event default type: {t}": "拖拽新增默认类型：{t}",
        "Channels Fit": "通道自适应", "Channels Default": "通道默认",
        "Channel +": "通道 +", "Channel −": "通道 −",
        "Fit all channels into one screen": "所有通道挤进一屏显示",
        "Keep each channel at a readable height; a scrollbar appears when they don't fit":
            "每个通道保持可读高度，放不下时出现右侧滚动条",
        "Increase each channel's height": "增大每个通道的高度",
        "Decrease each channel's height": "减小每个通道的高度",
        "Scoring": "判读", " Current Frame Stage: ": " 当前帧分期: ",
        "◀ Prev Event": "◀ 上个事件", "Next Event ▶": "下个事件 ▶",
        "All Types": "全部类型", "Undo": "撤销",
        "Lights Off": "关灯", "Lights On": "开灯",
        # ---- 帮助/设置 ----
        "About": "关于",
                '[Browse] Wheel = page · Ctrl+Wheel = change span · Shift+Wheel = single-channel gain · bottom scrollbar\n  ←/→ half page · PgUp/PgDn/Space full page · Home/End · +/- span · ↑/↓ gain (all)\n  Double-click blank area = jump to the 30s scoring page centered there · click overview to jump\n[Marking] Left-drag → menu (filtered by channel, last type pinned to top)\n  Click event to select · Delete to remove · drag event edges to resize · Ctrl+Z undo\n  N / B next / previous event (toolbar can filter by type)\n[Channels] Right-click a channel: gain / invert / reorder / hide / show all\n  Autoscale / Filter Parameters… (per-channel filter override) / Save & Load View Preset\n[Measure] Ctrl+Left-drag on a channel: Δt (and frequency for periodic signals) and Δamplitude\n[Staging] W 1 2 3 R set current frame and auto-advance\nF5 Analyze · F6 Spectrum · F7 Trends':
            '【浏览】滚轮 翻页 · Ctrl+滚轮 改跨度 · Shift+滚轮 单通道增益 · 底部滚动条\n  ←/→ 半页 · PgUp/PgDn/空格 整页 · Home/End · +/- 跨度 · ↑/↓ 全部增益\n  双击空白 = 以该点为中心进入 30 s 判读页 · 点击上方总览跳转\n【标记】左键拖选 → 菜单(按通道过滤，上次类型置顶)\n  点击事件选中 · Delete 删除 · 拖动事件边缘调整起止 · Ctrl+Z 撤销\n  N / B 下一个 / 上一个事件（工具栏可按类型筛选）\n【通道】右键通道：增益 / 反相 / 上下移 / 隐藏 / 显示全部\n  自动增益 / 滤波参数…(每通道独立滤波覆盖) / 保存与加载查看预设\n【测量】Ctrl+左键拖拽通道：Δt(周期信号附带换算频率)与Δ幅度\n【分期】W 1 2 3 R 设置当前帧并自动前进\nF5 分析 · F6 频谱 · F7 趋势',
        "SleepScope {version}\nSleep study (PSG / HSAT) analysis software.\n"
        "Scoring rules follow the AASM Scoring Manual.\n"
        "Results are for reference only and must be reviewed by a qualified professional.":
            "SleepScope {version}\n睡眠监测数据分析软件（PSG / HSAT）\n判读规则参考 AASM Scoring Manual。\n"
            "本软件分析结果仅供参考，需由专业人员复核。",
        "All": "全部",
        "Scoring not saved yet. Close anyway?": "判读结果尚未保存，确定关闭？",
        "Scoring not saved yet. Exit anyway?": "判读结果尚未保存，确定退出？",
        "Export Failed": "导出失败",
        "Notice": "提示",
        "Please open a recording first": "请先打开记录",
        "Basic Analysis Failed": "基础分析失败",
        "Analysis Failed": "分析失败",
        "Open Recording": "打开记录",
        "Path does not exist; it may have been moved or deleted": "路径不存在，可能已被移动或删除",
        "PAP Titration": "PAP 滴定",
        "No PAP pressure channel found, or not yet analyzed": "未找到 PAP 压力通道或未分析",
        "Please select MSLT/MWT under Analysis → Study Type and analyze first":
            "请先在 分析→检查类型 选择 MSLT/MWT 并分析",
        "Split Night": "分夜",
        "Please select split-night under Analysis → Study Type and analyze first":
            "请先在 分析→检查类型 选择分夜并分析",
        "Agreement": "一致性",
        "Please load another scoring result first (or a file with manual staging)":
            "请先加载另一份判读结果（或含人工分期的文件）",
        "Please run auto analysis first": "请先运行自动分析",
        "Report Failed": "报告失败",
        "System Events (lights/artifact)": "系统事件 (开关灯/伪迹)",
        "Respiratory": "呼吸",
        "SpO2": "血氧",
        "Arousal": "觉醒",
        "Limb Movement / EMG": "腿动 / 肌电",
        "Cardiac": "心脏",
        "Snore / Position": "鼾声 / 体位",
        # ---- 分析指标 (severity / rule 标签) ----
        "Normal": "正常",
        "Mild": "轻度",
        "Moderate": "中度",
        "Severe": "重度",
        "AASM 3%/Arousal (1A)": "AASM 3%/觉醒 (1A)",
        "AASM 4% (1B/CMS)": "AASM 4% (1B/CMS)",
        "Hypopnea without desat/arousal requirement (research criteria)": "低通气不要求氧减/觉醒（研究口径）",
        "Pediatric Criteria": "儿童标准",
        # ---- 单通道滤波参数对话框 ----
        "Filter Parameters": "滤波参数",
        "Mains Notch Filter (50/60 Hz)": "工频陷波 (50/60 Hz)",
        "High-pass (low cutoff)": "高通截止（下限）",
        "Low-pass (high cutoff)": "低通截止（上限）",
        "Role Default": "角色默认值",
        "Restore Default": "恢复默认",
        # ---- 查看预设 ----
        "Save View Preset…": "保存查看预设…",
        "Load View Preset…": "加载查看预设…",
        "View preset saved": "查看预设已保存",
        "View preset loaded": "查看预设已加载",
        # ---- 脑电幅度辅助线 ----
        "EEG ±37.5µV Reference Lines": "脑电 ±37.5µV 辅助线",
        # ---- PDF 报告 ----
        ' Suggests positional OSA.': ' 提示体位相关性 OSA。',
        '% of TST': '占 TST (%)',
        '1. Summary': '一、结论摘要',
        '2. Sleep Architecture': '二、睡眠结构',
        '3. Respiratory Events': '三、呼吸事件',
        '4. Oxygenation': '四、血氧',
        '5. Arousal / Limb Movement / Snore / Heart Rate': '五、觉醒 / 腿动 / 鼾声 / 心率',
        "6. Physician's Comments": '六、医师意见',
        'AHI (desat only)': 'AHI(仅氧减)',
        'AHI {ahi} /h ({sev}), ODI {odi} /h, lowest SpO2 {spo2min}, SpO2&lt;90% time {t90} min.': 'AHI {ahi} 次/小时（{sev}），ODI {odi} 次/小时，最低 SpO2 {spo2min}，SpO2&lt;90% 时间 {t90} 分钟。',
        'Arousal Index': '觉醒指数',
        'Asystole Events': '停搏次数',
        'Auto (Deep Learning)': '自动(深度学习)',
        'Auto (ML)': '自动(ML)',
        'Auto (Rule-based)': '自动(规则)',
        'Autonomic Arousal Index': '自主神经觉醒指数',
        'Bruxism Index': '磨牙指数',
        'CAP Rate (%)': 'CAP 率(%)',
        'Central AHI': '中枢性 AHI',
        'Central Apnea': '中枢性暂停',
        'Cheyne-Stokes (min)': '潮式呼吸(min)',
        'Count': '次数',
        'Demo Ground Truth': '演示真值',
        'Duration': '记录时长',
        'Duration (s)': '时长 (s)',
        'Extended Analysis': '扩展分析',
        'Heart Rate (bpm)': '心率 (bpm)',
        'Hours': '小时',
        'Hypopnea': '低通气',
        'Hypoventilation': '通气不足',
        'Hypoxic Burden': '缺氧负荷',
        'Index (/h)': '指数 (次/h)',
        'Index Basis': '指数基准',
        'Institution Name': '机构名称',
        'Latency (min)': '潜伏期(min)',
        'Lowest SpO2': '最低 SpO2',
        'Manual/Imported': '人工/导入',
        'Max CO2': '最高 CO2',
        'Max Event Duration': '最长事件',
        'Mean Event Duration': '平均事件时长',
        'Mean HR': '平均心率',
        'Mean SpO2': '平均 SpO2',
        'Mean sleep latency {lat} min, SOREMP {n} times': '平均睡眠潜伏期 {lat} min，SOREMP {n} 次',
        'Metric': '指标',
        'Min / Max': '最低/最高',
        'Mixed Apnea': '混合性暂停',
        'Nap': '小睡',
        'Neck': '颈围',
        'No': '否',
        'None': '无',
        'Not reached': '未达标',
        'Obstructive AHI': '阻塞性 AHI',
        'Obstructive Apnea': '阻塞性暂停',
        'Optimal Pressure: {p}': '建议压力：{p}',
        'Overnight Trends': '整夜趋势总览',
        'PLM Index': 'PLM 指数',
        'Phasic': '时相',
        "Physician's Comments": '医师意见',
        'Position': '体位',
        'Pressure': '压力',
        'REM Latency': 'REM 潜伏期',
        'Record Start': '记录开始',
        'Reduction (%)': '下降 (%)',
        'Resp. Events': '呼吸事件',
        'Respiratory Event List (first 60)': '呼吸事件列表（前 60 条）',
        'Scoring Physician': '判读医师',
        'Scoring Physician: {doctor}': '判读医师：{doctor}',
        'Scoring Rule': '判读规则',
        'Segment': '段',
        'Sleep Center': '睡眠监测中心',
        'Sleep Efficiency': '睡眠效率',
        'Sleep Latency': '入睡潜伏期',
        'Sleep Stage': '睡眠分期',
        'Sleep Study Report': '睡眠监测报告',
        'Sleep Time (h)': '睡眠时间 (h)',
        'Slept': '入睡',
        'Snore Index': '鼾声指数',
        'Split-Night Comparison': '分夜对比',
        'Stage': '分期',
        'Staging Method': '分期方式',
        'Start': '开始',
        'Suspected AFib (min)': '疑似房颤(min)',
        'Thoraco-Abd. Phase Angle (°)': '胸腹相位角(°)',
        'Time (min)': '时间 (min)',
        'Time in Bed': '总记录时间',
        'Tonic': '紧张',
        'Total Sleep Time (TST)': '总睡眠时间 TST',
        'Ventilatory Burden': '通气负荷',
        'WASO': '入睡后清醒 WASO',
        # ---- 检查类型下拉框 ----
        "PSG Diagnostic": "PSG 诊断",
        "Split-night": "分夜 Split-night",
        "HSAT (Home Sleep Apnea Test)": "HSAT 家庭睡眠呼吸监测",
        "MSLT (Multiple Sleep Latency Test)": "MSLT 多次睡眠潜伏期",
        "MWT (Maintenance of Wakefulness Test)": "MWT 清醒维持",
        "Pediatric scoring criteria (AASM Pediatric)": "儿童判读标准 (AASM Pediatric)",
        # ---- 检查类型对话框的其他标签 ----
        "Split-night switch (from start)": "分夜切换(距开始)",
        "Nap start times (from study start)": "小睡开始时间(距记录开始)，逗号分隔，可写 1.5h / 90m / 5400",
        "Nap start times": "小睡开始时刻",
        # ---- 表格对话框标题（"PAP Titration" 已在上方"分析"部分定义，"{mode} Results" 在本字典末尾）----
        "Split-night Comparison": "分夜对比",
        'Yes': '是',
        '{mode} Results': '{mode} 结果',
        # ---- SleepScreen V1 设备与 .ssr ----
        "SleepScreen V1 Device": "SleepScreen V1 设备",
        "SleepScreen V1 Device…": "SleepScreen V1 设备…",
        "Select SleepScreen .ssr file": "选择 SleepScreen .ssr 记录文件",
        "No SleepScreen V1 device detected. Connect USB-C after powering on.":
            "未检测到 SleepScreen V1 设备。请先开机，再插入 Type-C 数据线。",
        "File Name": "文件名",
        "Size": "大小",
        "Modified": "修改时间",
        "Sync Time Now": "立即校时",
        "Refresh": "刷新",
        "Copy & Open Locally…": "复制并打开本地副本…",
        "Open Selected": "打开选中文件",
        "Close": "关闭",
        "Synced": "已校时",
        "Unsynced": "未校时",
        "Battery": "电池",
        "Not mounted": "未挂载",
        "RTC time synchronized.": "RTC 时间已同步。",
        "Failed to synchronize RTC time.": "RTC 时间同步失败。",
        "Choose local folder to save .ssr": "选择保存 .ssr 文件的本地目录",
        "Copy Failed": "复制失败",
        "RTC unsynced": "未校时",
        "recovered without footer": "缺少尾块（已按掉电恢复）",
        "{n} bad blocks skipped": "已跳过 {n} 个损坏块",
        "RTC auto-synced": "已自动校时",
        "{n} .ssr files found": "发现 {n} 个 .ssr 文件",
        "recording too short, no sensor data yet": "录制过短，尚无传感器有效波形",
        "This recording is only {d:.1f}s long and sensors had not produced waveforms yet. Please select a longer recording.":
            "该文件仅录制了 {d:.1f} 秒，传感器尚未完成初始化出波，请选择时长更长的记录文件。",
        "No Signal": "无信号",
        "[No Signal]": "[无信号]",
    },
}

LANGUAGE_NAMES = {"en": "English", "zh": "简体中文"}


def tr(key: str, **kwargs) -> str:
    """翻译一个英文 key。缺失翻译时原样返回英文（永远不会显示裸代码）。"""
    table = TRANSLATIONS.get(_current_lang, {})
    s = table.get(key, key)
    return s.format(**kwargs) if kwargs else s


def set_language(code: str) -> None:
    global _current_lang
    if code in TRANSLATIONS:
        _current_lang = code


def get_language() -> str:
    return _current_lang


def available_languages() -> dict:
    return dict(LANGUAGE_NAMES)
