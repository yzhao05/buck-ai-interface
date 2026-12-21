/* Compare two records belonging to the selected device. */
"use strict";
document.addEventListener("DOMContentLoaded", () => {
  const get = id => document.getElementById(id);
  const fields = ["wave-a", "wave-b", "run-a", "run-b"];
  const channels = [
    {id:"current", key:"current_A", label:"电感电流", unit:"A"},
    {id:"voltage", key:"voltage_V", label:"输出电压", unit:"V"},
    {id:"pwm", key:"pwm", label:"实际门极 PWM", unit:"0 / 1"}
  ];
  const input = name => get("compare-" + name);
  const mode = get("comparison-mode");
  const active = () => mode.value === "compare";
  const statusLabels = {estimated:"估计", fixed:"固定", ignored:"忽略", weak:"弱可辨识", unobservable:"不可辨识", unavailable:"无数据", unknown:"状态未知"};
  const panel = get("comparison-panel");
  const isFault = () => panel.dataset.view === "fault";
  const methodNames = {circuit_fit:"开关电路波形拟合", pann:"PANN", weighted_integral:"抗噪加权积分", integral:"积分辨识"};
  let currentScope, catalogKey, loadVersion = 0, actionController = null;
  let ids = {}, waves = [], runs = [], loaded = [], loading = false, loadError = "", actionMessage = "";
  let diagnosis = null, reportLinks = null;
  let runsPickedByUser = false;
  let autoSelectWaves = true;
  let replayRequest;
  let selectionRevision=0;
  const useModel = () => !isFault() && input("reference-source").value === "auto" && Boolean(window.BuckDeviceBaseline?.parameters());

  function manualOptions() {
    const select = input("conclusion"), saved = select.value;
    function option(id,key,name,change) {
      const label=tr(name), item=new Option(label,key);
      // Keep manual_label in the report free of menu IDs and parameter hints.
      item.label=[id,label,change].filter(Boolean).join(" · ");
      return item;
    }
    select.replaceChildren(new Option(tr("尚未判定"), ""),option("H00","healthy","健康状态"));
    for (const [title,items] of isFault() ? BuckScenarios.faults : BuckScenarios.maintenance) {
      const group=document.createElement("optgroup");
      group.label=tr(title);
      for (const item of items) group.append(option(...item));
      select.append(group);
    }
    select.add(new Option(tr("原因待定"), "unresolved"));
    select.value = saved;
  }

  function invalidateActions() {
    actionController?.abort();
    actionController = null;
    actionMessage = "";
    if (reportLinks) {
      for (const url of [reportLinks.pdfUrl, reportLinks.jsonUrl]) URL.revokeObjectURL(url);
      reportLinks = null;
    }
    for (const format of ["pdf", "json"]) input(format).removeAttribute("href");
    input("downloads").hidden = true;
  }

  function resetAssessment() {
    invalidateActions();
    input("conclusion").value = "";
    input("healthy-reference").checked = false;
    input("use-agent").checked = false;
    diagnosis = null;
  }

  const byTime = (a,b) => (b.created || 0) - (a.created || 0) || String(b.id).localeCompare(String(a.id));
  // A recovered archive may reuse an ID with a new file or signal mapping.
  function runHash(run) {
    const recorded=run?.result?.file_sha256, archived=run?.dataset?.sha256;
    return recorded && archived && recorded!==archived ? "" : recorded || archived || "";
  }
  function sourceKey(row) {
    if (!row) return null;
    const r=row.result;
    if (!r) return [row.id,row.sha256,BuckDevices.mapKey(row.mapping),row.epoch,row.filename];
    // Same-time archive conflicts can replace a fit without changing its ID or updated
    // timestamp. Track the compared evidence, excluding charts and training histories.
    const d=r.diagnostics, pann=d?.pann;
    return [row.id,runHash(row),BuckDevices.mapKey(r.mapping),row.dataset?.filename || r.filename,
      r.method,r.options,r.parameters,r.R_estimated,r.metrics,r.quality,r.review_reasons,r.train_end_s,
      d?.parameter_status,d?.weak_parameters,d?.unobservable_parameters,d?.parasitics?.estimated,
      pann?.completed_epochs,pann?.stop_reason,pann?.fault_window?.fit_end_s];
  }
  const inventoryKey = (w,r) => JSON.stringify([w,r].map(rows=>rows.map(item=>[
    sourceKey(item),item.updated,item.created,item.filename || item.dataset?.filename])));
  const waveSelection = () => JSON.stringify(["wave-a","wave-b"].map(name=>sourceKey(waves.find(w=>w.id===ids[name]))));
  // A restored PANN fit can carry new evidence even if the underlying CSV is unchanged.
  const runSelection = () => JSON.stringify(selectedRuns().map(run=>[sourceKey(run),run?.updated]));
  function recordLabel(record, type) {
    const timestamp = record.created ? new Date(record.created).toLocaleString(BuckI18n.language === "en" ? "en-GB" : "zh-CN") : "";
    if (type === "wave") {
      const name = record.filename || record.id;
      const similar = waves.some(other => other.id !== record.id && other.filename === record.filename);
      const mapping = record.mapping || {};
      return [name, timestamp, similar && record.sha256?.slice(0,8),
        similar && [mapping.current, mapping.voltage, mapping.pwm].filter(Boolean).join("/")].filter(Boolean).join(" · ");
    }
    const result = record.result || {}, method = result.options?.method || result.method;
    return [record.dataset?.filename || result.filename, tr(methodNames[method] || method || ""), timestamp, record.id.slice(-8)].filter(Boolean).join(" · ");
  }

  function selectedRuns() {
    return ["a","b"].map(side => runs.find(r => r.id === ids["run-" + side]));
  }

  const pannComparison = () => input("method").value === "pann";
  function matchesMethod(run, filter = input("method").value) {
    const result = run.result || {}, options = result.options || {};
    if (!filter) return true;
    if ((options.method || result.method) !== filter) return false;
    if (filter !== "pann") return true;
    const statuses = result.diagnostics?.parameter_status;
    return options.mode === "FULL_STAGE" && Boolean(result.mapping?.pwm) &&
      (options.pwm_source === "measured" || result.diagnostics?.drive_source === "measured PWM") &&
      BuckCircuit.parts.every(([key,option]) => options[option] == null &&
        (statuses ? statuses[key] === "estimate" : Object.hasOwn(options,option)) &&
        Number.isFinite(result.parameters?.[key]));
  }

  function alignPannWaves() {
    for (const side of ["a","b"]) {
      const run = runs.find(row => row.id === ids["run-"+side]);
      ids["wave-"+side] = waves.find(wave => runUsesWave(run,wave))?.id || "";
    }
    populate("wave",waves);
  }

  function runUsesWave(run, wave) {
    const hash=runHash(run);
    const mapping=run?.result?.mapping;
    return Boolean(wave && hash && hash===wave.sha256 && mapping &&
      BuckDevices.mapKey(mapping)===BuckDevices.mapKey(wave.mapping));
  }

  function alignDefaultRuns() {
    if (runsPickedByUser) return;
    const [a,b]=["wave-a","wave-b"].map(key=>waves.find(w=>w.id===ids[key]));
    if (!a || !b) return;
    const ra=runs.find(run=>runUsesWave(run,a));
    const rb=runs.find(run=>run.id!==ra?.id && runUsesWave(run,b));
    if (ra && rb) {ids["run-a"]=ra.id; ids["run-b"]=rb.id;}
  }

  function populate(type, rows) {
    for (const side of ["a","b"]) {
      const select = input(type + "-" + side);
      select.replaceChildren(new Option(tr(type === "wave" ? "选择波形记录" : "选择辨识记录"), ""));
      for (const row of rows) {
        select.add(new Option(recordLabel(row, type), row.id));
      }
      select.value = ids[type + "-" + side] || "";
      select.title = select.selectedOptions[0]?.textContent || "";
    }
  }

  function choosePair(type, rows) {
    const a = type + "-a", b = type + "-b";
    if (!rows.some(row => row.id === ids[a])) ids[a] = "";
    if (!rows.some(row => row.id === ids[b])) ids[b] = "";
    if (type === "wave" && !autoSelectWaves) { populate(type, rows); return; }
    if (!ids[a] && !ids[b] && rows.length) {
      ids[a] = (rows[1] || rows[0]).id;
      ids[b] = rows.length > 1 ? rows[0].id : "";
    } else if (!ids[b] && ids[a] && rows.length === 2) {
      ids[b] = rows.find(row => row.id !== ids[a])?.id || "";
    }
    populate(type, rows);
  }

  const guideWaiting="当前任务结束后，助手会在本会话中发送操作指南。";
  let pendingGuideScope = null;
  function clearPendingGuide() {
    if (pendingGuideScope && get("notice-text").textContent===tr(guideWaiting)) notice();
    pendingGuideScope=null;
  }
  function syncRecords() {
    const device = window.BuckDevices?.current();
    if (device?.scope !== currentScope) {
      clearPendingGuide();
      if (currentScope !== undefined && active()) autoSelectWaves=false;
      currentScope = device?.scope;
      ids = {}; catalogKey = null; waves = []; runs = []; runsPickedByUser=false;
      input("reference-source").value="auto";
      replayRequest?.abort();
      ++loadVersion; loaded = []; loading = false; loadError = "";
      resetAssessment();
      trends.clearWorkspace();
      if (!active()) {
        populate("wave",waves); populate("run",runs);
        input("parameters").replaceChildren();
        input("plots").hidden=true;
        for (const {id} of channels) input(id).replaceChildren();
      }
    }
    if (!active()) return;
    if (!device) { populate("wave",waves); populate("run",runs); render(); return; }
    // A recovered or copied conversation can refer to the same identification job.
    const nextRuns = mergeExperiments(BuckDevices.listRuns().filter(run=>matchesMethod(run))).sort(byTime);
    const nextWaves = BuckDevices.listWaves().filter(wave => !pannComparison() ||
      nextRuns.some(run => runUsesWave(run,wave))).sort(byTime);
    const key = inventoryKey(nextWaves,nextRuns);
    if (key === catalogKey) return;
    const beforeWaves=waveSelection(), beforeRuns=runSelection();
    catalogKey = key; waves = nextWaves; runs = nextRuns;
    choosePair("wave", waves); alignDefaultRuns(); choosePair("run", runs);
    if (pannComparison() && autoSelectWaves) alignPannWaves();
    const waveChanged=beforeWaves!==waveSelection(), runChanged=beforeRuns!==runSelection();
    if (waveChanged || runChanged) resetAssessment();
    if (waveChanged || (runChanged && useModel()) || loadError) void loadPair();
    else render();
  }

  async function loadPair() {
    const version = ++loadVersion, scope = currentScope;
    replayRequest?.abort();
    const model=useModel();
    if (model && !ids["wave-b"] && waves.length===1 && autoSelectWaves) {
      if (!pannComparison()) ids["wave-a"]="";
      ids["wave-b"]=waves[0].id; populate("wave",waves);
    }
    const pair = [ids["wave-a"], ids["wave-b"]];
    loadError = ""; loaded = []; loading = model ? Boolean(pair[1]) : pair.every(Boolean) && pair[0] !== pair[1];
    render();
    if (!loading) return;
    try {
      let records;
      if (model) {
        replayRequest=new AbortController();
        const signal=replayRequest.signal;
        const subject=waves.find(row=>row.id===pair[1]);
        if (!subject?.mapping?.pwm) throw Error(tr("请选择待测 B 的实际门极 PWM 列。"));
        const baseline=BuckDeviceBaseline.parameters();
        const run=selectedRuns()[1];
        const options=runUsesWave(run,subject) ? run.result.options : null;
        const vin=options?.vin ?? get("vin").value, frequency=options?.frequency_hz ?? Number(get("frequency").value)*1000;
        const load=options?.resistance_ohm ?? get("fixed-r").value;
        const source=await BuckDevices.comparisonSource(subject);
        signal.throwIfAborted();
        const form=new FormData();
        form.append("parameters",JSON.stringify(baseline)); form.append("vin",vin);
        form.append("resistance_ohm",load); form.append("frequency_hz",frequency);
        const result=await BuckDevices.comparisonRequest("model-reference",[{...subject,...source}],form,{signal});
        const {chart,model_reference}=result;
        const summary={rows:chart.original_points,start_s:chart.time_s[0],end_s:chart.time_s.at(-1)};
        records=[{id:"model:"+subject.sha256,filename:tr("七参数模型参考"),model_reference,
          chart:{time_s:chart.time_s,current_A:chart.predicted_current_A,voltage_V:chart.predicted_voltage_V},
          summary:{...summary,current:result.current,voltage:result.voltage}},
          {...subject,...source,chart,summary:{...summary,current:result.measured_current,voltage:result.measured_voltage}}];
      } else records=await Promise.all(pair.map(id => BuckDevices.loadWave(id)));
      if (version !== loadVersion || scope !== BuckDevices.current()?.scope) return;
      if (!records.every((row,i) => (model && i===0 || row?.id === pair[i]) && row.chart?.time_s?.length > 1)) {
        throw new Error("所选波形数据无法恢复，请在该工作区重新导入 CSV。");
      }
      loaded = records;
    } catch (error) {
      if (version === loadVersion) loadError = error.message || "波形加载失败";
    } finally {
      if (version === loadVersion) { replayRequest=null; loading = false; render(); }
    }
  }

  function hasChannel(record, key) {
    const chart=record?.chart;
    return chart?.time_s?.length > 1 && chart[key]?.length === chart.time_s.length;
  }

  function plot(svg, channel) {
    if (!active() || loaded.length !== 2 || !svg.clientWidth) return;
    const traces = loaded.flatMap((record,side)=>hasChannel(record,channel)
      ? [{side,t:record.chart.time_s,y:record.chart[channel]}] : []);
    svg.replaceChildren();
    if (!traces.length) return;
    const w = Math.max(160, svg.clientWidth), h = 145, left = 42, right = w-15, top = 12, bottom = h-24;
    const lo = Math.min(...loaded.map(r=>r.chart.time_s[0])), hi = Math.max(...loaded.map(r=>r.chart.time_s.at(-1)));
    let low = Infinity, high = -Infinity;
    for (const {y} of traces) for (const n of y) if (Number.isFinite(n)) {low=Math.min(low,n); high=Math.max(high,n);}
    if (hi <= lo || !Number.isFinite(low)) return;
    const pad = Math.max((high-low)*.09,Math.abs(high)*.005,.001);
    low -= pad; high += pad;
    const x = value => left+(value-lo)/(hi-lo)*(right-left), y = value => bottom-(value-low)/(high-low)*(bottom-top);
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    for (let i=0; i<4; i++) {
      const yy = top+(bottom-top)*i/3;
      svg.append(svgNode("line",{x1:left,x2:right,y1:yy,y2:yy,class:"chart-grid"}),
        svgNode("text",{x:left-5,y:yy+3,"text-anchor":"end",fill:"#75888c","font-size":9},fmt(high-(high-low)*i/3,3)));
    }
    for (let i=0; i<5; i++) {
      const value=lo+(hi-lo)*i/4;
      svg.append(svgNode("text",{x:x(value),y:h-7,"text-anchor":"middle",fill:"#75888c","font-size":9},fmt(value*1e3,3)));
    }
    for (const {side,t,y:values} of traces) {
      const path=[];
      for (let i=0; i<t.length; i++) {
        const xx=x(t[i]).toFixed(2), yy=y(values[i]).toFixed(2);
        path.push(i === 0 ? `M${xx},${yy}` : channel==="pwm" ? `H${xx}V${yy}` : `L${xx},${yy}`);
      }
      svg.append(waveformPath(path.join(" "),side===1));
    }
  }

  function drawPlots() {
    if (input("plots").hidden) return;
    for (const {id,key} of channels) {
      const svg=input(id);
      if (!svg.parentElement.hidden) plot(svg,key);
    }
  }

  function parameterStatus(result, key, option) {
    if (!Number.isFinite(result.parameters?.[key])) return "unavailable";
    const opts = result.options || {};
    if (key === "R_ohm") {
      if (typeof result.R_estimated === "boolean") return result.R_estimated ? "estimated" : "fixed";
      return opts.mode ? (opts.mode === "LCR" ? "estimated" : "fixed") : "unknown";
    }
    if (!opts.mode) return "unknown";
    if (opts.mode === "FULL_STAGE") {
      const status = fullStageStatus(result, key, option);
      return {"忽略":"ignored","固定":"fixed","不可辨识":"unobservable","弱可辨识":"weak","估计":"estimated"}[status];
    }
    if (key === "L_H" || key === "C_F") return "estimated";
    if (!["rL_ohm","rC_ohm"].includes(key)) return "unavailable";
    if (opts.mode === "LC_RL_RC" && seriesResistanceEstimated(result,key,option)) return "estimated";
    if ((!opts.include_parasitics && opts.mode !== "LC_RL_RC") || opts[option] === 0) return "ignored";
    return "fixed";
  }

  const parameters = [...BuckCircuit.parts, ["R_ohm","resistance_ohm","","负载电阻 R","Ω",1]];
  function parameterPoint(result, [key,option,,,,scale]) {
    const status = parameterStatus(result,key,option);
    const value = ["unavailable","unobservable","ignored"].includes(status) ? null : result.parameters[key]*scale;
    return {status,value};
  }
  const trends = createComparisonTrends(parameters,parameterPoint,statusLabels,run=>recordLabel(run,"run"));

  function parameterRows() {
    const pair = selectedRuns();
    if (!pair.every(run => run?.result?.parameters)) return [];
    const rows=[];
    for (const part of parameters) {
      const [key,,,label,unit] = part;
      const [{status:statusA,value:a},{status:statusB,value:b}] = pair.map(({result}) => parameterPoint(result,part));
      if ([statusA,statusB].every(v => v==="unavailable" || v==="ignored")) continue;
      const baseline = window.BuckDeviceBaseline?.value(key) ?? null;
      rows.push({key,label:tr(label),unit,baseline,a,b,statusA,statusB});
    }
    return rows;
  }

  let parameterPair, selectedParameter;

  function parameterChange({a,b,statusA,statusB}) {
    if (!(a>0) || b===null || ![statusA,statusB].every(s=>s==="estimated" || s==="weak")) return null;
    const percent=(b-a)/a*100;
    return Number.isFinite(percent) ? percent : null;
  }

  function changeLabel(percent) {
    if (percent===null) return "—";
    if (percent===0) return "0%";
    if (Math.abs(percent)<0.005) return "≈0%";
    const magnitude=Math.abs(percent);
    const value=magnitude<100 ? magnitude.toFixed(2) : fmt(magnitude,4);
    return (percent>0 ? "+" : "−")+value+"%";
  }

  function showParameter(detail,{label,unit,baseline,a,b,statusA,statusB}) {
    const name=document.createElement("strong");
    name.textContent=label+" ("+unit+")";
    detail.replaceChildren(name);
    function field(text,style) {
      const node=document.createElement("span");
      node.textContent=text;
      node.className=style;
      detail.append(node);
    }
    if (baseline!==null) field(tr("设备基准")+" "+baseline,"compare-param-baseline");
    for (const [letter,value,status] of [["A",a,statusA],["B",b,statusB]]) {
      const suffix=statusA===statusB ? "" : " · "+tr(statusLabels[status]);
      field(letter+" "+fmt(value,6)+suffix,"compare-param-value");
    }
    if (statusA===statusB) field(tr(statusLabels[statusA]),statusA==="weak" ? "compare-param-weak" : "compare-param-status");
  }

  function drawParameters() {
    const container=input("parameters");
    const focused=container.contains(document.activeElement);
    container.replaceChildren();
    if (!isFault()) {
      trends.render(currentScope, input("method").value, runs);
      return;
    }
    const rows=parameterRows().map(row=>({...row,percent:parameterChange(row)}));
    if (!rows.length) return;
    const magnitude=row=>row.percent===null ? -1 : Math.abs(row.percent);
    rows.sort((a,b)=>magnitude(b)-magnitude(a));
    const pair=JSON.stringify([currentScope,runSelection()]);
    if (pair!==parameterPair) selectedParameter=null;
    parameterPair=pair;

    const heading=document.createElement("div"), title=document.createElement("strong");
    heading.className="compare-param-heading";
    title.textContent=tr("参数变化");
    heading.append(title," "+tr("B 相对 A"));
    const strip=document.createElement("div"), detail=document.createElement("div");
    strip.className="compare-param-strip";
    strip.setAttribute("role","group");
    strip.setAttribute("aria-label",heading.textContent);
    detail.className="compare-param-detail";
    detail.setAttribute("aria-live","polite");
    detail.setAttribute("aria-atomic","true");
    function select(row) {
      selectedParameter=row.key;
      for (const button of strip.children) {
        const active=button.dataset.parameter===row.key;
        button.setAttribute("aria-pressed",String(active));
        if (active) {
          const left=button.offsetLeft, right=left+button.offsetWidth;
          if (left<strip.scrollLeft) strip.scrollLeft=left;
          else if (right>strip.scrollLeft+strip.clientWidth) strip.scrollLeft=right-strip.clientWidth;
        }
      }
      showParameter(detail,row);
    }
    for (const row of rows) {
      const {key,label,percent,statusA,statusB}=row;
      const button=document.createElement("button"), delta=document.createElement("strong");
      button.type="button";
      button.dataset.parameter=key;
      button.textContent=key.split("_")[0];
      delta.textContent=changeLabel(percent);
      if (Math.abs(percent)>=0.005) delta.className=percent>0 ? "increase" : "decrease";
      button.append(delta);
      const weak=statusA==="weak" || statusB==="weak";
      if (weak || (percent===null && statusA===statusB && statusA==="fixed")) {
        const note=document.createElement("small");
        note.textContent=weak ? (BuckI18n.language==="en" ? "Weak" : "弱可辨识") : tr("固定");
        if (weak) note.className="compare-param-weak";
        button.append(note);
      }
      const statuses=[...new Set([statusA,statusB])].map(s=>tr(statusLabels[s]));
      button.title=[label,delta.textContent,...statuses].join(" · ");
      button.setAttribute("aria-label",button.title);
      button.addEventListener("click",()=>select(row));
      strip.append(button);
    }
    container.append(heading,strip,detail);
    select(rows.find(row=>row.key===selectedParameter) || rows[0]);
    if (focused) strip.querySelector('[aria-pressed="true"]').focus({preventScroll:true});
  }

  function hasGateFiles() {
    return loaded.length === 2 && loaded.every(wave => wave.mapping?.pwm && (wave.file instanceof Blob || wave.archiveSource));
  }

  function updateButtons() {
    const twoRuns = selectedRuns().every(Boolean), twoWaves = loaded.length === 2;
    const busy = loading || Boolean(actionController);
    input("healthy-reference").disabled = !hasGateFiles();
    input("use-agent").disabled = !isFault() || busy || !state.connected || !hasGateFiles();
    input("diagnose").disabled = !isFault() || busy || !state.connected || !hasGateFiles() || !input("healthy-reference").checked;
    input("conclusion").disabled = !twoRuns && !twoWaves;
    const pendingReview=isFault() && input("use-agent").checked && !diagnosis;
    input("explain").disabled = busy || historyLocked() || !state.connected || (!twoRuns && !twoWaves) || pendingReview;
    input("export").disabled = busy || !state.connected || (!twoRuns && !twoWaves);
  }

  function renderDiagnosis() {
    const out = input("diagnosis");
    BuckFaultEvidence.decision(input("fault-decision"),isFault() ? diagnosis?.agent : null);
    BuckFaultEvidence.render(input("fault-evidence"), isFault() ? diagnosis : null);
    input("agent-note").hidden = !isFault() || !diagnosis;
    if (!isFault()) { ui(out,""); return; }
    if (!diagnosis) {
      ui(out, loaded.length === 2 && !hasGateFiles() ? "自动故障分析需要两份原始 CSV 和实际门极映射。" :
        input("use-agent").checked && !actionController ? "请先检测波形差异，再让 Agent 解释复核结果。" : "");
      return;
    }
    const lines = [BuckFault.interpretation(diagnosis), BuckFault.reasons[diagnosis.reason]].filter(Boolean).map(tr);
    if (diagnosis.v2?.version==="V2") {
      const {d,pann_status}=diagnosis.v2;
      const status={
        accepted:"已采用 PANN 参数证据",
        no_pair:"未选中与波形匹配的 PANN 记录",
        review_only:"PANN 拟合质量未达标，沿用波形判断",
        unverified_pair:"当前会话无法核验 PANN 记录，沿用波形判断",
        pre_event_only:"PANN 只覆盖异常前，沿用波形判断",
        model_mismatch:"需要两份七参数联合辨识结果",
        condition_mismatch:"PANN 工况或时间窗不一致，沿用波形判断",
        file_or_mapping_mismatch:"文件或映射不匹配，未采用 PANN 对比。"
      }[pann_status] || "未采用 PANN 参数证据";
      lines.push(["V2",Array.isArray(d) && d.join(" / "),tr(status)].filter(Boolean).join(" · "));
    }
    if (Number.isFinite(diagnosis.event_time_s)) lines.push(tr("异常起始时间")+" "+fmt(diagnosis.event_time_s*1e6,6)+" µs");
    if (diagnosis.candidates?.length) lines.push(tr("候选解释")+" · "+
      diagnosis.candidates.map(key=>tr(BuckFault.candidates[key] || "原因待定")).join(" / "));
    for (const [key,label,unit] of [["recovered_episodes","支路局部恢复次数",""],["voltage_ripple_V","异常后电压纹波（5 周期中位数）"," V"],
      ["current_ripple_A","异常后电流纹波（周期中位数）"," A"],["off_current_A","关断阶段最低电流（周期中位数）"," A"]]) {
      const value=diagnosis.evidence?.[key];
      if (Number.isFinite(value)) lines.push(tr(label)+" "+fmt(value,5)+unit);
    }
    out.textContent=(diagnosis.agent ? tr("Python 初判")+" · " : "")+lines.join("\n");
  }

  function render() {
    input("plots").hidden = loaded.length !== 2;
    for (const [side,name] of ["a","b"].entries()) {
      const summary=input("signals-"+name), record=loaded[side];
      summary.hidden=!record;
      const names=channels.filter(c=>hasChannel(record,c.key)).map(c=>tr(c.label));
      summary.textContent=record ? names.length+" "+tr("个信号")+" · "+names.join(" / ") : "";
    }
    for (const {id,key,unit} of channels) {
      const svg=input(id), wrap=svg.parentElement, title=wrap.previousElementSibling;
      const a=hasChannel(loaded[0],key), b=hasChannel(loaded[1],key);
      title.hidden=wrap.hidden=!a && !b;
      title.querySelector("small").textContent=unit;
      const legend=title.querySelector(".chart-legend");
      legend.replaceChildren();
      if (a) legend.append(chartKey(tr(loaded[0].model_reference ? "七参数模型参考" : b ? "参考波形 A" : "仅 A")));
      if (b) legend.append(chartKey(tr(a ? "待测波形 B" : "仅 B"),"dashed"));
      if (wrap.hidden) svg.replaceChildren();
    }
    const model=useModel(), replay=loaded[0]?.model_reference;
    input("wave-a").hidden=model;
    ui(input("wave-a").closest("label").querySelector("span"),model ? "七参数模型参考" : "参考波形 A");
    input("healthy-reference").closest("label").hidden=model;
    input("diagnose").hidden=model;
    input("replay-info").hidden=!model;
    input("replay-info").textContent=model ? [tr("按 B 的实际 PWM 回放，采用标准反馈电路和模型上电初态（输出电容 12 V）。"),
      tr(runUsesWave(selectedRuns()[1],waves.find(w=>w.id===ids["wave-b"])) ? "工况取自 B 的辨识记录。" : "工况取自左侧的输入电压、固定负载和开关频率。"),
      replay && `Vin ${replay.vin} V · R ${replay.resistance_ohm} Ω · ${replay.frequency_hz/1000} kHz · RMSE ${fmt(replay.current_rmse_A,5)} A / ${fmt(replay.voltage_rmse_V,5)} V`].filter(Boolean).join(" ") : "";
    const sharedWave = !model && ids["wave-a"] && ids["wave-a"] === ids["wave-b"];
    ui(input("wave-status"), sharedWave ? "两次辨识使用同一份波形。下方可对比参数并导出结果。" :
      loading ? (model ? "正在生成七参数模型参考…" : "正在读取两份波形…") : loadError || (loaded.length !== 2 ? (model ? "请选择待测波形 B。" : "请选择同一设备的两份波形记录。") : ""));
    const pair = selectedRuns();
    const mismatch = loaded.length === 2 && pair.every(Boolean) && pair.some((run,i)=>(!model || i===1) && !runUsesWave(run,loaded[i]));
    ui(input("run-status"), pannComparison() && runs.length < 2 ? "此设备需要两次七参数 PANN 结果。请使用含实际门极 PWM 的 CSV 完成辨识。" :
      !pair.every(Boolean) ? "请选择同一设备的两次辨识结果。" :
      mismatch ? "所选辨识结果与上方波形的来源或映射不同，请分别解读。" : "");
    drawParameters(); renderDiagnosis(); updateButtons();
    ui(input("action-status"), actionMessage);
    requestAnimationFrame(drawPlots);
  }

  function snapshot() {
    const workspace=BuckDevices.current(), pair=selectedRuns(), manual=input("conclusion").value;
    const waves=loaded.map(({id,filename,sha256,mapping,created,chart,summary,model_reference})=>{
      const {chart:duplicate,...stats}=summary || {};
      return {id,filename:model_reference ? tr("七参数模型参考") : filename,sha256,mapping,created,summary:stats,chart,model_reference};
    });
    const results=pair.every(Boolean) ? pair.map(run=>{
      const r=run.result, opts=r.options || {}, pann=r.diagnostics?.pann;
      return {id:run.id,filename:run.dataset?.filename || r.filename || "",
        sha256:runHash(run),method:opts.method || r.method || "",
        mode:opts.mode || "",mapping:r.mapping,created:run.created,metrics:r.metrics,
        quality:r.quality, review_reasons:r.review_reasons?.map(reason=>reason.code).filter(Boolean).slice(0,32),
        pann_completed_epochs:pann?.completed_epochs,pann_stop_reason:pann?.stop_reason,
        pann_fit_end_s:pann?.fault_window?.fit_end_s};
    }) : [];
    return {workspace:{id:workspace.id,name:workspace.name}, waves,runs:results,parameters:parameterRows(),
      assessment:{manual:manual || null,manual_label:manual ? input("conclusion").selectedOptions[0].textContent : null,
        reference_healthy:input("healthy-reference").checked,diagnosis}};
  }

  function selectedPann() {
    const pair=selectedRuns();
    if (!pair.every((run,i)=>run?.result?.options?.pwm_source==="measured" &&
        (run.result.options.method || run.result.method)==="pann" && runUsesWave(run,loaded[i]))) return null;
    const data=snapshot();
    data.runs.forEach((row,i)=>{
      row.train_end_s=pair[i].result.train_end_s;
      row.pwm_source=pair[i].result.options.pwm_source;
    });
    return data;
  }

  async function execute(action) {
    if (input(action).disabled || (action==="diagnose" && !input("healthy-reference").checked)) return;
    invalidateActions();
    const controller=new AbortController(), signal=controller.signal, scope=currentScope;
    actionController=controller;
    const useAgent=input("use-agent").checked;
    actionMessage={diagnose:BuckFault.progress(useAgent),explain:"正在发送对比记录…",export:"正在生成对比报告…"}[action];
    const stale=()=>signal.aborted || scope!==BuckDevices.current()?.scope || !active();
    if (action==="diagnose") diagnosis=null;
    render();
    try {
      if (action==="diagnose") {
        const result=await BuckComparisonActions.diagnose({waveA:loaded[0],waveB:loaded[1],signal,workspaceId:BuckDevices.current().id,
          useAgent,pann:selectedPann()});
        if (!stale()) { diagnosis=BuckFault.requireResult(result); actionMessage=""; }
      } else if(action==="explain") {
        await BuckComparisonActions.explain(snapshot(),{signal});
        if (!stale()) actionMessage="对比解释已发送至当前对话。";
      } else {
        const files=await BuckComparisonActions.exportReport(snapshot(),{signal});
        if (stale()) { URL.revokeObjectURL(files.pdfUrl); URL.revokeObjectURL(files.jsonUrl); return; }
        reportLinks=files;
        for (const format of ["pdf","json"]) {
          input(format).href=files[format+"Url"]; input(format).download=files[format+"Name"];
        }
        input("downloads").hidden=false; actionMessage="";
      }
      return !stale();
    } catch(error) {
      if (!stale()) actionMessage=error.message;
    } finally {
      if (actionController===controller) { actionController=null; render(); }
    }
  }

  function setMode(sync=true) {
    const compare=active(), heading=compare ? "波形与辨识结果对比" : "波形与辨识结果";
    ui(get("analysis-heading"), heading);
    BuckI18n.attr(get("analysis-panel"),"aria-label",heading);
    ui(get("analysis-description"), !compare ? "查看测量波形、模型预测与验证误差。" :
      isFault() ? "对比健康与待测波形，检查器件故障和负载变化。" : "对比基准参数和辨识结果，评估电感、电容及串联阻抗的变化。");
    get("analysis-panel").classList.toggle("comparing",compare);
    get("comparison-panel").hidden=!compare;
    if (!compare) clearPendingGuide();
    BuckFault.refresh();
    if(compare) {
      if (sync) {
        const previousVersion=loadVersion;
        autoSelectWaves=true; catalogKey=null; syncRecords();
        if (previousVersion===loadVersion && (useModel() || (ids["wave-a"] && ids["wave-b"] && !loaded.length && !loading))) void loadPair();
      }
      render();
    } else {
      if (replayRequest) {replayRequest.abort(); replayRequest=null; ++loadVersion; loading=false;}
      invalidateActions(); requestAnimationFrame(drawCharts);
    }
  }

  for (const name of fields) input(name).addEventListener("change", () => {
    const [type,side]=name.split("-"), other=type+(side==="a"?"-b":"-a"), next=input(name).value;
    if (next && next===ids[other]) ids[other]=ids[name];
    ids[name]=next;
    populate(type,type==="wave"?waves:runs);
    if (type==="wave") {
      if (pannComparison()) {
        for (const s of [side,side==="a"?"b":"a"]) {
          const wave=waves.find(row=>row.id===ids["wave-"+s]);
          const otherSide=s==="a"?"b":"a";
          if (!runUsesWave(runs.find(row=>row.id===ids["run-"+s]),wave)) {
            const candidates=runs.filter(run=>runUsesWave(run,wave));
            ids["run-"+s]=(candidates.find(run=>run.id!==ids["run-"+otherSide]) || candidates[0])?.id || "";
          }
        }
      } else alignDefaultRuns();
      populate("run",runs); resetAssessment(); void loadPair();
    } else {
      if (pannComparison()) {
        runsPickedByUser=true; alignPannWaves(); resetAssessment(); void loadPair(); return;
      }
      runsPickedByUser=true; invalidateActions(); input("conclusion").value="";
      diagnosis=null;
      input("use-agent").checked=false;
      if (useModel()) void loadPair(); else render();
    }
  });
  input("method").addEventListener("change", () => {
    ids["run-a"] = ids["run-b"] = "";
    catalogKey = null; runsPickedByUser = false;
    if (pannComparison()) autoSelectWaves = true;
    resetAssessment(); syncRecords();
  });
  function refreshReference() {
    if (!active()) return;
    resetAssessment(); void loadPair();
  }
  document.addEventListener("buck-baseline-change",()=>{
    if (!active()) return;
    if (!isFault() && input("reference-source").value==="auto") refreshReference();
    else { invalidateActions(); render(); }
  });
  input("reference-source").addEventListener("change",refreshReference);
  for (const id of ["vin","frequency","fixed-r"]) get(id).addEventListener("change",()=>{if(useModel()) refreshReference();});
  input("healthy-reference").addEventListener("change",()=>{
    if (!input("healthy-reference").checked) input("use-agent").checked=false;
    invalidateActions(); diagnosis=null; render();
  });
  input("use-agent").addEventListener("change",()=>{ invalidateActions(); diagnosis=null; render(); });
  input("conclusion").addEventListener("change",()=>{ invalidateActions(); render(); });
  for(const action of ["diagnose","explain","export"]) input(action).addEventListener("click",()=>void execute(action));
  panel.addEventListener("change",event=>{
    if (!event.target.closest("#compare-trends, #fault-library")) selectionRevision++;
  });
  mode.addEventListener("change",()=>{selectionRevision++;setMode();});
  function requestMaintenanceGuide() {
    const csvStatus=state.dataset ? (state.mapping?.pwm ? "pwm_mapped" : "csv_loaded") : "no_csv";
    const prompt = isFault() ? "请指导我使用突发故障诊断，了解如何导入待测 CSV、选择健康参考并检查器件故障。" :
      "请指导我使用参数退化监测，了解如何导入 CSV、查阅器件手册和对比参数退化。";
    void sendMessage(tr(prompt), {maintenanceGuide:csvStatus});
  }
  function resumeMaintenanceGuide() {
    if (!pendingGuideScope || historyLocked()) return;
    // Let the current UI update finish before sendMessage calls controls() again.
    queueMicrotask(() => {
      if (!pendingGuideScope || historyLocked()) return;
      const sameView=active() && !get("analysis-panel").hidden && pendingGuideScope===BuckDevices.current().scope;
      clearPendingGuide();
      if (!sameView) return;
      if (!state.connected) {
        notice("请连接后端后再次点击入口，获取操作指南。");
        return;
      }
      requestMaintenanceGuide();
    });
  }
  function selectView(view) {
    if (panel.dataset.view === view) return;
    ++selectionRevision;
    ++loadVersion;
    replayRequest?.abort();
    replayRequest=null;
    loaded=[];
    loading=false;
    loadError="";
    clearPendingGuide();
    resetAssessment();
    panel.dataset.view = view;
    if (isFault()) trends.hide();
    input("maintenance").setAttribute("aria-pressed", String(!isFault()));
    input("fault").setAttribute("aria-pressed", String(isFault()));
    manualOptions();
  }
  function openView(view) {
    showWaveform();
    const changed = panel.dataset.view !== view;
    selectView(view);
    if (!active()) {
      mode.value="compare";
      mode.dispatchEvent(new Event("change"));
    } else if (changed) {
      setMode(false);
      void loadPair();
    }
    input(view).focus({preventScroll:true});
    input(view).scrollIntoView({block:"nearest"});
  }
  function openFaultView() {
    openView("fault");
    const fault=get("fault-panel");
    if (!fault.hidden) {
      fault.open=true;
      fault.querySelector("summary").focus();
    }
  }
  for (const view of ["maintenance","fault"]) {
    input(view).addEventListener("click", () => openView(view));
  }
  document.addEventListener("buck-stop-tasks",()=>{
    clearPendingGuide();
    ++loadVersion; ++selectionRevision;
    const pending=loading || actionController;
    if (loading) loadError="当前任务已停止。";
    if (actionController) actionMessage="当前任务已停止。";
    loading=false;
    actionController?.abort();
    actionController=null;
    replayRequest?.abort();
    replayRequest=null;
    if (pending && active()) render();
    else updateButtons();
  });
  get("open-maintenance").addEventListener("click", () => openWithGuide("maintenance"));
  get("open-fault-diagnosis").addEventListener("click", () => openWithGuide("fault"));
  function openWithGuide(view) {
    openView(view);
    if (isFault()) get("fault-panel").open=true;
    if (!state.connected) {
      notice(tr("请连接后端后再次点击入口，获取操作指南。"));
      return;
    }
    if (!activeConversation) {
      notice("会话准备好后，再次点击入口即可获取操作指南。");
      return;
    }
    if (historyLocked()) {
      pendingGuideScope=BuckDevices.current().scope;
      notice(guideWaiting,true);
      return;
    }
    clearPendingGuide();
    requestMaintenanceGuide();
  }
  document.addEventListener("buck-device-change",syncRecords);
  document.addEventListener("buck-language-change",()=>{
    invalidateActions();
    manualOptions(); populate("wave",waves); populate("run",runs);
    if(active()) render();
  });
  new ResizeObserver(()=>{if(active()) drawPlots();}).observe(input("plots"));
  manualOptions(); setMode();
  async function compareFromChat(step) {
    const filter = step.method === "all" ? "" : step.method ?? input("method").value;
    const available = mergeExperiments(BuckDevices.listRuns().filter(r=>matchesMethod(r,filter))).sort(byTime);
    const inventory = BuckDevices.listWaves().filter(w=>filter!=="pann" || available.some(r=>runUsesWave(r,w))).sort(byTime);
    const scope = BuckDevices.current().scope;
    const sameView = active() && filter===input("method").value && scope===currentScope;
    const named=step.wave_a || step.wave_b || step.run_a || step.run_b;
    if (step.selection==="current" && !sameView && !named && step.then && step.then!=="view")
      throw Error(tr("请先选择要对比的记录。"));
    const keepPair=sameView && (step.selection==="current" || (!step.selection && !step.method));
    const requested = {};
    for (const [type,rows] of [["run",available],["wave",inventory]]) {
      for (const side of ["a","b"]) {
        const explicit = step[type+"_"+side];
        if (explicit && !rows.some(r=>r.id===explicit)) throw Error(tr("所选记录不属于当前设备或辨识方法。"));
        requested[type+"-"+side] = explicit ?? (keepPair ? ids[type+"-"+side] || "" : undefined);
      }
      const a=type+"-a", b=type+"-b";
      if (requested[a] == null) requested[a]=(rows[1] && rows[1].id!==requested[b] ? rows[1] : rows.find(r=>r.id!==requested[b]))?.id;
      if (requested[b] == null) requested[b]=rows.find(r=>r.id!==requested[a])?.id;
    }
    if (filter==="pann" || step.wave_a || step.wave_b) {
      for (const side of ["a","b"]) {
        const w=inventory.find(w=>w.id===step["wave_"+side]);
        if (!w) continue;
        if (!step["run_"+side]) requested["run-"+side]=available.find(r=>runUsesWave(r,w))?.id;
        if (filter==="pann" && !runUsesWave(available.find(r=>r.id===requested["run-"+side]),w))
          throw Error(tr("所选记录不属于当前设备或辨识方法。"));
      }
    }
    for (const side of ["a","b"]) {
      if (!step["run_"+side] || step["wave_"+side]) continue;
      const run=available.find(r=>r.id===step["run_"+side]);
      requested["wave-"+side]=inventory.find(w=>runUsesWave(run,w))?.id || "";
    }
    if (requested["run-a"] && requested["run-a"]===requested["run-b"]) {
      if (step.run_a || step.run_b) throw Error(tr("请指定两条不同的辨识记录。"));
      requested["run-b"]="";
    }
    const previousWaves=waveSelection(), previousRuns=runSelection(), previousSource=input("reference-source").value;
    showWaveform();
    if (step.then==="diagnose") selectView("fault");
    else if (step.reference_source==="auto") selectView("maintenance");
    mode.value="compare"; input("method").value=filter;
    if (step.reference_source) input("reference-source").value=step.reference_source;
    else if (step.wave_a || step.run_a || step.selection==="latest") input("reference-source").value="measured";
    currentScope=scope; waves=inventory; runs=available; catalogKey=inventoryKey(waves,runs);
    Object.assign(ids,requested);
    runsPickedByUser=true; populate("run",runs);
    if (pannComparison()) alignPannWaves(); else populate("wave",waves);
    const changed=!sameView || previousSource!==input("reference-source").value ||
      previousWaves!==waveSelection() || previousRuns!==runSelection();
    if (changed) {
      // Detach the previous files before showing the new A/B labels. Baseline
      // and manual loading may take long enough for a user to request a report.
      resetAssessment();
      replayRequest?.abort(); replayRequest=null;
      ++loadVersion; loaded=[]; loading=true; loadError="";
    } else invalidateActions();
    setMode(false);
    const revision=++selectionRevision, waiting=loadVersion;
    try {
      window.BuckDeviceBaseline?.load();
      await window.BuckDeviceBaseline?.ready();
    } finally {
      if (changed && waiting===loadVersion) {
        loading=false;
        if (active() && revision!==selectionRevision) void loadPair();
      }
    }
    if (revision!==selectionRevision || scope!==BuckDevices.current().scope || !active()) throw Error(tr("对比选择已变化。"));
    const version=loadVersion+1;
    await loadPair();
    if (revision!==selectionRevision || scope!==BuckDevices.current().scope || version!==loadVersion || !active()) throw Error(tr("对比选择已变化。"));
    const pair=snapshot();
    if ((step.wave_a || step.wave_b) && !pair.waves.length && ids["wave-a"]!==ids["wave-b"])
      throw Error(input("wave-status").textContent);
    if (!pair.runs.length && !pair.waves.length) throw Error(input("run-status").textContent || input("wave-status").textContent);
    if (step.then && step.then!=="view") {
      if (step.then==="diagnose" && hasGateFiles() && !input("healthy-reference").checked) {
        if (!window.confirm(loaded[0].filename+"\n"+tr("请确认 A 是相同初态、同工况的健康波形。")))
          throw Error(tr("当前选择尚不满足此操作的条件。"));
        input("healthy-reference").checked=true; render();
      }
      if (input(step.then).disabled) throw Error(tr("当前选择尚不满足此操作的条件。"));
      const completed=await execute(step.then);
      if (scope!==BuckDevices.current().scope || version!==loadVersion || !active()) throw Error(tr("对比选择已变化。"));
      if (!completed) throw Error(tr(actionMessage || "操作未完成。"));
    }
    return [tr("波形与辨识结果对比"),
      ...pair.waves.map((w,i)=>(w.model_reference ? "A" : "CSV "+String.fromCharCode(65+i))+" · "+w.filename),
      ...pair.runs.map((r,i)=>tr("辨识记录")+" "+String.fromCharCode(65+i)+" · "+r.filename),
      ...pair.parameters.map(row=>row.label+" ("+row.unit+") · "+tr("设备基准")+" "+(row.baseline??"—")+" / A "+fmt(row.a,6)+" / B "+fmt(row.b,6)),
      input("wave-status").textContent, step.then==="export" ? tr("已生成对比报告。") : "",
      step.then==="diagnose" ? input("diagnosis").textContent : ""].filter(Boolean).join("\n");
  }
  window.BuckComparisonView={openView,openFaultView,updateButtons,resumeMaintenanceGuide,compareFromChat,sevenPann:run=>matchesMethod(run,"pann")};
});
