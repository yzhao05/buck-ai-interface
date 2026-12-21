/* Compare the active waveform with a separately mapped healthy reference. */
"use strict";
const BuckFault = (() => {
  const names = ["time", "current", "voltage", "pwm"];
  const units = ["time_unit", "current_unit", "voltage_unit"];
  const statuses = {normal:"未发现异常", abnormal:"检测到波形异常", inconclusive:"数据不足，无法判断"};
  function requireResult(result) {
    if (!Object.hasOwn(statuses,result?.status) || !Array.isArray(result.candidates) ||
        !result.candidates.every(code=>typeof code==="string")) {
      throw new Error("响应内容与接口格式不符，请检查后端地址或登录状态。");
    }
    return result;
  }
  const interpretations = {baseline_match:"与健康参考一致", operating_change:"符合工况变化",
    fault_candidate:"存在器件故障候选", ambiguous:"存在多个可能原因", insufficient:"数据不足，无法判断"};
  function interpretation(result) {
    if (result.knowledge_scope==="out_of_domain") return "超出诊断范围";
    if (result.status==="abnormal" && !result.candidates?.length) return "检测到异常，原因待定";
    return interpretations[result.interpretation];
  }
  const reasons = {reference_timing:"请核对健康参考的门极列和开关周期。", insufficient_cycles:"请核对两份记录的起始时间和可比较的周期数。",
    cycle_limit:"共同记录超过 3,000 个开关周期，请截取相同启动条件下的较短记录。",
    baseline_mismatch:"事件前的两条波形已不匹配，请核对初态和工况。", insufficient_coverage:"请核对两份记录的结束时间、采样间隔和数据缺口。",
    quiet:"共同时间段内未见持续的异常偏差。", change:"相对健康参考检测到波形变化。"};
  const candidates = BuckScenarios.candidates;
  const agentTimeout = 180000;
  const progress = enabled => enabled ? "正在提取特征，并由 DeepSeek 核对诊断证据…" : "正在比较电流、电压与门极波形…";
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
    field("use-agent").checked = false;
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
      subject = currentSubject(); field("use-agent").checked = false; clearResult();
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
    field("use-agent").disabled = field("run").disabled;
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
    if (outcome.agent) {
      const decision = document.createElement("div");
      BuckFaultEvidence.decision(decision,outcome.agent);
      box.append(decision,node("Python 初判")," · ");
    }
    const title = document.createElement("strong");
    const summary = interpretation(outcome);
    const heading = outcome.status==="abnormal" && !outcome.candidates.length ? summary : statuses[outcome.status];
    ui(title, heading);
    box.append(title);
    const reason = reasons[outcome.reason];
    for (const label of [summary, reason].filter(label=>label && label!==heading)) {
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
      ["recovered_episodes","支路局部恢复次数","",1], ["voltage_ripple_V","异常后电压纹波（5 周期中位数）"," V",1],
      ["current_ripple_A","异常后电流纹波（周期中位数）"," A",1], ["off_current_A","关断阶段最低电流（周期中位数）"," A",1],
      ["peak_current_delta_A","最大电流差"," A",1], ["peak_voltage_delta_V","最大电压差"," V",1],
      ["period_s","参考开关周期"," µs",1e6], ["baseline_cycles","基线周期数","",1],
      ["time_resolution_s","起始时间分辨率"," µs",1e6]
    ]) {
      if (Number.isFinite(evidence[key])) row(label, fmt(evidence[key] * scale, 5) + unit);
    }
    if (list.childElementCount) box.append(list);
    const evidenceBox = document.createElement("div");
    BuckFaultEvidence.render(evidenceBox, outcome);
    if (!evidenceBox.hidden) box.append(evidenceBox);
  }
  async function upload(file) {
    if (!file || historyLocked() || working) return;
    const owner = currentScope(), batch=taskBatch;
    state.busy = working = true;
    clearResult();
    field("use-agent").checked = false;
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
    const useAgent = field("use-agent").checked;
    clearResult(); state.busy = working = true;
    message = progress(useAgent); controls();
    try {
      await ensureDatasetAvailable();
      batch.controller.signal.throwIfAborted();
      if (owner !== currentScope() || target !== currentSubject() || ref !== reference) return;
      const result = await api("/api/fault-diagnosis", {method:"POST", timeout:useAgent ? agentTimeout : undefined, body:{
        dataset_id:state.dataset.dataset_id, mapping:state.mapping,
        reference_dataset_id:ref.dataset_id, reference_mapping:referenceMapping(),
        ...(useAgent ? {use_agent:true,agent_language:BuckI18n.language} : {})
      }});
      if (batch!==taskBatch || owner !== currentScope() || target !== currentSubject() || ref !== reference) return;
      outcome=requireResult(result); message=""; render();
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
    for (const key of [...names, ...units]) field(key).onchange = () => {
      field("use-agent").checked = false; clearResult(); refresh();
    };
    field("use-agent").onchange = () => { clearResult(); refresh(); };
    field("run").onclick = diagnose;
    document.addEventListener("buck-language-change", render);
  }
  return {bind, refresh, requireResult, candidates, interpretation, progress, agentTimeout, reasons: Object.freeze(reasons)};
})();
