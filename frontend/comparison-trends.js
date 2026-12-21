/* Trends are a separate selection of saved runs. A/B still drives the report. */
"use strict";
function createComparisonTrends(parts, pointFor, statuses, recordLabel) {
  const get = name => document.getElementById("trend-"+name);
  const charts = get("charts"), choices = get("options"), records = get("records");
  const selected = new Set(["L_H","C_F"]), excluded = new Set();
  let scope, method, catalog, language, runs = [], plotWidth = 0;

  function el(tag, text, css) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (css) node.className = css;
    return node;
  }
  function checkbox(parent, key, label, checked) {
    const row = el("label"), box = el("input");
    box.type = "checkbox";
    box.value = key;
    box.checked = checked;
    row.append(box,el("span",label));
    parent.append(row);
  }
  function drawChart(part, chosen) {
    const [key,,,label,unit] = part;
    const points = chosen.map(run => pointFor(run.result,part));
    const values = points.map(p=>p.value).filter(Number.isFinite);
    const baseline = window.BuckDeviceBaseline?.value(key);
    const title = tr(label)+" ("+unit+")";
    const box = el("section",undefined,"trend-chart"), header = el("header");
    box.dataset.parameter = key;
    header.append(el("strong",title));
    box.append(header);
    charts.append(box);
    if (!values.length) {
      box.append(el("p",tr("所选记录中没有此参数的有效值。"),"field-note"));
      return;
    }
    const first = points[0], last = points.at(-1);
    if (points.length>1 && first.value>0 && last.value!==null &&
        [first,last].every(p=>["estimated","weak"].includes(p.status))) {
      const delta = (last.value-first.value)*100/first.value;
      const change = el("span","Δ "+(delta>0?"+":"")+fmt(delta,4)+"%","trend-delta");
      change.title = tr("首末变化");
      header.append(change);
    }
    const legend = el("div",undefined,"chart-legend");
    const available = points.filter(p=>p.value!==null);
    if (available.some(p=>["estimated","weak"].includes(p.status))) {
      legend.append(chartKey(tr("辨识值"),"point"));
    }
    for (const status of ["fixed","unknown"]) {
      if (available.some(p=>p.status===status)) legend.append(chartKey(tr(statuses[status]),"hollow"));
    }
    if (Number.isFinite(baseline)) {
      values.push(baseline);
      legend.append(chartKey(tr("设备基准")+" "+fmt(baseline,8)+" "+unit,"dashed baseline"));
    }
    box.append(legend);
    plot(box,title,values,[{points,unit}],chosen,baseline);
  }

  const filename = run => run.dataset?.filename || run.result.filename || run.id;
  const stageInfo = run => /^(H00|M\d+)_T(\d+)(?:_|\.)/i.exec(filename(run));
  const stageName = run => "T"+stageInfo(run)[2];
  const groupOf = run => stageInfo(run)?.[1].toUpperCase();
  const lcParts = ["L_H","C_F"].map(key=>parts.find(p=>p[0]===key));
  let combined=false, local=null, request=0, fileError=false;
  let recordGroup, visibleRuns=[];

  function drawCombined(chosen) {
    const box=el("section",undefined,"trend-chart lc");
    charts.append(box);
    const title=tr("L / C 保留率"), header=el("header");
    header.append(el("strong",title));
    box.append(header);
    const lines=lcParts.map((part,j)=>({
      unit:part[4], name:j?"C":"L",
      points:chosen.map(run=>{
        if (local) return {raw:run.values[j],status:"local"};
        const {value,status}=pointFor(run.result,part);
        const usable=Number.isFinite(value) && value>0 && ["estimated","weak"].includes(status);
        return {raw:usable?value:null,status};
      })
    }));
    const ref=chosen.findIndex((_,i)=>lines.every(line=>line.points[i].raw!==null));
    if (ref<0) {
      box.append(el("p",tr("缺少同时有效的 L、C 辨识值。"),"field-note"));
      return;
    }
    const label=local ? chosen[ref].stage : filename(chosen[ref]);
    header.append(el("small","100% · "+label));
    const legend=el("div",undefined,"chart-legend");
    const values=[];
    for (const line of lines) {
      const base=line.points[ref].raw;
      legend.append(chartKey(line.name+" · "+fmt(base,7)+" "+line.unit,line.name==="C"?"dashed":"point"));
      for (const point of line.points) {
        const pct=point.raw===null ? null : point.raw/base*100;
        point.value=Number.isFinite(pct)?pct:null;
        if (point.value!==null) values.push(point.value);
      }
    }
    box.append(legend);
    plot(box,title,values,lines,chosen,null);
    const note=local ? tr("文件内数值未经工作区复核。") : tr("两项均有有效辨识值的首条记录为 100%。");
    box.append(el("p",note,"field-note"));
  }

  // Both views share hit testing, keyboard navigation, tick spacing and gaps.
  function plot(box,title,values,lines,chosen,baseline) {
    const overlay=lines.length===2, count=chosen.length;
    const low=Math.min(...values), high=Math.max(...values);
    const pad=overlay ? Math.max(.5,(high-low)*.12) : (high-low)*.14 || Math.abs(high)*.04 || 1;
    const min=Math.max(0,low-pad), max=high+pad;
    const width=Math.max(plotWidth,250), height=overlay?212:154, top=12, bottom=height-26;
    let ticks=Array.from({length:4},(_,i)=>max-i*(max-min)/3);
    if (overlay) {
      // Use readable percentage intervals and always include the shared 100% mark.
      const span=max-min, power=10**Math.floor(Math.log10(span/4));
      const step=[1,2,2.5,5,10].find(k=>k*power>=span/5)*power;
      const first=Math.ceil((min-100)/step), last=Math.floor((max-100)/step);
      ticks=Array.from({length:last-first+1},(_,i)=>100+(first+i)*step);
    }
    let digits=4;
    while (digits<10 && new Set(ticks.map(n=>fmt(n,digits))).size<ticks.length) digits++;
    const tick=n=>fmt(n,digits)+(overlay?"%":"");
    const left=Math.max(46,Math.max(...ticks.map(n=>tick(n).length))*6.6+10), right=width-21;
    const x=i=>count===1 ? (left+right)/2 : left+i*(right-left)/(count-1);
    const y=v=>top+(max-v)*(bottom-top)/(max-min);
    const svg=svgNode("svg",{viewBox:"0 0 "+width+" "+height,role:"slider",tabindex:0,
      "aria-label":title+" · "+tr("选择数据点"),"aria-valuemin":1,"aria-valuemax":count});
    box.append(svg);
    for (const v of ticks) {
      svg.append(svgNode("line",{x1:left,x2:right,y1:y(v),y2:y(v),class:"chart-grid"}),
        svgNode("text",{x:left-8,y:y(v)+3,"text-anchor":"end"},tick(v)));
    }
    const stride=Math.max(1,Math.ceil((count-1)/Math.max(1,Math.floor((right-left)/42))));
    function axisLabel(i) {
      if (overlay && local && chosen[i].stage.length<=5) return chosen[i].stage;
      if (overlay && !local && get("group").value) return stageName(chosen[i]);
      return String(i+1);
    }
    for (let i=0;i<count;i++) {
      if (i===count-1 || (i%stride===0 && count-1-i>=stride)) {
        svg.append(svgNode("text",{x:x(i),y:height-7,"text-anchor":"middle"},axisLabel(i)));
      }
    }
    if (Number.isFinite(baseline)) {
      svg.append(svgNode("line",{x1:left,x2:right,y1:y(baseline),y2:y(baseline),class:"trend-reference"}));
    }
    function describe(line,i) {
      const {raw,value,status}=line.points[i];
      const stateLabel=status==="local"?"":" · "+tr(statuses[status]);
      if (!overlay) return (value===null ? "—" : fmt(value,8)+" "+line.unit)+stateLabel;
      const info=value===null ? "—" : fmt(raw,7)+" "+line.unit+" · "+fmt(value,5)+"%";
      return line.name+"  "+info+(status==="estimated"?"":stateLabel);
    }
    const detail=i=>local ? chosen[i].stage : recordLabel(chosen[i]);
    for (const line of lines) {
      let d="",move=true;
      const markers=[], css=line.name==="C"?" capacitance":"";
      line.points.forEach(({value,status},i)=>{
        if (!Number.isFinite(value)) { move=true; return; }
        d+=(move?"M":"L")+x(i)+" "+y(value)+" ";
        move=false;
        const dot=svgNode("circle",{cx:x(i),cy:y(value),r:count>45?2:3.5,class:"trend-point "+status+css});
        dot.append(svgNode("title",{},detail(i)+" · "+describe(line,i)));
        markers.push(dot);
      });
      svg.append(svgNode("path",{d,fill:"none",class:"trend-series"+css}),...markers);
    }
    const cursor=svgNode("line",{y1:top,y2:bottom,class:"trend-cursor"});
    svg.append(cursor);
    const readout=el("div",undefined,"trend-readout");
    box.append(readout);
    let index=-1;
    function inspect(i) {
      i=Math.max(0,Math.min(count-1,i));
      if (index===i) return;
      index=i;
      const run=chosen[i], text=lines.map(line=>describe(line,i));
      let name=local ? run.stage : (i+1)+" · "+filename(run);
      if (overlay && !local && resultQuality(run.result)==="需复核") name+=" · "+tr("辨识需复核");
      cursor.setAttribute("x1",x(i));
      cursor.setAttribute("x2",x(i));
      svg.setAttribute("aria-valuenow",i+1);
      svg.setAttribute("aria-valuetext",[name,...text].join(" · "));
      readout.replaceChildren(el("span",name),...text.map(t=>el("strong",t)));
      readout.title=detail(i);
    }
    function locate(event) {
      const rect=svg.getBoundingClientRect();
      const pos=(event.clientX-rect.left)*width/rect.width;
      inspect(Math.round((pos-left)*(count-1)/(right-left)));
    }
    svg.addEventListener("pointermove",locate);
    svg.addEventListener("pointerdown",locate);
    svg.addEventListener("keydown",event=>{
      const next={ArrowLeft:index-1,ArrowDown:index-1,ArrowRight:index+1,ArrowUp:index+1,Home:0,End:count-1};
      if (Object.hasOwn(next,event.key)) { event.preventDefault(); inspect(next[event.key]); }
    });
    inspect(count-1);
  }

  function drawLimits(chosen) {
    const box = get("screen"), rules = window.BuckDeviceBaseline?.limits?.() || {};
    box.replaceChildren();
    box.hidden = !chosen.length || !(rules.L || rules.C);
    if (box.hidden) return;
    const en = BuckI18n.language==="en";
    box.append(el("strong",en?"Threshold check · selected records":"阈值检查 · 已选记录"));
    const checks = [["L_H","L",rules.L],["C_F","C",rules.C],
      ["rC_ohm","ESR",rules.C?.esr_increase_pct ? {increase_pct:rules.C.esr_increase_pct}:null]];
    for(const run of chosen) {
      const row = el("div"), result=run.result;
      row.append(el("strong",run.dataset?.filename || result.filename || run.id));
      if (result.diagnostics?.pann?.fault_window) {
        row.append(el("div",en?"Pre-event fit only. Review the fault waveform.":"仅拟合突变前数据，请复核故障波形。"));
        box.append(row); continue;
      }
      const review = resultQuality(result)==="需复核" || !result.quality;
      if (review) row.append(el("span",en?" · Review estimates":" · 辨识需复核"));
      for (const [key,name,rule] of checks) {
        if (!rule) continue;
        const ref=BuckDeviceBaseline.value(key);
        const {value,status}=pointFor(result,parts.find(p=>p[0]===key));
        if (!(ref>0) || status!=="estimated" || !Number.isFinite(value)) {
          row.append(el("div",name+" · "+(en?"No reliable estimate or baseline":"缺少可靠估计或正基准")));
          continue;
        }
        const delta=(value/ref-1)*100;
        const hit=delta>=rule.increase_pct-1e-8 || (rule.decrease_pct && delta<=-rule.decrease_pct+1e-8);
        const label=hit ? (review ? (en?"Review crossing":"达到阈值，待复核") : (en?"Threshold reached":"达到阈值")) :
          (en?"Within limits":"未达阈值");
        const bound=(rule.decrease_pct?"−"+rule.decrease_pct+"% / ":"")+"+"+rule.increase_pct+"%";
        row.append(el("div",name+" "+(delta>0?"+":"")+fmt(delta,4)+"% · "+bound+" · "+label,hit?"exceeded":""));
      }
      box.append(row);
    }
  }

  function draw() {
    const group = combined && !local ? get("group").value : "";
    if (group!==recordGroup) {
      recordGroup=group;
      visibleRuns=group ? runs.filter(run=>groupOf(run)===group || /^H00_T00[_.]/i.test(filename(run)))
        .sort((a,b)=>Number(stageInfo(a)[2])-Number(stageInfo(b)[2])) : runs;
      records.replaceChildren();
      for (const run of visibleRuns) checkbox(records,run.id,recordLabel(run),!excluded.has(run.id));
    }
    const chosen=visibleRuns.filter(run=>!excluded.has(run.id));
    get("split").setAttribute("aria-pressed",String(!combined));
    get("combined").setAttribute("aria-pressed",String(combined));
    get("parameters").hidden=combined;
    get("files").hidden=Boolean(local);
    get("group").hidden=!combined || Boolean(local) || get("group").options.length<2;
    get("local-source").hidden=!local;
    get("report-note").hidden=Boolean(local);
    get("local-name").textContent=local?.name || "";
    get("local-error").hidden=!fileError;
    get("local-error").textContent=fileError ? tr("请打开含 stage,L_uH,C_uF 的趋势表，电感量和电容量须为正数。") : "";
    for (const box of choices.querySelectorAll("input")) box.disabled = !box.checked && selected.size>=2;
    get("selected").textContent = [...selected].map(key=>key.split("_")[0]).join(" + ") || "0 / 2";
    get("count").textContent = chosen.length+" / "+visibleRuns.length;
    get("all").disabled = chosen.length===visibleRuns.length;
    get("none").disabled = !chosen.length;
    const hint = local ? "本地预览按文件行序显示，不写入设备记录或参与阈值检查。" :
      !runs.length ? "当前设备和方法下暂无辨识记录。" : !chosen.length ? "请至少勾选一条 CSV 辨识记录。" :
      !combined && !selected.size ? "请勾选要显示的参数。" : chosen.length===1 ? "再选一条记录即可查看变化。" :
      group ? "按文件名中的阶段排序，包含已勾选的健康基准。" : "横轴为辨识顺序，从早到晚。";
    get("hint").textContent=tr(hint);
    drawLimits(local?[]:chosen);
    charts.replaceChildren();
    plotWidth=charts.clientWidth;
    if (combined) {
      const rows=local?.rows || chosen;
      if (rows.length) drawCombined(rows);
    } else if (chosen.length) {
      for (const key of selected) drawChart(parts.find(part=>part[0]===key),chosen);
    }
  }

  function resetFile() {
    ++request;
    local=null;
    fileError=false;
  }
  get("split").onclick=()=>{resetFile(); combined=false; draw();};
  get("combined").onclick=()=>{combined=true; draw();};
  get("group").onchange=draw;
  get("local-clear").onclick=()=>{resetFile(); draw();};
  get("local-open").onclick=()=>get("local-file").click();

  // A local summary is a preview only. Never insert its rows into the experiment catalog.
  function parseTrend(text) {
    const lines=text.trim().split(/\r?\n/);
    const cells=line=>line.split(",").map(v=>v.trim().replace(/^"(.*)"$/,"$1"));
    const header=cells(lines.shift()).map(v=>v.replace(/[µμ]/g,"u"));
    if (header.join(",")!=="stage,L_uH,C_uF" || !lines.length || lines.length>5000) throw Error();
    const labels=new Set();
    return lines.map(line=>{
      const [stage,L,C,...extra]=cells(line);
      const values=[L,C].map(Number);
      if (!stage || labels.has(stage) || extra.length || !values.every(v=>Number.isFinite(v) && v>0)) throw Error();
      labels.add(stage);
      return {stage,values};
    });
  }
  get("local-file").onchange=async event=>{
    const file=event.target.files[0];
    if (!file) return;
    event.target.value="";
    const version=++request;
    try {
      if (file.size>1024*1024) throw Error();
      const rows=parseTrend(await file.text());
      if (version!==request) return;
      local={name:file.name,rows};
      fileError=false;
      combined=true;
    } catch {
      if (version!==request) return;
      local=null;
      fileError=true;
    }
    draw();
  };

  choices.addEventListener("change",({target:box})=>{
    if (box.checked && selected.size>=2) { box.checked=false; return; }
    if (box.checked) selected.add(box.value); else selected.delete(box.value);
    draw();
  });
  records.addEventListener("change",({target:box})=>{
    if (box.checked) excluded.delete(box.value); else excluded.add(box.value);
    draw();
  });
  function checkAll(checked) {
    for (const box of records.querySelectorAll("input")) {
      box.checked=checked;
      if (checked) excluded.delete(box.value); else excluded.add(box.value);
    }
    draw();
  }
  get("all").onclick=()=>checkAll(true);
  get("none").onclick=()=>checkAll(false);
  new ResizeObserver(()=>{
    if (charts.clientWidth && charts.clientWidth!==plotWidth) draw();
  }).observe(charts);
  function render(nextScope,nextMethod,rows) {
    if (nextScope!==scope || nextMethod!==method) {
      resetFile();
      get("group").value="";
      excluded.clear();
      scope=nextScope;
      method=nextMethod;
      catalog=null;
    }
    if (catalog!==rows || language!==BuckI18n.language) {
      catalog=rows;
      language=BuckI18n.language;
      runs=[...rows].reverse();
      const groups=get("group"), previous=groups.value;
      const names=[...new Set(runs.map(groupOf).filter(group=>group?.startsWith("M")))].sort();
      groups.replaceChildren(new Option(tr("所选记录 · 按辨识时间"),""));
      for (const group of names) {
        const name=BuckScenarios.maintenanceById[group];
        groups.add(new Option([group,name && tr(name),tr("按阶段")].filter(Boolean).join(" · "),group));
      }
      if (names.includes(previous)) groups.value=previous;
      choices.replaceChildren();
      for (const [key,,,label,unit] of parts) checkbox(choices,key,tr(label)+" ("+unit+")",selected.has(key));
      recordGroup=null;
    }
    draw();
  }
  function clearWorkspace() {
    resetFile();
    scope=undefined; catalog=null; recordGroup=null; runs=[]; visibleRuns=[];
    records.replaceChildren(); charts.replaceChildren(); get("screen").replaceChildren();
    get("screen").hidden=true; get("local-source").hidden=true;
    get("local-name").textContent=""; get("group").replaceChildren();
    get("count").textContent="0 / 0";
  }
  return {render,clearWorkspace,hide:()=>{resetFile(); charts.replaceChildren();}};
}
