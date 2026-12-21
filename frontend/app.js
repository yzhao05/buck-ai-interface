/* Buildless frontend: safe text rendering, server-owned results, no provider key. */
"use strict";
const $ = (id) => document.getElementById(id);
const ui = window.BuckI18n.text;
const tr = window.BuckI18n.translate;
const local = ["localhost", "127.0.0.1"].includes(location.hostname);
const config = window.BUCK_CONFIG || {};
function savedValue(key) {
  try { return localStorage.getItem(key) || ""; } catch { return ""; }
}
function tokenKey(address) {
  try {
    const url = new URL(address);
    if (!["http:", "https:"].includes(url.protocol)) return null;
    return `buck-access-token:${new URL(".", location.href).pathname}:${url.href.replace(/\/$/, "")}`;
  } catch { return null; }
}
function savedToken(address) {
  const key = tokenKey(address);
  return key ? savedValue(key) : "";
}
let base = savedValue("buck-api-url") || config.apiBaseUrl || (local ? location.origin : "");
let accessToken = savedToken(base);
let gzipCsvBackend = null;
let archiveDatasetBackend = null;
let archiveComparisonBackend = null;
let workspaceArchiveBackend = null;
let archiveUploadBackend = null;
let archiveCommitBackend = null;
let sessionId = crypto.randomUUID();
let taskBatch = {id:crypto.randomUUID(), controller:new AbortController()};
const pendingStops = new Map();
const state = { dataset: null, csvFile: null, mapping: null, summary: null, result: null, resultId: null, savedRun: null,
  truthDraft: {l:"",c:""}, truthComparison: null, truthError: "",
  history: [], connected: false, busy: false, chatBusy: false, syncBusy: false, job: null, chart: null, zoom: null,
  identificationOpen: false, waveformOpen: false };
const fmt = (value, digits = 4) => Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : "—";
const tools = {search_conversation:"检索会话记录", read_conversation_message:"读取历史消息", get_waveform_summary:"读取波形统计", flag_waveform_issue:"标记波形待排查", get_identification_result:"读取辨识结果", get_experiment_history:"读取实验历史", get_analysis_history:"读取历史分析", start_identification:"启动物理辨识", search_knowledge:"检索专业资料", list_knowledge:"浏览知识目录", read_knowledge:"读取知识全文", read_image_curve:"读取图片曲线"};
tools.run_diagnostic_controls="运行参数与初值对照";
tools.calculate_buck_knowledge="计算 Buck 公式";
tools.read_workspace_catalog="读取工作区记录";
tools.operate_workspace="操作工作台";
tools.read_experiment_results="读取所选历史辨识结果";
Object.assign(tools,{get_diagnostic_evidence:'读取训练与残差证据',connect_plecs:'连接或唤醒 PLECS',
  open_plecs_model:'打开电路模型',search_plecs_models:'搜索电路模型文件夹',select_plecs_model:'选择实验电路',get_plecs_models:'读取电路参数和端口',configure_plecs_ports:'修改仿真输出通道',run_plecs_experiment:'运行 PLECS 对比实验',
  get_plecs_job_result:'接回仿真结果',evaluate_plecs_experiment:'比较仿真辨识误差',read_diagnosis:'读取诊断记录',record_diagnosis:'更新诊断证据'});
function localPlecsConfig(){try{return JSON.parse(savedValue(`buck-plecs:${base}`)||'null');}catch{return null;}}
function isLocalBackend(url){
  try{return ['localhost','127.0.0.1','[::1]'].includes(new URL(url).hostname);}catch{return false;}
}
const backendAuthHeaders = new Map();
function appTokenHeader(){
  const fallback = config.studioBackend && base === config.apiBaseUrl ? 'X-Buck-Authorization' : 'Authorization';
  return backendAuthHeaders.get(base) || fallback;
}
function updatePlecsControls(){
  const direct=isLocalBackend($("api-url").value.trim());
  $("plecs-direct-note").hidden=!direct;
  $("bridge-pair").hidden=direct;
  $("bridge-instructions").hidden=direct;
  ui($("bridge-check"),direct?"检查本机 PLECS 连接":"检查连接器状态");
}
let settingsSubmission=0;
async function syncPlecsConfig(config=localPlecsConfig()){
  if(!config)return false;
  const address=base, owner=sessionId, submission=settingsSubmission;
  const local=isLocalBackend(address);
  if(!local && !(await api('/api/bridge/status',{timeout:null})).paired)return false;
  if(address!==base || owner!==sessionId || submission!==settingsSubmission)return false;
  await api(local?'/api/plecs/settings':'/api/bridge/settings',{method:'POST',body:config,timeout:null});
  return true;
}
function notice(text = "", success = false) { ui($("notice-text"), text); $("notice").hidden = !text; $("notice").className = "notice" + (success ? " success" : ""); }
function toggleSection(buttonId, contentId, label, expanded) {
  const button = $(buttonId), content = $(contentId);
  const open = expanded ?? content.hidden;
  content.hidden = !open;
  button.setAttribute("aria-expanded", String(open));
  window.BuckI18n.attr(button,"aria-label",`${open ? "收起" : "展开"}${label}`);
  window.BuckI18n.attr(button,"title",`${open ? "收起" : "展开"}${label}`);
  button.textContent = open ? "−" : "+";
}
function setComposerCollapsed(collapsed) {
  $("chat-form").classList.toggle("compose-collapsed", collapsed);
  const button = $("toggle-chat-compose");
  button.setAttribute("aria-expanded", String(!collapsed));
  for (const attribute of ["aria-label", "title"]) window.BuckI18n.attr(button, attribute, collapsed ? "展开输入框" : "收起输入框");
  button.textContent = collapsed ? "▶" : "▼";
  $("chat-input").rows = collapsed ? 1 : 3;
  $("chat-input").wrap = collapsed ? "off" : "soft";
  try { localStorage.setItem("buck-compose-collapsed", String(collapsed)); } catch { /* Keep the current view without storage. */ }
}
function setPaneCollapsed(side, collapsed) {
  const panel = $(side === "left" ? "sidebar-panel" : "analysis-panel");
  const button = $(`toggle-${side}-pane`);
  $("workspace").classList.toggle(`${side}-collapsed`, collapsed);
  panel.classList.toggle("pane-collapsed", collapsed);
  button.setAttribute("aria-expanded", String(!collapsed));
  const label = side === "left" ? (collapsed ? "展开左栏" : "收起左栏") : (collapsed ? "展开右栏" : "收起右栏");
  for (const attr of ["aria-label", "title"]) window.BuckI18n.attr(button, attr, label);
  button.textContent = (side === "left") !== collapsed ? "‹" : "›";
  if (collapsed) {
    if (side === "left") closeCsvLibrary();
    $("chart-tooltip").hidden = true;
    button.focus({preventScroll:true});
  }
  requestAnimationFrame(drawCharts);
}
function setIdentificationOpen(open) {
  state.identificationOpen = open;
  state.waveformOpen = open;
  $("workspace").classList.toggle("identification-open", open);
  $("workspace").classList.toggle("waveform-open", open);
  $("analysis-panel").hidden = !open;
  $("results-card").hidden = !open;
  $("identification-form").hidden = !open;
  $("enter-identification").hidden = open;
  $("enter-identification").setAttribute("aria-expanded", String(open));
  if (open) {
    setPaneCollapsed("left", false);
    setPaneCollapsed("right", false);
    $("vin").focus({preventScroll:true});
    requestAnimationFrame(drawCharts);
  } else {
    $("chart-tooltip").hidden = true;
    $("enter-identification").focus({preventScroll:true});
  }
  controls();
}
function showWaveform() {
  state.waveformOpen = true;
  $("workspace").classList.add("waveform-open");
  $("analysis-panel").hidden = false;
  setPaneCollapsed("right", false);
  requestAnimationFrame(drawCharts);
}
function errorText(body, fallback) {
  if (typeof body?.detail === "string" && body.detail.trim()) return body.detail;
  if (Array.isArray(body?.detail)) {
    const reasons = body.detail.filter(e => typeof e?.msg === "string").map(e =>
      Array.isArray(e.loc) && e.loc.length > 1 ? `${e.loc.slice(1).join(".")}: ${e.msg}` : e.msg);
    if (reasons.length) return reasons.join("\n");
  }
  return fallback;
}
const CSV_TIMEOUT_MS = 120000;
const httpErrorHints = {
  400: "请求格式无效，请检查提交的数据。",
  401: "身份验证失败，请检查连接设置中的应用口令。",
  403: "服务拒绝访问，请检查账号或应用访问权限。",
  404: "请求的资源不存在，请检查后端地址或重新选择数据。",
  408: "服务端等待接收请求超时，请检查连接后重试。",
  409: "请求与当前任务状态冲突，请检查正在运行的任务。",
  413: "上传请求超过服务端大小限制。",
  415: "服务不支持此次提交的文件格式。",
  422: "提交的数据未通过服务端校验。",
  429: "请求过于频繁，请稍后重试。",
  500: "后端处理请求时发生内部错误，请查看后端日志。",
  502: "网关未收到有效的后端响应。",
  503: "服务暂不可用。",
  504: "网关等待后端响应超时。",
  507: "服务器归档空间不足，CSV 未保存。请检查档案容量。"
};

function startCsvDeadline() {
  const controller = new AbortController();
  const {signal} = controller;
  const timer = setTimeout(() => controller.abort(new Error("导入已达到 2 分钟上限。")), CSV_TIMEOUT_MS);
  return {signal:AbortSignal.any([signal, taskBatch.controller.signal]), timer};
}

// IndexedDB and file reads may outlive the import. Release the UI at the deadline.
function waitForImport(work, signal) {
  if (!signal) return work;
  return new Promise((resolve, reject) => {
    const abort = () => reject(signal.reason);
    if (signal.aborted) abort();
    else signal.addEventListener("abort", abort, {once:true});
    Promise.resolve(work).then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
  });
}

async function prepareCsvTransfer(form, signal) {
  const file = form.get("file");
  if (!(file instanceof File) || file.size < 1024*1024 || file.size > 32*1024*1024 ||
      typeof CompressionStream !== "function") return form;
  const packed = await new Response(file.stream().pipeThrough(new CompressionStream("gzip"), {signal})).blob();
  if (packed.size >= file.size) return form;
  const transfer = new FormData();
  for (const [key,value] of form) {
    if (key === "file") transfer.append(key, packed.slice(0,packed.size,"application/vnd.buck.csv+gzip"),file.name);
    else transfer.append(key,value);
  }
  return transfer;
}
async function api(path, {method = "GET", body, signal, timeout, asBlob = false, archiveCode = "", archiveProtocol = "", owner = sessionId, batch = taskBatch} = {}) {
  if (!base) throw new Error("请在连接设置中填写魔搭创空间的应用地址，或启动本地后端。");
  const route = path.split(/[?#]/, 1)[0];
  const csvPost = method === "POST" && ["/api/datasets", "/api/datasets/from-archive", "/api/analyze"].includes(route);
  if (timeout === undefined && !signal) timeout = csvPost ? CSV_TIMEOUT_MS : 90000;
  if (route !== "/api/tasks/stop") {
    signal = signal ? AbortSignal.any([signal,batch.controller.signal]) : batch.controller.signal;
    const stopping = pendingStops.get(owner);
    if (stopping) await stopping;
    signal.throwIfAborted();
  }
  const controller = timeout == null ? null : new AbortController();
  const forwardAbort = () => controller?.abort(signal.reason);
  if (signal?.aborted) forwardAbort();
  else if (controller) signal?.addEventListener("abort", forwardAbort, {once:true});
  const requestSignal = controller?.signal || signal;
  const timer = controller && setTimeout(() => controller.abort(), timeout);
  let receivedResponse = false;
  const headers = {"X-Session-ID": owner};
  if (method === "POST" && !route.startsWith("/api/archive/")) headers["X-Task-Batch"] = batch.id;
  if (accessToken && path !== "/api/health") headers[appTokenHeader()] = `Bearer ${accessToken}`;
  if (archiveCode) headers["X-Archive-Key"] = archiveCode;
  if (archiveProtocol) headers["X-Archive-Protocol"] = archiveProtocol;
  if (body && !(body instanceof FormData)) headers["Content-Type"] = "application/json";
  try {
    requestSignal?.throwIfAborted();
    if (route === "/api/datasets" && body instanceof FormData) {
      const file = body.get("file");
      if (!(file instanceof File) || !file.name.toLowerCase().endsWith(".csv")) throw new Error("请上传 .csv 文件。");
      if (!file.size) throw new Error("文件为空，请从 PLECS 重新导出数据。");
      if (file.size > 32 * 1024 * 1024) throw new Error("CSV 原文件超过 32 MiB，请缩短导出区间或降低导出采样密度。");
    }
    if (gzipCsvBackend === base && method === "POST" && body instanceof FormData &&
        (path.split("?")[0] === "/api/datasets" || /^\/api\/archive\/conversations\/[^/]+\/files\//.test(path))) {
      try { body = await prepareCsvTransfer(body, requestSignal); }
      catch { throw new Error("读取或压缩文件失败，请重新选择可在本机打开的 CSV。"); }
    }
    const response = await fetch(base.replace(/\/$/, "") + path, {method, headers,
      body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined, signal: requestSignal});
    receivedResponse = true;
    requestSignal?.throwIfAborted();
    if (response.ok && asBlob) return await response.blob();
    if (response.status === 204 && !csvPost && route !== "/api/demo") return {};
    let data;
    try {
      data = await response.json();
    } catch (error) {
      if (requestSignal?.aborted) throw error;
      if (response.ok) {
        if (!(error instanceof SyntaxError)) throw error;
        throw new Error("响应内容与接口格式不符，请检查后端地址或登录状态。");
      }
      data = {};
    }
    if (!response.ok) {
      const hint = httpErrorHints[response.status] || "服务返回错误，请按 HTTP 状态码检查该接口。";
      const detail = errorText(data, "");
      const reason = detail && detail !== hint ? hint + "\n" + detail : hint;
      throw Object.assign(new Error(`HTTP ${response.status} · ${method} ${path.split(/[?#]/)[0]}\n${reason}`),
        {status:response.status,detail:data?.detail,retryAfter:Number(response.headers.get("Retry-After"))});
    }
    if (method === "POST" && ["/api/datasets","/api/datasets/from-archive","/api/demo"].includes(route) &&
        !(data?.dataset_id && data.filename && Array.isArray(data.columns) && data.suggested_mapping && Number.isInteger(data.rows))) {
      throw new Error("响应内容与接口格式不符，请检查后端地址或登录状态。");
    }
    if (route === "/api/analyze" && !(data?.current && data.voltage && Array.isArray(data.chart?.time_s)
        && Array.isArray(data.chart.current_A) && Array.isArray(data.chart.voltage_V))) {
      throw new Error("响应内容与接口格式不符，请检查后端地址或登录状态。");
    }
    requestSignal?.throwIfAborted();
    return data;
  } catch (error) {
    if (signal?.aborted) throw signal.reason;
    if (controller?.signal.aborted) {
      throw new Error(`请求超时（${timeout / 1000} 秒）：${method} ${route}`);
    }
    if (error instanceof TypeError) {
      const reason = navigator.onLine === false ? "浏览器处于离线状态，请恢复网络连接后重试。"
        : receivedResponse ? "服务端响应传输中断，请重试。" : "浏览器未收到 HTTP 响应。请检查网络、后端地址和跨域设置。";
      throw new Error(`${method} ${route}\n${reason}`);
    }
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", forwardAbort);
  }
}
function resolvePwmSource(selected, mode, method, mapping) {
  if (selected !== "auto") return selected;
  if (mode === "FULL_STAGE") return method === "pann" || mapping?.pwm ? "measured" : "controller";
  return mapping && !mapping.pwm ? "controller" : "measured";
}
function pwmSource() {
  return resolvePwmSource($("pwm-source").value, $("fit-mode").value, $("fit-method").value, state.mapping);
}
function stagePartIsFree(changes, field, id) {
  return Object.hasOwn(changes,field) ? changes[field] === null : $(id).value === "";
}
function usesCircuitFitSeeds(changes={}, mapping=state.mapping) {
  const currentMode=$("fit-mode").value, mode=changes.mode ?? currentMode;
  const method=changes.method ?? (mode==="FULL_STAGE" && mode!==currentMode ? "circuit_fit" : $("fit-method").value);
  return mode==="FULL_STAGE" && method==="circuit_fit"
    && resolvePwmSource(changes.pwm_source ?? $("pwm-source").value,mode,method,mapping)==="measured"
    && stagePartIsFree(changes,"inductance_h","stage-l") && stagePartIsFree(changes,"capacitance_f","stage-c");
}
function prepareControllerDefaults() {
  if ($("fit-mode").value === "FULL_STAGE" || pwmSource() !== "controller") return;
  if (!$("start-ms").value) $("start-ms").value = "0";
  if (!$("end-ms").value) {
    const end = state.summary?.end_s;
    $("end-ms").value = Number.isFinite(end) && end > 0 ? String(Number(Math.min(0.8, end*1000).toPrecision(12))) : "0.8";
  }
}
let reviewedWave = null;
function controls() {
  window.BuckComparisonView?.updateButtons();
  BuckDevices.refresh();
  BuckFault.refresh();
  const full = $("fit-mode").value === "FULL_STAGE";
  ui($("pwm-source").querySelector('[value="controller"]'), full ? "模型闭环 · RC 补偿与 PWM" : "三列 CSV · 已知控制器重建");
  const jointParasitics = full || $("fit-mode").value === "LC_RL_RC";
  $("full-stage-inputs").hidden=!full;
  const method=$("fit-method");
  method.querySelector('[value="circuit_fit"]').disabled=!full;
  method.querySelector('[value="weighted_integral"]').disabled=full;
  if(full && method.value==="weighted_integral") method.value="circuit_fit";
  if(!full && method.value==="circuit_fit") method.value="weighted_integral";
  const fullPann = full && method.value==="pann";
  const pannOption=method.querySelector('[value="pann"]');
  ui(pannOption, pannOption.disabled ? "PANN · 需后端 PyTorch" : full ? "PANN · 完整非理想模型，联合辨识" : "PANN · 物理网络微调");
  ui($("pwm-source").querySelector('[value="auto"]'), fullPann ? "自动：回放实测门极 PWM" : full ? "自动：有门极列时回放，否则使用模型闭环" : "自动：有 PWM 列则使用，否则重建");
  if(jointParasitics && $("include-parasitics").value!=="true") {
    $("include-parasitics").value="true";
    $("controller-confirmed").value="no";
  }
  for(const id of ["inductor-resistance","capacitor-esr"]) {
    $(id).required=!jointParasitics;
    $(id).placeholder=jointParasitics ? "" : "0";
  }
  const waiting = historyLocked();
  if (reviewedWave!==state.summary) reviewedWave=null;
  const reviewable=Boolean(state.dataset && state.mapping && state.summary && !state.savedRun);
  $("analyze-waveform").disabled=waiting || !state.connected || !activeConversation || !reviewable;
  $("wave-review-actions").hidden=!reviewable || reviewedWave!==state.summary;
  $("wave-review-fit").disabled=waiting;
  $("wave-review-fault").disabled=waiting;
  $("chat-mode").disabled=waiting || !state.connected || !$("chat-mode").querySelector("option:not(:disabled)");
  $("diagnostic-reference-file").disabled=waiting || !state.result;
  $("choose-diagnostic-reference").disabled=waiting || !state.result;
  $("diagnostic-reference-confirm").disabled=waiting || !selectedDiagnosticReference();
  $("pwm-denoise").disabled=waiting;$("pwm-filter-cycles").disabled=waiting || $("pwm-denoise").value==='none';
  for(const id of ["chat-attachment-choice","chat-pdf-file","attach-circuit-image","chat-image-file","reuse-chat-image"]) $(id).disabled=waiting;
  $("toggle-result-library").disabled=!activeConversation || (waiting && $("result-library-menu").hidden);
  document.querySelectorAll(".result-library-item").forEach(button=>button.disabled=waiting);
  $("ask-error").disabled = !state.result || (waiting && $("analysis-menu").hidden);
  for(const id of ["analyze-here","analyze-new"]) $(id).disabled=waiting || !state.result;
  if (!state.result) closeAnalysisMenu();
  renderAnalysisHistory();
  $("calculate-parameter-error").disabled=waiting || !state.result;
  for (const input of $("truth-fields").querySelectorAll("input")) input.disabled=waiting || !state.result;
  window.BuckCircuit.setBusy(waiting); window.BuckCircuit.render();
  $("chat-input").disabled = state.syncBusy;
  $("open-settings").disabled = state.syncBusy || archiveRunning;
  $("sync-now").disabled = waiting || !state.connected || archiveRunning;
  $("sync-verify").disabled = waiting || !state.connected || archiveRunning;
  $("apply-mapping").disabled = !state.dataset || waiting;
  $("load-demo").disabled = waiting;
  $("toggle-csv-library").disabled = !activeConversation || (waiting && $("csv-library-menu").hidden);
  document.querySelectorAll(".csv-library-item").forEach(button=>button.disabled=waiting);
  $("empty-demo").disabled = waiting;
  $("csv-file").disabled = waiting;
  $("clear-data").disabled = waiting;
  $("send-chat").disabled = waiting || !state.connected || !activeConversation;
  window.BuckComparisonView?.resumeMaintenanceGuide();
  $("delete-chat").disabled = waiting;
  $("new-chat").disabled = waiting;
  document.querySelectorAll(".history-item").forEach(button => button.disabled = waiting);
  $("leave-identification").disabled = waiting;
  $("pann-settings").hidden = $("fit-method").value !== "pann";
  for (const id of ["pann-state","pann-cycles"]) $(id).closest("label").hidden=fullPann;
  const reconstructed = pwmSource() === "controller";
  $("controller-settings").hidden = !reconstructed || full;
  $("fit-mode").querySelector('[value="LCR"]').disabled = reconstructed;
  if (reconstructed && $("fit-mode").value === "LCR") $("fit-mode").value = "LC";
  if(full) ui($("parasitic-hint"),fullPann
    ? "完整非理想 PANN：映射实测 PWM，填写负载 R，将 L、C 留空。寄生项留空参与联合估计，填写数值则固定。"
    : "七项分别设置：留空辨识，正数固定，0 忽略。使用绕组电流和输出端电压。自动模式优先回放已映射的实际门极，缺少门极列时使用模型闭环。");
  else ui($("parasitic-hint"), jointParasitics ? "联合模式：负载 R 固定；每项电阻留空辨识，正数固定，0 忽略。CSV 电压必须是输出端 vo。" : "两项均为已知值，不参与辨识。开启后请填写两项，可显式填写 0；CSV 电压必须是输出端 vo。");
  const parasiticEnabled = $("include-parasitics").value === "true";
  $("parasitic-settings").hidden = !parasiticEnabled;
  const parameterIds=full ? BuckCircuit.parts.map(p=>p[2]) : ["inductor-resistance","capacitor-esr"];
  const parasiticMissing = parasiticEnabled && parameterIds.some(id=>!(jointParasitics && $(id).value==="" && !$(id).validity.badInput) && !validNumericInput($(id)));
  const showSeeds = usesCircuitFitSeeds();
  $("circuit-fit-seeds").hidden = !showSeeds;
  let invalidSeed = false;
  for (const [,,id] of BuckCircuit.parts) {
    const input = $("seed-" + id);
    const available = showSeeds && !$(id).value;
    input.disabled = waiting || !available;
    input.closest("label").hidden = !available;
    if (available && (input.validity.badInput || (input.value && !validNumericInput(input)))) invalidSeed = true;
  }
  $("seed-input-error").hidden = !invalidSeed;
  ui($("parasitic-error"),full?"请检查七项参数的单位和范围，或清空相应输入框以辨识。":"请填写电感绕组电阻和电容 ESR（Ω，0～1000），再开始辨识。");
  $("parasitic-error").hidden = !parasiticMissing;
  const sameResult = resultMatchesCurrent(state.result);
  $("identify").disabled = !state.identificationOpen || !state.connected || !state.mapping || waiting || sameResult || parasiticMissing || invalidSeed;
  $("identify-complete-hint").hidden = !state.result;
  ui($("identify-complete-hint"), sameResult
    ? "当前配置已完成辨识。修改上方参数后可重新辨识。"
    : "右侧显示上次结果。点击开始参数辨识后，将按当前设置重新计算。");
  $("fixed-r-label").hidden = $("fit-mode").value === "LCR";
  $("method-hint").hidden = $("fit-method").value !== "weighted_integral";
  for (const id of ["include-parasitics","inductor-resistance","capacitor-esr","map-time","map-current","map-voltage","map-pwm","time-unit","current-unit","voltage-unit","vin","frequency","fit-mode","fixed-r","fit-method","pann-state","pann-cycles","pann-epochs","start-ms","end-ms","train-fraction","pwm-source","controller-confirmed"]) $(id).disabled = waiting;
  for(const [, , id] of BuckCircuit.parts) $(id).disabled=waiting;
  if(full) {
    if(fullPann && fullPannInputIssue()) $("identify").disabled=true;
    if(pwmSource()==="measured" && !state.mapping?.pwm) $("identify").disabled=true;
  }
  renderIdentificationPlan();
}
function setChatModels(health){
  const picker=$("chat-mode");
  const available=health?.chat_models ?? (health?.chat_mode==="deepseek"?["deepseek"]:[]);
  for(const option of picker.options)option.disabled=!available.includes(option.value);
  let preferred;
  try{preferred=localStorage.getItem("buck-chat-model:"+base);}catch{}
  const chosen=Array.from(picker.options).find(option=>option.value===preferred && !option.disabled)
    || Array.from(picker.options).find(option=>!option.disabled);
  picker.value=chosen?.value || "deepseek";
  picker.title=tr(chosen?"聊天模型":health?"未配置聊天模型密钥":"等待连接分析后端");
  picker.disabled=!chosen || historyLocked();
}
$("chat-mode").addEventListener("change",()=>{
  try{localStorage.setItem("buck-chat-model:"+base,$("chat-mode").value);}catch{}
});
async function connect() {
  const address = base;
  $("connection-status").className = "status";
  $("connection-status").replaceChildren(document.createElement("i"), window.BuckI18n.node("正在连接"));
  try {
    const health = await api("/api/health", {timeout: 60000});
    if (address !== base) return false;
    if (typeof health?.chat_mode !== "string") throw new Error("该地址未返回 Buck Lab 服务状态，请填写实际运行应用的地址。");
    if (['Authorization','X-Buck-Authorization'].includes(health.app_auth_header)) {
      backendAuthHeaders.set(address,health.app_auth_header);
    } else {
      backendAuthHeaders.delete(address);
    }
    archiveEnabled=Boolean(health.archive_enabled); archivePersistent=Boolean(health.archive_persistent);
    if (!archiveEnabled) syncStatus("此后端尚未启用双向同步，请更新后端。");
    state.connected = true;
    $("connection-status").className = "status connected";
    $("connection-status").replaceChildren(document.createElement("i"), window.BuckI18n.node("后端已连接"));
    gzipCsvBackend = health.csv_upload_gzip === true ? base : null;
    archiveDatasetBackend = health.archive_dataset_import === true ? base : null;
    archiveComparisonBackend = health.archive_comparison === true ? base : null;
    workspaceArchiveBackend = health.workspace_archive === true ? base : null;
    archiveUploadBackend = health.archive_csv_upload === true ? base : null;
    archiveCommitBackend = health.archive_dataset_commit === true ? base : null;
    setChatModels(health);
    const pannOption = $("fit-method").querySelector('[value="pann"]');
    pannOption.disabled = !health.pann_available;
    if (!health.pann_available && $("fit-method").value === "pann") {
      $("fit-method").value = "weighted_integral";
    }
    const source = health.source_url || config.sourceUrl;
    if (source && /^https:\/\//.test(source)) { $("source-link").href = source; ui($("source-link"), "本项目源码 ↗"); }
    if (health.requires_token && !accessToken) notice("后端已连接。请在连接设置中输入应用访问口令后上传数据。");
    else notice();
    return true;
  } catch (error) {
    if (address !== base) return false;
    state.connected = false;
    $("connection-status").replaceChildren(document.createElement("i"), window.BuckI18n.node("尚未连接"));
    setChatModels(null);
    notice(error.message);
    return false;
  } finally { controls(); }
}
function mappingFromForm() {
  return {time:$("map-time").value, current:$("map-current").value, voltage:$("map-voltage").value,
    pwm:$("map-pwm").value || null, time_unit:$("time-unit").value, current_unit:$("current-unit").value, voltage_unit:$("voltage-unit").value};
}
function fullPannInputIssue() {
  if ($("fit-mode").value!=="FULL_STAGE" || $("fit-method").value!=="pann") return "";
  if (pwmSource()!=="measured" || !state.mapping?.pwm) return "完整非理想 PANN 需要映射实际门极 PWM。";
  if (["stage-l","stage-c"].some(id => $(id).value!=="" || $(id).validity.badInput)) return "完整非理想 PANN 要求将 L 和 C 留空。";
  return "";
}
function missingMeasuredPwmHint() {
  return $("fit-mode").value==="FULL_STAGE"
    ? "请映射实际门极 PWM 列，或选择模型闭环。"
    : "当前未映射实际 PWM 列，请补齐，或选择并确认控制器重建。";
}
function readyStatus() {
  const issue=fullPannInputIssue();
  if (issue) {
    ui($("job-status"), issue);
    return;
  }
  ui($("job-status"), $("fit-mode").value==="FULL_STAGE" && pwmSource()==="controller" ? "数据就绪 · 可开始辨识" : pwmSource() === "controller"
    ? ($("controller-confirmed").value === "yes" ? "三列数据就绪 · 固定 R 辨识 L/C" : "请确认已知控制电路配置后开始辨识")
    : state.mapping?.pwm ? "数据就绪 · 可开始辨识" : missingMeasuredPwmHint());
}
function validNumericInput(el) {
  // Disabled controls are excluded from browser constraint validation. Chat
  // temporarily disables the form, but its draft still needs the same checks.
  const probe=el.cloneNode();probe.disabled=false;probe.value=el.value;
  return Boolean(el.value.trim()) && !el.validity.badInput && Number.isFinite(Number(el.value)) && probe.checkValidity();
}
function options({allowIncompleteParasitics=false}={}) {
  const numeric = (id) => {
    const el = $(id);
    if (!validNumericInput(el) || (id==="fixed-r" && Number(el.value)<=0.01)) throw new Error("请检查工况输入范围：" + el.closest("label")?.textContent.trim());
    return Number(el.value);
  };
  const includeParasitics = $("include-parasitics").value === "true";
  const full = $("fit-mode").value==="FULL_STAGE";
  const missingDraft = id => (full || allowIncompleteParasitics || $("fit-mode").value==="LC_RL_RC") && $(id).value === "" && !$(id).validity.badInput;
  if(includeParasitics && ["inductor-resistance","capacitor-esr"].some(id=>!missingDraft(id) && !validNumericInput($(id))))
    throw new Error(tr("请填写电感绕组电阻和电容 ESR（Ω，0～1000），再开始辨识。"));
  const seeds = {};
  if (usesCircuitFitSeeds()) {
    for (const [key,,id,,,scale] of BuckCircuit.parts) {
      const input = $("seed-" + id);
      if (!$(id).value && (input.value || input.validity.badInput)) {
        if (!validNumericInput(input)) throw new Error(tr("请检查初值范围或留空使用自动起点。"));
        seeds[key] = Number((Number(input.value) / scale).toPrecision(15));
      }
    }
  }
  return {include_parasitics:includeParasitics,
    circuit_fit_initial:Object.keys(seeds).length ? seeds : null,
    ...($("fit-mode").value==="LC_RL_RC" ? {joint_zero_is_fixed:true} : {}),
    inductor_resistance_ohm:includeParasitics && !missingDraft("inductor-resistance") ? numeric("inductor-resistance") : null,
    capacitor_esr_ohm:includeParasitics && !missingDraft("capacitor-esr") ? numeric("capacitor-esr") : null,
    ...(full ? Object.fromEntries(BuckCircuit.parts.map(([,field,id,,,scale])=>[field,missingDraft(id)?null:Number((numeric(id)/scale).toPrecision(15))])) : {}),
    vin:numeric("vin"), frequency_hz:numeric("frequency")*1000,
    pwm_source:pwmSource(), controller_confirmed:$("controller-confirmed").value === "yes",
    controller:(full ? $("controller-parameters").value : pwmSource() === "controller") ? window.BuckCircuit.read() : null,
    pwm_denoise:!full && pwmSource()==='controller' ? $("pwm-denoise").value : 'sg',
    pwm_filter_cycles:!full && pwmSource()==='controller' ? ($("pwm-denoise").value==='none' ? 1 : numeric('pwm-filter-cycles')) : 6,
    start_s:$("start-ms").value === "" && !$("start-ms").validity.badInput ? null : numeric("start-ms")/1000,
    end_s:$("end-ms").value === "" && !$("end-ms").validity.badInput ? null : numeric("end-ms")/1000,
    train_fraction:Number($("train-fraction").value)/100, mode:$("fit-mode").value,
    resistance_ohm:numeric("fixed-r"), method:$("fit-method").value,
    epochs:$("fit-method").value === "pann" ? numeric("pann-epochs") : 100,
    pann_initial_state:$("pann-state").value, pann_window_cycles:Number($("pann-cycles").value)};
}
function resultMatchesData(result) {
  return Boolean(result && state.dataset && state.mapping
    && result.file_sha256 === state.dataset.sha256
    && Object.entries(state.mapping).every(([key,value]) => result.mapping?.[key] === value));
}
function resultMatchesCurrent(result, {requireCurrentSolver=true}={}) {
  // Drafts may be temporarily blank/invalid while typing. They never invalidate a completed run.
  if (!resultMatchesData(result)) return false;
  if (requireCurrentSolver && result.options?.mode === "FULL_STAGE" && !result.diagnostics?.fixed_step_s) return false;
  // The new closed-loop solver covers free L and C with any free parasitic.
  const opts = result.options;
  if (requireCurrentSolver && opts?.mode === "FULL_STAGE" && opts.method === "circuit_fit" && opts.pwm_source === "controller"
      && opts.inductance_h == null && opts.capacitance_f == null
      && BuckCircuit.parts.filter(([,field]) => opts[field] == null).length > 2
      && !result.diagnostics?.closed_loop_joint_strategy) return false;
  // Older measured-gate fits ranked starts on a subset of training observations.
  if (requireCurrentSolver && usesCircuitFitSeeds() && !result.diagnostics?.multistart?.scoring_observations) return false;
  try {
    return Object.entries(options()).every(([key,value]) => value && typeof value === "object"
      ? (key !== "circuit_fit_initial" || Object.keys(value).length === Object.keys(result.options?.[key] || {}).length)
        && Object.entries(value).every(([field,number])=>result.options?.[key]?.[field] === number)
      : (result.options?.[key] ?? (key==="include_parasitics" ? false : null)) === value);
  } catch { return false; }
}
function invalidateResult() {
  displayPWMQuality(null);
  closeResultLibrary();state.savedRun=null;$("selected-result").value="";
  $("selected-result-name").hidden=true;$("result-archive-note").hidden=true;
  closeAnalysisMenu();
  clearReportDownloads();
  state.result = null; state.resultId = null;
  state.truthDraft={l:"",c:""};state.truthComparison=null;state.truthError="";displayTruthComparison();
  $("result-assessment").hidden = true;
  $("review-reasons").hidden = true; $("review-reason-list").replaceChildren();
  $("full-stage-results").hidden = true;
  $("full-stage-results").replaceChildren();
  $("result-parasitics").hidden = true;
  $("result-l").closest(".parameter-grid").hidden = false;
  for (const key of ["result-l", "result-c", "result-r"]) ui($(key), "—");
  ui($("result-badge"), "等待计算"); $("result-badge").className = "badge";
  ui($("result-notes"), "拟合完成后显示估计参数和留出误差。没有独立真值时，不报告参数真实误差。");
  $("validation").hidden = true; $("diagnostics").hidden = true;
  $("ask-error").disabled = true; $("download-report").disabled = true;
  state.chart = state.summary?.chart ?? null;
  drawCharts();
}
function fillMappings(dataset) {
  for (const [name, id] of [["time","map-time"],["current","map-current"],["voltage","map-voltage"],["pwm","map-pwm"]]) {
    const select = $(id); select.replaceChildren();
    if (name === "pwm") { const option = new Option("", ""); ui(option,"不选择（无 PWM 列）"); select.add(option); }
    dataset.columns.forEach(c => select.add(new Option(c, c)));
    select.value = dataset.suggested_mapping[name] || "";
  }
  for (const id of ["time-unit","current-unit","voltage-unit"]) $(id).selectedIndex = 0;
}
async function uploadCsvDataset(file,signal,{keep,reference=false,epoch,stageOnly=false,backupSource}={}) {
  const archive=!reference && epoch!=null && canArchiveUpload() && !stageOnly;
  // Local mode saves in the browser first and syncs in the background.
  // Associate the temporary parse with this vault without writing a second CSV.
  const localStage=file && !reference && !serverArchiveOnly() && supportsArchiveWrites() && archiveCommitBackend===base;
  const device=BuckDevices.current().id;
  const request={method:"POST",signal,archiveCode:archive || stageOnly || localStage ? archiveKey : ""};
  let path="/api/demo";
  if (file) {
    path="/api/datasets"+(reference ? "?reference=true" : keep ? "?keep_dataset_id="+encodeURIComponent(keep) : "");
    const form=new FormData();
    form.append("file",file);
    if (stageOnly || localStage) form.append("stage_only","true");
    if ((archive || stageOnly) && backupSource) {
      form.append("backup_conversation_id",backupSource.conversationId);
      form.append("backup_epoch",String(backupSource.epoch));
    }
    if (archive) {
      form.append("archive_epoch",String(epoch));
      form.append("archive_device",device);
    }
    request.body=form;
  } else if (archive) request.body={epoch,device};
  const dataset=await api(path,request);
  if (archive) verifyArchivedWave(dataset,dataset.archived_wave,epoch,device);
  return dataset;
}
async function importData(file = null, entry = null, confirmedMapping = null, deviceSource = null, progress = "") {
  if (historyLocked()) return;
  const scope=BuckDevices.current().scope;
  if (entry?.scope && entry.scope!==scope) return;
  // An explicit import belongs to the latest clear generation already received
  // locally. A later clear during this request must still invalidate this file.
  const uploadEpoch=csvImportEpoch(entry);
  state.busy = true; controls(); notice();
  ui($("job-status"), "正在读取并检查数据…");
  const status = $("csv-import-status");
  status.hidden = false;
  ui(status,entry ? "正在从历史会话恢复 CSV…" : "正在读取并检查数据…");
  const {signal, timer} = startCsvDeadline();
  const demo=!file && !entry;
  let stage = "读取 CSV 失败", archived=false;
  try {
    const restored=entry && await waitForImport(resolveHistoricalCsv(entry,signal,
      {copyEpoch:deviceSource ? null : uploadEpoch,keep:state.dataset?.dataset_id}),signal);
    if (restored?.file) file=restored.file;
    let uploaded=restored?.dataset;
    stage = "上传或解析 CSV 失败";
    if (file || demo) {
      if (file) status.textContent = `${progress}${tr("正在上传 CSV")} · ${file.name} · ${(file.size/1048576).toFixed(2)} MiB`;
      uploaded=await uploadCsvDataset(file,signal,{epoch:deviceSource ? null : uploadEpoch,
        stageOnly:Boolean(deviceSource && canCommitCsv()),backupSource:restored?.backupSource,
        keep:supportsArchiveWrites() ? state.dataset?.dataset_id : null});
    }
    signal.throwIfAborted();
    if (scope!==BuckDevices.current().scope) return;
    if ((readConversation(activeConversation.id)?.file_epoch || 0)>uploadEpoch ||
        savedValue(conversationPrefix+"deleted:"+activeConversation.id))
      throw new Error("此 CSV 所属会话已删除或数据已清除，请重新选择。");
    archived=Boolean(uploaded.archived_wave);
    activeConversation.file_epoch=uploadEpoch;
    state.deviceWaveSource=deviceSource;
    state.dataset = uploaded; BuckDevices.rememberWave(null,uploaded.archived_wave); state.mapping = null; state.summary = null; state.chart = null; state.zoom = null;
    $("chart-container").hidden=true; $("chart-empty").hidden=false;
    for (const id of ["stat-voltage","stat-current","stat-duration"]) ui($(id),"—");
    ui($("stat-points"),"正在读取并检查数据…");
    $("wave-subtitle").textContent=uploaded.filename;
    state.csvFile = null;
    ui(status,restored?.dataset ? "正在准备历史波形…" : "CSV 已接收，正在准备波形…");
    invalidateResult(); fillMappings(uploaded);
    if (confirmedMapping) {
      for (const [field,id] of Object.entries({time:"map-time",current:"map-current",voltage:"map-voltage",pwm:"map-pwm",time_unit:"time-unit",current_unit:"current-unit",voltage_unit:"voltage-unit"}))
        $(id).value=confirmedMapping[field] || "";
    }
    $("controller-confirmed").value = "no";
    $("file-info").hidden = false; $("file-name").textContent = uploaded.filename;
    ui($("file-rows"), `${uploaded.rows.toLocaleString()} 行 · CSV 已读取`);
    ui($("chat-context"), `已关联：${uploaded.filename}`);
    $("start-ms").value = demo ? "0" : ""; $("end-ms").value = demo ? "0.8" : "";
    if (demo) { $("vin").value = "28"; $("frequency").value = "100"; }
    stage = "保存 CSV 副本失败";
    if (restored?.dataset || (uploaded.archived_wave && archivePersistent)) csvWarning();
    else await waitForImport(archiveCurrentCsv(file, signal), signal);
    stage = "CSV 已接收，波形检查失败";
    await applyMapping(true, signal);
    $("mapping-details").open = !demo;
    if (demo) notice("已加载真实 PLECS Case16A 数据。已将辨识区间设为 0～0.8 ms，避开 1 ms 的负载突变。", true);
    else if (archived && archivePersistent) notice("CSV 已归档并显示波形，请核对信号列与单位。",true);
    else notice("CSV 已自动加载并显示波形，请核对信号列与单位。", true);
    return {dataset:uploaded,archived};
  } catch (error) {
    if (signal.aborted && signal.reason?.name==="AbortError")return;
    if (state.dataset && !state.mapping) {
      $("mapping-details").open=true;
      ui($("stat-points"), "数据读取或检查未完成");
    }
    const message = `${stage}\n${error.message}`;
    notice(message); ui($("job-status"), stage);
    return {error:message,archived,retryAfter:error.status===429 ? error.retryAfter : null};
  }
  finally {
    clearTimeout(timer);
    if (!(signal.aborted && signal.reason?.name==="AbortError")) {
      status.hidden = true; state.busy = false; $("csv-file").value = ""; persistConversation(); controls();
    }
  }
}
async function applyMapping(justUploaded = false, signal = taskBatch.controller.signal) {
  if (!state.dataset) return;
  if (!justUploaded) await ensureDatasetAvailable();
  signal.throwIfAborted();
  const selected = mappingFromForm();
  const summary = await api("/api/analyze", {method:"POST", body:{dataset_id:state.dataset.dataset_id, mapping:selected}, signal});
  if (state.deviceWaveSource && BuckDevices.mapKey(selected)!==BuckDevices.mapKey(state.deviceWaveSource.mapping)) {
    // An explicit remapping becomes a new measurement in this conversation.
    await retainRemappedCsv(signal);
  }
  const preserveResult = state.result && Object.entries(selected).every(([key,value])=>state.mapping?.[key] === value);
  state.mapping = selected; state.summary = summary; state.chart = summary.chart; state.zoom = null;
  BuckDevices.rememberWave();
  prepareControllerDefaults(); controls();
  if (preserveResult) displayResult();
  else invalidateResult();
  displaySummary();
  if (!preserveResult) readyStatus();
  showWaveform();
  drawCharts(); controls();
}
function displaySummary() {
  if (!state.summary || !state.dataset) return;
  const summary = state.summary;
  function stat(id, value, unit) { $(id).replaceChildren(window.BuckI18n.node(fmt(value)), Object.assign(document.createElement("small"), {textContent:unit})); }
  stat("stat-voltage", summary.voltage.mean, "V"); stat("stat-current", summary.current.rms, "A"); stat("stat-duration", summary.duration_s*1000, "ms");
  ui($("stat-points"), "");
  $("wave-subtitle").textContent = state.dataset.filename;
  $("chart-empty").hidden = true; $("chart-container").hidden = false;
}
let fitTimer, fitStartedAt, trainingStartedAt;
function startFitTimer(elapsedSeconds = 0, trainingSeconds = null) {
  const start = performance.now() - elapsedSeconds * 1000;
  fitStartedAt = Math.min(fitStartedAt ?? start, start);
  const timer = $("fit-elapsed");
  trainingStartedAt = Number.isFinite(trainingSeconds)
    ? Math.min(trainingStartedAt ?? Infinity, performance.now() - trainingSeconds * 1000) : undefined;
  const render = () => {
    const seconds = Math.floor((performance.now() - (trainingStartedAt ?? fitStartedAt)) / 1000);
    ui(timer, trainingStartedAt === undefined ? `已用时 ${seconds} 秒` : `PANN 训练时间：${seconds} 秒`);
  };
  render();
  timer.hidden = false;
  if (fitTimer === undefined) fitTimer = setInterval(render, 1000);
}
function stopFitTimer() {
  clearInterval(fitTimer);
  fitTimer = fitStartedAt = trainingStartedAt = undefined;
  $("fit-elapsed").hidden = true;
}
async function stopCurrentTasks() {
  const owner=sessionId, batch=taskBatch, button=$("stop-current-tasks");
  if (pendingStops.has(owner)) return;
  const stopping=api("/api/tasks/stop",{method:"POST",owner,batch,timeout:30000});
  pendingStops.set(owner,stopping);
  button.disabled=true;
  taskBatch={id:crypto.randomUUID(), controller:new AbortController()};
  batch.controller.abort(new DOMException(tr("当前任务已停止。"),"AbortError"));
  BuckHarness.stopLocal();
  closeCsvLibrary();
  const finishManualStop=stopManualProgress();
  document.dispatchEvent(new Event("buck-stop-tasks"));
  pendingConfigurationStart=null;
  const plan=currentIdentificationPlan();
  if (plan && !["complete","cancelled"].includes(plan.status)) {
    plan.status="cancelled"; plan.jobId=null; plan.note="当前任务已停止。";
    try { saveIdentificationPlan(plan); } catch(error) { notice(error.message); }
  }
  state.job=null;
  state.busy=state.chatBusy=state.syncBusy=state.planRunning=false;
  $("csv-import-status").hidden=true;
  $("csv-file").value="";
  stopFitTimer();
  ui($("job-status"),"已释放界面，正在停止后台任务…");
  ui($("agent-status"),"已释放界面，正在停止后台任务…");
  try {
    persistConversation(); controls();
    const response=await stopping;
    if(response.status!=="stopped")throw Error(tr("无法确认后台停止状态。"));
    void finishManualStop?.(true);
    if(owner!==sessionId)return;
    const label=response.external_plecs_unconfirmed ? "后台任务已停止，请在 PLECS 中确认已接收的仿真是否结束。" : "当前任务已停止。";
    ui($("job-status"),label); ui($("agent-status"),label);
  } catch(error){
    void finishManualStop?.(false);
    if(owner===sessionId){
      ui($("job-status"),"无法确认后台停止状态。");
      ui($("agent-status"),"无法确认后台停止状态。");
      notice(tr("请检查连接后再次点击「停止当前任务」。")+" "+error.message);
    }
  } finally {
    pendingStops.delete(owner); button.disabled=false; controls();
  }
}
async function startFit({fromChat=false,waitForCompletion=false,onSubmitted=null,executionSelection=null}={}) {
  if (!state.identificationOpen || !state.mapping || (fromChat ? state.busy || state.syncBusy || state.job : historyLocked()) || resultMatchesCurrent(state.result)) return;
  const batch = taskBatch;
  let submitted=false;
  try {
    startFitTimer();
    const inputIssue=fullPannInputIssue();
    if(inputIssue) throw new Error(tr(inputIssue));
    const fitOptions = options();
    if(fromChat){
      const question=executionSelectionQuestion(executionSelection,[fitOptions.method],[fitOptions.pwm_source],{mode:fitOptions.mode,allowAuto:$('pwm-source').value==='auto'});
      if(question)throw new Error(question);
      if(fitOptions.pwm_source==='measured'&&!state.mapping.pwm)throw new Error(tr(missingMeasuredPwmHint()));
    }
    state.busy = true; controls(); invalidateResult(); notice();
    ui($("job-status"), "正在提交辨识任务…");
    await ensureDatasetAvailable();
    batch.controller.signal.throwIfAborted();
    submitted=true;
    const response = await api("/api/identify", {method:"POST", body:{dataset_id:state.dataset.dataset_id,mapping:state.mapping,options:fitOptions,
      ...(BuckDevices.current().id ? {device_workspace:BuckDevices.current().id} : {})}});
    batch.controller.signal.throwIfAborted();
    BuckDevices.jobStarted(response.job_id);
    if(onSubmitted)onSubmitted(response.job_id);
    if (response.resumed) notice("已找回正在运行的辨识任务，正在恢复进度。",true);
    state.busy = false;
    if(waitForCompletion)return await watchJob(response.job_id);
    if (fromChat) { void watchJob(response.job_id); return {job_id:response.job_id}; }
    await watchJob(response.job_id);
  } catch (error) {
    if (batch !== taskBatch) return {status:"cancelled"};
    // The POST may have reached the server even when its response was lost.
    if (!waitForCompletion && submitted && (!error.status || error.status===409 || error.status>=500)) {
      try { if (await resumeActiveJob()) return fromChat ? {job_id:state.job,resumed:true} : undefined; } catch { /* Keep the original error visible. */ }
    }
    stopFitTimer();
    notice(error.message);
    ui($("job-status"), submitted && (!error.status || error.status>=500) ? "提交状态暂未确认，请检查连接后重试。" : "辨识未完成");
    if (fromChat) return {error:error.message,uncertain:submitted && (!error.status || error.status>=500 || error.status===409)};
  }
  finally { if (batch === taskBatch) { state.busy = false; controls(); } }
}
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function resumeActiveJob() {
  if (state.job) return true;
  const batch = taskBatch;
  const conversationId=activeConversation?.id;
  let response;
  try { response=await api("/api/jobs/active",{timeout:10000}); }
  catch (error) { if (error.status===404) return false; throw error; }
  if (batch!==taskBatch || activeConversation?.id!==conversationId || !response.job?.job_id) return false;
  if (response.job.device_workspace!==undefined) BuckDevices.jobStarted(response.job.job_id,response.job.device_workspace);
  notice("已找回正在运行的辨识任务，正在恢复进度。",true);
  void watchJob(response.job.job_id);
  return true;
}
async function watchJob(id) {
  if (state.job) return;
  state.job = id; persistConversation(); controls();
  startFitTimer();
  let retries=0, refreshExperiments=false;
  try {
    // A long training run has no total polling deadline; the job decides when it ends.
    while (state.job === id) {
      let response;
      try {
        response = await api(`/api/jobs/${id}`);
        if (state.job !== id) return {status:"cancelled"};
        if (!["queued","running","complete","failed","cancelled"].includes(response.status)) throw new Error("任务进度响应不完整。");
      } catch (error) {
        if (state.job !== id) return {status:"cancelled"};
        if (error.status && ![408,429].includes(error.status) && error.status<500) throw error;
        retries++;
        // Keep the ID and lock: a failed GET does not cancel server training.
        ui($("job-status"),"暂时无法读取进度，正在自动重连；后端任务可能仍在运行。");
        await pause(Math.min(10000,1200*2**Math.min(retries-1,3)));
        continue;
      }
      if (retries) notice();
      retries=0;
      if (response.status === "cancelled") {
        ui($("job-status"),"当前任务已停止。");
        return {status:"cancelled",job_id:id};
      }
      const stages = {checking:"正在检查数据与电路配置…", pwm_reconstruction:"正在对训练电压去噪、重建 PWM 并检查脉冲质量…",
        initialization:"正在计算参数初值…", pann_training:"正在使用开关信息训练 PANN…", validation:"正在验证预测波形…"};
      if (response.status === "queued" || response.status === "running") {
        startFitTimer(response.elapsed_s ?? 0, response.stage === "pann_training" ? response.training_elapsed_s : null);
        ui($("job-status"), response.status === "queued" ? "任务已排队…" : stages[response.stage] || "正在拟合与验证…");
      }
      if (response.status === "complete") {
        let matches=false;
        try { matches=BuckDevices.ownsRun(id) && resultMatchesCurrent(response.result,{requireCurrentSolver:false}); } catch { /* The user may have edited fields before recovery. */ }
        if (!matches) {
          refreshExperiments=true;
          notice("原辨识任务已完成，结果将恢复到实验历史；当前配置已更改，可重新开始辨识。");
          ui($("job-status"),"原任务已完成，当前配置尚未辨识");
          return {error:tr("原任务已完成，当前配置尚未辨识")};
        }
        state.result = response.result; state.resultId = id; displayResult();
        const {elapsed_s, training_elapsed_s} = response.result;
        ui($("job-status"), Number.isFinite(training_elapsed_s)
          ? `辨识完成 · 总用时 ${elapsed_s} 秒 · PANN 训练时间：${training_elapsed_s} 秒`
          : `辨识完成 · 用时 ${elapsed_s} 秒`);
        return {status:"complete",job_id:id};
      }
      if (response.status === "failed") {
        displayPWMQuality(response.pwm_reconstruction);notice(response.error);
        ui($("job-status"),"任务未完成，请检查提示");
        return {status:"failed",job_id:id,error:response.error};
      }
      await pause(1200);
    }
  } catch (error) { notice(error.message); ui($("job-status"), "任务未完成，请检查提示"); return {error:error.message}; }
  finally {
    if (state.job === id) {
      stopFitTimer();
      try { if (refreshExperiments) await recoverExperiments(); }
      finally { if (state.job === id) { state.job = null; persistConversation(); controls(); } }
    }
  }
}
function resultReviewReasons(result) {
  if (Array.isArray(result.review_reasons)) {
    const reasons=result.review_reasons.filter(r=>r.code!=="pann_best_at_end");
    if ((result.method || result.options?.method)==="pann" && !result.diagnostics?.pann?.convergence && !reasons.some(r=>r.code==="pann_insufficient_history")) reasons.push({code:"pann_insufficient_history"});
    return reasons;
  }
  // Older backends and saved jobs contain the same evidence but no reason list.
  const reasons=[], metrics=result.metrics || {}, d=result.diagnostics || {};
  for (const channel of ["current","voltage"]) {
    const value=metrics[`${channel}_nrmse_pct`];
    if (value>5) reasons.push({code:`${channel}_nrmse`,value,threshold:5});
  }
  if (d.parameter_at_bound) reasons.push({code:"parameter_at_bound"});
  const condition=d.identifiability_condition_number ?? d.CR_condition_number;
  if (condition>100) reasons.push({code:"condition_number",value:condition,threshold:100});
  const pann=(result.method || result.options?.method)==="pann" ? d.pann || {} : {};
  if (pann.stop_reason==="time_budget") reasons.push({code:"pann_time_budget",completed_epochs:pann.completed_epochs,requested_epochs:pann.epochs});
  if ((result.method || result.options?.method)==="pann") reasons.push(...(pann.convergence?.reasons || [{code:"pann_insufficient_history"}]));
  return reasons;
}
function resultAssessment(r) {
  const c=r.diagnostics?.pann?.convergence;
  return {waveform:{status:[r.metrics.current_nrmse_pct,r.metrics.voltage_nrmse_pct].every(v=>Number.isFinite(v)&&v<=5) ? "passed" : "review",threshold_pct:5},
    training:(r.method || r.options?.method)==="pann" ? c || {status:"insufficient_history"} : {status:"not_applicable"},
    parameter_accuracy:parameterComparison(r) ? {status:"compared",...parameterComparison(r)} : {status:"unverified",reason:"no_ground_truth_comparison"}};
}
function circuitFitStartName(key) {
  const names={default:"默认起点",nominal:"默认起点",scaled:"缩放起点",scaled_lc:"L、C 缩放起点",
    low_L:"低电感起点",training_integral:"训练段积分起点",user_initial:"自定义起点",
    direct_default:"默认起点直接拟合",direct_nominal:"默认起点直接拟合",direct_scaled:"缩放起点直接拟合",
    full_refinement:"全训练段细化起点",sampling_bandwidth:"采样带宽起点",
    confirm_L_H:"电感交叉验证起点",confirm_C_F:"电容交叉验证起点"};
  const scaled=String(key).match(/^(winding_capacitance|capacitor_esl)_(0\.1|10)x$/);
  if(scaled)return `${scaled[1]==="winding_capacitance"?"Cw":"ESL"} × ${scaled[2]}`;
  return Object.hasOwn(names,key) ? tr(names[key]) : key;
}
function displayCircuitFitAssessment(diagnostics,list) {
  const starts=diagnostics?.multistart, status=diagnostics?.parameter_status;
  const add=(label,value)=>{
    const li=document.createElement("li");
    li.textContent=`${tr(label)}: ${value}`;list.append(li);
  };
  const summary=$("training-assessment");
  if(!starts){
    const replayOnly=BuckCircuit.parts.every(([key])=>["fixed","ignored","unobservable"].includes(status?.[key]));
    ui(summary,replayOnly
      ? "没有可优化的待估参数，仅回放电路波形。"
      : "迭代最小二乘拟合；此记录未提供多起点对照。");
    return;
  }
  const count=starts.comparable_starts;
  const span=starts.lc_span_pct ?? starts.parameter_span_pct;
  const hasSpread=Number.isInteger(count) && count>=2 && Number.isFinite(span?.L_H) && Number.isFinite(span?.C_F);
  const conclusion=hasSpread && typeof starts.lc_consensus==="boolean"
    ? tr(starts.lc_consensus?"不同初值得到的 L、C 一致（5% 判据）":"L、C 的多初值一致性待复核")
    : tr("现有记录不足以判断 L、C 的跨起点一致性");
  ui(summary,`${tr("迭代最小二乘拟合")} · ${conclusion}`);
  const trials=Array.isArray(starts.trials) ? starts.trials : [];
  const selected=trials.find(trial=>trial.start===starts.selected_start);
  const lcValues=values=>Number.isFinite(values?.L_H) && Number.isFinite(values?.C_F)
    ? ` (L = ${fmt(values.L_H*1e6,6)} µH, C = ${fmt(values.C_F*1e6,6)} µF)` : "";
  if(starts.selected_start){
    // The closed-loop refinement continues from a fitted candidate with the same independent start ID.
    const origin=starts.selected_start==="full_refinement" && selected?.start_id!=null
      ? trials.find(trial=>trial!==selected && trial.start_id===selected.start_id) : null;
    const chosen=origin
      ? circuitFitStartName(origin.start)+lcValues(origin.start_SI)+" → "+circuitFitStartName(starts.selected_start)
      : circuitFitStartName(starts.selected_start)+lcValues(selected?.start_SI);
    add("选中的优化起点",chosen);
  }
  if(Number.isInteger(count)){
    const total=starts.distinct_starts;
    add("达到相近训练误差的初值组数",Number.isInteger(total) ? `${count} / ${total}` : String(count));
  }
  if(hasSpread)add("近优解的参数极差 / 均值",`L ${fmt(span.L_H,4)}% · C ${fmt(span.C_F,4)}%`);
  const user=trials.find(trial=>trial.user_initial || trial.start==="user_initial");
  const outcomes={selected:"已选用该起点的结果",comparable:"训练误差接近选中解",higher_residual:"训练误差较大，已采用其他起点的结果",failed:"该起点求解失败，已采用其他起点的结果"};
  if(user && Object.hasOwn(outcomes,user.fit_status)){
    add("自定义初值的拟合结果",tr(outcomes[user.fit_status])+lcValues(user.fitted_SI));
    if(user!==selected && Number.isFinite(user.normalized_train_rmse) && Number.isFinite(selected?.normalized_train_rmse))
      add("归一化训练 RMSE（自定义起点 / 选中解）",`${fmt(user.normalized_train_rmse)} / ${fmt(selected.normalized_train_rmse)}`);
  }
  list.hidden=!list.childElementCount;
}
function displayAssessment() {
  refreshDiagnosticReference();
  const r=state.result;$("result-assessment").hidden=!r;if(!r)return;
  displayPWMQuality(r.diagnostics?.pwm_reconstruction);
  $("measurement-evidence-list").replaceChildren();
  for(const text of measurementLines(r)){const li=document.createElement("li");li.textContent=text;$("measurement-evidence-list").append(li);}
  const a=resultAssessment(r), c=a.training;
  ui($("waveform-assessment"),a.waveform.status==="passed" ? "达标：电流、电压留出 NRMSE 均不超过 5%" : "未达标或缺少有效留出误差");
  ui($("accuracy-assessment"),parameterComparison(r) ? "已对照用户提供的真值，详见上方相对误差（真值未独立核验）" : "未验证：尚未计算真值相对误差");
  const list=$("training-evidence-list");list.replaceChildren();
  $("training-evidence").hidden=!c.thresholds;
  const circuitFit=(r.method || r.options?.method)==="circuit_fit";
  ui($("solver-assessment-label"),circuitFit?"求解情况":"训练稳定性");
  const solverList=$("circuitfit-evidence");solverList.replaceChildren();solverList.hidden=true;
  if(circuitFit){displayCircuitFitAssessment(r.diagnostics,solverList);return;}
  const labels={stable:"末段稳定（经验判据，非收敛证明）",not_stable:"尚未达到末段稳定判据",insufficient_history:"证据不足：轮数过少或历史未记录逐轮数据",not_applicable:"不适用：积分方法无迭代训练"};
  ui($("training-assessment"), c.status==="stable" && a.waveform.status!=="passed" ? "训练已稳定，但拟合未达标（经验判据）" : c.status==="stable" && c.version==="two-window-stability-v2" ? "训练已稳定（试用判据，待实验校准）" : labels[c.status] || labels.insufficient_history);
  if (!c.thresholds)return;
  const add=(label,value)=>{const li=document.createElement("li");li.textContent=`${tr(label)}: ${value}`;list.append(li);};
  const t=c.thresholds;
  const training=r.diagnostics?.pann;
  if (Number.isInteger(training?.completed_epochs) && Number.isInteger(training.epochs))
    add("已完成轮数 / 请求轮数",`${training.completed_epochs} / ${training.epochs}`);
  if (training?.stop_reason==="numerical_stationarity")
    add("停止原因",tr("下一步更新已小于数值精度"));
  add("判据版本",c.version || "tail-stability-v1");
  add("窗口轮数 / 要求连续稳定次数",`${t.window_epochs} / ${t.required_stable_checks}`);
  add("末段连续稳定次数",`${c.stable_checks} / ${t.required_stable_checks}`);
  if (c.version==="two-window-stability-v2") {
    add("最少参数训练轮数",`${t.minimum_epochs}`);
    if (!Number.isFinite(c.loss_mean_change_pct))return;
    add("前窗口 / 后窗口轮次",`${c.previous_start_epoch}–${c.previous_end_epoch} / ${c.start_epoch}–${c.end_epoch}`);
    add("前窗口 / 后窗口平均损失",`${c.previous_mean_loss.toExponential(6)} / ${c.current_mean_loss.toExponential(6)}`);
    add("平均损失相对变化 / 要求",`${fmt(c.loss_mean_change_pct,6)}% / < ${t.loss_mean_change_pct}%`);
    add("平均损失绝对变化 / 容差",`${c.loss_absolute_change.toExponential(6)} / < ${t.loss_absolute_tolerance}`);
    add("损失绝对容差是否生效",tr(c.loss_absolute_tolerance_used ? "是" : "否"));
    for (const [key,value] of Object.entries(c.parameter_span_pct || {})) add("参数峰峰变化 / 阈值",`${key}: ${fmt(value,6)}% / < ${t.parameter_span_pct}%`);
    add("损失归一化分母下限",`${t.loss_scale_floor}`);
    return;
  }
  if (!Number.isFinite(c.loss_span_pct))return;
  add("评估轮次",`${c.start_epoch}–${c.end_epoch}`);
  add("损失峰峰变化 / 阈值",`${fmt(c.loss_span_pct,5)}% / ${t.loss_span_pct}%`);
  add("损失首尾变化（负值表示下降）",`${fmt(c.loss_change_pct,5)}%`);
  for (const [key,value] of Object.entries(c.parameter_span_pct || {})) add("参数峰峰变化 / 阈值",`${key}: ${fmt(value,5)}% / ${t.parameter_span_pct}%`);
  for (const [key,value] of Object.entries(c.selected_parameter_gap_pct || {})) add("返回参数与末段最大差异 / 阈值",`${key}: ${fmt(value,5)}% / ${t.selected_parameter_gap_pct}%`);
  add("末段平均损失与最佳损失差异 / 阈值",`${fmt(c.selected_loss_gap_pct,5)}% / ${t.selected_loss_gap_pct}%`);
  add("损失归一化分母下限",`${t.loss_scale_floor}`);
}
function displayReviewReasons() {
  const r=state.result, list=$("review-reason-list");list.replaceChildren();
  $("review-reasons").hidden = !r || (r.quality!=="需复核" && !resultReviewReasons(r).length);
  if ($("review-reasons").hidden) return;
  const labels={current_nrmse:"留出电流归一化 RMSE",voltage_nrmse:"留出电压归一化 RMSE",condition_number:"参数辨识条件数",
    pann_loss_unstable:"末段损失峰峰变化",pann_parameters_unstable:"末段参数最大峰峰变化",pann_selected_parameters_gap:"返回参数与末段最大差异",pann_selected_loss_gap:"末段平均损失与最佳损失差异",
    pann_loss_mean_change:"前后窗口平均损失相对变化",pann_parameter_window_change:"最近窗口参数最大峰峰变化"};
  const reasons=resultReviewReasons(r);
  for (const reason of reasons) {
    let text;
    if (labels[reason.code]) {
      const unit=reason.code!=="condition_number" ? "%" : "";
      const operator=["pann_loss_mean_change","pann_parameter_window_change"].includes(reason.code) ? "≥" : ">";
      text=`${tr(labels[reason.code])}: ${fmt(reason.value,6)}${unit} ${operator} ${reason.threshold}${unit}`;
    } else if (reason.code==="parameter_at_bound") text=tr("初始化或参数估计触及上下限，需检查参数约束及模型与数据是否匹配。");
    else if (reason.code==="pann_time_budget") {
      text=tr("PANN 达到训练时间预算，尚不能确认充分收敛。");
      if (Number.isFinite(reason.completed_epochs) && Number.isFinite(reason.requested_epochs)) text+=` ${tr("已完成轮数 / 请求轮数")}: ${reason.completed_epochs} / ${reason.requested_epochs}`;
    } else if (reason.code==="pann_fault_window") {
      text=tr("检测到支路突变，仅用此前样本拟合至")+" "+fmt(r.diagnostics.pann.fault_window.fit_end_s*1e6,6)+" µs";
    } else if (reason.code==="pann_insufficient_history") {
      text=tr(r.diagnostics?.pann?.stop_reason==="numerical_stationarity" ? "参数更新已达数值精度，实际轮数不足以评价连续窗口稳定性。" :
        "逐轮记录不足，无法完成连续窗口检查；请增加训练轮数或重新辨识。");
    } else if (reason.code==="pann_stability_short") {
      text=`${tr("末段连续稳定次数不足")}: ${reason.value} < ${reason.threshold}`;
    } else if(reason.code==="single_comparable_start") text=tr("仅一组初值达到相近训练误差，尚无法验证 L、C 的多初值一致性。");
    else if(reason.code==="lc_starts_disagree") text=tr("训练误差相近的起点给出了不同的 L 或 C。");
    else if(reason.code==="pwm_edge_resolution") {
      text=tr("PWM 翻转的采样区间跨越多个仿真步。训练段仅在电流斜率支持时细化边沿，留出段采用记录时刻。请用保留实际门极边沿的 CSV 复核。");
      const timing=r.diagnostics?.pwm_edge_timing;
      if (timing) text+=` ${tr("训练段调整的边沿数")} ${timing.adjusted_training_edges} / ${timing.coarse_training_edges} · ${tr("最大时间调整")} ${fmt(timing.max_adjustment_s*1e9,5)} ns`;
    }
    else if(reason.code==="weak_circuit_parameters") text=tr("部分器件参数对当前波形不敏感，请查看七参数结果中的标记。");
    else text=tr("此项复核原因尚无法显示，请查看计算条件与诊断。");
    const li=document.createElement("li");li.textContent=text;list.append(li);
  }
  if (!reasons.length) {const li=document.createElement("li");ui(li,"历史结果未记录可确认的触发原因，请查看计算条件与诊断或重新辨识。");list.append(li);}
}
function resultQuality(r) {
  return r.quality==="需复核" || resultReviewReasons(r).length>0 ? "需复核" : r.quality;
}
function displayResult({preserveZoom=false}={}) {
  const r = state.result, p = r.parameters;
  state.chart = r.chart ?? state.summary?.chart ?? null;
  if (!preserveZoom) state.zoom = null;
  drawCharts();
  $("result-archive-note").hidden=!state.savedRun;
  if(state.savedRun)ui($("result-archive-note"),state.result.chart
    ? "上方显示所选实验的测量波形与模型预测。左侧保留当前设置。"
    : "正在查看已保存实验摘要，未包含完整波形和逐轮训练记录。左侧设置与上方波形仍对应当前导入的数据。");
  clearReportDownloads();
  displayTruthComparison();
  ui($("result-l"), fmt(p.L_H*1e6,5)); ui($("result-c"), fmt(p.C_F*1e6,5)); ui($("result-r"), fmt(p.R_ohm,5));
  const full = r.options?.mode==="FULL_STAGE";
  const list=$("full-stage-results");
  list.hidden=!full; list.replaceChildren();
  $("result-l").closest(".parameter-grid").hidden=full;
  if(full){
    for(const [key,field,,label,unit,scale] of BuckCircuit.parts){
      const status=fullStageStatus(r,key,field);
      const cell=document.createElement("div"), name=document.createElement("span"), value=document.createElement("strong"), units=document.createElement("small");
      name.append(BuckI18n.node(label)," · ",BuckI18n.node(status));
      value.textContent=status==="忽略"||status==="不可辨识"?"—":fmt(p[key]*scale,6);units.textContent=unit;
      cell.append(name,value,units);list.append(cell);
    }
    const load=document.createElement("div"),name=document.createElement("span"),value=document.createElement("strong"),unit=document.createElement("small");
    ui(name,"负载电阻 R · 固定");value.textContent=fmt(p.R_ohm,5);unit.textContent="Ω";
    load.append(name,value,unit);list.append(load);
  }
  $("result-parasitics").hidden = r.options?.mode !== "LC_RL_RC";
  if (r.options?.mode==="LC_RL_RC") {
    for(const {key,id,option,label} of truthParts.filter(({id})=>id==="rl" || id==="rc")) {
      ui($("result-"+id),fmt(p[key],6));
      ui($("result-"+id+"-label"),label+" · "+(seriesResistanceEstimated(r,key,option) ? "估计" : r.options[option]===0 ? "忽略" : "固定"));
    }
  }
  ui($("r-label"), r.R_estimated ? "负载电阻 R · 估计" : "负载电阻 R · 固定");
  const quality=resultQuality(r);
  ui($("result-badge"), quality); $("result-badge").className = "badge " + (quality==="需复核" ? "warning" : "good");
  displayAssessment();
  displayReviewReasons();
  $("validation").hidden = false; ui($("rmse-i"), fmt(r.metrics.current_rmse_A) + " A"); ui($("rmse-v"), fmt(r.metrics.voltage_rmse_V*1000) + " mV");
  const driveNote = r.diagnostics.pwm_reconstruction?.status === "complete"
    ? "PWM 重建已完成：仅使用训练段电压与已知控制器生成 0/1 开关信息，再固定 R 辨识所选参数。\n" : "";
  const initialization = r.diagnostics.lc_initialization_used;
  let seedNote = "";
  if (initialization === "startup_transient") {
    seedNote = "L、C 初值来自上电瞬态\n";
    const [l,c] = r.diagnostics.startup_LC_seed_SI || [];
    if (Number.isFinite(l) && Number.isFinite(c)) {
      seedNote += `L = ${fmt(l*1e6,6)} µH, C = ${fmt(c*1e6,6)} µF\n`;
    }
  } else if (initialization === "default") {
    seedNote = "L、C 使用默认初值\n";
  } else if (r.diagnostics.initialization_used) {
    const labels = {startup_transient:"单项辨识初值来自上电瞬态",default:"单项辨识使用默认初值",resonance:"单项辨识使用谐振初值"};
    if (labels[r.diagnostics.initialization_used]) seedNote = labels[r.diagnostics.initialization_used] + "\n";
  }
  ui($("result-notes"), `${seedNote}${driveNote}${r.validation_kind}\n${parameterErrorNote()}`);
  $("diagnostics").hidden = false;
  displayDiagnostics();
  $("ask-error").disabled = false; $("download-report").disabled = false;
}
function displayDiagnostics() {
  if (!state.result) return;
  const r = state.result;
  // Translate display strings only. Keep the result and exported report intact.
  $("diagnostic-text").textContent = JSON.stringify(
    {method:r.diagnostics,conditions:r.options,warnings:r.warnings,validation_errors:r.metrics,review_reasons:resultReviewReasons(r)},
    (_key,value)=>typeof value === "string" ? tr(value) : value, 2);
}
function clearChat() {
  state.history = [];
  $("conversation-panel").classList.add("is-empty");
  $("chat-messages").querySelectorAll(".message").forEach(el => el.remove());
  $("chat-messages").querySelector(".welcome").hidden = false;
  $("chat-messages").querySelector(".suggestions").hidden = false;
}
function message(role, content, mode = "", images = []) {
  const article = document.createElement("article"); article.className = `message ${role}`;
  const label = document.createElement("div"); label.className = "message-label";
  if (role === "assistant") { const icon = document.createElement("span"); icon.className = "assistant-icon"; icon.textContent = "✳"; label.append(icon); }
  label.append(window.BuckI18n.node(role === "user" ? "你" : "实验助手"));
  if (mode) { const badge = document.createElement("span"); badge.className = "message-mode"; ui(badge, mode); label.append(badge); }
  const text = document.createElement("div"); text.className = "message-content"; text.textContent = content;
  if (role === "assistant" && window.BuckMarkdown) window.BuckMarkdown.render(text,content);
  article.append(label, text); renderMessageImages(article,images); $("chat-messages").append(article);
  $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
  return article;
}
function replyTimeLabel(seconds, label = "本次回复用时") {
  return `${label} ${seconds.toFixed(2)} 秒`;
}
function startPendingReply(content, label) {
  const pending = message("assistant", content);
  const started = performance.now();
  const text = pending.querySelector(".message-content");
  text.classList.add("typing");
  ui(text, content);
  const timer = document.createElement("span");
  timer.className = "message-mode reply-timer";
  timer.setAttribute("role", "timer");
  timer.setAttribute("aria-live", "off");
  ui(timer, replyTimeLabel(0, label));
  pending.querySelector(".message-label").append(timer);
  const interval = setInterval(() => {
    ui(timer, replyTimeLabel((performance.now() - started) / 1000, label));
  }, 100);
  let elapsed;
  return () => {
    if (elapsed === undefined) {
      elapsed = (performance.now() - started) / 1000;
      clearInterval(interval);
      pending.remove();
    }
    return elapsed;
  };
}
function measurementLines(result, {forExport = false} = {}) {
  const report=result?.measurement_diagnostics;
  if(!report)return [tr("此历史结果未记录噪声与残差诊断，重新辨识后可获得。")];
  const flags={bias:"残差均值偏置",slow_variation:"残差缓慢变化",correlated_residual:"相邻残差相关",edge_concentration:"残差在开关边沿集中"};
  const comparisons={same_order:"与估计噪声同量级",above_noise:"高于估计噪声",below_noise:"低于估计噪声，需核对估计假设",unavailable:"噪声量级证据不足"};
  const lines=[];
  const pwm=result?.diagnostics?.pwm_reconstruction;
  if(pwm?.quality)lines.push(`${tr('PWM 重建质量检查')}: ${tr(pwm.quality.status==='passed'?'结构检查通过，不代表开关时刻已验证。':'重建不可信，已停止辨识。')} ${pwm.filter.method}, ${pwm.filter.window_cycles} ${tr('开关周期')}`);
  for(const [key,label] of [["current","电流"],["voltage","电压"]]){
    const c=report.channels[key];
    let text=`${tr(label)}: ${tr(comparisons[c.noise_comparison] || comparisons.unavailable)}`;
    if(Number.isFinite(c.noise_sigma))text+=` · ${tr("估计噪声标准差")} ${fmt(c.noise_sigma,5)} ${c.unit} · RMSE / σ = ${fmt(c.rmse_to_noise_ratio,4)}`;
    text+=` · ${tr("残差均值")} ${fmt(c.residual_mean,5)} ${c.unit}`;
    if(c.flags.length)text+=" · "+c.flags.map(flag=>tr(flags[flag] || flag)).join(" / ");
    else if(forExport)text+=" · "+tr("未触发形状筛查，不代表已通过白噪声检验");
    if(c.noise_above_application_threshold)text+=" · "+tr("估计噪声高于 5% 门槛，优先改善测量条件");
    lines.push(text);
  }
  if(report.edge_source!=="measured_heldout_PWM")lines.push(tr("没有实测留出 PWM，未评价开关边沿残差。"));
  if(forExport)lines.push(tr("当前仅评价同记录后段；参数区间与新记录预测尚未验证。"));
  return lines;
}
function displayPWMQuality(info){
  const valid=Boolean(info?.quality);$("pwm-quality-details").hidden=!valid;
  $("pwm-quality-details")._diagnostics=info;
  if(!valid)return;
  ui($("pwm-quality-summary"),info.quality.status==='passed'?'结构检查通过，不代表开关时刻已验证。':'重建不可信，已停止辨识。');
  $("pwm-quality-json").textContent=JSON.stringify(info,null,2);
}
let diagnosticReference=null, diagnosticReferenceUpload=0;
function selectedDiagnosticReference(){
  return diagnosticReference?.owner===sessionId && diagnosticReference.resultId===state.resultId && diagnosticReference.base===base ? diagnosticReference : null;
}
function refreshDiagnosticReference(){
  $("choose-diagnostic-reference").closest("details").hidden=state.result?.options?.mode==="FULL_STAGE";
  const ref=selectedDiagnosticReference();
  $("diagnostic-reference-file").disabled=!state.result;
  $("choose-diagnostic-reference").disabled=!state.result;
  $("diagnostic-reference-confirm").disabled=!ref;
  if(!ref)$("diagnostic-reference-confirm").checked=false;
  $("diagnostic-reference-status").replaceChildren(window.BuckI18n.node(ref ? "已选择参考：" : "未选择参考，仍可运行参数与初值交换对照。"));
  if(ref)$("diagnostic-reference-status").append(document.createTextNode(ref.filename));
}
$("choose-diagnostic-reference").onclick=()=>$("diagnostic-reference-file").click();
$("diagnostic-reference-file").addEventListener('change',async event=>{
  const file=event.target.files[0];event.target.value='';
  if(!file || !state.result || state.chatBusy)return;
  const attempt=++diagnosticReferenceUpload;
  const context={owner:sessionId,resultId:state.resultId,base};
  diagnosticReference=null;refreshDiagnosticReference();
  try{
    const form=new FormData();form.append('file',file);
    const uploaded=await api('/api/datasets?reference=true',{method:'POST',body:form});
    if(attempt!==diagnosticReferenceUpload || context.owner!==sessionId || context.resultId!==state.resultId || context.base!==base)return;
    diagnosticReference={...context,dataset_id:uploaded.dataset_id,filename:uploaded.filename};
    refreshDiagnosticReference();
  }catch(error){notice(error.message);}
});
function decorateResponse(article, response) {
    if(response.diagnosis?.hypotheses?.length){
      const box=document.createElement('details');box.className='message-tools';
      const heading=document.createElement('summary');ui(heading,'误差假设与证据');box.append(heading);
      const statuses={open:'待检查',supported:'有证据支持',rejected:'已排除',unresolved:'尚不能区分',systematic_floor:'系统性误差下限'};
      for(const hypothesis of response.diagnosis.hypotheses){
        const p=document.createElement('p');
        p.append(document.createTextNode(`${hypothesis.cause} · `),window.BuckI18n.node(statuses[hypothesis.status]||hypothesis.status),document.createTextNode(`: ${hypothesis.assessment}`));box.append(p);
      }
      const next=document.createElement('p');next.textContent=response.diagnosis.rationale||response.diagnosis.next_step||'';box.append(next);article.append(box);
    }
    if(response.simulation_evaluations?.length){
      const box=document.createElement('details');box.className='message-tools';
      const heading=document.createElement('summary');ui(heading,'仿真重新辨识与误差比较');box.append(heading);
      const pre=document.createElement('pre');pre.textContent=JSON.stringify(response.simulation_evaluations,null,2);box.append(pre);article.append(box);
    }
    if(response.plecs_experiments?.length){
      const box=document.createElement('details');box.className='message-tools';
      const title=document.createElement('summary');ui(title,'PLECS 对比实验记录');box.append(title);
      const pre=document.createElement('pre');pre.textContent=JSON.stringify(response.plecs_experiments,null,2);box.append(pre);article.append(box);
    }
    if(response.control_checks){
      const box=document.createElement('details');box.className='message-tools diagnostic-controls-evidence';
      const summary=document.createElement('summary');ui(summary,'诊断对照执行记录');box.append(summary);
      const report=response.control_checks;
      const p=document.createElement('p');
      ui(p,report.status==='completed'?'已完成四组前向对照，未重新训练；数值效应不等于硬件原因已证实。':'对照未完成，不能据此声称原因已验证。');box.append(p);
      if(report.error){const error=document.createElement('p');ui(error,report.error);box.append(error);}
      const labels={integral_measured:'积分参数 + 测量初值',integral_pann_state:'积分参数 + PANN 初值',pann_measured:'PANN 参数 + 测量初值',pann_pann_state:'PANN 参数 + PANN 初值'};
      for(const [name,row] of Object.entries(report.cases || {})){
        const item=document.createElement('p');item.append(window.BuckI18n.node(labels[name] || name),document.createTextNode(`: RMSE ${fmt(row.heldout_measured.current_rmse_A,5)} A / ${fmt(row.heldout_measured.voltage_rmse_V,5)} V`));box.append(item);
      }
      if(report.reference){const ref=document.createElement('p');ref.append(window.BuckI18n.node(report.reference.status==='evaluated_user_declared_reference'?'已与用户声明的干净参考比较。':'干净参考对照未执行。'));if(report.reference.reason)ref.append(document.createTextNode(' '),window.BuckI18n.node(report.reference.reason));box.append(ref);}
      article.append(box);
    }
    decorateConversationRetrieval(article,response.conversation_retrieval);
    if(response.repeatability && (response.repeatability.groups?.length || response.repeatability.excluded_missing_context)){
      const box=document.createElement("details");box.className="message-tools repeatability-evidence";
      const title=document.createElement("summary");ui(title,"多次实验一致性依据");box.append(title);
      const list=document.createElement("ul");box.append(list);
      const add=(...parts)=>{const li=document.createElement("li");li.append(...parts.map(text=>window.BuckI18n.node(text)));list.append(li);};
      const groups=response.repeatability.groups || [];
      if(!groups.length)add("缺少可比较的完整实验配置，暂不计算离散程度。");
      for(const group of groups){
        add(`${group.method} / ${group.pwm_source} / ${group.mode}: `,"不同 CSV 数",`: ${group.distinct_files}; `,"排除同文件重复运行",`: ${group.same_file_reruns_excluded}`);
        if(group.distinct_files<2)add("至少需要两份不同 CSV 才能计算观察到的离散程度。");
        for(const [key,p] of Object.entries(group.parameters)){
          const part = BuckCircuit.parts.find(([parameter]) => parameter === key);
          const factor = part?.[5] ?? 1, unit = part?.[4] ?? 'Ω';
          add(`${key.split('_')[0]}: `,"观察范围",` ${fmt(p.min*factor,6)}–${fmt(p.max*factor,6)} ${unit}; CV = ${fmt(p.cv_pct,4)}%`);
        }
      }
      add("需确认同一电路与独立采集；观察范围不是置信区间，也不是新工况预测验证。");
      if(response.repeatability.omitted_groups)add("未展示分组数",`: ${response.repeatability.omitted_groups}`);
      article.append(box);
    }
    const timing = [
      [response.reply_elapsed_s, response.task_state ? "本次等待用时" : "本次回复用时"],
      [response.recovery_elapsed_s, "本次恢复用时"],
      [response.agent_budget?.elapsed_s, "后台处理用时"],
    ].find(([seconds]) => Number.isFinite(seconds) && seconds >= 0);
    if (response.route?.label || timing) {
      const task = document.createElement("div"); task.className = "message-tools message-task";
      if (response.route?.label) task.append(window.BuckI18n.node("任务："), window.BuckI18n.node(response.route.label));
      if (timing) {
        if (response.route?.label) task.append(" · ");
        task.append(window.BuckI18n.node(replyTimeLabel(...timing)));
      }
      if(response.ui_action?.parser)task.append(document.createTextNode(" · "),window.BuckI18n.node(response.ui_action.parser==='gpt-6.1-terra'?"GPT-6.1 Terra 计划解析":"DeepSeek 计划解析"));
      article.querySelector(".message-label").after(task);
    }
    if (response.tool_calls?.length) {
      const log = document.createElement("details"); log.className = "message-tools tool-execution-log";
      const summary = document.createElement("summary");
      ui(summary, "工具执行记录");
      log.append(summary);
      response.tool_calls.forEach((t,index) => {
        if(index)log.append("\n");
        const row=document.createElement('div');
        row.append(window.BuckI18n.node(tools[t.name] || t.name), " · ", window.BuckI18n.node(t.status));
        if(t.query)row.append(document.createTextNode(` · ${t.query} (${t.count})`));
        if(t.name==="read_image_curve" && t.diagnostic)row.append(document.createTextNode(" · "+t.diagnostic));
        if(t.name==="calculate_buck_knowledge"){
          if(t.formula_id)row.append(document.createTextNode(" · "+t.formula_id));
          if(t.error)row.append(document.createTextNode(" · "+t.error));
          if(t.results){
            const details=document.createElement("details");
            const label=document.createElement("summary");
            ui(label,"查看计算输入与结果");
            const values=document.createElement("pre");
            values.textContent=JSON.stringify({parameters:t.parameters,input_sources:t.input_sources,results:t.results},null,2);
            details.append(label,values);
            row.append(details);
          }
        }
        log.append(row);
      });
      article.append(log);
    }
}
function configurationFingerprint() {
  return JSON.stringify({conversation:activeConversation?.id,session:sessionId,base,
    dataset:state.dataset?.dataset_id,sha256:state.dataset?.sha256,mapping:state.mapping,result:state.resultId,
    truth:state.truthDraft,reference:selectedDiagnosticReference(),referenceConfirmed:$('diagnostic-reference-confirm').checked,
    fields:experimentFields.filter(id=>!["chat-images","chat-pdf","reasoning-mode"].includes(id)).map(id=>[$(id).id,$(id).value]),
    mappingFields:["map-time","map-current","map-voltage","map-pwm","time-unit","current-unit","voltage-unit"].map(id=>$(id).value)});
}
function validTuningInterval(changes){
  const start='start_s' in changes?changes.start_s:($('start-ms').value===''?null:Number($('start-ms').value)/1000);
  const end='end_s' in changes?changes.end_s:($('end-ms').value===''?null:Number($('end-ms').value)/1000);
  return start===null||end===null||start<end;
}
async function applyIdentificationAction(action, context) {
  const stale="会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。";
  if (!context || action.id!==context.request_id || configurationFingerprint()!==context.fingerprint) return tr(stale);
  if(action.type==='configure_plecs_ports')return applyPlecsPorts(action,context);
  if(action.type==="cancel_pending_identification"){
    const key=`buck-ui-action:${sessionId}:${action.id}`;
    if(sessionStorage.getItem(key))return tr("此操作已处理，未重复应用或启动。");
    sessionStorage.setItem(key,"processed");
    pendingConfigurationStart=null;
    const plan=currentIdentificationPlan();
    if(plan&&!['complete','cancelled'].includes(plan.status)){
      plan.status='cancelled';plan.note="已取消后续任务；已提交的计算仍会完成并保存。";
      saveIdentificationPlan(plan);renderIdentificationPlan();
    }
    return tr("已取消后续任务；已提交的计算仍会完成并保存。");
  }
  if(action.type==="identification_plan")return acceptIdentificationPlan(action,context);
  if (action.type!=="configure_identification" || typeof action.open_panel!=="boolean" || typeof action.start_after_apply!=="boolean") throw new Error("配置操作格式无效。");
  const changes=action.changes;
  if (!validConfigurationChanges(changes,{allowCircuitFitStarts:true}) || !validConfigurationExtras(action)
      || ("method" in changes && !["pann","weighted_integral","circuit_fit"].includes(changes.method))
      || ("mode" in changes && !["LC","LCR","LC_RL_RC","FULL_STAGE"].includes(changes.mode))
      || ("resistance_ohm" in changes && !(typeof changes.resistance_ohm==="number" && Number.isFinite(changes.resistance_ohm) && changes.resistance_ohm>.01 && changes.resistance_ohm<=100000))) throw new Error("配置操作格式无效。");
  if(action.start_after_apply && currentIdentificationPlan()?.status!=='paused' &&
      (new Set(action.execution_selection?.methods).size>1 || new Set(action.execution_selection?.pwm_sources).size>1))
    throw new Error('多个执行选项需要辨识计划，请重新提交计划。尚未启动辨识。');
  if(action.start_after_apply && currentIdentificationPlan()?.status==='paused'){
    const plan=currentIdentificationPlan(), selected=action.execution_selection?.pwm_sources || [];
    const expected=plan.version===3 ? ['measured','controller'] :
      [plan.changes?.pwm_source || plan.execution_selection?.pwm_sources?.[0] || $('pwm-source').value];
    const missing=executionSelectionQuestion(action.execution_selection,plan.methods,expected);
    if(missing)return missing;
    if(selected.length && (selected.some(source=>!expected.includes(source)) || expected.some(source=>!selected.includes(source))))
      throw new Error('本次选择的 PWM 来源与暂停计划不同。请先取消原计划，再启动新的计划。');
  }
  const key=`buck-ui-action:${sessionId}:${action.id}`;
  if (sessionStorage.getItem(key))return tr("此操作已处理，未重复应用或启动。");
  if (state.job || state.busy || state.syncBusy)return tr("已有任务或同步正在进行，本次未修改配置或启动新实验。");
  // Check the backend too: a submission from a previous page may still be running.
  const active=await api("/api/jobs/active",{timeout:10000});
  if (configurationFingerprint()!==context.fingerprint)return tr(stale);
  if(active.job?.job_id){BuckDevices.jobStarted(active.job.job_id,active.job.device_workspace || "");void watchJob(active.job.job_id);return tr("已有任务或同步正在进行，本次未修改配置或启动新实验。");}
  if (state.busy || state.syncBusy || state.job)return tr("已有任务或同步正在进行，本次未修改配置或启动新实验。");
  if (changes.method==="pann" && $("fit-method").querySelector('[value="pann"]').disabled)return tr("后端未安装 PyTorch，未切换方法或启动实验。");
  const staged=await prepareConfigurationExtras(action,context);
  const selectedSource=changes.pwm_source||$('pwm-source').value;
  const targetMapping=staged.mapping||state.mapping;
  if (changes.circuit_fit_initial && Object.values(changes.circuit_fit_initial).some(value=>value!==null)) {
    if (!usesCircuitFitSeeds(changes,targetMapping))
      return tr("设置优化起点需要选择七参数 CircuitFit、实测 PWM，并将 L 和 C 留空。本次设置未应用。");
    if (BuckCircuit.parts.some(([key,field,id])=>changes.circuit_fit_initial[key]!=null && !stagePartIsFree(changes,field,id)))
      return tr("只能为待辨识的参数设置优化起点。本次设置未应用。");
  }
  const targetSource=resolvePwmSource(selectedSource,changes.mode||$('fit-mode').value,changes.method||$('fit-method').value,targetMapping);
  const loadOnly=staged.dataset && !Object.keys(changes).length && !action.start_after_apply;
  if(!loadOnly && targetSource==='controller'&&(changes.mode||$('fit-mode').value)==='LCR')return tr('重建 PWM 需要固定负载 R，可选择 LC 或 LC_RL_RC 模式，本次未修改设置。');
  // Mark before applying; replaying stored replies/retrying the same response cannot run twice.
  sessionStorage.setItem(key,"processed");
  pendingConfigurationStart=null;
  const applied=await applyConfigurationExtras(action,staged);
  if (action.open_panel || Object.keys(changes).length || action.start_after_apply) {
    toggleSection("toggle-experiment","experiment-content","实验配置",true);
    setIdentificationOpen(true);
  }
  applied.push(...applyConfigurationChanges(changes,{resetConfirmation:Boolean(staged.dataset||staged.mappingChanged||staged.imageChanged)}));
  // A previously inactive input can still hold a manual draft. When chat
  // re-enables it, use only starts present in the validated request or patch.
  if(context.options && usesCircuitFitSeeds()){
    for(const [key,,id] of BuckCircuit.parts){
      if(!$(id).value && context.options.circuit_fit_initial?.[key]==null && changes.circuit_fit_initial?.[key]==null)
        $('seed-'+id).value='';
    }
  }
  controls();persistConversation();
  const prefix=tr(applied.length ? "辨识设置已应用。" : "参数辨识面板已打开。")+(applied.length ? ` ${applied.join(" · ")}。` : "");
  if(action.start_after_apply || action.request_selection){
    const question=executionSelectionQuestion(action.execution_selection,[$('fit-method').value],[pwmSource()],{mode:$('fit-mode').value,allowAuto:$('pwm-source').value==='auto'});
    if(question)return prefix+'\n\n'+question;
  }
  if (!action.start_after_apply){
    const review=action.open_panel||Boolean(staged.dataset||staged.mapping)||Object.keys(changes).length;
    return prefix+" "+tr(state.result?"未启动实验，右侧保留已有结果。":"未启动实验。")+(review?identificationReviewFeedback():"");
  }
  const plan=currentIdentificationPlan();
  if(plan&&plan.status==='paused'){
    plan.execution_selection=action.execution_selection;
    plan.status='queued';saveIdentificationPlan(plan);return prefix+' '+tr('将继续已有辨识计划，并重新检查实验条件。');
  }
  if (!state.dataset) {toggleSection("toggle-import","import-content","导入波形",true);return prefix+" "+tr("请先上传 CSV；本次未启动实验。");}
  if (!state.mapping) {$("mapping-details").open=true;return prefix+" "+tr("请补齐并应用时间、电流、电压列映射；本次未启动实验。");}
  if ($("fit-mode").value!=="FULL_STAGE" && pwmSource()==="controller" && $("controller-confirmed").value!=="yes") {
    pendingConfigurationStart={fingerprint:configurationFingerprint()};
    $("controller-settings").hidden=false;return prefix+' '+tr('请核对并确认：当前电路接线与控制图一致，参数也与当前设置一致吗？回复“确认”后继续本次辨识；确认前未启动实验。');
  }
  const inputIssue=fullPannInputIssue();
  if(inputIssue)return prefix+" "+tr(inputIssue);
  if (pwmSource()==="measured" && !state.mapping.pwm)return prefix+" "+tr("请映射实际 PWM 列，或手动选择并确认控制器重建；本次未启动实验。");
  if (resultMatchesCurrent(state.result))return prefix+" "+tr("当前配置已有完成结果，未重复启动实验。");
  const started=await startFit({fromChat:true,executionSelection:action.execution_selection});
  return prefix+" "+(started?.job_id ? tr("辨识任务已提交，进度与结果将在右侧显示。") : tr("未能启动实验：")+tr(started?.error || "请检查当前任务和输入设置。"));
}
async function sendMessage(value, {analysisRequest=false,deviceComparison=null,maintenanceGuide=null,waveformReview=false,signal}={}) {
  const batch = taskBatch;
  signal = signal ? AbortSignal.any([signal,batch.controller.signal]) : batch.controller.signal;
  const standaloneContext=deviceComparison ? {device_comparison:deviceComparison} :
    maintenanceGuide ? {maintenance_guide:maintenanceGuide} : waveformReview ? {waveform_review:true} : null;
  const reviewScope=waveformReview ? BuckDevices.current().scope : null;
  const reviewSummary=waveformReview ? state.summary : null;
  signal?.throwIfAborted();
  const language=window.BuckI18n.language;
  const images=standaloneContext ? [] : chatImages();
  const pdf = analysisRequest || standaloneContext ? null : chatPdf();
  const text = value.trim() || (pdf ? tr("请分析此 PDF 附件。") : images.length ? tr("请分析这些图片。") : ""); if (!text || historyLocked() || !activeConversation) return;
  if (!state.connected) { window.alert("Backend is not connected. Please connect to the backend and try again."); return; }
  const currentOnly=analysisRequest;
  const targetResultId=state.resultId;
  if(currentOnly && (!state.result || !targetResultId)){notice("当前显示结果已变化或不可用，请在右侧重新选择要分析的已保存结果后再试。");return;}
  const corpus=currentOnly || standaloneContext ? [] : conversationMessages(readConversation(activeConversation.id));
  const analysisMeta=currentOnly ? analysisDescriptor() : null;
  // Read-only analysis belongs to the displayed completed run, not unsubmitted form edits.
  const analyzeResult = !standaloneContext && Boolean(state.result);
  const analysisMapping = analyzeResult ? state.result.mapping : state.mapping;
  let fitOptions;
  if (!standaloneContext) {
    try { fitOptions = analyzeResult ? structuredClone(state.result.options) : options(); } catch { /* Invalid form drafts do not block chat. */ }
  }
  state.chatBusy = true;
  let finishPending;
  let workspaceReply, workspaceContext;
  try {
    controls();
    $("conversation-panel").classList.remove("is-empty");
    if (!standaloneContext) $("chat-input").value = "";
    $("chat-messages").querySelector(".welcome").hidden = true; $("chat-messages").querySelector(".suggestions").hidden = true;
    const displayText=pdf ? text+"\n\n📎 "+pdf.name : text;
    const userArticle=message("user", displayText,"",images);
    const previousHistory = currentOnly || standaloneContext ? [] : readConversation(activeConversation.id).messages.filter(m=>m.mode!=="请求未完成")
      .slice(-10).map(m=>({role:m.role,content:m.content.slice(0,8000),...(m.images?.length?{images:m.images}:{})}));
    const requestMessage=rememberMessage("user", displayText, analysisMeta ? {analysis_request:analysisMeta} : null,"",images);
    if (!currentOnly && !standaloneContext) workspaceContext={request_id:requestMessage.id,
      scope:BuckDevices.current().scope,comparison:BuckWorkspaceCommands.selection(),conversation:activeConversation.id};
    if(pdf)$("chat-pdf").value="";
    if (!standaloneContext) setChatImages([]);
    persistConversation();
    userArticle.dataset.messageId=requestMessage.id;
    finishPending = startPendingReply("正在读取实验上下文…");
    // Restore unanalysed input from UI state. A chat must not discard a displayed
    // result because its source cache expired; execution restores inputs in startFit.
    if (waveformReview) {
      await ensureDatasetAvailable();
      Object.assign(standaloneContext,{dataset_id:state.dataset.dataset_id,mapping:state.mapping});
    }
    let datasetAvailable=Boolean(state.dataset);
    if (!standaloneContext && state.mapping && !analyzeResult) {
      try { await ensureDatasetAvailable(); } catch (error) { datasetAvailable=false;notice(error.message); }
    }
    if(currentOnly && (!state.result || state.resultId!==targetResultId))throw new Error("当前显示结果已变化或不可用，请在右侧重新选择要分析的已保存结果后再试。");
    const comparison=fitOptions ? parameterComparison() : null;
    // Persist the displayed result in the task request even for a freshly
    // completed run; backend job/dataset caches can disappear after a restart.
    const savedResult=analyzeResult ? displayedExperiment() : null;
    let actionContext=null;
    if (!currentOnly && !standaloneContext) {
      try {
        const draftOptions=options({allowIncompleteParasitics:true}), epochInput=$("pann-epochs");
        // Integral mode does not use the hidden epoch field. An unfinished
        // epoch edit must not make every unrelated chat request fail with 422.
        if (validNumericInput(epochInput)) draftOptions.epochs=Number(epochInput.value);
        draftOptions.pwm_denoise=$('pwm-denoise').value;
        if(validNumericInput($('pwm-filter-cycles')))draftOptions.pwm_filter_cycles=Number($('pwm-filter-cycles').value);
        draftOptions.controller=BuckCircuit.read();
        const catalog=await configurationCatalog({includeRemote:true});
        actionContext={request_id:requestMessage.id,options:draftOptions,fingerprint:configurationFingerprint(),catalog,plecs:localPlecsConfig()};
      } catch { /* Invalid drafts remain a form validation error. */ }
    }
    if (!standaloneContext) { try { await syncPlecsConfig(); } catch (error) { notice(error.message); } }
    const common={message:text,...($("chat-mode").value==="gpt-6.1-terra"?{chat_model:"gpt-6.1-terra"}:{}),reasoning_mode:$("reasoning-mode").value,language};
    signal.throwIfAborted();
    const response = await window.BuckHarness.request(standaloneContext ? {...common,...standaloneContext} :
      {...common,images,...(pdf ? {pdf} : {}),history:previousHistory,current_result_analysis:currentOnly,circuit_filename:$("controller-image-name").value,
      workspace_context:workspaceContext ? BuckWorkspaceCommands.catalog(requestMessage.id) : undefined,
      ui_context:actionContext ? {request_id:actionContext.request_id,options:actionContext.options,pwm_source_setting:$('pwm-source').value,
        plecs_ports:actionContext.plecs ? plecsPortContext(actionContext.plecs) : null,
        mapping:state.dataset?mappingFromForm():null,columns:state.dataset?.columns||[],catalog:publicConfigurationCatalog(actionContext.catalog),
        previous_local_csv_action:isLocalBackend(base)?previousLocalCsvAction(activeConversation):null,
        pending_start:pendingConfigurationStart?.fingerprint===actionContext.fingerprint,
        paused_plan:currentIdentificationPlan()?.status==='paused',
        pending_reference_confirmation:Boolean(selectedDiagnosticReference()&&!$('diagnostic-reference-confirm').checked)} : undefined,
      dataset_id:!datasetAvailable || state.savedRun ? null : savedResult
        ? (savedResult.dataset.sha256 && savedResult.dataset.sha256===state.dataset?.sha256 ? state.dataset.dataset_id : null)
        : state.mapping ? state.dataset?.dataset_id : null,mapping:analysisMapping,
      saved_result:savedResult || undefined,...(BuckDevices.current().id ? {device_workspace:BuckDevices.current().id} : {}),
      options:fitOptions,result_id:fitOptions ? state.resultId : null,
      enable_diagnostic_controls:analyzeResult && state.result?.options?.mode!=="FULL_STAGE",
      diagnostic_reference:analyzeResult && selectedDiagnosticReference() && $("diagnostic-reference-confirm").checked ? {dataset_id:diagnosticReference.dataset_id,result_id:state.resultId,confirmed_same_experiment:true} : undefined,
      ground_truth:comparison ? {result_id:state.resultId,...comparison.ground_truth} : undefined,
      conversation_messages:corpus,
      // Displayed result and editable form are separate contexts. The Agent chooses tools.
      experiments:currentOnly ? [] : chatExperiments(),result_library:currentOnly ? [] : chatResultLibrary(),
      identification_enabled:!currentOnly && !savedResult && state.identificationOpen && Boolean(fitOptions)});
    signal?.throwIfAborted();
    if (response.mode === "provider_error") {
      response.reply_elapsed_s = finishPending();
      const failureText = window.BuckHarness.replyText(response,response.provider_error);
      const article = message("assistant", failureText, "请求未完成");
      decorateResponse(article, response);
      const failedReply = rememberMessage("assistant", failureText, {
        mode:response.mode, request_message_id:requestMessage.id, route:response.route, reply_elapsed_s:response.reply_elapsed_s, tool_calls:response.tool_calls,
        agent_budget:response.agent_budget, plecs_experiments:response.plecs_experiments,diagnosis:response.diagnosis,simulation_evaluations:response.simulation_evaluations,
        control_checks:response.control_checks, retrieved_sources:response.retrieved_sources,
        error_code:response.error_code,budget_reason:response.budget_reason,finish_reason:response.finish_reason,
        agent_task_id:response.agent_task_id,conversation_retrieval:response.conversation_retrieval
      }, "请求未完成");
      article.dataset.messageId=failedReply.id;
      window.alert(response.provider_error);
      if (response.job_id) { BuckDevices.jobStarted(response.job_id); invalidateResult(); void watchJob(response.job_id); }
      return;
    }
    if (response.ui_action?.type==="workspace_command" && workspaceContext) {
      workspaceReply=response;
      return;
    }
    if (response.ui_action) {
      try {response.answer=await applyIdentificationAction(response.ui_action,actionContext);}
      catch(error){response.error_code='ui_action_failed';response.answer=tr("未能应用配置操作：")+tr(error.message);}
      response.ui_action_status=response.answer;
      window.BuckHarness.showOutcome(window.BuckHarness.replyText(response,response.answer),response.error_code?'界面操作失败':'界面处理结果');
    }
    response.reply_elapsed_s = finishPending();
    const answer = window.BuckHarness.replyText(response,response.answer);
    const replyMode=response.error_code ? "请求未完成" : ({"deepseek":"DeepSeek","gpt-6.1-terra":"GPT-6.1 Terra"}[response.mode] || "请求未完成");
    const article = message("assistant", answer, replyMode);
    decorateResponse(article, response);
    const savedReply=rememberMessage("assistant", answer, {mode:response.mode,route:response.route, reply_elapsed_s:response.reply_elapsed_s, tool_calls:response.tool_calls, sources:response.sources,retrieved_sources:response.retrieved_sources,
      error_code:response.error_code,
      agent_task_id:response.agent_task_id,diagnosis:response.diagnosis,request_message_id:requestMessage.id,conversation_retrieval:response.conversation_retrieval,
      repeatability:response.repeatability,
      control_checks:response.control_checks,
      agent_budget:response.agent_budget,plecs_experiments:response.plecs_experiments,simulation_evaluations:response.simulation_evaluations,
      ...(response.ui_action ? {ui_action:response.ui_action,ui_action_status:response.ui_action_status} : {}),
      ...(analysisMeta && !response.job_id ? {analysis:{...analysisMeta,request_id:requestMessage.id}} : {})}, replyMode);
    article.dataset.messageId=savedReply.id;
    if (waveformReview && !response.error_code && reviewScope===BuckDevices.current().scope &&
        state.summary===reviewSummary && response.waveform_review?.sha256===state.dataset?.sha256) {
      reviewedWave=reviewSummary;
      if (response.waveform_review.needs_review) BuckComparisonView.openFaultView();
    }
    if (response.job_id) { BuckDevices.jobStarted(response.job_id); invalidateResult(); void watchJob(response.job_id); }
  } catch (error) {
    if (signal?.aborted) return;
    const elapsed = finishPending?.();
    const note = window.BuckHarness.taskNotice(error);
    const text = note?.text || tr(error.message);
    const mode = note ? "任务状态" : "请求未完成";
    const metadata = {...note?.response, reply_elapsed_s:elapsed};
    const article = message("assistant",text,mode);
    decorateResponse(article,metadata);
    rememberMessage("assistant",text,metadata,mode);
    if (!note) window.alert("Chat request failed. Please check the backend connection and try again.");
  } finally {
    finishPending?.();
    if (batch !== taskBatch) return;
    state.chatBusy = false;
    controls();
    if (workspaceReply) {
      let answer;
      try {answer=await BuckWorkspaceCommands.apply(workspaceReply.ui_action,workspaceContext);}
      catch(error){answer=tr("操作未完成。")+" "+error.message;}
      window.BuckHarness.showOutcome(answer,"界面处理结果");
      if (workspaceContext.conversation===activeConversation?.id) {
        const metadata={...workspaceReply,answer,ui_action_status:answer,request_message_id:workspaceContext.request_id};
        const article=message("assistant",answer,workspaceReply.mode==="deepseek"?"DeepSeek":"GPT-6.1 Terra");
        decorateResponse(article,metadata);
        BuckWorkspaceCommands.continuation(article,workspaceContext);
        article.dataset.messageId=rememberMessage("assistant",answer,metadata,workspaceReply.mode).id;
      }
    }
    $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
    startQueuedIdentificationPlan();
  }
}
function svgNode(name, attrs = {}, text = null) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", name);
  Object.entries(attrs).forEach(([k,v]) => el.setAttribute(k,v));
  if (text !== null) el.textContent = text;
  return el;
}
// All waveform and trend legends use the same solid and dashed line samples.
function chartKey(label, style = "solid") {
  const key = document.createElement("span");
  key.className = "chart-key " + style;
  key.textContent = label;
  return key;
}
function waveformPath(d, dashed) {
  const stroke = dashed ? "var(--comparison-line)" : "var(--series)";
  return svgNode("path",{d,fill:"none",stroke,"stroke-linejoin":"round",
    "stroke-width":dashed ? 2.1 : 1.5,...(dashed===undefined ? {} : {"stroke-dasharray":dashed ? "5 3" : "none"})});
}
function drawChart(id, channel, predictedChannel) {
  const svg = $(id), chart = state.chart;
  if (!chart || !svg.clientWidth) return;
  const w = svg.clientWidth, h = 156, left = 48, right = 18, top = 14, bottom = 25;
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.replaceChildren();
  const t = chart.time_s, ys = chart[channel];
  const ps = chart[predictedChannel]?.length === t.length ? chart[predictedChannel] : null;
  const legend = svg.parentElement.previousElementSibling.querySelector(".chart-legend");
  legend.replaceChildren(chartKey(tr("测量波形")));
  if (ps) {
    const prediction = chartKey(tr("模型预测"),"dashed");
    if (id === "current-chart") prediction.id = "prediction-legend";
    legend.append(prediction);
  }
  const isGate = channel === "pwm";
  const lo = state.zoom?.[0] ?? t[0], hi = state.zoom?.[1] ?? t[t.length-1];
  const indices = t.map((v,i) => (v >= lo && v <= hi) ? i : -1).filter(i => i >= 0);
  // At the left edge of a zoomed gate plot, hold the last sampled state.
  if (isGate && !indices.length) {
    const next = t.findIndex(value => value > lo);
    indices.push(next < 0 ? t.length-1 : Math.max(0,next-1));
  } else if (isGate && indices[0] > 0 && t[indices[0]] > lo) {
    indices.unshift(indices[0]-1);
  }
  if (!isGate && indices.length < 2) return;
  let yMin = Infinity, yMax = -Infinity;
  for (const i of indices) { yMin=Math.min(yMin,ys[i],ps?.[i]??Infinity); yMax=Math.max(yMax,ys[i],ps?.[i]??-Infinity); }
  const pad = Math.max((yMax-yMin)*.12, Math.abs(yMax)*.01, .001); yMin-=pad; yMax+=pad;
  if (isGate) { yMin = -0.12; yMax = 1.12; }
  const x = v => left+(v-lo)/(hi-lo)*(w-left-right), y = v => h-bottom-(v-yMin)/(yMax-yMin)*(h-top-bottom);
  if (chart === state.result?.chart && state.result.train_end_s < hi) {
    const sx = x(Math.max(lo,state.result.train_end_s));
    svg.append(svgNode("rect", {x:sx,y:top,width:Math.max(0,w-right-sx),height:h-top-bottom,fill:"#f5f5f5"}));
    if (state.result.train_end_s >= lo) {
      svg.append(svgNode("line",{x1:sx,y1:top,x2:sx,y2:h-bottom,stroke:"#000","stroke-opacity":.4,"stroke-dasharray":"3 4"}));
      svg.append(svgNode("text",{x:sx+5,y:top+9,fill:"#91a5af","font-size":"8"},tr("留出验证")));
    }
  }
  const ticks = isGate ? [0,1] : Array.from({length:4}, (_,k) => yMin+(yMax-yMin)*k/3);
  for (const value of ticks) {
    const yy=y(value);
    svg.append(svgNode("line",{x1:left,y1:yy,x2:w-right,y2:yy,class:"chart-grid"}));
    svg.append(svgNode("text",{x:left-9,y:yy+3,"text-anchor":"end",fill:"#9caeb4","font-size":"9"},fmt(value,3)));
  }
  for(let k=0;k<6;k++) {
    const value=lo+(hi-lo)*k/5, xx=x(value);
    svg.append(svgNode("line",{x1:xx,y1:top,x2:xx,y2:h-bottom,class:"chart-grid vertical"}));
    svg.append(svgNode("text",{x:xx,y:h-7,"text-anchor":"middle",fill:"#a1b1b7","font-size":"9"},fmt(value*1000,3)));
  }
  const path = values => indices.map((i,j) => {
    const xx = x(Math.max(lo,t[i])).toFixed(2), yy = y(values[i]).toFixed(2);
    return j && isGate ? `H${xx}V${yy}` : `${j?"L":"M"}${xx},${yy}`;
  }).join(" ") + (isGate ? ` H${x(hi).toFixed(2)}` : "");
  svg.append(waveformPath(path(ys)));
  if (ps) svg.append(waveformPath(path(ps),true));
  let drag = null;
  const overlay = svgNode("rect",{x:left,y:top,width:w-left-right,height:h-top-bottom,fill:"transparent"});
  const selection = svgNode("rect",{x:left,y:top,width:0,height:h-top-bottom,fill:"#00000012",stroke:"#000"});
  svg.append(selection, overlay);
  const timeAt = event => { const box=svg.getBoundingClientRect(); return Math.max(lo,Math.min(hi,lo+((event.clientX-box.left)*w/box.width-left)/(w-left-right)*(hi-lo))); };
  overlay.onpointerdown = event => { drag=timeAt(event); overlay.setPointerCapture(event.pointerId); };
  overlay.onpointermove = event => {
    const time=timeAt(event);
    if(drag!==null) {selection.setAttribute("x",x(Math.min(time,drag)));selection.setAttribute("width",Math.abs(x(time)-x(drag)));}
    let l=0,r=t.length-1;while(l<r){const mid=(l+r)>>1;if(t[mid]<time)l=mid+1;else r=mid;}
    const tip=$("chart-tooltip"); tip.hidden=false;
    if (isGate && l > 0 && t[l] > time) l--;
    const unit = isGate ? "" : channel==="current_A" ? " A" : " V";
    tip.textContent=`${fmt((isGate ? time : t[l])*1000,5)} ms\n${tr("测量")} ${fmt(ys[l],5)}${unit}`+(ps?`\n${tr("预测")} ${fmt(ps[l],5)}`:"");
    tip.style.left=Math.min(event.clientX+12,window.innerWidth-150)+"px";tip.style.top=Math.max(10,event.clientY-70)+"px";
  };
  overlay.onpointerup = event => {
    if(drag!==null) {const end=timeAt(event); if(Math.abs(end-drag)>(hi-lo)*.02){state.zoom=[Math.min(end,drag),Math.max(end,drag)];drawCharts();}else selection.setAttribute("width",0);}
    drag=null;
  };
  overlay.onpointercancel=()=>{drag=null;selection.setAttribute("width",0);};
  overlay.onpointerleave=()=>{$("chart-tooltip").hidden=true;};
  svg.ondblclick=()=>{state.zoom=null;drawCharts();};
}
function drawCharts() {
  const chart = state.chart;
  $("chart-empty").hidden = Boolean(chart);
  $("chart-container").hidden = !chart;
  $("chart-tooltip").hidden = true;
  const hasGate = Array.isArray(chart?.pwm) && chart.pwm.length > 0 && chart.pwm.length === chart.time_s.length;
  $("pwm-chart-wrap").hidden = !hasGate;
  if (!hasGate) $("pwm-chart").replaceChildren();
  if (!chart) {
    for (const id of ["current-chart","voltage-chart"]) $(id).replaceChildren();
    return;
  }
  const filename = chart === state.result?.chart ? state.result.filename || state.savedRun?.dataset.filename : null;
  $("wave-subtitle").textContent = filename || state.dataset?.filename || "";
  drawChart("current-chart","current_A","predicted_current_A"); drawChart("voltage-chart","voltage_V","predicted_voltage_V");
  if (hasGate) drawChart("pwm-chart","pwm");
  if(state.chart) ui($("chart-caption"), `${state.chart.original_points.toLocaleString()} 计算点 · ${state.chart.display_points.toLocaleString()} 显示点${state.chart.decimated?'（显示已抽样）':''}`);
  $("view-full").classList.toggle("active",!state.zoom); $("view-tail").classList.toggle("active",Boolean(state.zoom));
}
let reportExportAttempt = 0;
let reportExportBusy = false;
const reportDownloadUrls = [];
function clearReportDownloads() {
  reportExportAttempt++;
  reportExportBusy = false;
  $("report-location-dialog").close();
  for (const url of reportDownloadUrls) URL.revokeObjectURL(url);
  reportDownloadUrls.length = 0;
  $("report-downloads").hidden = true;
  $("download-report-files").hidden=false;
  for (const id of ["report-pdf-link", "report-json-link"]) {
    $(id).hidden = true; $(id).removeAttribute("href"); $(id).removeAttribute("download");
  }
}
function prepareReportDownload(blob, filename, id) {
  const link = $(id), url = URL.createObjectURL(blob);
  reportDownloadUrls.push(url);
  link.href = url; link.download = filename; link.hidden = false;
  return link;
}
function downloadReportPair() {
  $("report-json-link").click();
  $("report-pdf-link").click();
}
async function exportReports({filesOnly=false}={}) {
  if (!state.result || reportExportBusy) return;
  if(!filesOnly){
    const reason=reportFolderUnavailableReason();
    if(reason){
      ui($("report-location-reason"),reason);
      $("report-location-dialog").showModal();
      return;
    }
  }
  clearReportDownloads();
  const attempt = reportExportAttempt;
  reportExportBusy = true; $("download-report").disabled = true;$("download-report-files").disabled=true;
  // Start the native picker before potentially expensive snapshot serialization.
  // Keep the original click activation; consume the promise inside try below.
  let picker;
  if(!filesOnly){
    try{picker=window.showDirectoryPicker({id:'buck-report-export',mode:'readwrite'});}
    catch(error){picker=Promise.reject(error);}
  }
  // Capture once: editing inputs or switching conversations must never mix runs.
  const exportedAt = new Date(), language = window.BuckI18n.language;
  const report = structuredClone({application:"Buck Lab 0.1.0",exported_at:exportedAt.toISOString(),summary:state.savedRun ? null : state.summary,
    result:{...state.result,quality:resultQuality(state.result),parameter_comparison:parameterComparison(),parameter_error:parameterComparison(),parameter_error_note:parameterErrorNote(),assessment:resultAssessment(state.result),review_reasons:resultReviewReasons(state.result)},conversation:state.history});
  const run=activeConversation?.experiments?.find(item=>item.id===state.resultId);
  const filename = run ? experimentReportName(run) : reportFilename(report.result, exportedAt);
  const notes = (report.result.warnings || []).map(note=>tr(note));
  if(report.result.measurement_diagnostics)notes.push(...measurementLines(report.result, {forExport: true}),tr("训练段局部噪声估计不是传感器标定；残差线索不改变 5% 应用门槛。"));
  $("report-downloads").hidden = false;
  const stem=filename.replace(/\.json$/i,''),json=new Blob([JSON.stringify(report,null,2)],{type:"application/json;charset=utf-8"});
  let parent=null,pdfReady=false;
  try {
    // The picker must run in the original click gesture, before any network await.
    if(!filesOnly){
      ui($("report-export-status"),"请选择保存位置，将在其中创建同名报告文件夹。");
      parent=await picker;
      if(attempt!==reportExportAttempt)return;
    }
    ui($("report-export-status"), "正在生成 PDF 和 JSON…");
    prepareReportDownload(json,filename,"report-json-link");
    const pdf = await api("/api/reports/pdf", {method:"POST",asBlob:true,body:{language,exported_at:report.exported_at,result:report.result,notes}});
    if (attempt !== reportExportAttempt) return;
    if (pdf.type !== "application/pdf" || await pdf.slice(0,5).text() !== "%PDF-") throw new Error("后端未返回有效的 PDF，请更新后端后重试。");
    if(attempt!==reportExportAttempt)return;
    pdfReady=true;prepareReportDownload(pdf,filename.replace(/\.json$/,".pdf"),"report-pdf-link");
    $("download-report-files").hidden=true;
    if(parent){
      const savedName=await saveReportFolder(parent,stem,json,pdf,()=>attempt===reportExportAttempt);
      if(attempt!==reportExportAttempt)return;
      const status=$("report-export-status");status.replaceChildren(window.BuckI18n.node("报告已保存到："),document.createTextNode(`${parent.name}/${savedName}/`));
    }else{
      downloadReportPair();
      ui($("report-export-status"),"PDF 和 JSON 已生成，保存位置由浏览器下载设置决定。如需每次选择位置，请在浏览器下载设置中启用保存前询问；如下载被拦截，请点击下方链接分别保存。");
    }
  } catch (error) {
    if (attempt !== reportExportAttempt) return;
    if(error.name==='AbortError' && !pdfReady && $('report-json-link').hidden)ui($("report-export-status"),"已取消导出。");
    else if(pdfReady){
      downloadReportPair();
      ui($("report-export-status"),"文件夹保存未完成，目标位置可能已有部分文件。已改为下载 PDF 和 JSON；如下载被拦截，请点击下方链接分别保存。");
    }else if($('report-json-link').hidden){
      ui($("report-export-status"),"无法访问所选位置。请重新选择，或改为分别下载 PDF 和 JSON。");
    }else{
      ui($("report-export-status"), "PDF 生成失败，JSON 仍可下载。请检查后端连接与版本后重新导出。");notice(error.message);
    }
  } finally {
    if (attempt === reportExportAttempt) {
      reportExportBusy = false; $("download-report").disabled = !state.result;$("download-report-files").disabled=!state.result;
    }
  }
}
function reportFilename(result, date = new Date()) {
  const day = `${String(date.getMonth()+1).padStart(2,"0")}${String(date.getDate()).padStart(2,"0")}`;
  const stem = String(result.filename || "dataset").replace(/\.csv$/i, "");
  const safeStem = stem.normalize("NFKC").replace(/[^\p{L}\p{N}-]+/gu,"-").slice(0,48).replace(/^-+|-+$/g,"") || "dataset";
  const condition = stem.match(/(?:^|[^a-z0-9])case\s*\d+([ab])(?=[^a-z0-9]|$)/i)?.[1]?.toUpperCase() || safeStem;
  // Noise and seed labels describe the input filename, never an estimate from the waveform.
  const noiseMatch = stem.match(/(?:^|[_ -])noise(\d{1,2})(?=[_ -]|$)/i);
  const pctMatch = stem.match(/(?:^|[_ -])(\d+(?:\.\d+)?)pct(?=[_ -]|$)/i);
  const noise = noiseMatch ? `${Number(noiseMatch[1])}pct` : pctMatch ? `${Number(pctMatch[1])}pct`
    : /(?:^|[_ -])clean(?=[_ -]|$)/i.test(stem) ? "clean" : "noiseNA";
  const seed = stem.match(/(?:^|[_ -])(?:seed|s)(\+?\d+)(?=[_ -]|$)/i)?.[1];
  const opts = result.options || {};
  const drive = opts.mode==="FULL_STAGE" && opts.pwm_source==="controller" ? "closedloop"
    : result.diagnostics?.pwm_reconstruction?.status === "complete" || opts.pwm_source === "controller" ? "rebuilt"
    : opts.pwm_source === "measured" || result.diagnostics?.drive_source === "measured PWM" ? "measured" : "pwmNA";
  const method = {circuit_fit:"CircuitFit",pann:"PANN",weighted_integral:"WIntegral",integral:"Integral"}[result.method || opts.method] || "methodNA";
  const window = method !== "PANN" ? "NA" : opts.mode === "FULL_STAGE" ? "powerup" : opts.pann_window_cycles === 0 ? "auto"
    : [1,2,3].includes(opts.pann_window_cycles) ? `${opts.pann_window_cycles}cycle` : "windowNA";
  const epochs = window==="powerup" && Number.isInteger(opts.epochs) ? `_${opts.epochs}epochs` : "";
  return `${day}_${condition}_${noise}_${seed === undefined ? "seedNA" : "s"+Number(seed)}_${drive}_${method}_${window}${epochs}.json`;
}
function downloadReport() {
  void exportReports();
}
$("download-report-files").onclick=()=>void exportReports({filesOnly:true});
$("close-report-location").onclick=()=>$("report-location-dialog").close();
$("confirm-report-files").onclick=()=>{$("report-location-dialog").close();void exportReports({filesOnly:true});};
ui($("download-report"),reportFolderUnavailableReason() ? "↓ 导出报告（PDF + JSON）" : "↓ 导出报告文件夹");
setupChatImages();
for (const [,,id] of BuckCircuit.parts) $("seed-" + id).oninput = () => {
  controls();
  persistConversation();
};
async function importCsvFiles(input) {
  // Snapshot the FileList before importData clears the picker. CSV parsing
  // is serialized on the server and each file gets its own deadline.
  const files=Array.from(input);
  if (historyLocked() || !files.length || !BuckDevices.commitSelection()) return;
  if (files.length===1) return importData(files[0]);
  const batch=taskBatch, failures=[], scope=BuckDevices.current().scope;
  let archived=0;
  for (const [index,file] of files.entries()) {
    if (scope!==BuckDevices.current().scope) return;
    const progress=`${index+1}/${files.length} · `;
    let result=await importData(file,null,null,null,progress);
    if (batch!==taskBatch) return;
    if (result?.retryAfter>0 && result.retryAfter<=61) {
      state.busy=true;controls();
      const status=$("csv-import-status");
      status.hidden=false;
      status.textContent=progress+tr("服务器限流，稍后自动继续上传。");
      try {
        await waitForImport(pause(result.retryAfter*1000),batch.controller.signal);
      } catch {return;}
      if (batch!==taskBatch) return;
      state.busy=false;
      if (scope!==BuckDevices.current().scope) {status.hidden=true;controls();return;}
      result=await importData(file,null,null,null,progress);
    }
    if (batch!==taskBatch) return;
    if (result?.archived) archived++;
    if (!result?.dataset) failures.push(file.name+" · "+(result?.error || tr("读取 CSV 失败")));
  }
  const summary=(canArchiveUpload() ? tr("服务器已写入")+` ${archived}/${files.length} · ` : "")+
    tr("已完成波形检查")+` ${files.length-failures.length}/${files.length}`;
  notice([summary,...failures].join("\n"),!failures.length);
}
$("csv-file").onchange = event => { void importCsvFiles(event.target.files); };
$("close-notice").onclick = () => notice();
$("load-demo").onclick = $("empty-demo").onclick = () => void importData();
$("toggle-result-library").onclick=toggleResultLibrary;
document.addEventListener("buck-language-change",renderResultLibrary);
$("toggle-csv-library").onclick = () => void toggleCsvLibrary();
$("dropzone").ondragover = event => {event.preventDefault();$("dropzone").classList.add("dragover");};
$("dropzone").ondragleave = () => $("dropzone").classList.remove("dragover");
$("dropzone").ondrop = event => {event.preventDefault();$("dropzone").classList.remove("dragover");void importCsvFiles(event.dataTransfer.files);};
$("apply-mapping").onclick = async()=>{
  const batch=taskBatch;
  state.busy=true; controls();
  try { await applyMapping(); if(batch===taskBatch)notice("列映射已应用。",true); }
  catch(e){ if(batch===taskBatch)notice(e.message); }
  finally { if(batch===taskBatch){state.busy=false;persistConversation();controls();} }
};
for(const id of ["map-time","map-current","map-voltage","map-pwm","time-unit","current-unit","voltage-unit"]) $(id).onchange=()=>{state.mapping=null;invalidateResult();ui($("job-status"), "映射已更改，请点击应用并检查数据");controls();};
for(const id of ["vin","frequency","fit-mode","fixed-r","fit-method","pann-state","pann-cycles","pann-epochs","start-ms","end-ms","train-fraction"]) $(id).oninput=()=>{
  if(id==="fit-mode" && $("fit-mode").value==="FULL_STAGE") $("fit-method").value="circuit_fit";
  if(["vin","frequency","fixed-r"].includes(id) && pwmSource()==="controller") $("controller-confirmed").value="no";
  $("fixed-r-label").hidden=$("fit-mode").value==="LCR";ui($("train-label"), $("train-fraction").value+"%");controls();
  if(state.mapping)readyStatus();
  persistConversation();
};
for(const id of ["include-parasitics",...BuckCircuit.parts.map(p=>p[2])]) $(id).addEventListener("input",()=>{
  if(id==="include-parasitics") {
    if($(id).value==="true") { $("fit-mode").value="FULL_STAGE"; $("fit-method").value="circuit_fit"; }
    else if(["FULL_STAGE","LC_RL_RC"].includes($("fit-mode").value)) $("fit-mode").value="LC";
  }
  $("controller-confirmed").value="no";controls();BuckCircuit.render(true);
  if(state.mapping)readyStatus();
  persistConversation();
});
$("pwm-source").onchange=()=>{
  prepareControllerDefaults();
  controls(); if (state.mapping) readyStatus(); persistConversation();
};
$("controller-confirmed").onchange=()=>{controls();if(state.mapping)readyStatus();persistConversation();};
for(const id of ['pwm-denoise','pwm-filter-cycles'])$(id).addEventListener('change',()=>{controls();persistConversation();});
document.addEventListener("buck-circuit-change",()=>{
  $("controller-confirmed").value="no";controls();
  if(state.mapping)readyStatus();persistConversation();
});
$("identify").onclick=()=>void startFit();
$("calculate-parameter-error").onclick=calculateParameterError;
displayTruthComparison();
$("truth-fields").oninput=({target})=>{
  if (!target.dataset.truth) return;
  state.truthDraft[target.dataset.truth]=target.validity.badInput ? "invalid" : target.value;state.truthComparison=null;state.truthError="";
  captureExperiment({updateTruth:true});
  if(state.result)displayResult({preserveZoom:true});else displayTruthComparison();
  persistConversation();
};
$("enter-identification").onclick=()=>setIdentificationOpen(true);
$("analyze-waveform").onclick=()=>void sendMessage(tr("请检查当前 CSV 的测量波形，判断是否适合参数辨识，并说明下一步。"),{waveformReview:true});
$("wave-review-fault").onclick=()=>BuckComparisonView.openFaultView();
$("wave-review-fit").onclick=()=>setIdentificationOpen(true);
for (const side of ["left", "right"]) {
  $(`toggle-${side}-pane`).onclick=()=>setPaneCollapsed(side,!$("workspace").classList.contains(`${side}-collapsed`));
}
$("leave-identification").onclick=()=>setIdentificationOpen(false);
$("toggle-import").onclick=()=>toggleSection("toggle-import","import-content","导入波形");
$("view-full").onclick=()=>{state.zoom=null;drawCharts();};
$("view-tail").onclick=()=>{if(state.chart){const t=state.chart.time_s;const frequency=(state.chart===state.result?.chart && state.result.options.frequency_hz) || Number($("frequency").value)*1000;state.zoom=[Math.max(t[0],t[t.length-1]-10/frequency),t[t.length-1]];drawCharts();}};
$("chat-form").onsubmit=event=>{event.preventDefault();void sendMessage($("chat-input").value);};
$("toggle-chat-compose").onclick=()=>setComposerCollapsed(!$("chat-form").classList.contains("compose-collapsed"));
$("compact-chat-images").onclick=()=>setComposerCollapsed(false);
setComposerCollapsed(savedValue("buck-compose-collapsed")==="true");
$("chat-input").onkeydown=event=>{
  if(event.key!=="Enter" || event.isComposing)return;
  if(event.shiftKey){if($("chat-form").classList.contains("compose-collapsed"))setComposerCollapsed(false);}
  else{event.preventDefault();void sendMessage($("chat-input").value);}
};
document.querySelectorAll("[data-prompt]").forEach(button=>button.onclick=()=>void sendMessage(button.dataset.prompt));
function closeAnalysisMenu() {
  $("analysis-menu").hidden=true;$("ask-error").setAttribute("aria-expanded","false");
  $("ask-error").disabled=historyLocked() || !state.result;
}
$("ask-error").onclick=()=>{
  if(!$("analysis-menu").hidden){closeAnalysisMenu();return;}
  if (historyLocked() || !state.result) return;
  $("analysis-menu").hidden=false;$("ask-error").setAttribute("aria-expanded","true");
  $("analyze-here").focus();
};
$("analyze-here").onclick=()=>{closeAnalysisMenu();void sendMessage(tr("请分析当前辨识结果的误差，并给出有依据的修改计划。"),{analysisRequest:true});};
$("analyze-new").onclick=()=>{closeAnalysisMenu();void analyzeInNewConversation();};
document.addEventListener("keydown",event=>{
  if($("analysis-menu").hidden || !event.target.closest(".analysis-action"))return;
  if(event.key==="Escape"){event.preventDefault();closeAnalysisMenu();$("ask-error").focus();}
  if(["ArrowDown","ArrowUp"].includes(event.key)){
    event.preventDefault();(document.activeElement===$("analyze-here")?$("analyze-new"):$("analyze-here")).focus();
  }
});
$("compare-analyses").onclick=()=>{
  const input=$("chat-input");
  if (!input.value.trim()) {
    input.value=tr("请检索本会话中关于……的讨论，并根据原文总结结论与后续安排。");
    persistConversation();
    input.focus();
    const placeholder=/…+/.exec(input.value);
    if (placeholder) input.setSelectionRange(placeholder.index,placeholder.index+placeholder[0].length);
  } else input.focus();
};
$("new-chat").onclick=()=>void newConversation();$("download-report").onclick=downloadReport;
$("delete-chat").onclick=()=>void deleteConversation();
$("clear-data").onclick=async()=>{
  if (historyLocked() || !state.dataset) return;
  const batch=taskBatch, scope=csvScope();
  const current=()=>batch===taskBatch && activeConversation && scope===csvScope();
  state.busy=true; controls();
  try {
    try { await api(`/api/datasets/${state.dataset.dataset_id}`,{method:"DELETE"}); }
    catch(error) { if(error.status!==404) throw error; }
    if (!current()) return;
    // Legacy, single-workspace conversations clear their file generation. A
    // multi-device conversation shares one generation across workspaces.
    // Detach the active view there so clearing A cannot erase B's archive.
    const latest=readConversation(activeConversation.id);
    const epoch=activeConversation.file_epoch || 0;
    const clearFiles=latest && (latest.file_epoch || 0)===epoch &&
      !activeConversation.device_catalog?.names?.length && !latest.device_catalog?.names?.length;
    if (clearFiles) {
      let next=Math.max(Date.now(),epoch+1);
      if (supportsArchiveWrites()) {
        // Do not publish a new local generation until the server has checked
        // concurrent device uploads and committed the conditional clear.
        const body={...wireRecord(latest),attachment:null,file_epoch:next,
          meta_updated:Math.max(Date.now(),(latest.meta_updated || 0)+1)};
        const reply=await archiveRequest(`/conversations/${latest.id}?verify=false&clear_from=${epoch}`,
          {method:"POST",body});
        if (!current()) return;
        if (reply.deleted) throw new Error("此 CSV 所属会话已删除或数据已清除，请重新选择。");
        next=reply.record.file_epoch;
        saveMergedRecord(reply.record);
      }
      if (next>epoch) {
        activeConversation.file_epoch=next;
        await window.BuckAttachments.remove(scope,next);
        if (!current()) return;
      }
    }
    resetExperiment(); persistConversation();
  }catch(error){if(current())notice(error.message);}
  finally {if(current()){state.busy=false;controls();}}
};
$("open-settings").onclick=async()=>{$("api-url").value=base;$("access-token").value=accessToken;$("sync-code").value=archiveKey;$("plecs-executable").value='';ui($("settings-status"), "");$("settings-dialog").showModal();
  $("plecs-model-directory").value='';
  updatePlecsControls();
  const rememberedPlecs=localPlecsConfig();
  fillPlecsBinding(rememberedPlecs?.analysis_binding);
  if(rememberedPlecs){$("plecs-executable").value=rememberedPlecs.executable;$("plecs-model-directory").value=rememberedPlecs.model_directory||'';}
  try{if(['localhost','127.0.0.1','[::1]'].includes(new URL(base).hostname)){
    const selectedBase=base, owner=sessionId;const p=await api('/api/plecs/settings',{timeout:5000});
    if(base!==selectedBase || sessionId!==owner || !$("settings-dialog").open || $("api-url").value!==selectedBase)return;
    if(!$("plecs-executable").value)$("plecs-executable").value=p.executable || '';
    if(!$("plecs-model-directory").value)$("plecs-model-directory").value=p.model_directory || '';
    if(!rememberedPlecs && p.analysis_binding && !Array.from($('plecs-binding-model').closest('details').querySelectorAll('input'))
      .some(input=>input.type==='checkbox'?input.checked:Boolean(input.value)))fillPlecsBinding(p.analysis_binding);
  }}catch{/* PLECS configuration is optional. */}
};
$("sync-now").onclick=()=>void synchronizeArchive({currentFirst:true});
$("sync-verify").onclick=()=>void synchronizeArchive({background:true,verify:true});
$("copy-sync-code").onclick=async()=>{
  try { await navigator.clipboard.writeText($("sync-code").value);ui($("settings-status"),"同步恢复码已复制，请妥善保管。"); }
  catch { ui($("settings-status"),"复制失败，请手动复制同步恢复码。"); }
};
$("api-url").oninput=()=>{
  updatePlecsControls();ui($("settings-status"),"");
  $("plecs-executable").value='';
  $("plecs-model-directory").value='';
  fillPlecsBinding(null);
  ui($('bridge-instructions'),'');
  // Never carry the previous backend's credential into a different connection.
  $("access-token").value=tokenKey($("api-url").value.trim())===tokenKey(base) ? accessToken : savedToken($("api-url").value.trim());
};
$("forget-access-token").onclick=()=>{
  const key=tokenKey($("api-url").value.trim());
  if(!key){ui($("settings-status"), "请先填写有效的后端地址。");return;}
  try {
    localStorage.removeItem(key);
    $("access-token").value="";
    if(key===tokenKey(base))accessToken="";
    ui($("settings-status"), "已清除这个后端在当前浏览器中记住的口令。");
  }catch{ui($("settings-status"), "浏览器不允许清除存储，请在浏览器设置中清除此网站的数据。");}
};
$("close-settings").onclick=()=>$("settings-dialog").close();
$("settings-form").onsubmit=async event=>{
  event.preventDefault();
  let submission=settingsSubmission;
  try {
    const url=new URL($("api-url").value.trim());
    if(!["http:","https:"].includes(url.protocol)||url.username||url.password||url.search||url.hash)throw new Error("请输入有效的 http(s) 后端地址。");
    if(location.protocol==="https:"&&url.protocol!=="https:")throw new Error("HTTPS 页面需要连接 HTTPS 后端。");
    if(historyLocked() || archiveRunning)throw new Error("请等待当前请求结束后切换连接。");
    const plecsConfig=readPlecsSettings();
    const next=url.toString().replace(/\/$/,"");
    if(base&&next!==base&&state.dataset)throw new Error("切换后端前请先清除当前数据。");
    const backendChanged=next!==base;
    const nextCode=$("sync-code").value.trim().toLowerCase();
    if (nextCode && !/^[a-f0-9]{64}$/.test(nextCode)) throw new Error("同步恢复码应为 64 位十六进制字符。");
    const codeChanged=!backendChanged && nextCode && nextCode!==archiveKey;
    if ((backendChanged || codeChanged) && serverArchiveOnly() && [...archiveUncommitted].some(id=>{
      const r=readConversation(id);
      return r && !matchesArchiveBootstrap(r);
    })) throw new Error("请先同步当前档案，再切换服务器或恢复码。");
    submission=++settingsSubmission;
    if(backendChanged || codeChanged)persistConversation();
    base=next;accessToken=$("access-token").value.trim();
    let remembered=true;
    try {
      localStorage.setItem("buck-api-url",base);
      if(accessToken)localStorage.setItem(tokenKey(base),accessToken);
      else localStorage.removeItem(tokenKey(base));
    }catch{remembered=false;}
    if (codeChanged || (backendChanged && nextCode && nextCode!==archiveKey)) localStorage.setItem(archiveKeyStorage(),nextCode);
    ui($("settings-status"), "正在连接…");
    if(backendChanged || codeChanged){state.connected=false;resetExperiment();await initializeHistory();}
    if(submission!==settingsSubmission)return;
    const owner=sessionId;
    const stillCurrent=()=>submission===settingsSubmission && base===next;
    if(await connect()){
      if(!stillCurrent() || sessionId!==owner)return;
      await syncPlecsConfig(plecsConfig);
      if(!stillCurrent() || sessionId!==owner)return;
      localStorage.setItem(`buck-plecs:${base}`,JSON.stringify(plecsConfig));
      const reopened=await synchronizeArchive({preferRemote:true,currentFirst:true});
      if(!stillCurrent())return;
      if(!reopened && !state.dataset && activeConversation?.attachment)await restoreConversationExperiment(activeConversation);
      if(!stillCurrent())return;
      scheduleArchiveSync();
      $("settings-dialog").close();ui($("settings-status"), "");
      if(!remembered)notice("已连接，但浏览器禁止保存设置；关闭页面后需要重新输入访问口令。");
    }
    else if(stillCurrent())ui($("settings-status"), "连接未成功，请检查页面提示。");
  }catch(e){if(submission===settingsSubmission)ui($("settings-status"), e.message);}
};
$("chat-input").addEventListener("input",persistConversation);
$("reasoning-mode").addEventListener("change",persistConversation);
$("experiment-content").addEventListener("change",persistConversation);
for (const [button,content,label] of [["toggle-experiment","experiment-content","实验配置"],["toggle-history","history-content","历史会话"]]) {
  $(button).onclick=()=>{
    toggleSection(button,content,label);
    try {localStorage.setItem(`buck-panel:${new URL(".",location.href).pathname}:${button}`,$(content).hidden ? "closed" : "open");} catch {}
  };
}
document.addEventListener("buck-language-change",()=>{ $("chart-tooltip").hidden=true; displaySummary(); displayDiagnostics(); displayReviewReasons(); displayAssessment(); drawCharts(); renderHistory(); renderExperiments(); });
window.addEventListener("pagehide",persistConversation);
new ResizeObserver(()=>drawCharts()).observe($("current-chart"));
$("conversation-panel").classList.add("is-empty");
BuckFault.bind();
BuckDevices.bind();
controls();void (async()=>{await initializeHistory();if(await connect()){
  const reopened=await synchronizeArchive({preferRemote:true,currentFirst:true});
  if(!reopened) await restoreConversationExperiment(activeConversation);
  scheduleArchiveSync();
}})();

function plecsPortContext(config){
  const b=config.analysis_binding || {};
  return {model_name:b.model_name || '',current_port:b.current_port ?? null,voltage_port:b.voltage_port ?? null,pwm_port:b.pwm_port ?? null};
}
async function applyPlecsPorts(action,context){
  const saved=localPlecsConfig();
  if(!saved || JSON.stringify(saved)!==JSON.stringify(context.plecs))throw new Error('连接设置已变化，请重新发送端口指令。');
  if($('settings-dialog').open){
    const draft=readPlecsSettings();
    const keys=['model_name','current_port','voltage_port','pwm_port','L_parameter','C_parameter','confirmed','same_circuit_and_conditions'];
    if(draft.model_directory!==(saved.model_directory || '') || draft.executable!==(saved.executable || '') ||
       keys.some(key=>(draft.analysis_binding?.[key] ?? '')!==(saved.analysis_binding?.[key] ?? ''))){
      throw new Error('连接设置已变化，请重新发送端口指令。');
    }
  }
  const old=plecsPortContext(saved);
  const model=action.model_name;
  if(typeof model!=='string' || !/^[^/\\\r\n]+\.plecs$/i.test(model) ||
     (old.model_name && old.model_name.toLowerCase().replace(/\.plecs$/,'')!==model.toLowerCase().slice(0,-6)))throw new Error('模型文件名与当前端口绑定不符。');
  const changes=Object.entries(action.changes || {});
  for(const [key,value] of changes){
    if(!['current_port','voltage_port','pwm_port'].includes(key) ||
       !(key==='pwm_port' && value===null) && !(Number.isInteger(value) && value>=1 && value<=64))throw new Error('配置操作格式无效。');
  }
  if(!changes.length)throw new Error('配置操作格式无效。');
  const binding={...old,...saved.analysis_binding,...action.changes,model_name:old.model_name || model};
  if(action.source_sha256){
    if(!/^[0-9a-f]{64}$/.test(action.source_sha256))throw new Error('配置操作格式无效。');
    binding.source_sha256=action.source_sha256;
  }
  const channels=[binding.current_port,binding.voltage_port,binding.pwm_port].filter(n=>n!=null);
  if(new Set(channels).size!==channels.length)throw new Error('电流、电压和 PWM 需要不同的通道号。');
  let status=tr('端口设置已与指令一致。');
  if(!old.model_name || binding.source_sha256!==saved.analysis_binding?.source_sha256 || changes.some(([key,value])=>old[key]!==value)){
    binding.confirmed=false;
    binding.same_circuit_and_conditions=false;
    localStorage.setItem(`buck-plecs:${base}`,JSON.stringify({...saved,analysis_binding:binding}));
    fillPlecsBinding(binding);
    status=tr('端口设置已保存，更改后需重新核对绑定。');
    try{
      if(!await syncPlecsConfig())status=tr('端口已保存在本机，配对连接器后可同步到后端。');
    }catch{status=tr('端口已保存在本机，后端同步待重试。');}
  }
  const labels={current_port:'电流输出端口',voltage_port:'电压输出端口',pwm_port:'PWM 输出端口（可留空）'};
  const lines=changes.map(([key,value])=>{
    const row=action.evidence?.[key];
    const trace=Array.isArray(row?.path) ? [...row.path,row.component].filter(Boolean).join(' ← ') : '';
    return tr(labels[key])+' = '+(value ?? '—')+(trace?' ('+trace+')':'');
  });
  return status+' '+binding.model_name+'\n\n'+lines.join('\n\n');
}
function readPlecsSettings(){
  const model=$('plecs-binding-model').value.trim();
  const binding=model?{model_name:model,source_sha256:$('plecs-binding-model').dataset.sourceSha256 || null,current_port:$('plecs-binding-current').value?Number($('plecs-binding-current').value):null,voltage_port:$('plecs-binding-voltage').value?Number($('plecs-binding-voltage').value):null,
      pwm_port:$('plecs-binding-pwm').value?Number($('plecs-binding-pwm').value):null,L_parameter:$('plecs-binding-l').value.trim(),C_parameter:$('plecs-binding-c').value.trim(),
      confirmed:$('plecs-binding-confirmed').checked,same_circuit_and_conditions:$('plecs-binding-same').checked}:null;
  if($('plecs-binding-confirmed').checked){
    if(!binding?.current_port || !binding.voltage_port || !binding.L_parameter || !binding.C_parameter)
      throw new Error('请填写模型文件名、电流和电压通道及 L/C 参数键后再确认。');
    const ports=[binding.current_port,binding.voltage_port,binding.pwm_port].filter(n=>n!=null);
    if(new Set(ports).size!==ports.length)throw new Error('电流、电压和 PWM 需要不同的通道号。');
  }
  return {executable:$('plecs-executable').value.trim(),model_directory:$('plecs-model-directory').value.trim(),analysis_binding:binding};
}
function fillPlecsBinding(binding){
  $('plecs-binding-model').dataset.sourceSha256=binding?.source_sha256 || '';
  for(const [id,key] of [['model','model_name'],['current','current_port'],['voltage','voltage_port'],['pwm','pwm_port'],['l','L_parameter'],['c','C_parameter']])$('plecs-binding-'+id).value=binding?.[key]??'';
  $('plecs-binding-confirmed').checked=Boolean(binding?.confirmed);$('plecs-binding-same').checked=Boolean(binding?.same_circuit_and_conditions);
}
for(const id of ['plecs-model-directory','plecs-binding-model','plecs-binding-current','plecs-binding-voltage','plecs-binding-pwm','plecs-binding-l','plecs-binding-c']){
  $(id).addEventListener('input',()=>{
    if(id==='plecs-model-directory' || id==='plecs-binding-model')delete $('plecs-binding-model').dataset.sourceSha256;
    $('plecs-binding-confirmed').checked=false;
    $('plecs-binding-same').checked=false;
  });
}
window.BuckHarness.bind();
