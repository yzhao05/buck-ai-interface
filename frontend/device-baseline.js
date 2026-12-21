/* Confirmed values belong to the device, independently of its CSVs and fits. */
"use strict";
document.addEventListener("DOMContentLoaded", () => {
  const form = $("baseline-form"), fields = $("baseline-fields");
  const save = $("baseline-save"), reload = $("baseline-reload"), status = $("baseline-status");
  // The archive stores the displayed engineering units, preserving entered precision.
  const keys = {L_H:"L_uH", C_F:"C_uF", Cw_F:"Cw_pF", ESL_H:"ESL_nH"};
  for (const [key,,,name,unit] of BuckCircuit.parts) {
    const label = document.createElement("label"), caption = document.createElement("span");
    caption.append(BuckI18n.node(name), " (" + unit + ")");
    const field = document.createElement("input");
    field.name = keys[key] || key;
    field.id = "baseline-"+field.name;
    field.type = "number"; field.step = "any"; field.min = "0"; field.required = true;
    label.append(caption, field); fields.append(label);
  }
  const inputs = [...fields.querySelectorAll("input")];
  let scope, revision = 0, request = 0, manualRequest = 0, useJson = false;
  const deviceScope = () => activeConversation && archiveKey &&
    JSON.stringify([base, archiveKey, BuckDevices.current().id]);
  const endpoint = device => "/device-baseline?device=" + encodeURIComponent(device);
  const manuals = createBaselineManuals();
  let confirmed = null, limits = {}, pending = Promise.resolve();
  window.BuckDeviceBaseline = {
    parameters: () => scope && scope === deviceScope() ? confirmed : null,
    ready: () => pending,
    limits: () => scope && scope === deviceScope() ? limits : {},
    load: () => load(),
    value(key) { return scope && scope === deviceScope() ? confirmed?.[keys[key] || key] ?? null : null; }
  };
  function publish(parameters, rules = {}) {
    limits = rules ?? {};
    confirmed = parameters;
    document.dispatchEvent(new Event("buck-baseline-change"));
  }
  function editor(enabled, changed = false) {
    fields.disabled = !enabled;
    $("baseline-manuals").disabled = !enabled;
    save.disabled = !enabled || !changed;
  }
  function load(force = false) {
    const next = deviceScope();
    if ($("comparison-mode").value !== "compare" || (!force && next === scope)) return pending;
    pending = read(next);
    return pending;
  }
  function checked(data, expectedRevision) {
    // Only an explicit empty revision means that a new baseline can be created.
    const valid = data?.revision === 0 ? data.parameters === null :
      Number.isSafeInteger(data?.revision) && data.revision > 0 &&
      inputs.every(field => Number.isFinite(data.parameters?.[field.name]) && data.parameters[field.name] >= 0) &&
      data.parameters.L_uH > 0 && data.parameters.C_uF > 0;
    if (!valid || (expectedRevision !== undefined && data.revision !== expectedRevision))
      throw new Error("设备基准响应格式异常，请检查后端版本。");
    return data;
  }
  async function fetchBaseline(device, stale) {
    // The workspace-aware backend requires an explicit device in the body,
    // including the empty name for the default workspace.
    if (workspaceArchiveBackend===base && serverArchiveOnly()) {
      const data = await archiveRequest("/baselines/read",{method:"POST",body:{device}});
      return {data:checked(data), json:true};
    }
    try {
      return {data:checked(await archiveRequest(endpoint(device))), json:false};
    } catch (error) {
      if (stale() || error.name === "AbortError" || [400,401,403,429].includes(error.status)) throw error;
      // Retry the read once without a query string. Never replay a write.
      const data = await archiveRequest("/baselines/read",{method:"POST",body:{device}});
      return {data:checked(data), json:true};
    }
  }
  function failure(error) {
    if (!error.status) return error.message;
    return "HTTP "+error.status+"\n"+(httpErrorHints[error.status] || "服务返回错误，请按 HTTP 状态码检查该接口。");
  }
  async function read(next) {
    scope = next;
    publish(null);
    const id = ++request, manualId = ++manualRequest;
    editor(false); form.reset(); manuals.reset(); reload.hidden = true;
    $("baseline-device").textContent = next ? BuckDevices.current().name : "";
    ui(status, next ? "正在读取设备基准…" : "");
    if (!next) return;
    const device = BuckDevices.current().id;
    const stale = () => id !== request || next !== deviceScope();
    const catalog = archiveRequest("/baseline-manuals").catch(()=>null);
    let result;
    try {
      result = await fetchBaseline(device, stale);
    } catch (error) {
      if (stale()) return;
      reload.hidden = false;
      ui(status, "读取基准失败。\n"+failure(error));
      return;
    }
    if (stale()) return;
    const {data} = result;
    useJson = result.json;
    revision = data.revision;
    for (const field of inputs) field.value = data.parameters?.[field.name] ?? "";
    publish(data.parameters, data.manuals);
    editor(true);
    ui(status, revision ? "已保存当前设备的基准。" : "当前设备尚未保存基准。");
    // The optional catalogue may finish after the user has edited or saved.
    $("baseline-manuals").replaceChildren(BuckI18n.node("正在读取手册…"));
    const entries = await catalog;
    if (manualId === manualRequest && next === deviceScope()) manuals.render(entries, limits);
  }
  form.addEventListener("input", () => {
    editor(true, true); ui(status, "基准有未保存的修改。");
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    pending = write();
  });
  async function write() {
    if (save.disabled || !scope || scope !== deviceScope()) return;
    for (const key of ["L_uH", "C_uF"]) {
      const field = form.elements.namedItem(key);
      if (field.valueAsNumber <= 0) {
        field.focus(); ui(status, "主电感和输出电容须大于零。"); return;
      }
    }
    const parameters = Object.fromEntries(inputs.map(field => [field.name, field.valueAsNumber]));
    const id = ++request, device = scope;
    editor(false); ui(status, "正在保存设备基准…");
    try {
      const name = BuckDevices.current().id;
      const body = {revision, parameters, manuals:manuals.values()};
      if (useJson) body.device = name;
      const data = checked(await archiveRequest(useJson ? "/baselines/save" : endpoint(name), {method:"POST",body}), body.revision+1);
      if (id !== request || device !== deviceScope()) return;
      revision = data.revision;
      publish(data.parameters, data.manuals);
      editor(true); ui(status, "已保存当前设备的基准。");
    } catch (error) {
      if (id !== request || device !== deviceScope()) return;
      const conflict = error.status === 409;
      if (conflict) publish(null);
      editor(!conflict, true); reload.hidden = !conflict;
      ui(status, conflict ? "基准已在其他页面更新，请重新读取。" : "保存失败，请重试。\n"+failure(error));
    }
  }
  document.addEventListener("buck-manual-imported",async () => {
    const id=request;
    if (!scope || scope!==deviceScope()) return;
    await pending;
    const catalog=await archiveRequest("/baseline-manuals").catch(()=>null);
    if (catalog && id===request && scope===deviceScope()) {
      ++manualRequest;
      manuals.render(catalog,manuals.values() ?? limits);
    }
  });
  reload.onclick = () => void load(true);
  $("comparison-mode").addEventListener("change", () => void load());
  document.addEventListener("buck-device-change", () => {
    // Invalidate a hidden device's pending response even if the user switches back.
    if (scope !== undefined && scope !== deviceScope() && $("comparison-mode").value !== "compare") {
      ++request; ++manualRequest; scope = undefined;
      confirmed=null; limits={}; revision=0;
      pending=Promise.resolve();
      editor(false); form.reset(); manuals.reset(); reload.hidden=true;
      $("baseline-device").textContent=""; ui(status,"");
    } else void load();
  });
  document.addEventListener("buck-language-change", () => {
    if (scope) $("baseline-device").textContent = BuckDevices.current().name;
  });
  void load();
});
