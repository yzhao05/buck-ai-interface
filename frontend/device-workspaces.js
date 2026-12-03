/* Device membership is part of the private conversation archive. Waveform bytes
   stay in the existing CSV attachment store; runs retain their original owner. */
"use strict";
window.BuckDevices = (() => {
  const mappingKeys = ["time", "current", "voltage", "pwm", "time_unit", "current_unit", "voltage_unit"];
  const input = () => $("device-workspace-input");
  const selected = () => $("device-workspace-value").value;
  const label = name => name || tr("默认工作区");
  const current = () => ({id:selected(), name:label(selected()), scope:JSON.stringify([conversationPrefix, activeConversation?.id, selected()])});
  const catalog = record => record?.device_catalog || {};
  const mapKey = m => JSON.stringify(mappingKeys.map(key => m?.[key] ?? null));
  const waveKey = w => JSON.stringify([w.device,w.sha256,w.filename,mapKey(w.mapping)]);
  let lastScope, lastInventory, restoring = null;
  const sources = () => {
    const all = new Map(conversationCache);
    if (activeConversation) all.set(activeConversation.id, activeConversation);
    return Array.from(all.values()).filter(r => !savedValue(conversationPrefix+"deleted:"+r.id));
  };
  function mergeCatalog(epoch, ...catalogs) {
    const names = new Set(), waves = new Map(), jobs = new Map();
    for (const c of catalogs) {
      for (const name of c?.names || []) names.add(name);
      for (const w of c?.waves || []) if (w.epoch===epoch) waves.set(w.id,w);
      for (const [id,name] of Object.entries(c?.jobs || {})) jobs.set(id,name);
    }
    return {names:[...names].sort(), waves:[...waves.values()].sort((a,b)=>a.id.localeCompare(b.id)),
      jobs:Object.fromEntries([...jobs].sort(([a],[b])=>a.localeCompare(b)))};
  }
  function change(additions) {
    if (!activeConversation) return;
    activeConversation.device_catalog=mergeCatalog(activeConversation.file_epoch || 0,catalog(activeConversation),additions);
  }
  function jobStarted(id,device=selected()) {
    if (id && activeConversation && !Object.hasOwn(catalog(activeConversation).jobs || {},id)) {
      change({jobs:{[id]:device}});
    }
  }
  function rememberWave(mapping=state.mapping) {
    const d=state.dataset,m=mapping;
    if (!d || !activeConversation || state.deviceWaveSource) return;
    const epoch=activeConversation.file_epoch || 0;
    const data={device:selected(),sha256:d.sha256,filename:d.filename,mapping:m ? {...m} : null,epoch};
    const existing=(catalog(activeConversation).waves || []).find(w=>w.epoch===epoch && waveKey(w)===waveKey(data));
    if (!existing) change({waves:[{...data,id:crypto.randomUUID(),created:restoring?.created || Date.now()}]});
  }
  function recordsFor(record) {
    const c=catalog(record), epoch=record.file_epoch || 0;
    const rows=(c.waves || []).filter(w=>w.epoch===epoch);
    const matches=(d,m,device)=>rows.some(w=>w.device===device && w.sha256===d.sha256 && mapKey(w.mapping)===mapKey(m));
    const fallback=(d,m,id,created,device) => {
      if (d?.sha256 && m?.time && !matches(d,m,device)) rows.push({id,device,sha256:d.sha256,
        filename:d.filename,mapping:m,created,epoch});
    };
    const a=record.attachment;
    if (a && !a.deviceSource && (a.csvEpoch || 0)===epoch) fallback(a.dataset,a.mapping,"attachment",record.updated,a.device || "");
    for (const run of record.experiments || []) if (!epoch && !Object.hasOwn(c.jobs || {},run.id)) fallback(run.dataset,run.result.mapping,
      "run-"+run.id,run.created,c.jobs?.[run.id] || "");
    return rows.map(w=>({...w,id:record.id+":"+w.id,conversationId:record.id}));
  }
  function listWaves() {
    const unique=new Map();
    const rows=sources().flatMap(recordsFor).filter(w=>w.mapping && w.device===selected())
      .sort((a,b)=>b.created-a.created || a.id.localeCompare(b.id));
    for (const w of rows) if (!unique.has(waveKey(w))) unique.set(waveKey(w),w);
    return [...unique.values()];
  }
  function listRuns() {
    return sources().flatMap(r=>(r.experiments || []).filter(run=>(catalog(r).jobs?.[run.id] || "")===selected())
      .map(run=>({...run,conversationId:r.id}))).sort((a,b)=>b.created-a.created || a.id.localeCompare(b.id));
  }
  function ownsRun(id,record=activeConversation) {
    return (catalog(record).jobs?.[id] || "")===selected();
  }
  function waveById(id) {
    const w=listWaves().find(w=>w.id===id);
    if (!w) throw new Error(tr("所选波形已不可用，请重新选择。"));
    return w;
  }
  async function loadFile(id) {
    const w=waveById(id);
    if (state.csvFile && state.dataset?.sha256===w.sha256) return state.csvFile;
    return historicalCsvFile({...w,prefix:conversationPrefix,scope:current().scope});
  }
  async function loadWave(id) {
    const w=waveById(id), scope=current().scope;
    const local=state.dataset?.sha256===w.sha256 && mapKey(state.mapping)===mapKey(w.mapping) && state.summary;
    let file;
    try {file=await loadFile(id);}
    catch(error) {if (!local) throw error;file=null;}
    if (current().scope!==scope) throw new Error(tr("所选波形已不可用，请重新选择。"));
    let summary=local;
    if (!summary) {
      const form=new FormData();
      form.append("file",file,w.filename);form.append("mapping",JSON.stringify(w.mapping));
      summary=await api("/api/comparisons/waveform",{method:"POST",body:form,timeout:CSV_TIMEOUT_MS});
      if (current().scope!==scope) throw new Error(tr("所选波形已不可用，请重新选择。"));
    }
    return {...w,file,summary,chart:summary.chart};
  }
  function closeList() {
    $("device-workspace-list").hidden=true;
    $("device-workspace-toggle").setAttribute("aria-expanded","false");
    input().setAttribute("aria-expanded","false");
  }
  function deviceNames() {
    const records=sources();
    const synced=activeConversation && conversationCache.get(activeConversation.id);
    if (synced && synced!==activeConversation && !savedValue(conversationPrefix+"deleted:"+synced.id)) records.push(synced);
    return ["", ...new Set(records.flatMap(r=>[...(catalog(r).names || []),r.fields?.["device-workspace-value"],r.attachment?.device,
      ...(catalog(r).waves || []).map(w=>w.device),...Object.values(catalog(r).jobs || {})]).filter(Boolean))];
  }
  function refreshOptions() {
    const menu=$("device-workspace-list"), names=new Set(deviceNames());
    const existing=new Map(Array.from(menu.children,option=>[option.value,option]));
    for (const [name,option] of existing) if (!names.has(name)) option.remove();
    for (const name of names) {
      let option=existing.get(name);
      if (!option) {
        option=document.createElement("button");option.type="button";option.value=name;
        option.setAttribute("role","option");option.onclick=()=>void switchTo(name);
        menu.append(option);
      }
      option.textContent=label(name);option.setAttribute("aria-selected",String(name===selected()));
    }
  }
  function openList() {
    if (!activeConversation || historyLocked()) return;
    if (!input().disabled && input().value!==selected()) void switchTo(input().value);
    refreshOptions();
    $("device-workspace-list").hidden=false;
    $("device-workspace-toggle").setAttribute("aria-expanded","true");input().setAttribute("aria-expanded","true");
  }
  function refresh() {
    const scope=current().scope;
    const locked=!activeConversation || historyLocked();
    input().disabled=locked;$("device-workspace-toggle").disabled=locked;
    const restoreButton=$("device-workspace-restore");
    restoreButton.hidden=Boolean(state.dataset) || !activeConversation || !listWaves().length;
    restoreButton.disabled=locked;
    if (scope!==lastScope || !$("device-workspace-picker").contains(document.activeElement)) input().value=selected();
    if (scope!==lastScope || locked) closeList();
    else if (!$("device-workspace-list").hidden) refreshOptions();
    const inventory=JSON.stringify(sources().map(r=>[r.id,r.updated,r.file_epoch,r.experiments?.length,
      catalog(r).waves?.length,r.meta_updated,r.experiments?.at(-1)?.updated]));
    if (scope!==lastScope || inventory!==lastInventory) {
      lastScope=scope;lastInventory=inventory;
      document.dispatchEvent(new CustomEvent("buck-device-change"));
    }
  }
  function switchTo(value) {
    const name=value.trim().normalize("NFC");
    closeList();
    if (!activeConversation || historyLocked()) {input().value=selected();return;}
    if (name===selected()) {input().value=name;return;}
    if (name.length>100) {input().value=selected();notice(tr("设备名称最多可填写 100 个字符。"));return;}
    if (!persistConversation()) {input().value=selected();return;}
    const comparing=$("comparison-mode")?.value==="compare" && !$("analysis-panel").hidden;
    if (name) change({names:[name]});
    $("device-workspace-value").value=name;
    resetExperiment();notice();input().value=name;persistConversation();
    if (comparing) showWaveform();
    controls();
  }
  async function restoreLatest() {
    const device=input().value.trim().normalize("NFC");
    if (device!==selected()) switchTo(device);
    if (device!==selected()) return;
    if (!activeConversation || historyLocked() || state.dataset) return;
    const wave=listWaves()[0];
    if (!wave) return;
    restoring=wave;
    try {
      const source=wave.conversationId!==activeConversation.id ? {conversationId:wave.conversationId,epoch:wave.epoch,
        sha256:wave.sha256,filename:wave.filename,mapping:wave.mapping} : null;
      const outcome=await importData(null, signal=>historicalCsvFile({...wave,prefix:conversationPrefix,scope:current().scope},signal),wave.mapping,source);
      if (!outcome?.dataset) return;
      const run=listRuns().find(item=>item.conversationId===activeConversation?.id &&
        item.dataset.sha256===wave.sha256 && mapKey(item.result.mapping)===mapKey(wave.mapping));
      if (run) await selectExperiment(run.id);
    } finally {restoring=null;}
  }
  function bind() {
    const field=input(), group=$("device-workspace-picker"), toggle=$("device-workspace-toggle"), menu=$("device-workspace-list");
    $("device-workspace-restore").onclick=restoreLatest;
    toggle.onclick=()=>menu.hidden?openList():closeList();
    field.addEventListener("keydown",event=>{
      if (event.isComposing) return;
      if (event.key==="Enter") {event.preventDefault();void switchTo(field.value);}
      if (event.key==="ArrowDown") {event.preventDefault();openList();menu.querySelector("button")?.focus();}
      if (event.key==="Escape") {field.value=selected();closeList();field.blur();}
    });
    field.addEventListener("blur",event=>{
      if(!group.contains(event.relatedTarget) && field.value!==selected()) void switchTo(field.value);
    });
    group.addEventListener("focusout",event=>{if(!group.contains(event.relatedTarget))closeList();});
    menu.addEventListener("keydown",event=>{
      const options=Array.from(menu.querySelectorAll("button")), index=options.indexOf(document.activeElement);
      if (event.key==="Escape") {closeList();toggle.focus();}
      if (event.key==="ArrowUp"||event.key==="ArrowDown") {
        event.preventDefault();options[(index+(event.key==="ArrowUp"?-1:1)+options.length)%options.length]?.focus();
      }
    });
  }
  return {bind,refresh,current,listWaves,listRuns,loadWave,loadFile,mergeCatalog,rememberWave,jobStarted,ownsRun,mapKey};
})();
