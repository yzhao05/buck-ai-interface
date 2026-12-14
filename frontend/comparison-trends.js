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
    const low = Math.min(...values), high = Math.max(...values);
    const pad = (high-low)*.14 || Math.abs(high)*.04 || 1;
    const min = Math.max(0,low-pad), max = high+pad;
    const width = Math.max(plotWidth,250), height = 154, top = 12, bottom = height-26;
    const ticks = Array.from({length:4},(_,i)=>max-i*(max-min)/3);
    let digits = 4;
    while (digits<10 && new Set(ticks.map(n=>fmt(n,digits))).size<ticks.length) digits++;
    const left = Math.max(46,Math.max(...ticks.map(n=>fmt(n,digits).length))*6.6+10);
    const right = width-18;
    const x = i => points.length===1 ? (left+right)/2 : left+i*(right-left)/(points.length-1);
    const y = value => top+(max-value)*(bottom-top)/(max-min);
    const svg = svgNode("svg",{viewBox:"0 0 "+width+" "+height,role:"slider",tabindex:0,
      "aria-label":title+" · "+tr("选择数据点"),"aria-valuemin":1,"aria-valuemax":points.length});
    box.append(svg);
    for (const value of ticks) {
      svg.append(svgNode("line",{x1:left,x2:right,y1:y(value),y2:y(value),class:"chart-grid"}),
        svgNode("text",{x:left-8,y:y(value)+3,"text-anchor":"end"},fmt(value,digits)));
    }
    const stride = Math.max(1,Math.ceil((points.length-1)/Math.max(1,Math.floor((right-left)/42))));
    for (let i=0;i<points.length;i++) {
      if (i===points.length-1 || (i%stride===0 && points.length-1-i>=stride)) {
        svg.append(svgNode("text",{x:x(i),y:height-7,"text-anchor":"middle"},String(i+1)));
      }
    }
    if (Number.isFinite(baseline)) {
      svg.append(svgNode("line",{x1:left,x2:right,y1:y(baseline),y2:y(baseline),class:"trend-reference"}));
    }
    // Break the series at missing or unobservable values.
    let d = "", move = true;
    const markers = [];
    points.forEach(({value,status},i)=>{
      if (value===null) { move=true; return; }
      d += (move?"M":"L")+x(i)+" "+y(value)+" ";
      move=false;
      const dot = svgNode("circle",{cx:x(i),cy:y(value),r:points.length>45?2:3.5,class:"trend-point "+status});
      dot.append(svgNode("title",{},recordLabel(chosen[i])+" · "+fmt(value,8)+" "+unit+" · "+tr(statuses[status])));
      markers.push(dot);
    });
    svg.append(svgNode("path",{d,fill:"none",class:"trend-series"}),...markers);
    const cursor = svgNode("line",{y1:top,y2:bottom,class:"trend-cursor"});
    svg.append(cursor);
    const readout = el("div",undefined,"trend-readout");
    box.append(readout);
    let index = -1;
    function inspect(i) {
      i = Math.max(0,Math.min(points.length-1,i));
      if (index===i) return;
      index=i;
      const run=chosen[i], {value,status}=points[i];
      const name=run.dataset?.filename || run.result.filename || run.id;
      const text=(value===null ? "—" : fmt(value,8)+" "+unit)+" · "+tr(statuses[status]);
      cursor.setAttribute("x1",x(i));
      cursor.setAttribute("x2",x(i));
      svg.setAttribute("aria-valuenow",i+1);
      svg.setAttribute("aria-valuetext",name+" · "+text);
      readout.replaceChildren(el("span",(i+1)+" · "+name),el("strong",text));
      readout.title=recordLabel(run);
    }
    function locate(event) {
      const rect=svg.getBoundingClientRect();
      const pos=(event.clientX-rect.left)*width/rect.width;
      inspect(Math.round((pos-left)*(points.length-1)/(right-left)));
    }
    svg.addEventListener("pointermove",locate);
    svg.addEventListener("pointerdown",locate);
    svg.addEventListener("keydown",event=>{
      const next={ArrowLeft:index-1,ArrowDown:index-1,ArrowRight:index+1,ArrowUp:index+1,Home:0,End:points.length-1};
      if (Object.hasOwn(next,event.key)) { event.preventDefault(); inspect(next[event.key]); }
    });
    inspect(points.length-1);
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
    const chosen = runs.filter(run=>!excluded.has(run.id));
    for (const box of choices.querySelectorAll("input")) box.disabled = !box.checked && selected.size>=2;
    get("selected").textContent = [...selected].map(key=>key.split("_")[0]).join(" + ") || "0 / 2";
    get("count").textContent = chosen.length+" / "+runs.length;
    get("all").disabled = chosen.length===runs.length;
    get("none").disabled = !chosen.length;
    const hint = !runs.length ? "当前设备和方法下暂无辨识记录。" : !chosen.length ? "请至少勾选一条 CSV 辨识记录。" :
      !selected.size ? "请勾选要显示的参数。" : chosen.length===1 ? "再选一条记录即可查看变化。" : "横轴为辨识顺序，从早到晚。";
    get("hint").textContent=tr(hint);
    drawLimits(chosen);
    charts.replaceChildren();
    plotWidth=charts.clientWidth;
    if (chosen.length) for (const key of selected) drawChart(parts.find(part=>part[0]===key),chosen);
  }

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
      excluded.clear();
      scope=nextScope;
      method=nextMethod;
      catalog=null;
    }
    if (catalog!==rows || language!==BuckI18n.language) {
      catalog=rows;
      language=BuckI18n.language;
      runs=[...rows].reverse();
      choices.replaceChildren();
      for (const [key,,,label,unit] of parts) checkbox(choices,key,tr(label)+" ("+unit+")",selected.has(key));
      records.replaceChildren();
      for (const run of runs) checkbox(records,run.id,recordLabel(run),!excluded.has(run.id));
    }
    draw();
  }
  return {render,hide:()=>charts.replaceChildren()};
}
