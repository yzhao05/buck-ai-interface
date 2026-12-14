/* Compare the active waveform with a separately mapped healthy reference. */
"use strict";
const BuckFault = (() => {
  const names = ["time", "current", "voltage", "pwm"];
  const units = ["time_unit", "current_unit", "voltage_unit"];
  const statuses = {normal:"未检测到异常", abnormal:"检测到波形异常", inconclusive:"当前证据不足"};
  const interpretations = {baseline_match:"与健康参考一致", operating_change:"符合工况变化",
    fault_candidate:"存在器件故障候选", ambiguous:"多种原因仍可解释波形", insufficient:"现有波形不足以判定"};
  const reasons = {reference_timing:"请核对健康参考的门极列和开关周期。", insufficient_cycles:"请核对两份记录的起始时间和可比较的周期数。",
    cycle_limit:"共同记录超过 3,000 个开关周期，请截取相同启动条件下的较短记录。",
    baseline_mismatch:"事件前的两条波形已不匹配，请核对初态和工况。", insufficient_coverage:"请核对两份记录的结束时间、采样间隔和数据缺口。",
    quiet:"共同时间段内未见持续的异常偏差。", change:"相对健康参考检测到波形变化。"};
  const candidates = {
    output_load_step:"输出负载突变", capacitor_leakage:"电容并联漏电通路（等效候选）", capacitor_short:"电容低阻短路",
    capacitor_open:"电容支路开路", capacitance_loss:"有效容量下降", capacitor_esr:"电容串联阻抗增大",
    intermittent_contact:"间歇性接触故障", winding_open:"绕组通路开路（含端接断开）", shorted_turns:"电感匝间短路",
    core_damage:"有效电感下降（可能为磁芯损伤）", mosfet_open:"MOSFET 沟道无法导通", mosfet_short:"MOSFET 漏源短路",
    diode_open:"续流二极管开路", diode_short:"续流二极管短路", gate_drive_loss:"门极驱动丢失",
    gate_source_damage:"MOSFET 栅源钳位（可能为栅源损伤）", unresolved:"故障位置尚不能区分"
  };
  let scope = "", subject = "", reference = null, outcome = null, message = "", working = false;
  const field = key => document.getElementById("fault-" + key);
  function currentScope() { return JSON.stringify([base, sessionId, activeConversation?.id, document.getElementById("device-workspace-value").value]); }
  function currentSubject() { return JSON.stringify([state.dataset?.sha256, state.mapping]); }
  function referenceMapping() {
    return Object.fromEntries([...names, ...units].map(key => [key, field(key).value]));
  }
  function validReference() {
    const mapped = names.map(key => field(key).value);
    return reference && mapped.every(Boolean) && new Set(mapped).size === mapped.length;
  }
  function clearReference() {
    reference = null;
    field("map").hidden = true;
    field("map").open = false;
    field("reference-name").textContent = "";
    for (const key of names) field(key).replaceChildren();
    clearResult();
  }
  function clearResult() {
    message = "";
    outcome = null;
    field("result").hidden = true;
    field("result").replaceChildren();
  }
  function refresh() {
    if (scope !== currentScope()) {
      scope = currentScope(); clearReference(); field("panel").open = false;
    }
    if (subject !== currentSubject()) {
      subject = currentSubject(); clearResult();
    }
    const panel = document.getElementById("comparison-panel");
    const visible = !panel.hidden && panel.dataset.view === "fault" && Boolean(state.dataset);
    field("panel").hidden = !visible;
    field("subject-name").textContent = state.dataset?.filename || "";
    const locked = !visible || historyLocked() || !state.connected || working;
    field("choose").disabled = locked;
    field("file").disabled = locked;
    for (const key of [...names, ...units]) field(key).disabled = locked;
    field("run").disabled = locked || !state.mapping?.pwm || !validReference();
    const hint = !state.mapping?.pwm ? "请先在当前 CSV 的信号映射中选择并应用实际门极 PWM 列。" :
      reference && !validReference() ? "请选择健康参考的四个不同信号列。" : "";
    ui(field("status"), message || hint);
  }
  function showMapping(data) {
    for (const key of names) {
      const select = field(key);
      const placeholder = new Option("", "");
      ui(placeholder, "选择信号列");
      select.replaceChildren(placeholder, ...data.columns.map(column => new Option(column, column)));
      select.value = data.suggested_mapping[key] || "";
    }
    for (const key of units) field(key).value = data.suggested_mapping[key];
    field("reference-name").textContent = data.filename;
    field("map").hidden = false;
    field("map").open = !validReference();
  }
  function render() {
    const box = field("result");
    box.replaceChildren();
    box.hidden = !outcome;
    if (!outcome) return;
    const node = BuckI18n.node;
    const title = document.createElement("strong");
    ui(title, statuses[outcome.status]);
    box.append(title);
    const reason = reasons[outcome.reason];
    for (const label of [interpretations[outcome.interpretation], reason].filter(Boolean)) {
      const p = document.createElement("p"); ui(p, label); box.append(p);
    }
    const list = document.createElement("dl");
    function row(label, ...value) {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      ui(dt, label); dd.append(...value); list.append(dt, dd);
    }
    if (Number.isFinite(outcome.event_time_s)) row("异常起始时间", fmt(outcome.event_time_s * 1e6, 6) + " µs");
    if (outcome.candidates?.length) {
      const labels = new Set(outcome.candidates.map(key => candidates[key] || candidates.unresolved));
      row("候选解释", ...Array.from(labels).flatMap((label,i) => i ? [" / ", node(label)] : [node(label)]));
    } else if (outcome.status === "abnormal") {
      row("候选解释", node("当前工况或波形特征不足以定位具体器件。"));
    }
    const evidence = outcome.evidence || {};
    for (const [key,label,unit,scale] of [
      ["recovered_episodes","恢复次数","",1], ["voltage_ripple_V","电压纹波"," V",1],
      ["current_ripple_A","周期电流纹波"," A",1], ["off_current_A","关断阶段电流"," A",1],
      ["peak_current_delta_A","最大电流差"," A",1], ["peak_voltage_delta_V","最大电压差"," V",1],
      ["period_s","参考开关周期"," µs",1e6], ["baseline_cycles","基线周期数","",1],
      ["time_resolution_s","起始时间分辨率"," µs",1e6]
    ]) {
      if (Number.isFinite(evidence[key])) row(label, fmt(evidence[key] * scale, 5) + unit);
    }
    if (list.childElementCount) box.append(list);
  }
  async function upload(file) {
    if (!file || historyLocked() || working) return;
    const owner = currentScope(), batch=taskBatch;
    state.busy = working = true;
    clearResult();
    message = "正在读取健康参考波形…";
    controls();
    try {
      const form = new FormData(); form.append("file", file);
      const data = await api("/api/datasets?reference=true&reference_purpose=fault", {method:"POST", body:form});
      if (owner !== currentScope()) return;
      reference = data;
      showMapping(data); message = "";
    } catch (error) {
      if (batch===taskBatch && owner === currentScope()) { clearReference(); message = error.message; }
    } finally {
      if(batch===taskBatch){state.busy = working = false; controls();}
    }
  }
  async function diagnose() {
    if (field("run").disabled) return;
    const owner = currentScope(), target = currentSubject(), ref = reference, batch=taskBatch;
    clearResult(); state.busy = working = true;
    message = "正在比较电流、电压与门极波形…"; controls();
    try {
      await ensureDatasetAvailable();
      batch.controller.signal.throwIfAborted();
      if (owner !== currentScope() || target !== currentSubject() || ref !== reference) return;
      const result = await api("/api/fault-diagnosis", {method:"POST", body:{
        dataset_id:state.dataset.dataset_id, mapping:state.mapping,
        reference_dataset_id:ref.dataset_id, reference_mapping:referenceMapping()
      }});
      if (owner !== currentScope() || target !== currentSubject() || ref !== reference) return;
      if (!Object.hasOwn(statuses,result?.status) || !Array.isArray(result.candidates)) {
        throw new Error("响应内容与接口格式不符，请检查后端地址或登录状态。");
      }
      outcome=result; message=""; render();
    } catch (error) {
      if (batch===taskBatch && owner === currentScope() && target === currentSubject()) {
        if (error.status === 404) { clearReference(); message = "波形缓存已过期，请重新选择健康参考 CSV。"; }
        else message = error.message;
      }
    } finally {
      if(batch===taskBatch){state.busy = working = false; controls();}
    }
  }
  function bind() {
    document.addEventListener("buck-stop-tasks",()=>{if(working){working=false;message="当前任务已停止。";}});
    field("choose").onclick = () => field("file").click();
    field("file").onchange = event => {
      const file=event.target.files[0]; event.target.value=""; void upload(file);
    };
    for (const key of [...names, ...units]) field(key).onchange = () => { clearResult(); refresh(); };
    field("run").onclick = diagnose;
    document.addEventListener("buck-language-change", render);
  }
  return {bind, refresh, candidates: Object.freeze(candidates),
    interpretations: Object.freeze(interpretations), reasons: Object.freeze(reasons)};
})();
