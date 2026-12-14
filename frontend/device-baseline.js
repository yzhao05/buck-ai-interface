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
  let scope, revision = 0, request = 0;
  const deviceScope = () => activeConversation && archiveKey &&
    JSON.stringify([base, archiveKey, BuckDevices.current().id]);
  const endpoint = () => "/device-baseline?device=" + encodeURIComponent(BuckDevices.current().id);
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
    limits = rules;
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
  async function read(next) {
    scope = next;
    publish(null);
    const id = ++request;
    editor(false); form.reset(); manuals.reset(); reload.hidden = true;
    $("baseline-device").textContent = next ? BuckDevices.current().name : "";
    ui(status, next ? "正在读取设备基准…" : "");
    if (!next) return;
    try {
      const [data,catalog] = await Promise.all([archiveRequest(endpoint()),
        archiveRequest("/baseline-manuals").catch(()=>null)]);
      if (id !== request || next !== deviceScope()) return;
      revision = data.revision;
      for (const field of inputs) field.value = data.parameters?.[field.name] ?? "";
      manuals.render(catalog, data.manuals);
      publish(data.parameters, data.manuals);
      editor(true);
      ui(status, revision ? "已保存当前设备的基准。" : "当前设备尚未保存基准。");
    } catch {
      if (id !== request || next !== deviceScope()) return;
      reload.hidden = false; ui(status, "读取基准失败，请重新读取。");
    }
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
      const data = await archiveRequest(endpoint(), {method:"POST", body:{revision, parameters, manuals:manuals.values()}});
      if (id !== request || device !== deviceScope()) return;
      revision = data.revision;
      publish(data.parameters, data.manuals);
      editor(true); ui(status, "已保存当前设备的基准。");
    } catch (error) {
      if (id !== request || device !== deviceScope()) return;
      const conflict = error.status === 409;
      if (conflict) publish(null);
      editor(!conflict, true); reload.hidden = !conflict;
      ui(status, conflict ? "基准已在其他页面更新，请重新读取。" : "保存失败，请重试。");
    }
  }
  document.addEventListener("buck-manual-imported",async () => {
    const id=request;
    if (!scope || scope!==deviceScope()) return;
    await pending;
    const catalog=await archiveRequest("/baseline-manuals").catch(()=>null);
    if (catalog && id===request && scope===deviceScope()) manuals.render(catalog,manuals.values() ?? limits);
  });
  reload.onclick = () => void load(true);
  $("comparison-mode").addEventListener("change", () => void load());
  document.addEventListener("buck-device-change", () => {
    // Invalidate a hidden device's pending response even if the user switches back.
    if (scope !== deviceScope() && $("comparison-mode").value !== "compare") {
      ++request; scope = undefined;
    } else void load();
  });
  document.addEventListener("buck-language-change", () => {
    if (scope) $("baseline-device").textContent = BuckDevices.current().name;
  });
  void load();
});
