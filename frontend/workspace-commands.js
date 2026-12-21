/* Commands operate on registered application controls, never provider-supplied selectors or code. */
"use strict";
window.BuckWorkspaceCommands = (() => {
  const native = new Set(("csv-file dropzone fault-file fault-choose chat-pdf-file chat-image-file manual-file circuit-file upload-circuit circuit-upload-edit choose-diagnostic-reference diagnostic-reference-file copy-sync-code source-link confirm-report-files").split(" "));
  const privateFields = new Set(("api-url access-token sync-code plecs-executable plecs-model-directory forget-access-token bridge-pair settings-form compare-use-agent fault-use-agent").split(" "));
  const confirmed = new Set(("compare-healthy-reference controller-confirmed diagnostic-reference-confirm plecs-binding-confirmed plecs-binding-same clear-data delete-chat").split(" "));
  const dedicated = new Set(("identify plan-continue send-chat chat-input agent-steer agent-cancel stop-current-tasks").split(" "));
  const fileButtons = {"csv-file":"dropzone","fault-file":"fault-choose","circuit-file":"upload-circuit","diagnostic-reference-file":"choose-diagnostic-reference",
    "chat-pdf-file":"chat-attachment-choice","chat-image-file":"chat-attachment-choice","manual-file":"chat-attachment-choice"};
  function catalog(id) {
    const waves=BuckDevices.listWaves().slice(0,300).map(w=>({kind:"wave",id:w.id,name:w.filename.slice(0,512)}));
    const runs=mergeExperiments(BuckDevices.listRuns()).reverse().slice(0,300).map(r=>({kind:"run",id:r.id,
      name:(r.dataset?.filename || r.result.filename || "").slice(0,512),method:r.result.options?.method || r.result.method || "",
      seven_pann:BuckComparisonView.sevenPann(r)}));
    const controls={};
    for (const el of document.querySelectorAll("button[id],select[id],input[id],textarea[id],details[id],a[id],form[id]")) {
      if (el.closest("#chat-messages,#agent-preview") || el.type==="hidden") continue;
      // Expose choice IDs, never typed text, secrets, connection details or filesystem paths.
      controls[el.id]=el instanceof HTMLSelectElement && !el.closest("#settings-dialog")
        ? [...el.options].filter(o=>!o.disabled).slice(0,100).map(o=>o.value.slice(0,128)) : [];
    }
    return {request_id:id,device:BuckDevices.current().id,records:[...waves,...runs],controls};
  }
  async function reveal(element) {
    if (element.closest("#settings-dialog") && !$("settings-dialog").open) $("open-settings").click();
    if (element.closest("#circuit-dialog") && !$("circuit-dialog").open) $("edit-circuit").click();
    if (element.closest("#analysis-panel")) {
      showWaveform();
      if (element.closest("#fault-panel,.fault-only")) BuckComparisonView.openView("fault");
      else if (element.closest(".maintenance-only")) BuckComparisonView.openView("maintenance");
      else if (element.closest("#comparison-panel") && $("comparison-mode").value!=="compare") {
        $("comparison-mode").value="compare"; $("comparison-mode").dispatchEvent(new Event("change"));
      }
      if (element.closest(".metrics-grid,.waveform-card,.results-card") && !element.closest("#comparison-panel") && $("comparison-mode").value!=="single") {
        $("comparison-mode").value="single"; $("comparison-mode").dispatchEvent(new Event("change"));
      }
      if (element.closest("#baseline-form")) await BuckDeviceBaseline.load();
    }
    if (element.closest("#sidebar-panel")) setPaneCollapsed("left",false);
    if (element.closest("#identification-form") && !state.identificationOpen) setIdentificationOpen(true);
    for (const [id,toggle] of [["experiment-content","toggle-experiment"],["import-content","toggle-import"],["history-content","toggle-history"]]) {
      if (element.closest("#"+id) && $(id).hidden) $(toggle).click();
    }
    for(let p=element.parentElement;p;p=p.parentElement) if(p instanceof HTMLDetailsElement) p.open=true;
    if (element.id==="csv-library-list" && $("csv-library-menu").hidden) await toggleCsvLibrary();
    if (element.id==="result-library-list" && $("result-library-menu").hidden) await toggleResultLibrary();
    if (element.id==="device-workspace-list" && element.hidden) $("device-workspace-toggle").click();
  }
  function feedback(el) {
    el.scrollIntoView({block:"center"}); el.focus({preventScroll:true});
    return tr("请在页面上完成此操作。")+" ("+(el.getAttribute("aria-label") || el.id)+")";
  }
  async function operate(step,ctx) {
    const {op,target,value}=step;
    if (op==="zoom") {
      const times=state.chart?.time_s, {start_s:start,end_s:end}=step;
      if (!times?.length || !(start>=times[0] && end<=times[times.length-1] && end>start))
        throw Error(tr("请选择当前波形范围内的起止时间。"));
      showWaveform();
      $("comparison-mode").value="single";
      $("comparison-mode").dispatchEvent(new Event("change"));
      state.zoom=[start,end];
      drawCharts();
      return {text:tr("波形观测")+" · "+start+" – "+end+" s"};
    }
    const el=$(target);
    if (!el || el.closest("#chat-messages, #agent-preview")) throw Error(tr("当前页面没有这个控件。")+" "+target);
    const scope=BuckDevices.current().scope;
    await reveal(el);
    if (scope!==BuckDevices.current().scope) throw Error(tr("对比选择已变化。"));
    if (el.closest("#fault-panel")?.hidden) throw Error(tr("请先导入待测 CSV。"));
    if (el.closest("#fault-map")?.hidden) throw Error(tr("请先选择健康参考 CSV。"));
    if ((native.has(target) || el.type==="file" || ["settings-form","forget-access-token","bridge-pair"].includes(target)) && op==="activate") {
      if (el.matches(":disabled")) throw Error(tr("当前选择尚不满足此操作的条件。"));
      if (el instanceof HTMLAnchorElement && !el.getClientRects().length) throw Error(tr("当前选择尚不满足此操作的条件。"));
      if (el instanceof HTMLFormElement) {
        ctx.resume=()=>el.requestSubmit();
        return {stop:true,text:tr("请点击回复下方的按钮继续。")};
      }
      ctx.resume=()=>el.click();
      return {stop:true,text:tr("请点击回复下方的按钮继续。")};
    }
    if (privateFields.has(target) || el.type==="password" || el.type==="file")
      return {stop:true,text:feedback($(fileButtons[target]) || el)};
    if (confirmed.has(target) && op!=="focus") {
      if (target==="clear-data" || target==="delete-chat") {
        if (op!=="activate") throw Error(tr("此控件不支持该操作。"));
        if (target==="clear-data" && !window.confirm(tr("清除当前数据")+"？")) return {stop:true,text:tr("操作未完成。")};
      } else if (op==="set" && ["true","yes"].includes(value)) {
        const label=el.closest("label")?.innerText || target;
        if (!window.confirm(label)) return {stop:true,text:tr("操作未完成。")};
      } else if (op!=="set") return {stop:true,text:feedback(el)};
    }
    if (op==="focus") return {text:feedback(el)};
    if (dedicated.has(target)) throw Error(tr("请使用该功能的专用命令或页面按钮。")+" "+target);
    if (el.matches(":disabled")) throw Error(tr("当前选择尚不满足此操作的条件。")+" "+target);
    if (op==="expand" || op==="collapse") {
      const open=op==="expand";
      if (el instanceof HTMLDetailsElement) el.open=open;
      else if (el.hasAttribute("aria-expanded")) {if ((el.getAttribute("aria-expanded")==="true")!==open) el.click();}
      else throw Error(tr("此控件不支持该操作。")+" "+target);
    } else if (op==="choose") {
      if (!["history-list","experiment-runs","device-workspace-list","csv-library-list","result-library-list","analysis-history"].includes(target))
        throw Error(tr("此控件不支持该操作。")+" "+target);
      const selector=target==="device-workspace-list" ? '[role="option"]' : 'button:not(:disabled),[role="option"]';
      const items=[...el.querySelectorAll(selector)].filter(node=>node.innerText.trim()===value || node.innerText.split("\n")[0].trim()===value || node.title===value);
      if (items.length!==1) throw Error(tr("请指定唯一的记录名称。"));
      items[0].click();
    } else if (op==="set") {
      if (el.type==="checkbox") {
        if (!["true","false"].includes(value)) throw Error(tr("请检查输入值。"));
        if (el.checked!==(value==="true")) el.click();
      } else if (el instanceof HTMLSelectElement) {
        const option=[...el.options].find(o=>!o.disabled && (o.value===value || o.text===value));
        if (!option) throw Error(tr("请检查输入值。")+" "+target);
        if (target==="chat-attachment-choice" && option.value!=="circuit") {
          ctx.resume=()=>{el.value=option.value;el.dispatchEvent(new Event("change",{bubbles:true}));};
          return {stop:true,text:tr("请点击回复下方的按钮继续。")};
        }
        el.value=option.value; el.dispatchEvent(new Event("change",{bubbles:true}));
      } else if (el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement) {
        const probe=el.cloneNode(); probe.value=value;
        if (el.readOnly || probe.value!==value || !probe.checkValidity()) throw Error(tr("请检查输入值。")+" "+target);
        el.value=value; el.dispatchEvent(new Event("input",{bubbles:true})); el.dispatchEvent(new Event("change",{bubbles:true}));
        if (target==="device-workspace-input") {
          el.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true}));
          if(BuckDevices.current().id!==value.trim().normalize("NFC")) throw Error(tr("请检查输入值。"));
        }
      } else throw Error(tr("此控件不支持该操作。")+" "+target);
    } else if (op==="activate") {
      if (el instanceof HTMLDetailsElement) el.open=true;
      else if (el.matches("button,a,input[type=checkbox]")) {
        if (!el.getClientRects().length) throw Error(tr("当前选择尚不满足此操作的条件。")+" "+target);
        el.click();
        if (target==="baseline-save") {
          await BuckDeviceBaseline.ready();
          return {text:$("baseline-status").textContent,stop:!$("baseline-save").disabled || !$("baseline-reload").hidden || !$("baseline-form").checkValidity()};
        }
      } else return {text:feedback(el),stop:true};
    }
    return {text:tr("已操作")+" · "+target};
  }
  async function apply(action,ctx) {
    if (action.id!==ctx.request_id || ctx.scope!==BuckDevices.current().scope ||
        ctx.comparison!==selection() || !Array.isArray(action.steps) || !action.steps.length || action.steps.length>20)
      throw Error(tr("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。"));
    const key="buck-ui-action:"+sessionId+":"+action.id;
    if(sessionStorage.getItem(key)) return tr("此操作已处理，未重复应用或启动。");
    sessionStorage.setItem(key,"processed");
    const messages=[];
    let scope=ctx.scope;
    for(const step of action.steps) {
      try {
        if (scope!==BuckDevices.current().scope) throw Error(tr("对比选择已变化。"));
        const result=step.op==="compare" ? {text:await BuckComparisonView.compareFromChat(step)} : await operate(step,ctx);
        messages.push(result.text);
        if(result.stop) break;
        if (step.target==="device-workspace-input") scope=BuckDevices.current().scope;
      } catch(error) {
        messages.push(tr("操作未完成。")+" "+error.message);break;
      }
    }
    return messages.join("\n");
  }
  function continuation(article,ctx) {
    if (!ctx.resume) return;
    const scope=BuckDevices.current().scope, confirmedSelection=selection(), button=document.createElement("button");
    button.type="button"; button.className="button secondary small";
    ui(button,"继续页面操作");
    button.onclick=()=>{
      button.disabled=true;
      if (scope===BuckDevices.current().scope && confirmedSelection===selection() && !historyLocked() && ctx.conversation===activeConversation?.id) ctx.resume();
      else notice(tr("对比选择已变化。"));
    };
    (document.querySelector("dialog[open]") || article).append(button);
    button.closest("dialog")?.addEventListener("close",()=>button.remove(),{once:true});
  }
  function selection() {
    return JSON.stringify(["comparison-mode","compare-method","compare-reference-source","compare-wave-a","compare-wave-b","compare-run-a","compare-run-b","compare-conclusion"]
      .map(id=>$(id).value).concat($("comparison-panel").dataset.view,$("compare-healthy-reference").checked,
        $("compare-use-agent").checked,$("fault-use-agent").checked,state.dataset?.sha256,state.mapping));
  }
  return {catalog,apply,selection,continuation};
})();
