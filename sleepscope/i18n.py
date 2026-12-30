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
        "Select Philips study folder (containing .rml and .edf files)":
            "选择 Philips 记录文件夹（含 .rml 和 .edf 文件）",
        "No Philips .rml and .edf files found in that folder":
            "该文件夹中没有找到有效的 Philips .rml 和 .edf 文件",
        "Opened Philips recording: {n} channels, {m} scored events (set as reference scoring)":
            "已打开 Philips 记录：{n} 通道，{m} 个判读事件（已设为对比判读）",
        "Select Compumedics study folder (containing .edf and ProFusion .xml files)":
            "选择 Compumedics 记录文件夹（含 .edf 和 ProFusion .xml 文件）",
        "No Compumedics .edf and ProFusion .xml files found in that folder":
            "该文件夹中没有找到可配对的 Compumedics .edf 和 ProFusion .xml 文件",
        "Opened Compumedics recording: {n} channels, {m} scored events (set as reference scoring)":
            "已打开 Compumedics 记录：{n} 通道，{m} 个判读事件（已设为对比判读）",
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
        "Download & Open": "下载并打开",
        "Download": "下载",
        "Download Folder…": "下载目录…",
        "Reset Download Folder": "恢复默认下载目录",
        "Download folder: {path}": "下载目录：{path}",
        "Change…": "更改…",
        "Default": "默认",
        "Download folder updated: {path}": "下载目录已更新：{path}",
        "Download folder reset to default: {path}": "下载目录已恢复默认：{path}",
        "Download Failed": "下载失败",
        "Local Status": "本地状态",
        "Downloaded": "已下载",
        "Not Downloaded": "未下载",
        "Patient Information (Medical Record ID required)": "患者信息（病历号必填，作为唯一标识）",
        "Medical Record ID *": "病历号 *",
        "Required (unique ID)": "必填（唯一标识）",
        "Name": "姓名",
        "Sex": "性别",
        "Age": "年龄",
        "Height (cm)": "身高 (cm)",
        "Weight (kg)": "体重 (kg)",
        "Diagnosis / Notes": "诊断 / 备注",
        "More / Scales…": "更多 / 量表…",
        "Loaded saved patient info from local record": "已从本地记录自动载入患者信息",
        "Open after download": "下载后自动打开",
        "Erase SD Data…": "擦除 SD 数据…",
        "Please enter Medical Record ID (required).": "请填写病历号（必填）。",
        "Recording Already Downloaded": "数据已下载",
        "This recording already exists on your computer:\n{path}": "电脑中已存在同一份记录：\n{path}",
        "Open Local Copy": "直接打开电脑数据",
        "Re-download (Overwrite)": "重新下载（覆盖）",
        "Save as New Copy": "另存为新副本",
        "Cancel": "取消",
        "File Name Conflict": "文件名冲突",
        "A different recording with the same name already exists:\n{path}\nHow would you like to save this file?":
            "本地已存在同名但不同的记录：\n{path}\n请选择保存方式：",
        "Overwrite Existing": "覆盖现有文件",
        "Downloading…": "正在下载…",
        "Downloading {done:.1f} / {total:.1f} MB ({pct}%)": "下载中 {done:.1f} / {total:.1f} MB ({pct}%)",
        "Cancelling…": "正在取消…",
        "Saved to:\n{path}": "已保存到：\n{path}",
        "SD card has {n} recording(s) ({mb:.1f} MB).": "SD 卡内共有 {n} 份记录（共 {mb:.1f} MB）。",
        "Warning: {n} file(s) have NOT been downloaded locally yet and cannot be recovered!":
            "警告：其中有 {n} 份文件尚未下载到电脑，擦除后无法恢复！",
        "Erase Downloaded Only ({n})": "仅擦除已下载（{n} 份）",
        "Erase All ({n})": "全部擦除（{n} 份）",
        "Deleted {n} file(s), {e} error(s):\n{detail}": "已删除 {n} 份文件，{e} 个错误：\n{detail}",
        "Erased {n} recording(s) from SD card.": "已从 SD 卡擦除 {n} 份记录。",
        "Report Template": "报告模板",
        "PSG Full Report": "PSG 完整报告",
        "Respiratory / HSAT Report": "呼吸筛查报告 (HSAT)",
        "MSLT / MWT Nap Report": "小睡报告 (MSLT / MWT)",
        "PAP Titration Report": "呼吸机滴定报告 (PAP)",
        "Auto-save to: {path}": "自动保存至：{path}",
        "Generate & Open": "生成并打开",
        "Report saved: {path}": "报告已自动保存：{path}",
        "No analysis results yet. Run Auto Analyze now and open the report automatically?":
            "当前尚未分析。是否立即运行自动分析并在完成后自动打开报告？",
        "Medical Record ID": "病历号",
        "Sex / Age": "性别 / 年龄",
        "Template": "模板",
        "Snore / Heart Rate": "鼾声与心率",
        "Arousal / Limb Movement / Snore / Heart Rate": "微觉醒、腿动、鼾声与心率",
        "MSLT / MWT Results": "小睡结果 (MSLT / MWT)",
        "Summary": "结论摘要",
        "Sleep Architecture": "睡眠结构",
        "Respiratory Events": "呼吸事件汇总",
        "Oxygenation": "血氧饱和度分析",
        "Signal Quality": "信号质量评估",
        "Channel": "通道",
        "Signal Name": "原始信号",
        "Valid (%)": "有效率 (%)",
        "Status": "状态",
        "Good": "良好",
        "Low": "偏低",
        "No valid SpO2 signal detected": "未检测到有效血氧信号",
        "check sensor connection.": "请检查血氧探头连接。",
        "Apneas + Hypopneas": "呼吸暂停 + 低通气 (A+H)",
        "All Apneas": "全部呼吸暂停 (AI)",
        "Event Type": "事件类型",
        "Supine (/h)": "仰卧 (/h)",
        "Non-Supine (/h)": "非仰卧 (/h)",
        "REM (/h)": "REM (/h)",
        "NREM (/h)": "NREM (/h)",
        "Mean Dur (s)": "平均时长(s)",
        "Max Dur (s)": "最长时长(s)",
        "Duration (min)": "时长 (min)",
        "Duration (%)": "占比 (%)",
        "SpO2 Band": "血氧区间",
        "% Valid Time": "占有效时间 (%)",
        "Highest SpO2": "最高 SpO2",
        "Desat Count": "氧减次数",
        "HR <50 bpm": "心率 <50 bpm",
        "HR >100 bpm": "心率 >100 bpm",
        "Physician's Comments & Signature": "判读意见与签名",
        "Reviewed By": "审核医生",
        "Report Date": "报告日期",
        "Height / Weight / BMI": "身高 / 体重 / BMI",
        "Record Date": "记录日期",
        "Start – End": "开始 – 结束",
        "Total Recording Time": "总记录时间 (TRT)",
        "Analysis Time": "有效分析时间",
        "Clinical Notes": "临床备注",
        "Airflow": "呼吸气流",
        "Thorax RIP": "胸部 RIP",
        "Abdomen RIP": "腹部 RIP",
        "Pulse / HR": "脉搏 / 心率",
        "Snore": "鼾声",
        "Optimal Pressure": "建议压力",
        "Mean Sleep Latency": "平均睡眠潜伏期",
        "All Naps": "全部小睡",
        "Episodes": "次",
        "Preceding Study": "前夜睡眠",
        "Suggested PAP": "推荐滴定压",
        "For clinical reference only; must be reviewed by a qualified physician.": "本报告仅供临床参考，需经执业医师审核确认。",
        "Page {p} / {n}": "第 {p} 页 / 共 {n} 页",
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
        "Analysis is already running…": "分析正在进行中…",
        "Analysis is still running. Please wait for it to finish before exiting.": "自动分析仍在运行，请等待完成后再退出。",
        "Override Recording Start Time": "自定义记录开始时间",
        "Original: {t}": "设备原始时间：{t}",
        "Original: Unsynced": "设备原始时间：未校时",
        "start time calibrated": "已校准开始时间",
        "Required (Patient ID)": "必填（患者唯一标识）",
        "Matched existing patient (ID: {pid}, {n} prior study/studies)": "已匹配已有患者（病历号：{pid}，历史检查 {n} 次）",
        "Warning: ID '{pid}' is already linked to '{existing}'": "注意：病历号 {pid} 已关联姓名“{existing}”",
        "Patient ID / Name Mismatch": "病历号与姓名不一致",
        "Medical Record ID '{pid}' is already linked to '{existing}', but you entered '{current}'.\n"
        "Please verify this is the same patient.":
            "病历号 {pid} 在本地已关联姓名“{existing}”，当前填写为“{current}”。\n请确认是否为同一位患者。",
        "Use Existing Name ({existing})": "使用已有姓名（{existing}）",
        "Continue Anyway": "仍然继续",
        "This recording already exists for Medical Record ID '{pid}':\n{path}\n"
        "To assign it to another patient, please change the Medical Record ID first.":
            "病历号 {pid} 下已存在同一份录音：\n{path}\n如需归档给其他患者，请先修改病历号。",
        "Save Under New ID ({pid})": "以新病历号另存（{pid}）",
        "Open…": "打开…",
        "Browse Local File…": "浏览本地文件…",
        "External Device…": "外部设备数据…",
        "Search name / ID / file, or filter like ahi>15 odi>10": "搜索姓名 / 病历号 / 文件，或条件如 ahi>15 odi>10",
        "Current Folder": "当前目录数据",
        "Recent History": "历史打开记录",
        "Recording Date": "录制时间",
        "File / Folder": "文件 / 文件夹",
        "File Path": "文件路径",
        "Date": "日期",
        "Reported": "已出报告",
        "Analyzed": "已分析",
        "Not Analyzed": "未分析",
        "Copy Selected…": "拷贝选中…",
        "Export CSV…": "导出 CSV…",
        "Move to Trash": "移至回收站",
        "Remove Selected": "移除选中",
        "Clean Missing": "清理失效记录",
        "Data Folder": "数据目录",
        "Data folder: {path}": "数据目录：{path}",
        "{n} item(s)": "共 {n} 项",
        "Path not found": "路径不存在（可能已移动或删除）",
        "Please check at least one recording first.": "请先勾选至少一条记录。",
        "Select Destination Folder": "选择拷贝目标文件夹",
        "Copied {n} item(s), {e} error(s):\n{detail}": "已拷贝 {n} 项，失败 {e} 项：\n{detail}",
        "Copied {n} item(s) to:\n{dst}": "已拷贝 {n} 项到：\n{dst}",
        "Cannot delete the currently open recording:\n{name}\nPlease close it first.":
            "无法删除当前正在打开的记录：\n{name}\n请先关闭后再删除。",
        "Move {n} selected item(s) ({sz}) to Trash?\n\n{items}":
            "确定将选中的 {n} 项（{sz}）移至回收站？\n\n{items}",
        "Could not move to Trash:\n{path}\nPermanently delete it instead?":
            "无法移至回收站：\n{path}\n是否改为永久删除？",
        "Removed {n} item(s), {e} error(s):\n{detail}": "已移除 {n} 项，失败 {e} 项：\n{detail}",
        "No records to export.": "没有可导出的记录。",
        "Exported {n} record(s) to:\n{path}": "已导出 {n} 条记录到：\n{path}",
        "Removed {n} missing record(s).": "已清理 {n} 条失效记录。",
        "QC": "可信度",
        "High": "高",
        "Scoring Confidence": "评分可信度",
        "Airflow & SpO2 Overlap": "气流∩血氧重叠有效",
        "QC Notes": "质控说明",
        "Recommendation": "复核建议",
        "{h:.1f}h valid": "有效 {h:.1f}h",
        "Flow∩SpO2 {p:.0f}%": "气流∩血氧 {p:.0f}%",
        "Short valid duration ({h:.1f}h < 2h)": "有效分析时长过短（{h:.1f}h < 2h）",
        "Valid duration below 4h ({h:.1f}h)": "有效分析时长不足 4h（{h:.1f}h）",
        "High artifact ratio ({p:.0f}%)": "伪迹占比较高（{p:.0f}%）",
        "{ch} valid rate low ({p:.0f}%)": "{ch}有效率过低（{p:.0f}%）",
        "{ch} valid rate moderate ({p:.0f}%)": "{ch}有效率偏低（{p:.0f}%）",
        "Low Airflow & SpO2 overlap ({p:.0f}%)": "气流与血氧同步有效率低（{p:.0f}%）",
        "RIP effort signal weak (event typing may be less accurate)": "胸腹呼吸带信号弱（阻塞/中枢分型精度可能下降）",
        "check airflow dropout or SpO2 artifact": "请复核气流脱落/漏检或血氧伪迹",
        "check airflow artifact or arousal-linked hypopneas": "请复核气流伪迹或觉醒型低通气",
        "{lbl}/ODI strongly diverged ({lbl}={a:.1f}, ODI={o:.1f}; {h})": "{lbl}/ODI 严重不一致（{lbl}={a:.1f}, ODI={o:.1f}；{h}）",
        "{lbl}/ODI moderately diverged ({lbl}={a:.1f}, ODI={o:.1f}; {h})": "{lbl}/ODI 关联偏低（{lbl}={a:.1f}, ODI={o:.1f}；{h}）",
        "High confidence — suitable for direct review": "可信度高，可直接参考复核",
        "Moderate confidence — spot-check flagged segments": "可信度一般，建议抽检复核异常段",
        "Low confidence — manual review or repeat study recommended": "可信度较低，建议人工复核或重测",
        "Report Templates…": "报告模板设置…",
        "Generate Report…": "生成报告…",
        "Department": "科室名称",
        "Output Format": "输出格式",
        "Save Mode": "保存方式",
        "New Version": "新建版本",
        "Overwrite Last Version": "覆盖上次版本",
        "Quick Phrases": "常用结论",
        "Insert": "插入",
        "Manage Phrases…": "管理短语…",
        "Template Settings…": "模板设置…",
        "Duplicate": "复制新建",
        "Delete": "删除",
        "Import…": "导入…",
        "Export…": "导出…",
        "Header & Appearance": "抬头与外观",
        "Sections & Content": "章节与内容",
        "Patient Fields & Signature": "患者字段与签名",
        "Template Name": "模板名称",
        "Base Type": "基础类型",
        "Report Title": "报告标题",
        "Default Institution": "默认机构名称",
        "Logo Image": "机构 Logo",
        "Browse…": "浏览…",
        "Clear": "清除",
        "Accent Color": "主题色",
        "Custom Color…": "自定义颜色…",
        "Footer Text": "页脚文字",
        "Show 4-Card Summary Strip": "显示 4 格核心结论卡片",
        "Move Up": "上移",
        "Move Down": "下移",
        "Confidence Display": "可信度显示",
        "Always Show": "始终显示",
        "Abnormal Only": "仅异常时显示",
        "Hidden": "隐藏",
        "Max Event List Rows": "呼吸事件明细最大行数",
        "Start Overnight Trends on New Page": "整夜趋势图从新页开始",
        "Trend Panels": "趋势图子图",
        "Patient Fields": "可选患者信息字段",
        "Show Reviewed By Field": "显示审核医生栏",
        "Default Reviewer": "默认审核医生",
        "Electronic Signature": "电子签名图",
        "Manage Quick Phrases": "管理常用临床结论",
        "Add": "新增",
        "Title": "标题",
        "Content": "正文",
        "Untitled": "未命名",
        "New Phrase": "新短语",
        "Select Image": "选择图片",
        "Neck Circumference": "颈围",
        "ESS Score": "ESS 评分",
        "STOP-Bang Score": "STOP-Bang 评分",
        "Clinical Diagnosis": "临床诊断",
        "Referring Physician": "申请医生",
        "Medications": "用药情况",
        "Respiratory Event List": "呼吸事件明细",
        "Respiratory Event List (first {n})": "呼吸事件明细（前 {n} 条）",
        "Respiratory Event List ({n})": "呼吸事件明细（共 {n} 条）",
        "Medical Navy": "医疗深蓝",
        "Clinical Forest": "临床墨绿",
        "Slate Gray": "沉稳石板灰",
        "Deep Indigo": "深邃靛紫",
        "Word (.docx)": "Word 文档 (.docx)",
        "PDF (.pdf)": "PDF 文档 (.pdf)",
        "PDF + Word (.pdf & .docx)": "PDF + Word 双格式",
        "Save": "保存",
        "python-docx is not installed; Word (.docx) export is unavailable.": "未安装 python-docx，暂不支持导出 Word (.docx)。",
        "Invalid template file format.": "无效的模板文件格式。",
        "Auto-overwrite: {path}": "将覆盖：{path}",
        "Reports saved: {pdf} and {docx}": "报告已保存：{pdf} 和 {docx}",
        "No image selected": "未选择图片",
        "Template imported: {name}": "已导入模板：{name}",
        "Template exported: {path}": "已导出模板：{path}",
        "Delete template '{name}'?": "确定删除模板“{name}”？",
        "Restore default settings for '{name}'?": "确定将“{name}”恢复为默认设置？",
        "New Template Name": "新模板名称",
        "Recording Time": "记录时间",
        "Downloaded ({tag})": "已下载（{tag}）",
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


def _settings_file(settings_path: str | None = None) -> str:
    import os
    return settings_path or os.path.join(os.path.expanduser("~"), ".sleepscope", "settings.json")


def save_language(code: str, settings_path: str | None = None) -> None:
    """将界面语言偏好持久化到 `~/.sleepscope/settings.json`（保留其余配置项）。"""
    import json
    import os
    if code not in TRANSLATIONS:
        return
    p = _settings_file(settings_path)
    data = {}
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
            if isinstance(raw, dict):
                data = raw
    except (OSError, ValueError):
        data = {}
    data["language"] = code
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_saved_language(settings_path: str | None = None) -> str:
    """读取并应用已保存的界面语言；不存在或非法时保持当前语言。"""
    import json
    p = _settings_file(settings_path)
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
            code = raw.get("language") if isinstance(raw, dict) else None
    except (OSError, ValueError):
        code = None
    if isinstance(code, str) and code in TRANSLATIONS:
        set_language(code)
    return get_language()
