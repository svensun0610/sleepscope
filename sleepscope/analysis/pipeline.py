"""完整分析流程与睡眠指标计算。"""
from __future__ import annotations

import logging

import numpy as np

from ..channels import auto_map
from ..i18n import tr
from ..io.edf import hypnogram_from_annotations
from ..model import APNEA_TYPES, EPOCH, N1, N2, N3, POSITIONS, REM, W, AnalysisResult
from .backend import BackendNotAvailable, load_backend

_log = logging.getLogger(__name__)

# 具体判读算法通过可选扩展分析插件（如 sleepscope_algo）实现，这里只按接口取用。
# 延迟到真正调用 analyze() 时才加载（见下），这样插件未安装时模块本身仍可正常导入，
# 只有用户点"自动分析"才会报错提示安装，不会导致整个程序打不开。


def sleep_mask_1hz(hyp, duration):
    n = int(duration)
    if hyp is None:
        return np.ones(n, bool)
    m = np.repeat(np.asarray(hyp) > 0, int(EPOCH))
    m = m[:n]
    if len(m) < n:
        m = np.pad(m, (0, n - len(m)), constant_values=False)
    return m


def sleep_metrics(hyp):
    hyp = np.asarray(hyp)
    ep_min = EPOCH / 60
    scored = hyp >= 0
    sleep = hyp > 0
    if not sleep.any():
        return {"tst_min": 0.0}
    first = int(np.argmax(sleep))
    last = len(hyp) - 1 - int(np.argmax(sleep[::-1]))
    tib = scored.sum() * ep_min
    spt = (last - first + 1) * ep_min
    tst = sleep.sum() * ep_min
    out = {
        "tib_min": tib, "spt_min": spt, "tst_min": tst,
        "sleep_efficiency": 100 * tst / tib if tib else 0,
        "sleep_latency_min": first * ep_min,
        "waso_min": float(np.sum(hyp[first:last + 1] == W) * ep_min),
    }
    rem_idx = np.where(hyp == REM)[0]
    out["rem_latency_min"] = float((rem_idx[0] - first) * ep_min) if len(rem_idx) else float("nan")
    for s, nm in ((W, "w"), (N1, "n1"), (N2, "n2"), (N3, "n3"), (REM, "rem")):
        m = float(np.sum(hyp == s) * ep_min)
        out[f"{nm}_min"] = m
        if s != W:
            out[f"{nm}_pct"] = 100 * m / tst
    # 分期转换次数 / 睡眠片段化
    out["stage_shifts"] = int(np.sum(np.diff(hyp[first:last + 1]) != 0))
    out["awakenings"] = int(np.sum((hyp[first:last][:-1] > 0) & (hyp[first + 1:last + 1][:-1] == W))) if last > first + 1 else 0
    return out


def _index(events, types, hours):
    n = sum(1 for e in events if e.type in types)
    return n, (n / hours if hours > 0 else 0.0)


def severity(ahi):
    if ahi < 5:
        return tr("Normal")
    if ahi < 15:
        return tr("Mild")
    if ahi < 30:
        return tr("Moderate")
    return tr("Severe")


def respiratory_metrics(events, hyp, pos_code, tst_h, duration):
    resp = [e for e in events if e.type in APNEA_TYPES + ("Hypopnea",)]
    out = {}
    for key, types in (("ahi", APNEA_TYPES + ("Hypopnea",)), ("ai", APNEA_TYPES),
                       ("hi", ("Hypopnea",)), ("oai", ("Obstructive Apnea",)),
                       ("cai", ("Central Apnea",)), ("mai", ("Mixed Apnea",)),
                       ("rdi", APNEA_TYPES + ("Hypopnea", "RERA")),
                       ("odi", ("Desaturation",)), ("arousal_index", ("Arousal",)),
                       ("plmi", ("PLM",))):
        n, idx = _index(events, types, tst_h)
        out[key + "_n"] = n
        out[key] = idx
    hyps = [e for e in events if e.type == "Hypopnea"]
    out["ohi"] = sum(1 for e in hyps if e.info.get("obstructive")) / tst_h if tst_h else 0
    out["chi"] = sum(1 for e in hyps if not e.info.get("obstructive")) / tst_h if tst_h else 0
    out["oahi"] = out["oai"] + out["mai"] + out["ohi"]
    out["cahi"] = out["cai"] + out["chi"]
    out["ahi_desat_only"] = (out["ai_n"] + sum(1 for e in hyps if e.info.get("associated") == "desat")) / tst_h if tst_h else 0
    out["severity"] = severity(out["ahi"])
    if resp:
        d = np.array([e.duration for e in resp])
        out["resp_dur_mean"] = float(d.mean())
        out["resp_dur_max"] = float(d.max())
    # 按分期 / 体位统计
    if hyp is not None:
        for nm, stages in (("rem", (REM,)), ("nrem", (N1, N2, N3))):
            mins = np.isin(hyp, stages).sum() * EPOCH / 3600
            n = sum(1 for e in resp if 0 <= int(e.start // EPOCH) < len(hyp) and hyp[int(e.start // EPOCH)] in stages)
            out[f"ahi_{nm}"] = n / mins if mins > 0 else float("nan")
    if pos_code is not None:
        sm = sleep_mask_1hz(hyp, duration)[: len(pos_code)]
        by = {}
        for code, name in enumerate(POSITIONS):
            h = np.sum((pos_code == code) & sm) / 3600
            n = sum(1 for e in resp if int(e.start) < len(pos_code) and pos_code[int(e.start)] == code)
            if h > 0:
                by[name] = {"hours": float(h), "n": n, "ahi": n / h}
        out["by_position"] = by
        sup = by.get("仰卧", {}).get("ahi", 0)
        non = [v for k, v in by.items() if k != "仰卧"]
        if non:
            nh = sum(v["hours"] for v in non)
            nn = sum(v["n"] for v in non)
            out["positional_osa"] = bool(sup >= 2 * (nn / nh if nh else 0) and out["ahi"] >= 5)
    return out


def analyze(rec, mapping=None, rule="3A", use_annot_hyp=True, model_path=None, progress=None,
            pediatric=False, split_s=None, naps=None, nap_mode="MSLT", staging="auto", markers=None, classify_resp=True):
    """对一份记录执行全部自动分析，返回 AnalysisResult。"""
    def step(msg, p):
        if progress:
            progress(msg, p)

    _algo = load_backend()  # 未安装 sleepscope_algo 时在此处抛 BackendNotAvailable，由调用方（GUI）捕获提示
    em, ox, rp, st = _algo.events_misc, _algo.oximetry, _algo.respiratory, _algo.staging
    if model_path is None:
        model_path = st.DEFAULT_MODEL
    mapping = dict(mapping or auto_map(list(rec.signals)))
    S = lambda role: rec.signals.get(mapping.get(role)) if mapping.get(role) else None  # noqa
    dur = rec.duration
    events, trends, metrics = [], {}, {}

    # 1. 睡眠分期
    step("睡眠分期…", 5)
    hyp, proba, auto = None, None, True
    if use_annot_hyp and rec.annotations:
        hyp = hypnogram_from_annotations(rec.annotations, rec.n_epochs)
        auto = hyp is None
    if hyp is None and (S("eeg") is not None):
        try:
            hyp, proba, method = st.stage(rec, mapping, model_path, method=staging)
            metrics["staging_method"] = method
        except Exception as ex:  # noqa
            _log.warning("Auto staging failed: %s", ex)
            metrics["staging_error"] = str(ex)
    if hyp is not None:
        metrics["staging_method"] = metrics.get("staging_method", "annotation")
        metrics.update(sleep_metrics(hyp))
    smask = sleep_mask_1hz(hyp, dur)
    tst_h = (metrics.get("tst_min") or dur / 60) / 60  # 无 EEG 时用记录时间 (HSAT: REI)
    metrics["index_basis"] = "TST" if hyp is not None else "记录时间(REI)"

    # 2. 觉醒
    arousals = []
    if S("eeg") is not None and hyp is not None:
        step("觉醒检测…", 30)
        arousals = em.detect_arousals(S("eeg"), hyp, S("emg_chin"))
        events += arousals

    # 3. 血氧
    desats = []
    if S("spo2") is not None:
        step("血氧分析…", 40)
        s1, valid = ox.clean_spo2(S("spo2").data, S("spo2").fs)
        trends["SpO2"] = (np.arange(len(s1)), s1)
        valid_spo2 = np.asarray(valid, bool) & np.isfinite(s1) & (s1 >= 50.0) & (s1 <= 100.0)
        if valid_spo2.any():
            drop = 3.0 if rule == "3A" else 4.0
            desats = ox.detect_desaturations(s1, drop=drop)
            desats = [d for d in desats if smask[min(len(smask) - 1, int(d.start))]]
            events += desats
            metrics.update(ox.spo2_stats(s1, valid_spo2, smask[: len(s1)]))
            metrics["spo2_max"] = float(np.nanmax(s1[valid_spo2]))
        else:
            metrics.update(
                spo2_mean=float("nan"), spo2_min=float("nan"), spo2_max=float("nan"),
                t90_min=float("nan"), t90_pct=float("nan"),
                t88_min=float("nan"), t85_min=float("nan"), t80_min=float("nan"),
                hypoxic_burden=float("nan"), odi=float("nan"), odi_n=0,
            )

    # 4. 呼吸
    if S("flow") is not None:
        step("呼吸事件检测…", 55)
        th, ab = S("thorax"), S("abdomen")
        min_dur = 10.0
        if pediatric:
            pediatric_apnea_min_duration = _algo.advanced.pediatric_apnea_min_duration
            min_dur = pediatric_apnea_min_duration(20)
        prof = rp.sensor_profile(S("flow").name + " " + str(getattr(S("flow"), "nox_type", "")))
        metrics["flow_profile"] = prof
        resp, rtr = rp.detect_respiratory(
            S("flow").data, S("flow").fs,
            th.data if th else None, th.fs if th else None,
            ab.data if ab else None, ab.fs if ab else None,
            desats, arousals, rule, smask, min_dur=min_dur,
            profile=prof)
        # 呼吸事件分型（阻塞性/中枢性/混合性）：具体规则由扩展分析插件实现
        if th is not None and ab is not None and classify_resp:
            try:
                fs_f = S("flow").fs
                from ..utils import block_resample
                # 具体分型参数/规则在扩展分析插件中实现，这里只按接口调用
                _algo.engines.classify_resp_events(
                    np.asarray(S("flow").data, float), block_resample(th.data, th.fs, fs_f),
                    block_resample(ab.data, ab.fs, fs_f), fs_f, resp, prof)
            except Exception as ex:  # noqa
                _log.warning("Respiratory event classification failed: %s", ex)
                metrics["classifier_error"] = str(ex)
        events += resp
        trends["呼吸频率"] = rtr["resp_rate"]
        trends["_flow_ratio"] = rtr["flow_ratio"]
        if "SpO2" in trends:
            metrics["hypoxic_burden"] = ox.hypoxic_burden(trends["SpO2"][1], desats, resp, tst_h)

    # 5. 腿动
    if S("leg") is not None:
        step("腿动检测…", 70)
        lms, plms = em.detect_limb_movements(S("leg"), smask)
        events += [e for e in lms if not any(p.start == e.start for p in plms)] + plms

    # 6. 鼾声
    if S("snore") is not None:
        step("鼾声检测…", 78)
        sn = em.detect_snores(S("snore"))
        events += sn
        metrics["snore_n"] = len(sn)
        metrics["snore_index"] = len(sn) / tst_h if tst_h else 0

    # 7. 心率
    step("心率分析…", 85)
    t, hr, r = em.heart_rate_trend(S("ecg"), S("pulse"), dur)
    if hr is not None:
        trends["心率"] = (t, hr)
        ok = np.isfinite(hr) & smask[: len(hr)]
        if ok.any():
            metrics["hr_mean"] = float(np.nanmean(hr[ok]))
            metrics["hr_min"] = float(np.nanmin(hr[ok]))
            metrics["hr_max"] = float(np.nanmax(hr[ok]))
        metrics.update(em.hrv_metrics(r))
        events += em.detect_hr_events(t, hr, smask)

    # 8. 体位
    pos_code = None
    if S("position") is not None:
        tp, pos_code = em.position_trend(S("position"))
        trends["体位"] = (tp, pos_code)

    # 9. 高级分析
    step("高级分析…", 92)
    adv = _algo.advanced
    resp_ev = [e for e in events if e.type in ("Obstructive Apnea", "Central Apnea", "Mixed Apnea", "Apnea", "Hypopnea")]
    try:
        csr, cs = adv.detect_cheyne_stokes(events, tst_h)
        events += csr
        metrics.update(cs)
        if "_flow_ratio" in trends:
            pb, _ = adv.periodic_breathing(trends["_flow_ratio"][1])
            events += pb
    except Exception as ex:
        _log.warning("Cheyne-Stokes / periodic breathing analysis failed: %s", ex)
    if S("etco2") is not None:
        hv, co2_tr, stt = adv.detect_hypoventilation(S("etco2"), hyp)
        events += hv
        trends["CO2 (mmHg)"] = co2_tr
        metrics.update(stt)
    flow_for_ve = None
    if S("flow") is not None:
        flow_for_ve = _algo.engines.prep_flow_for_ventilation(S("flow").data, S("flow").fs)
    elif S("thorax") is not None and S("abdomen") is not None:
        flow_for_ve = (adv.rip_sum_flow(S("thorax"), S("abdomen")), 10.0)
    if flow_for_ve is not None:
        ve = adv.minute_ventilation_eupnea(*flow_for_ve)
        trends["分钟通气 %eupnea"] = (np.arange(len(ve)), ve)
        metrics["ventilatory_burden"] = adv.ventilatory_burden(ve, resp_ev, tst_h)
    if S("thorax") is not None and S("abdomen") is not None:
        tpa, ang = adv.phase_angle_trend(S("thorax"), S("abdomen"))
        trends["胸腹相位角(°)"] = (tpa, ang)
        metrics["phase_angle_mean"] = float(np.nanmean(ang))
    if S("pleth") is not None:
        ptr, pev, pst = adv.pleth_analysis(S("pleth"), r)
        trends.update(ptr)
        events += pev
        metrics.update(pst)
        metrics["autonomic_arousal_index"] = len(pev) / tst_h if tst_h else 0
    if r is not None:
        rev, rst = adv.ecg_rhythm(r, hyp)
        events += rev
        metrics.update(rst)
        metrics.update(adv.hrv_frequency(r))
    if S("emg_chin") is not None:
        bx = adv.detect_bruxism(S("emg_chin"), hyp)
        events += bx
        metrics["bruxism_index"] = len(bx) / tst_h if tst_h else 0
        if hyp is not None:
            rw, rws = adv.rswa(S("emg_chin"), hyp)
            events += rw
            metrics.update(rws)
    if S("eeg") is not None and hyp is not None:
        try:
            metrics.update(adv.cap_analysis(S("eeg"), hyp))
        except Exception as ex:
            _log.warning("CAP analysis failed: %s", ex)
    if pos_code is not None:
        events += adv.position_changes(tp, pos_code)
    if hyp is not None and not markers and not any(e.type.lower().startswith("lights") for e in rec.annotations):
        events += adv.lights_detection(hyp)
    metrics.update(adv.snore_stats([e for e in events if e.type == "Snore"], tst_h))
    if S("cpap") is not None and hyp is not None:
        rows, best = adv.pap_titration(S("cpap"), events, hyp, trends.get("SpO2", (None, None))[1])
        metrics["pap_table"] = rows
        metrics["pap_optimal"] = best
        trends["PAP 压力"] = (np.arange(int(S("cpap").duration)),
                            np.asarray(S("cpap").data[:: max(1, int(S("cpap").fs))], float)[: int(S("cpap").duration)])
    trends.pop("_flow_ratio", None)

    if markers:
        events += list(markers)
    events.sort(key=lambda e: e.start)
    metrics.update(respiratory_metrics(events, hyp, pos_code, tst_h, dur))
    if split_s and hyp is not None:
        metrics["split_night"] = adv.split_night(events, hyp, split_s, dur)
    if naps and hyp is not None:
        metrics["mslt"] = adv.mslt_summary(hyp, naps, nap_mode)
        metrics["mslt"]["mode"] = nap_mode
    metrics["rule"] = {"3A": tr("AASM 3%/Arousal (1A)"), "4": tr("AASM 4% (1B/CMS)"),
                       "flow": tr("Hypopnea without desat/arousal requirement (research criteria)")}.get(rule, rule)
    if pediatric:
        metrics["rule"] += " · " + tr("Pediatric Criteria")
        metrics["severity"] = (tr("Normal") if metrics["ahi"] < 1 else tr("Mild") if metrics["ahi"] < 5
                               else tr("Moderate") if metrics["ahi"] < 10 else tr("Severe"))
    metrics["duration_h"] = dur / 3600
    step("完成", 100)
    res = AnalysisResult(hyp, proba, events, trends, metrics, mapping, auto)
    apply_exclusions(rec, res, rule)
    return res


def recompute_metrics(rec, result: AnalysisResult, rule="3A"):
    """手工修改事件/分期/伪迹/开关灯后重算指标（不重新检测）。"""
    return apply_exclusions(rec, result, rule)


def basic_analyze(rec, mapping=None, progress=None):
    """
    不依赖 sleepscope_algo 的轻量级内置分析：仅用公开标准方法（SpO2 ODI、简单心率峰值检测），
    让未安装算法包的用户也能跑通"分析→总览/波形/报告"的完整流程。精度明显低于
    sleepscope_algo 中经过人工判读数据验证调参的检测算法，仅用于演示/框架自测。
    """
    from ..basic_analyzer import basic_heart_rate_from_pulse, basic_heart_rate_from_waveform, basic_spo2_stats

    def step(msg, p):
        if progress:
            progress(msg, p)

    mapping = dict(mapping or auto_map(list(rec.signals)))
    S = lambda role: rec.signals.get(mapping.get(role)) if mapping.get(role) else None  # noqa
    dur = rec.duration
    events, trends, metrics = [], {}, {"staging_method": "none", "analysis_mode": "basic"}
    step("基础血氧统计…", 40)
    if S("spo2") is not None:
        stats, desats = basic_spo2_stats(S("spo2").data, S("spo2").fs)
        metrics.update(stats)
        events += desats
        trends["SpO2"] = (np.arange(len(S("spo2").data)) / S("spo2").fs, np.asarray(S("spo2").data, float))
    step("基础心率估计…", 70)
    if S("ecg") is not None:
        hr, hr_stats = basic_heart_rate_from_waveform(S("ecg").data, S("ecg").fs)
        metrics.update(hr_stats)
        # 注意：basic_heart_rate_from_waveform 只给整体统计，没有逐时刻心率序列，
        # 不要把原始 ECG 波形误当成心率趋势写进 trends["心率"]（那是 1Hz 心率-时间序列的位置）
    elif S("pulse") is not None:
        hr, hr_stats = basic_heart_rate_from_pulse(S("pulse").data, S("pulse").fs)
        metrics.update(hr_stats)
        if hr_stats:
            # Pulse 通道本身就是数值心率序列，重采样到 1Hz 后可以直接作为心率趋势展示
            from ..utils import block_resample
            pulse_1hz = block_resample(S("pulse").data, S("pulse").fs, 1.0)
            trends["心率"] = (np.arange(len(pulse_1hz)), pulse_1hz)
    metrics["duration_h"] = dur / 3600
    step("完成（基础模式）", 100)
    res = AnalysisResult(None, None, events, trends, metrics, mapping, True)
    apply_exclusions(rec, res)
    return res

# ===================================================================== 分析范围：开关灯 + 伪迹
MARKER_TYPES = ("Lights Off", "Lights On", "Artifact")
ROLE_GROUP = {"thermistor": "flow", "thorax": "flow", "abdomen": "flow", "pulse": "ecg", "pleth": "spo2"}
TREND_ROLE = {"SpO2": "spo2", "心率": "ecg", "呼吸频率": "flow", "分钟通气 %eupnea": "flow", "胸腹相位角(°)": "flow",
              "脉搏波幅度%": "spo2", "PTT (ms)": "spo2", "血压趋势 Δ(mmHg)": "spo2", "CO2 (mmHg)": "etco2",
              "体位": "position", "PAP 压力": "cpap"}


def _grp(r):
    return ROLE_GROUP.get(r, r)


def analysis_periods(events, duration) -> list[tuple[float, float]]:
    """根据手动开关灯标记计算有效分析区间列表 `[(start, end), ...]`。

    规则：
    - 无手动标记 → 整段 `[(0.0, duration)]`；自动估计（`info["auto"]=True`）或越界的标记忽略。
    - 连续同类型标记取更严格的内侧区间：`关1, 关2` → 取 `关2`（后者）；`开1, 开2` → 取 `开1`（前者）。
    - 交替出现的 `关-开-关-开` 形成多段有效分析区间（中间 `开→关` 区间排除在外）。
    - 首个有效标记为 `开` 时，默认 `[0.0, 开]` 有效；末尾未配对的 `关` 默认 `[关, duration]` 有效。
    """
    dur = float(duration)
    if dur <= 0.0:
        return []
    raw = [
        (float(e.start), e.type)
        for e in events
        if e.type in ("Lights Off", "Lights On")
        and not e.info.get("auto")
        and 0.0 <= e.start <= dur
    ]
    if not raw:
        return [(0.0, dur)]
    raw.sort(key=lambda item: (item[0], 0 if item[1] == "Lights Off" else 1))

    # 折叠连续同类型标记：连续关灯取后者，连续开灯取前者
    collapsed: list[tuple[float, str]] = []
    for t, kind in raw:
        if collapsed and collapsed[-1][1] == kind:
            if kind == "Lights Off":
                collapsed[-1] = (t, kind)
        else:
            collapsed.append((t, kind))

    periods: list[tuple[float, float]] = []
    i = 0
    if collapsed[0][1] == "Lights On":
        if collapsed[0][0] > 0.0:
            periods.append((0.0, collapsed[0][0]))
        i = 1
    while i < len(collapsed):
        t_off = collapsed[i][0]
        if i + 1 < len(collapsed):
            t_on = collapsed[i + 1][0]
            if t_on > t_off:
                periods.append((t_off, t_on))
            i += 2
        else:
            if dur > t_off:
                periods.append((t_off, dur))
            i += 1
    return periods


def analysis_period(events, duration):
    """返回有效分析范围的总体起止 `(first_start, last_end)`（兼容旧调用）。"""
    periods = analysis_periods(events, duration)
    if not periods:
        return 0.0, 0.0
    return periods[0][0], periods[-1][1]


def valid_masks(events, duration):
    """1 Hz 掩码 (True=参与分析)：全局 = 任一开关灯有效区间内且无"全部通道"伪迹；按通道组 = 该通道伪迹。"""
    n = int(np.ceil(duration))
    g = np.zeros(n, bool)
    for a0, a1 in analysis_periods(events, duration):
        g[int(a0):int(np.ceil(a1))] = True
    per = {}
    for e in events:
        if e.type != "Artifact":
            continue
        a, b = int(max(0, e.start)), int(min(n, np.ceil(e.start + e.duration)))
        role = _grp(e.channel or "")
        if role in ("", "all"):
            g[a:b] = False
        else:
            per.setdefault(role, np.ones(n, bool))[a:b] = False
    return g, per


def _mask_for(role, g, per):
    m = per.get(_grp(role or ""))
    return g if m is None else (g & m)


def apply_exclusions(rec, result, rule=None):
    """伪迹段/开关灯范围外：事件标记 excluded、趋势置空(NaN)、所有指标按有效时间重算。"""
    from ..model import EVENT_ROLE
    dur = rec.duration
    g, per = valid_masks(result.events, dur)
    n = len(g)
    for e in result.events:
        if e.type in MARKER_TYPES:
            continue
        m = _mask_for(EVENT_ROLE.get(e.type) or e.channel, g, per)
        i = int(min(n - 1, max(0, e.start + e.duration / 2)))
        if not m[i]:
            e.info["excluded"] = True
        else:
            e.info.pop("excluded", None)
    if getattr(result, "trends_raw", None) is None:
        result.trends_raw = dict(result.trends)
    result.trends = {}
    for k, (t, v) in result.trends_raw.items():
        t, v = np.asarray(t), np.asarray(v, float)
        m = _mask_for(TREND_ROLE.get(k, ""), g, per)
        idx = np.clip(t.astype(int), 0, n - 1)
        result.trends[k] = (t, np.where(m[idx], v, np.nan))
    met = dict(result.metrics)
    hyp_a = None
    if result.hypnogram is not None:
        hyp = np.asarray(result.hypnogram)
        centers = np.clip((np.arange(len(hyp)) * EPOCH + EPOCH / 2).astype(int), 0, n - 1)
        hyp_a = np.where(g[centers], hyp, -1)
        met.update(sleep_metrics(hyp_a))
    result.hypnogram_analysis = hyp_a
    smask = (sleep_mask_1hz(hyp_a, dur)[:n] if hyp_a is not None else np.ones(n, bool)) & g
    flow_ok = smask & _mask_for("flow", g, per)
    tst_h = flow_ok.sum() / 3600
    ok_events = [e for e in result.events if not e.info.get("excluded")]
    pos = result.trends_raw.get("体位", (None, None))[1]
    met.update(respiratory_metrics(ok_events, hyp_a, pos, tst_h, dur))
    if "SpO2" in result.trends_raw:
        v = np.asarray(result.trends_raw["SpO2"][1], float)
        k = min(len(v), n)
        valid = np.isfinite(v[:k]) & (v[:k] >= 50.0) & (v[:k] <= 100.0) & _mask_for("spo2", g, per)[:k]
        if valid.any():
            sm = sleep_mask_1hz(hyp_a, dur)[:k] if hyp_a is not None else None
            try:
                ox = load_backend().oximetry
                met.update(ox.spo2_stats(np.nan_to_num(v[:k], nan=95.0), valid, sm))
            except BackendNotAvailable:
                pass  # 未安装算法包时跳过血氧统计重算，其余指标仍正常更新
            met["spo2_max"] = float(np.nanmax(v[:k][valid]))
        else:
            met.update(
                spo2_mean=float("nan"), spo2_min=float("nan"), spo2_max=float("nan"),
                t90_min=float("nan"), t90_pct=float("nan"),
                t88_min=float("nan"), t85_min=float("nan"), t80_min=float("nan"),
                hypoxic_burden=float("nan"), odi=float("nan"), odi_n=0,
            )
    if "心率" in result.trends:
        hr = np.asarray(result.trends["心率"][1], float)
        ok = np.isfinite(hr) & smask[: len(hr)]
        if ok.any():
            met.update(hr_mean=float(np.mean(hr[ok])), hr_min=float(np.min(hr[ok])), hr_max=float(np.max(hr[ok])))
    periods = analysis_periods(result.events, dur)
    t0, t1 = (periods[0][0], periods[-1][1]) if periods else (0.0, 0.0)
    met["analysis_periods"] = periods
    met["analysis_start_s"], met["analysis_end_s"] = float(t0), float(t1)
    met["excluded_min"] = float((n - g.sum()) / 60)
    met["artifact_min"] = float(sum(e.duration for e in result.events if e.type == "Artifact") / 60)
    met["index_hours"] = float(tst_h)
    result.metrics = met
    from .reliability import assess_reliability
    rel = assess_reliability(rec, result, getattr(result, "mapping", None), g_mask=g, per_masks=per)
    met["reliability"] = rel["score"]
    met["reliability_detail"] = rel
    result.metrics = met
    return met
