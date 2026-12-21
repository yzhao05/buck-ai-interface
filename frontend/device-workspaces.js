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
  // Names can also come from old attachments and jobs. Only an explicit
  // re-open should override a closure, even after syncing a stale archive.
  function visibility(catalogs) {
    const marks=new Map();
    for (const c of catalogs) for (const [name,mark] of Object.entries(c?.visibility || {})) {
      const old=marks.get(name);
      if (!old || mark.updated>old.updated || (mark.updated===old.updated && mark.closed)) marks.set(name,mark);
    }
    return marks;
  }
  function mergeCatalog(epoch, ...catalogs) {
    const names = new Set(), waves = new Map(), jobs = new Map();
    for (const c of catalogs) {
      for (const name of c?.names || []) names.add(name);
      for (const w of c?.waves || []) if (w.epoch===epoch) waves.set(w.id,w);
      for (const [id,name] of Object.entries(c?.jobs || {})) jobs.set(id,name);
    }
    const marks=visibility(catalogs);
    return {...(marks.size ? {visibility:Object.fromEntries(marks)} : {}), names:[...names].sort(), waves:[...waves.values()].sort((a,b)=>a.id.localeCompare(b.id)),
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
  function rememberWave(mapping=state.mapping, archivedWave=null) {
    const d=state.dataset,m=mapping;
    if (!d || !activeConversation || state.deviceWaveSource) return;
    const epoch=activeConversation.file_epoch || 0;
    const data={device:selected(),sha256:d.sha256,filename:d.filename,mapping:m ? {...m} : null,epoch};
    const existing=(catalog(activeConversation).waves || []).find(w=>w.epoch===epoch && waveKey(w)===waveKey(data));
    if (!existing) change({waves:[{...data,id:archivedWave?.id || crypto.randomUUID(),
      created:archivedWave?.created ?? restoring?.created ?? Date.now()}]});
  }
  // Old jobs may lack a workspace tag. Only infer it from unambiguous uploads
  // in this conversation, never from the currently selected workspace.
  function runDevice(record, run) {
    const {jobs={},waves=[]}=catalog(record);
    if (Object.hasOwn(jobs,run.id)) return jobs[run.id];
    const sha=run.dataset?.sha256 || run.result?.file_sha256;
    // Clearing a default-only conversation advances the generation to the
    // clear timestamp. A re-upload cannot reassign an earlier saved result.
    const epoch=record?.file_epoch || 0;
    if (!sha || run.created<epoch) return "";
    const owners=new Set(waves.filter(w=>(w.epoch || 0)===epoch && w.sha256===sha).map(w=>w.device || ""));
    const a=record?.attachment;
    if (!a?.deviceSource && a?.dataset?.sha256===sha && (a.csvEpoch || 0)===epoch) owners.add(a.device || "");
    if (owners.size>1) return null;
    return owners.size ? owners.values().next().value : "";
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
    for (const run of record.experiments || []) if (!epoch && !Object.hasOwn(c.jobs || {},run.id)) {
      const owner=runDevice(record,run);
      if (owner!==null) fallback(run.dataset,run.result.mapping,"run-"+run.id,run.created,owner);
    }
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
    return sources().flatMap(r=>(r.experiments || []).filter(run=>runDevice(r,run)===selected())
      .map(run=>({...run,conversationId:r.id}))).sort((a,b)=>b.created-a.created || a.id.localeCompare(b.id));
  }
  function ownsRun(id,record=activeConversation) {
    // The result menu also includes records just merged by a background sync.
    // Look up those runs in the same record that supplied their workspace tags.
    const run=record?.experiments?.find(item=>item.id===id);
    if (record && record===activeConversation && !Object.hasOwn(catalog(record).jobs || {},id)) {
      const synced=conversationCache.get(record.id);
      if (synced && synced!==record && (!run || Object.hasOwn(catalog(synced).jobs || {},id))) {
        const remote=synced.experiments?.find(item=>item.id===id);
        if (remote) return runDevice(synced,remote)===selected();
      }
    }
    return runDevice(record,run || {id})===selected();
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
  async function comparisonSource(w) {
    if (w.device!==selected()) throw new Error(tr("所选波形已不可用，请重新选择。"));
    if (serverArchiveOnly() && archiveEnabled && state.connected && archiveComparisonBackend===base && archiveKey) {
      return {archiveSource:{conversation_id:w.conversationId,epoch:w.epoch,sha256:w.sha256,
        ...(workspaceArchiveBackend===base ? {source_device:w.device} : {}),
        filename:restoredCsvName(w.filename)}};
    }
    return {file:await loadFile(w.id)};
  }
  async function comparisonRequest(action, waves, body=new FormData(), {signal,timeout=CSV_TIMEOUT_MS}={}) {
    const scope=current().scope;
    let archiveCode="";
    for (const [index,wave] of waves.entries()) {
      if (wave.device!==undefined && wave.device!==selected()) throw new Error(tr("所选波形已不可用，请重新选择。"));
      const suffix=waves.length===1 ? "" : index===0 ? "_a" : "_b";
      if (wave.archiveSource) {
        archiveCode=archiveKey;
        body.append("source"+suffix,JSON.stringify(wave.archiveSource));
      } else {
        if (!wave.file || await csvDigest(wave.file)!==wave.sha256)
          throw new Error(tr("所选波形已不可用，请重新选择。"));
        body.append("file"+suffix,wave.file,wave.filename);
      }
      body.append("mapping"+suffix,JSON.stringify(wave.mapping));
    }
    signal?.throwIfAborted();
    if (current().scope!==scope) throw new Error(tr("所选波形已不可用，请重新选择。"));
    return api("/api/comparisons/"+action,{method:"POST",body,archiveCode,timeout,signal});
  }
  async function loadWave(id) {
    const w=waveById(id), scope=current().scope;
    const local=state.dataset?.sha256===w.sha256 && mapKey(state.mapping)===mapKey(w.mapping) && state.summary;
    let source;
    try {source=await comparisonSource(w);}
    catch(error) {if (!local) throw error;source={file:null};}
    if (current().scope!==scope) throw new Error(tr("所选波形已不可用，请重新选择。"));
    const wave={...w,...source};
    const summary=local || await comparisonRequest("waveform",[wave]);
    if (current().scope!==scope) throw new Error(tr("所选波形已不可用，请重新选择。"));
    return {...wave,summary,chart:summary.chart};
  }
  function closeList() {
    $("device-workspace-list").hidden=true;
    $("device-workspace-toggle").setAttribute("aria-expanded","false");
    input().setAttribute("aria-expanded","false");
  }
  function workspaceList() {
    const records=sources();
    const synced=activeConversation && conversationCache.get(activeConversation.id);
    if (synced && synced!==activeConversation && !savedValue(conversationPrefix+"deleted:"+synced.id)) records.push(synced);
    const marks=visibility(records.map(catalog));
    const names=["", ...new Set(records.flatMap(r=>[...(catalog(r).names || []),r.fields?.["device-workspace-value"],r.attachment?.device,
      ...(catalog(r).waves || []).map(w=>w.device),...Object.values(catalog(r).jobs || {})]).filter(Boolean))];
    const visible=names.filter(name=>!marks.get(name)?.closed);
    return {marks,names:visible.length ? visible : [""]};
  }
  function availableWorkspace(name) {
    const {names}=workspaceList();
    return names.includes(name) ? name : names[0];
  }
  function setClosed(name,closed,marks) {
    const updated=Math.max(Date.now(),(marks.get(name)?.updated || 0)+1);
    change({visibility:{[name]:{updated,closed}}});
  }
  function removeWorkspace(name) {
    if (!activeConversation || historyLocked()) return;
    const {names,marks}=workspaceList();
    if (!names.includes(name) || (!name && names.length===1)) return;
    const hint=name ? tr("重新输入原名并按 Enter 可恢复。") : tr("清空名称并按 Enter 可恢复默认工作区。");
    if (!window.confirm(tr("从列表删除工作区")+" “"+label(name)+"”?\n"+tr("保留历史 CSV、辨识结果和基准。")+hint)) return;
    if (!persistConversation()) return;
    setClosed(name,true,marks);
    if (names.length===1) setClosed("",false,marks);
    closeList();
    if (name===selected()) activate(names.find(other=>other!==name) || "");
    else persistConversation();
    $("device-workspace-toggle").focus();
  }
  function refreshOptions() {
    const menu=$("device-workspace-list"), {names}=workspaceList();
    const existing=new Map(Array.from(menu.children,row=>[row.firstElementChild.value,row]));
    for (const [name,row] of existing) if (!names.includes(name)) row.remove();
    for (const name of names) {
      let row=existing.get(name);
      if (!row) {
        row=document.createElement("div");
        row.className="device-workspace-row";
        const option=document.createElement("button"), remove=document.createElement("button");
        option.type=remove.type="button";option.value=name;
        option.setAttribute("role","option");option.onclick=()=>switchTo(name);
        remove.className="device-workspace-remove";remove.textContent="×";
        remove.onclick=()=>removeWorkspace(name);
        row.append(option,remove);
      }
      const [option,remove]=row.children;
      option.textContent=label(name);option.setAttribute("aria-selected",String(name===selected()));
      remove.disabled=!name && names.length===1;
      remove.title=remove.disabled ? tr("至少保留一个工作区") : tr("删除工作区")+" “"+label(name)+"”";
      remove.setAttribute("aria-label",remove.title);
      if (!row.parentNode) menu.insertBefore(row,name ? null : menu.firstChild);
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
    const {marks}=workspaceList();
    if (marks.get(name)?.closed) setClosed(name,false,marks);
    activate(name);
  }
  function commitSelection() {
    const name=input().value.trim().normalize("NFC");
    if (name!==selected()) switchTo(name);
    return name===selected();
  }
  function activate(name) {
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
      const outcome=await importData(null,{...wave,prefix:conversationPrefix,scope:current().scope},wave.mapping,source);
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
      if (event.key==="ArrowDown") {event.preventDefault();openList();menu.querySelector('[role="option"]')?.focus();}
      if (event.key==="Escape") {field.value=selected();closeList();field.blur();}
    });
    field.addEventListener("blur",event=>{
      if(!group.contains(event.relatedTarget) && field.value!==selected()) void switchTo(field.value);
    });
    group.addEventListener("focusout",event=>{if(!group.contains(event.relatedTarget))closeList();});
    menu.addEventListener("keydown",event=>{
      const selector=event.target.matches(".device-workspace-remove") ? ".device-workspace-remove" : '[role="option"]';
      const options=Array.from(menu.querySelectorAll(selector)), index=options.indexOf(document.activeElement);
      if (event.key==="Escape") {closeList();toggle.focus();}
      if (event.key==="ArrowUp"||event.key==="ArrowDown") {
        event.preventDefault();options[(index+(event.key==="ArrowUp"?-1:1)+options.length)%options.length]?.focus();
      }
    });
  }
  return {bind,refresh,current,commitSelection,availableWorkspace,listWaves,listRuns,loadWave,loadFile,comparisonSource,comparisonRequest,
    mergeCatalog,rememberWave,jobStarted,ownsRun,mapKey};
})();
