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
        const inventory=await archiveRequest("/csv-inventory");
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
        closeCsvLibrary();void importData(null,signal=>historicalCsvFile(entry,signal));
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
  const sources=[entry,...(entry.alternatives || [])];
  const deletedMessage="此 CSV 所属会话已删除或数据已清除，请重新选择。";
  const missingMessage="暂时无法从浏览器或后端恢复 CSV。请检查连接并重试同步；若两端均无有效副本，请重新上传原文件。";
  const deadline=performance.now()+CSV_TIMEOUT_MS;
  const available = source=> {
    signal?.throwIfAborted();
    if (source.prefix!==conversationPrefix || (source.scope && source.scope!==BuckDevices.current().scope))
      throw new Error("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。");
    const record=readConversation(source.conversationId);
    const epoch=record?.file_epoch || 0;
    return (record && epoch===source.epoch || source.fromInventory && epoch<=source.epoch)
      && !savedValue(source.prefix+"deleted:"+source.conversationId);
  };
  const asFile=blob=>new File([blob],entry.filename,{type:"text/csv"});
  const remoteSources=[], online=archiveEnabled && state.connected;
  let lastError=null;
  for (const source of sources) {
    if (!available(source)) continue;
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
        if (generation?.deleted || generation?.epoch>source.epoch) continue;
      }
      if (available(source)) return asFile(blob);
      continue;
    }
    remoteSources.push(source);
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
      else if (error.status!==410) lastError=error;
      continue;
    }
    if (available(source)) return asFile(blob);
  }
  throw lastError || new Error(deletedMessage);
}
// This is an inline disclosure, not a dismiss-on-outside-click popup.
document.addEventListener("keydown",event=>{
  if(event.key==="Escape" && !$("csv-library-menu").hidden && event.target.closest(".csv-library")){
    event.preventDefault();closeCsvLibrary();$("toggle-csv-library").focus();
  }
});
