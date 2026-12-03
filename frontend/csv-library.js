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
async function historicalCsvEntries({includeRemote=true}={}) {
    const prefix=conversationPrefix, {scope,id:device}=BuckDevices.current();
    renderHistory();
    const records = new Map(conversationCache);
    const remote = new Map();
    let incomplete = false;
    if (includeRemote && archiveEnabled && state.connected) {
      try {
        const inventory=await archiveRequest("/csv-inventory");
        for (const row of inventory.conversations) remote.set(row.id,row);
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
      for (const file of currentServer?.files || []) add(file);
      for (const upload of waves) add(upload);
      try {
        for (const file of await BuckAttachments.list(prefix+record.id)) if ((file.epoch || 0)===epoch) add(file);
      } catch { incomplete = true; }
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
        fromInventory:Boolean(currentServer), sha256:file.sha256, filename:deviceUploads.get(file.sha256)?.filename || file.filename,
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
  const generation = ++csvLibraryGeneration, prefix = conversationPrefix;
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
  finally { state.busy=false;controls(); }
}
async function historicalCsvFile(entry,signal) {
  let error;
  for (const source of [entry,...(entry.alternatives || [])]) {
    signal?.throwIfAborted();
    if (entry.scope && entry.scope!==BuckDevices.current().scope)
      throw new Error("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。");
    try {return new File([await historicalCsvBlob(source,signal)],entry.filename,{type:"text/csv"});}
    catch (failure) {error=failure;}
  }
  signal?.throwIfAborted();
  throw error;
}
async function historicalCsvBlob(entry,signal) {
  const stillAvailable = ()=> {
    signal?.throwIfAborted();
    if (entry.scope && entry.scope!==BuckDevices.current().scope)
      throw new Error("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。");
    const record=readConversation(entry.conversationId);
    const epoch=record?.file_epoch || 0;
    return entry.prefix===conversationPrefix
      && (record && epoch===entry.epoch || entry.fromInventory && epoch<=entry.epoch)
      && !savedValue(entry.prefix+"deleted:"+entry.conversationId);
  };
  if (!stillAvailable()) throw new Error("此 CSV 所属会话已删除或数据已清除，请重新选择。");
  let blob=null;
  try { blob=(await BuckAttachments.load(entry.prefix+entry.conversationId,entry.sha256,entry.epoch))?.blob; } catch {}
  if (blob && await csvDigest(blob)!==entry.sha256) blob=null;
  if (archiveEnabled && state.connected) {
    try {
      const remote=await archiveRequest(`/conversations/${entry.conversationId}?verify=false`,{signal});
      if (remote.deleted || (remote.record.file_epoch || 0)>entry.epoch) throw new Error("deleted");
    } catch(error) {
      if(error.message==="deleted") throw new Error("此 CSV 所属会话已删除或数据已清除，请重新选择。");
      // A failed metadata check must not prevent use of a valid browser copy.
    }
  }
  if (!blob && archiveEnabled && state.connected) {
    try {
      blob=await archiveRequest(`/conversations/${entry.conversationId}/files/${entry.sha256}`,{asBlob:true,timeout:CSV_TIMEOUT_MS,signal});
      if(await csvDigest(blob)!==entry.sha256)blob=null;
    } catch (error) {
      if (error.status !== 404) throw error;
      blob=null;
    }
  }
  if (!stillAvailable()) throw new Error("此 CSV 所属会话已删除或数据已清除，请重新选择。");
  if (!blob) throw new Error("暂时无法从浏览器或后端恢复 CSV。请检查连接并重试同步；若两端均无有效副本，请重新上传原文件。");
  return blob;
}
// This is an inline disclosure, not a dismiss-on-outside-click popup.
document.addEventListener("keydown",event=>{
  if(event.key==="Escape" && !$("csv-library-menu").hidden && event.target.closest(".csv-library")){
    event.preventDefault();closeCsvLibrary();$("toggle-csv-library").focus();
  }
});
