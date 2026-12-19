"""Traceable Case C knowledge. No labelling from filenames, no changes to rankings."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROFILES = json.loads((HERE / "fault_profiles.json").read_text(encoding="utf8"))
CALIBRATION = json.loads((HERE / "fault_measurements.json").read_text(encoding="utf8"))
# Primary component is an index, not a conclusion about which part failed.
# For example, F12 belongs to the drive path even though its name includes MOSFET.
COMPONENTS = {
    "capacitor": ("电容", "Capacitor"),
    "inductor": ("电感", "Inductor"),
    "mosfet": ("MOSFET", "MOSFET"),
    "diode": ("续流二极管", "Freewheeling diode"),
    "gate_driver": ("驱动电路", "Gate driver"),
    "load": ("负载", "Load"),
}
CASE_TYPES = {"fault": "故障", "parameter_step": "参数突变", "operating_change": "工况变化"}
INDEX_FIELDS = ("fault_id", "code", "component", "component_name", "component_name_en", "case_type", "aliases")


def _index(profile):
    zh, en = COMPONENTS[profile["component"]]
    return dict(component_name=zh, component_name_en=en, component=profile["component"],
                case_type=profile["case_type"], aliases=profile["aliases"])


def _card(profile):
    # Keep comparison snapshots compatible with the strict FaultCard schema.
    return {k: v for k, v in profile.items() if k not in ("metrics", "component", "case_type", "aliases")}


METRICS = {
    "current_mean_A": ("电流均值", "Mean current", "A"),
    "voltage_mean_V": ("电压均值", "Mean voltage", "V"),
    "current_min_A": ("电流最小值", "Minimum current", "A"),
    "current_ripple_A": ("电流纹波", "Current ripple", "A"),
    "voltage_ripple_V": ("电压纹波", "Voltage ripple", "V"),
    "dv_di_ohm": ("平台 ΔVo/ΔiL", "Plateau ΔVo/ΔiL", "Ω"),
    "on_slope_A_per_us": ("高电平 di/dt", "High-gate di/dt", "A/µs"),
    "off_slope_A_per_us": ("低电平 di/dt", "Low-gate di/dt", "A/µs"),
    "duty_pct": ("实际占空比", "Measured duty", "%"),
    "local_returns": ("局部回落次数", "Local returns", ""),
}
SCOPE = ("仅作工况 C 非理想 Buck 仿真案例对照。输入 28 V，100 kHz，6 Ω，健康 L 82 µH、C 470 µF、"
         "绕组电阻 0.31 Ω、ESR 0.18 Ω、ESL 18 nH。使用同初态健康前缀，实测门极，观察 0–800 µs。"
         "下列数值是两个注入时刻的样本，不能作通用阈值。末 8 周期按时间计算均值，纹波取各周期等相位"
         "采样的 95% 与 5% 分位差再平均。平台 ΔVo/ΔiL 不是器件 ESR。局部回落与全波形恢复分开判断。")
LAB = "examples/case_c_fault_lab"
MODEL_NOTES = f"{LAB}/模型接线与等效边界.md"
BOOK = "Erickson & Maksimović, Fundamentals of Power Electronics, ch. 2 (steady-state analysis)"
TI = "https://www.ti.com/lit/an/slva477c/slva477c.pdf"

# M numbers refer to the staged maintenance runs, not the older Buck_C_19 archive.
MAINTENANCE = {
    "H00": ("健康状态", "Healthy State", ""),
    "M01": ("电容量下降", "Capacitance Loss", "C ↓"),
    "M02": ("电容内阻增大", "Capacitor ESR Increase", "ESR ↑"),
    "M03": ("电容量下降且内阻增大", "Capacitance Loss and ESR Increase", "C ↓、ESR ↑"),
    "M04": ("电感量下降", "Inductance Loss", "L ↓"),
    "M05": ("电感绕组电阻增大", "Winding Resistance Increase", "DCR ↑"),
    "M06": ("电感量下降且绕组电阻增大", "Inductance Loss and DCR Increase", "L ↓、DCR ↑"),
    "M07": ("电感和电容同时退化", "Combined Inductor and Capacitor Degradation", "L ↓、C ↓、DCR ↑、ESR ↑"),
}

# These startup settings are contextual comparisons, not extra abrupt-event templates.
STARTUP = {
    "capacitance_loss": ("M01", "M03", "M07"),
    "capacitor_esr": ("M02", "M03", "M07"),
    "core_damage": ("M04", "M06", "M07"),
    "shorted_turns": ("M05", "M06"),
}


def _history(code):
    archive = CALIBRATION["history"]
    original = archive.get("archive/"+code, [])
    notes, index = [], {}
    if original:
        r = original[0]
        origin = "启动前已改变参数的对照" if r["injected_us"] is None else "413 µs 注入的历史案例"
        notes.append(f"{origin} {r['filename']}，末段电流纹波 {r['current_ripple_A']:.5g} A，"
                     f"电压纹波 {r['voltage_ripple_V']:.5g} V。")
        index["archive"] = original
    comparisons = {"core_damage": ("inductance_loss", "lc_loss"), "capacitance_loss": ("lc_loss",)}
    for kind in comparisons.get(code, ()):
        rows = archive["archive/"+kind]
        index["archive/"+kind] = rows
        r = rows[0]
        notes.append(f"上电前改变参数的历史对照 {r['filename']}，末段电流纹波 {r['current_ripple_A']:.5g} A，"
                     f"电压纹波 {r['voltage_ripple_V']:.5g} V。")
    if code in STARTUP:
        notes.append("以下是独立的上电前参数变化对照，不作为突变模板或故障标签。七参数 PANN 标记需复核。")
        for group in ("H00", *STARTUP[code]):
            rows = archive["maintenance/"+group]
            index[group] = [{"file":r["filename"], "sha256":r["sha256"]} for r in rows]
            r = rows[-1]
            notes.append(f"{group} {MAINTENANCE[group][0]}，{r['filename']} 的 L、C、ESR 辨识值分别为 {r['pann_L_uH']:.5g} µH、"
                         f"{r['pann_C_uF']:.5g} µF、{r['pann_ESR_ohm']:.5g} Ω。"
                         f"电流纹波 {r['current_ripple_A']:.5g} A，电压纹波 {r['voltage_ripple_V']:.5g} V。")
    return "\n".join(notes), index


def _doc(profile):
    code = profile["code"]
    rows = CALIBRATION["records"][code]
    ids = ["buck-switch-states", "buck-ripple-sizing"]
    if profile["component"] == "capacitor":
        ids += ["manual-04"]
    if profile["component"] == "inductor":
        ids += ["manual-07"]
    doc_id = "fault-" + profile["fault_id"].lower()
    history, history_index = _history(code)
    features = {k: [r[k] for r in rows] for k in profile["metrics"]}
    def describe(k, v):
        unit = METRICS[k][2]
        return METRICS[k][0]+" "+" / ".join("缺测" if x is None else f"{x:.5g}" for x in v)+" "+unit
    summary = "，".join(describe(k,v).strip() for k,v in features.items())
    examples = "、".join(f"{r['source']}/{r['filename']} ({r['injected_us']:g} µs)" for r in rows)
    content = "\n".join([profile["mechanism"], "支持线索："+profile["support"], "反向证据："+profile["contradiction"],
                          "需要区分："+profile["alternatives"], "进一步核验："+profile["verify"], SCOPE,
                          "按注入先后依次列出。"+summary, "案例索引："+examples,history,
                          "CSV 和波形图是本地仿真档案索引，未随应用发布。模型接线见 "+MODEL_NOTES+"。"
                          "关联资料 "+", ".join(ids)+" 仅说明物理关系与适用边界，未制定本例故障阈值。"])
    index = _index(profile)
    tags = " ".join(["故障诊断 波形特征 fault diagnosis Buck PLECS", code, profile["name_en"],
                     index["component_name"], index["component_name_en"], CASE_TYPES[index["case_type"]],
                     *index["aliases"]])
    return dict(id=doc_id, kind="fault", title=profile["fault_id"]+" "+profile["name"]+" / "+profile["name_en"],
                url=None,tags=tags, **index,
                content=content, summary=profile["support"],fault_id=profile["fault_id"],code=code,
                mechanism=profile["mechanism"],waveform_characteristics=profile["support"],
                quantitative_features=features, supporting_evidence=profile["support"],
                contradictory_evidence=profile["contradiction"],alternatives=profile["alternatives"],
                further_verification=profile["verify"],scope=SCOPE,history_index=history_index,
                references=[{"title":BOOK,"url":None},{"title":"TI SLVA477C · Buck stage sizing","url":TI},
                            {"title":"工况 C 故障注入接线与等效边界","path":MODEL_NOTES,"url":None},
                            {"title":"PLECS 模型模板","path":f"{LAB}/models/{rows[0]['model']}","url":None}],
                related_ids=ids, examples=[{k:r[k] for k in ("source","filename","model","plot","sha256","injected_us","detected_us")} for r in rows])


DOCUMENTS = [_doc(profile) for profile in PROFILES]
BY_CODE = {p["code"]:p for p in PROFILES}
DOC_IDS = {d["code"]:d["id"] for d in DOCUMENTS}


def fault_catalogue():
    """Bilingual built-in cards for on-demand browsing, independent of the user's data."""
    return [dict(_card(p), id=DOC_IDS[p["code"]], **_index(p)) for p in PROFILES]


def _observations(profile, detection, lang):
    tail = (detection.get("physical_features") or {}).get("tail") or {}
    observations = []
    for key in profile["metrics"]:
        metric, unit = METRICS[key][lang], METRICS[key][2]
        if key == "local_returns":
            v = detection.get("evidence",{}).get("recovered_episodes")
            if v is not None:
                observations.append(f"{metric} {v:g}")
            continue
        a, b = (tail.get(side,{}).get(key) for side in ("reference","observed"))
        if a is None or b is None:
            continue
        prefix = ("末段 A → B · ", "Tail A → B · ")[lang]
        observations.append(f"{prefix}{metric} {a:.5g} → {b:.5g} {unit}")
    return observations


def enrich_diagnosis(answer):
    """Attach evidence only for supplied candidates. Never promote a nearest out-of-domain match."""
    candidates = answer.get("candidates",[])
    default = ("quiet" if answer["status"]=="normal" else "insufficient" if answer["status"]=="inconclusive"
               else "matched" if len(candidates)==1 else "ambiguous")
    scope = answer.setdefault("knowledge_scope",default)
    answer["knowledge_evidence"] = []
    if scope not in {"matched","ambiguous"} or answer["status"]!="abnormal":
        return answer
    for code in dict.fromkeys(candidates):
        profile = BY_CODE.get(code)
        if profile is None:
            continue
        card = _card(profile)
        answer["knowledge_evidence"].append(dict(card,id=DOC_IDS[code],observations=_observations(profile,answer,0),
                                                  observations_en=_observations(profile,answer,1)))
    return answer
