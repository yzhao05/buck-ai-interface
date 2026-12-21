/* Reuse retained CSVs from this private history without switching conversations. */
"use strict";
let csvLibraryGeneration = 0;
function closeCsvLibrary() {
  csvLibraryGeneration++;
  $("csv-library-menu").hidden = true;
  $("csv-library-list").replaceChildren();
  $("toggle-csv-library").setAttribute("aria-expanded", "false");
  $("toggle-csv-library").disabled=historyLocked() || !activeConversation;
}
function currentCsvBlob(id, epoch, sha) {
  if (activeConversation?.id===id && (activeConversation.file_epoch || 0)===epoch &&
      !state.deviceWaveSource && state.dataset?.sha256===sha) return state.csvFile;
  return null;
}
async function historicalCsvEntries({includeRemote=true}={}) {
    const prefix=conversationPrefix, {scope,id:device}=BuckDevices.current();
    renderHistory();
    const records = new Map(conversationCache);
    const remote = new Map();
    let incomplete = false, remoteListed = false;
    if (includeRemote && archiveEnabled && state.connected) {
      try {
        const inventory=await archiveRequest("/csv-inventory"+(workspaceArchiveBackend===base ? "?device="+encodeURIComponent(device) : ""));
        for (const row of inventory.conversations) remote.set(row.id,row);
        remoteListed=true;
      } catch { incomplete=true; }
    }
    const ids = new Set([...records.keys(), ...remote.keys()]);
    const groups = await Promise.all([...ids].map(async id=>{
      const local=records.get(id), server=remote.get(id);
      if (server?.deleted || savedValue(prefix+"deleted:"+id)) return [];
      const epoch=Math.max(local?.file_epoch || 0, server?.file_epoch || 0);
      const record=(local && (local.file_epoch || 0)===epoch) ? {...local} : {id,file_epoch:epoch};
      const currentServer=server?.file_epoch===epoch ? server : null;
      const waves=[...(record.device_catalog?.waves || []).filter(w=>w.epoch===epoch), ...(currentServer?.uploads || [])];
      const ownership=new Set(), deviceUploads=new Map();
      for (const upload of waves) {
        ownership.add(upload.sha256);
        const previous=deviceUploads.get(upload.sha256);
        if (upload.device===device && (!previous || upload.created>previous.created)) deviceUploads.set(upload.sha256,upload);
      }
      const files = new Map();
      const add = file=>{
        if (/^[a-f0-9]{64}$/.test(file?.sha256) && typeof file.filename === "string") files.set(file.sha256, file);
      };
      const remoteCopies=new Set((currentServer?.files || []).map(file=>file.sha256));
      const localCopies=new Set();
      let localListed=true;
      for (const file of currentServer?.files || []) add(file);
      for (const upload of waves) add(upload);
      try {
        for (const file of await BuckAttachments.list(prefix+record.id)) if ((file.epoch || 0)===epoch) {
          add(file); localCopies.add(file.sha256);
        }
      } catch { localListed=false; incomplete=true; }
      const attached = record.attachment;
      if (attached?.dataset && (attached.csvEpoch || 0)===epoch) {
        ownership.add(attached.dataset.sha256);
        if (!attached.deviceSource) {
          add(attached.dataset);
          if ((attached.device || "")===device && !deviceUploads.has(attached.dataset.sha256))
            deviceUploads.set(attached.dataset.sha256,attached.dataset);
        }
      }
      return [...files.values()].filter(file=>deviceUploads.has(file.sha256) || (!device && !ownership.has(file.sha256))).map(file=>({conversationId:record.id, epoch, prefix, scope,
        fromInventory:Boolean(currentServer),
        localCopy:currentCsvBlob(id,epoch,file.sha256) ? true : (localListed ? localCopies.has(file.sha256) : undefined),
        remoteCopy:remoteListed ? remoteCopies.has(file.sha256) : undefined,
        sha256:file.sha256, filename:deviceUploads.get(file.sha256)?.filename || file.filename,
        updated:Math.max(record.updated || 0, currentServer?.updated || 0)}));
    }));
    if(scope!==BuckDevices.current().scope)throw new Error("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。");
    const unique=new Map();
    for (const source of groups.flat().sort((a,b)=>b.updated-a.updated || a.conversationId.localeCompare(b.conversationId))) {
      const entry=unique.get(source.sha256);
      if (entry) entry.alternatives.push(source);
      else unique.set(source.sha256,{...source,alternatives:[]});
    }
    return {entries:[...unique.values()], incomplete};
}
async function toggleCsvLibrary() {
  if (!$("csv-library-menu").hidden) { closeCsvLibrary(); return; }
  if (historyLocked() || !activeConversation) return;
  const generation = ++csvLibraryGeneration, prefix = conversationPrefix, batch=taskBatch;
  $("csv-library-menu").hidden = false;
  $("toggle-csv-library").setAttribute("aria-expanded", "true");
  $("csv-library-list").replaceChildren();
  ui($("csv-library-status"), "正在读取历史 CSV…");
  state.busy = true; controls();
  try {
    const {entries,incomplete}=await historicalCsvEntries();
    if (generation!==csvLibraryGeneration || prefix!==conversationPrefix) return;
    for (const entry of entries) {
      const button = document.createElement("button"); button.type="button";button.className="csv-library-item";
      button.dataset.sha256=entry.sha256;button.dataset.conversationId=entry.conversationId;
      const name = document.createElement("strong");name.textContent=entry.filename;
      const detail = document.createElement("small");
      detail.textContent=new Date(entry.updated).toLocaleString(window.BuckI18n.language==="en" ? "en-GB" : "zh-CN")+" · "+entry.conversationId.slice(0,8)+" · SHA-256 "+entry.sha256.slice(0,8);
      if ([entry,...entry.alternatives].every(s=>s.localCopy===false && s.remoteCopy===false))
        detail.textContent+=" · "+tr("仅有上传记录，尚未找到文件副本");
      button.append(name,detail);
      button.onclick=()=>{
        if(historyLocked() || generation!==csvLibraryGeneration || entry.scope!==BuckDevices.current().scope)return;
        closeCsvLibrary();void importData(null,entry);
      };
      $("csv-library-list").append(button);
    }
    ui($("csv-library-status"), incomplete
      ? "部分历史文件暂时无法查询，已显示可找到的 CSV；请检查连接后重试。"
      : entries.length ? "当前设备中，内容相同的 CSV 只显示一次。" : "暂无历史 CSV，上传后会自动加入此列表。");
  } catch { if (generation===csvLibraryGeneration) ui($("csv-library-status"), "历史 CSV 列表读取失败，请稍后重试。"); }
  finally { if(batch===taskBatch){state.busy=false;controls();} }
}
async function historicalCsvFile(entry,signal) {
  return (await resolveHistoricalCsv(entry,signal)).file;
}
function canImportArchiveDataset() {
  return serverArchiveOnly() && archiveEnabled && state.connected && archiveDatasetBackend===base && !!archiveKey;
}
function supportsArchiveWrites() {
  return archiveEnabled && state.connected && archiveUploadBackend===base && !!archiveKey;
}
function canArchiveUpload() {
  return serverArchiveOnly() && supportsArchiveWrites();
}
function canCommitCsv() {
  return canImportArchiveDataset() && canArchiveUpload() && archiveCommitBackend===base;
}
function csvImportEpoch(entry) {
  // The inventory can see a clear and re-upload in this chat before the
  // background metadata sync. Never adopt a different chat's generation.
  const id=activeConversation.id;
  const current=entry && [entry,...(entry.alternatives || [])].find(s=>s.conversationId===id && s.fromInventory);
  return Math.max(activeConversation.file_epoch || 0,readConversation(id)?.file_epoch || 0,current?.epoch || 0);
}
function verifyArchivedWave(dataset,wave,epoch,device) {
  if (!wave || wave.sha256!==dataset.sha256 || wave.epoch!==epoch || wave.device!==device)
    throw new Error("服务器尚未确认 CSV 校验值。");
}
async function retainCsv(dataset,epoch,signal) {
  const {id:device,scope}=BuckDevices.current();
  const fingerprint=configurationFingerprint();
  const wave=await api(`/api/datasets/${dataset.dataset_id}/archive`,
    {method:"POST",body:{epoch,device},archiveCode:archiveKey,signal,timeout:CSV_TIMEOUT_MS});
  verifyArchivedWave(dataset,wave,epoch,device);
  signal.throwIfAborted();
  if (scope!==BuckDevices.current().scope || configurationFingerprint()!==fingerprint ||
      (readConversation(activeConversation.id)?.file_epoch || 0)>epoch)
    throw new Error("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。");
  dataset.archived_wave=wave;
}
async function retainRemappedCsv(signal) {
  if (canCommitCsv()) {
    await retainCsv(state.dataset,activeConversation.file_epoch || 0,signal);
    state.deviceWaveSource=null;
    BuckDevices.rememberWave(null,state.dataset.archived_wave);
  } else {
    state.deviceWaveSource=null;
    await archiveCurrentCsv(state.csvFile,signal);
  }
}
function restoredCsvName(name) {
  const chars=Array.from(name);
  return chars.length===150 && !/\.csv$/i.test(name) ? chars.slice(0,146).join("")+".csv" : name;
}
// File consumers still need the bytes. Waveform imports can ask the server to
// materialize a dataset directly, preserving the local/offline backup path.
async function resolveHistoricalCsv(entry,signal,options=null) {
  const sources=[entry,...(entry.alternatives || [])];
  const deletedMessage="此 CSV 所属会话已删除或数据已清除，请重新选择。";
  const missingMessage="暂时无法从浏览器或后端恢复 CSV。请检查连接并重试同步；若两端均无有效副本，请重新上传原文件。";
  const removed=new Set();
  const deadline=performance.now()+CSV_TIMEOUT_MS;
  const available = source=> {
    signal?.throwIfAborted();
    if (source.prefix!==conversationPrefix || (source.scope && source.scope!==BuckDevices.current().scope))
      throw new Error("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。");
    const record=readConversation(source.conversationId);
    const epoch=record?.file_epoch || 0;
    if (epoch>source.epoch || savedValue(source.prefix+"deleted:"+source.conversationId)) {
      removed.add(source);
      return false;
    }
    return record && epoch===source.epoch || source.fromInventory && epoch<=source.epoch;
  };
  const name=restoredCsvName(entry.filename);
  const asFile=blob=>new File([blob],name,{type:"text/csv"});
  const online=archiveEnabled && state.connected, direct=options && canImportArchiveDataset()
    && (!options.reference || canArchiveUpload());
  const remoteSources=[];
  const priority=s=>Number(Boolean(s.remoteCopy))*2+Number(s.conversationId===activeConversation.id);
  if (direct) sources.sort((a,b)=>priority(b)-priority(a));
  let lastError=null;
  for (const [index,source] of sources.entries()) {
    if (!available(source)) continue;
    if (direct) {
      const body={conversation_id:source.conversationId,epoch:source.epoch,sha256:source.sha256,filename:name};
      if (workspaceArchiveBackend===base) body.source_device=BuckDevices.current().id;
      if (!options.reference && options.copyEpoch!=null && source.conversationId!==activeConversation.id) {
        body.copy_epoch=options.copyEpoch;
        if (canArchiveUpload()) body.device=BuckDevices.current().id;
      }
      const query=options.reference ? "?reference=true" : options.keep ? "?keep_dataset_id="+encodeURIComponent(options.keep) : "";
      const timeout=Math.ceil((deadline-performance.now())/(sources.length-index));
      if (timeout<=0) throw new Error("导入已达到 2 分钟上限。");
      try {
        const dataset=await api("/api/datasets/from-archive"+query,{method:"POST",archiveCode:archiveKey,body,timeout,signal});
        if (dataset.sha256!==entry.sha256) throw new Error("后端 CSV 校验失败，同步未完成。");
        // Only backends advertising atomic uploads accept the device field
        // and must acknowledge the copy before we replace the active waveform.
        if (body.device!==undefined) verifyArchivedWave(dataset,dataset.archived_wave,body.copy_epoch,body.device);
        if (available(source)) return {dataset,sourceId:source.conversationId};
        continue;
      } catch (error) {
        if (error.status===410) removed.add(source);
        if (!available(source) || error.status===410) continue;
        const corrupt=error.status===409 && error.detail==="Archived CSV checksum failed";
        if (error.status!==404 && !corrupt) throw error;
        // The new file may still be staged locally while the archive catches up.
        lastError=corrupt ? error : lastError || new Error(missingMessage);
      }
    }
    // Check every known browser copy before spending the import deadline downloading bytes.
    let blob=currentCsvBlob(source.conversationId,source.epoch,source.sha256);
    try { if (blob && await csvDigest(blob)!==source.sha256) blob=null; }
    catch { blob=null; }
    if (!blob) {
      try {
        blob=(await BuckAttachments.load(source.prefix+source.conversationId,source.sha256,source.epoch))?.blob;
        if (blob && await csvDigest(blob)!==source.sha256) blob=null;
      } catch { blob=null; }
    }
    if (!available(source)) continue;
    if (blob) {
      if (online) {
        let generation;
        try {generation=await archiveRequest(`/conversations/${source.conversationId}/file-generation`,{signal,timeout:4000});}
        catch {signal?.throwIfAborted();} // A verified browser copy is usable offline.
        if (generation?.deleted || generation?.epoch>source.epoch) {removed.add(source);continue;}
      }
      if (available(source)) return {file:asFile(blob),backupSource:source};
      continue;
    }
    if (!direct) remoteSources.push(source);
  }
  remoteSources.sort((a,b)=>Number(Boolean(b.remoteCopy))-Number(Boolean(a.remoteCopy)));
  for (const [index,source] of remoteSources.entries()) {
    if (!available(source)) continue;
    if (!online) {lastError=new Error(missingMessage);break;}
    const remaining=deadline-performance.now();
    if (remaining<=0) throw new Error("导入已达到 2 分钟上限。");
    const timeout=Math.ceil(remaining/(remoteSources.length-index));
    let blob;
    try {
      blob=await archiveRequest(`/conversations/${source.conversationId}/files/${source.sha256}?epoch=${source.epoch}`,{asBlob:true,timeout,signal});
      if (await csvDigest(blob)!==source.sha256) throw new Error("后端 CSV 校验失败，同步未完成。");
    } catch (error) {
      if (!available(source)) continue;
      if (error.status===404) lastError??=new Error(missingMessage);
      else if (error.status===410) removed.add(source);
      else lastError=error;
      continue;
    }
    if (available(source)) return {file:asFile(blob)};
  }
  if (removed.size===sources.length) throw Object.assign(new Error(deletedMessage),{status:410});
  throw lastError || new Error(missingMessage);
}
// This is an inline disclosure, not a dismiss-on-outside-click popup.
document.addEventListener("keydown",event=>{
  if(event.key==="Escape" && !$("csv-library-menu").hidden && event.target.closest(".csv-library")){
    event.preventDefault();closeCsvLibrary();$("toggle-csv-library").focus();
  }
});
