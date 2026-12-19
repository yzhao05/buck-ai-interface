/* Read-only catalogue. Only the first expansion needs a backend request. */
"use strict";
document.addEventListener("DOMContentLoaded", () => {
  const panel = document.getElementById("fault-library");
  if (!panel) return;
  const get = id => document.getElementById("fault-library-"+id);
  const component=get("component"), search=get("search"), results=get("results");
  const count=get("count"), reset=get("reset"), retry=get("retry");
  const order = ["capacitor","inductor","mosfet","diode","gate_driver","load"];
  const types = {fault:"故障", parameter_step:"参数突变", operating_change:"工况变化"};
  const componentAliases = {mosfet:["MOS 管"], diode:["二极管","diode"], gate_driver:["驱动","驱动器","gate drive"]};
  const fields = [
    ["mechanism","物理机理"], ["support","支持证据"], ["contradiction","反向证据"],
    ["alternatives","易混淆工况"], ["verify","进一步验证"]
  ];
  const label = (row,key) => row[BuckI18n.language==="en" ? key+"_en" : key] || row[key];
  const fold = text => text.normalize("NFKC").toLowerCase().replace(/[\s_\-–·]/g,"");
  let entries=null, request=null, source=null;

  function element(tag,text) {
    const item=document.createElement(tag);
    item.textContent=text;
    return item;
  }
  function matches() {
    const rows=entries.filter(row=>!component.value || row.component===component.value);
    const query=fold(search.value);
    if (!query) return rows;
    // Component queries include parameter steps. A "fault" qualifier selects F cases only.
    const prefix=query.replace(/(?:故障|faults?)$/,"");
    if (!prefix) return rows.filter(row=>row.case_type==="fault");
    const parts=row=>[row.component,row.component_name,row.component_name_en,...(componentAliases[row.component] || [])];
    const category=entries.find(row=>parts(row).some(name=>fold(name)===prefix));
    if (category) return rows.filter(row=>row.component===category.component && (query===prefix || row.case_type==="fault"));
    const type=Object.keys(types).find(key=>types[key]===query || fold(key)===query);
    if (type) return rows.filter(row=>row.case_type===type);
    // A case mentioned in a different entry's counterevidence must not override a direct lookup.
    const number=query.match(/^(?:fault)?([fct])(\d{1,2})$/);
    if (number) return rows.filter(row=>fold(row.fault_id)===number[1]+number[2].padStart(2,"0"));
    const terms=search.value.trim().split(/\s+/).map(fold).filter(Boolean);
    const fieldsMatch = values => {
      const text=fold(values.join(" | "));
      return terms.every(term=>text.includes(term));
    };
    const names=row=>[row.fault_id,row.id,row.code,row.name,row.name_en,...row.aliases];
    // Filter a direct hit by the selected component even when that leaves zero results.
    // A contrast case or a verification suggestion is not an alias for this case.
    const direct=entries.filter(row=>names(row).some(value=>fold(value)===query));
    if (direct.length) return direct.filter(row=>rows.includes(row));
    return rows.filter(row=>fieldsMatch([...names(row),...parts(row),
      types[row.case_type],row.case_type,row.mechanism,row.mechanism_en,row.support,row.support_en]));
  }
  function render() {
    if (!entries) return;
    const rows=matches();
    count.textContent=(rows.length ? tr("匹配案例") : tr("没有匹配的案例"))+" · "+rows.length+" / "+entries.length;
    reset.hidden=!component.value && !search.value;
    const open = new Set(Array.from(results.querySelectorAll("details[open]"),item=>item.dataset.id));
    const content=document.createDocumentFragment();
    for (const key of order) {
      const group=rows.filter(row=>row.component===key);
      if (!group.length) continue;
      const section=document.createElement("section");
      section.dataset.component=key;
      section.append(element("h3",label(group[0],"component_name")+" · "+group.length));
      for (const row of group) {
        const entry=document.createElement("details");
        entry.dataset.id=row.fault_id;
        entry.open=open.has(row.fault_id);
        const summary=element("summary",row.fault_id+" · "+label(row,"name"));
        summary.append(element("small",tr(types[row.case_type])));
        const details=document.createElement("dl");
        for (const [field,title] of fields) {
          const text=label(row,field);
          if (text) details.append(element("dt",tr(title)),element("dd",text));
        }
        entry.append(summary,details);
        section.append(entry);
      }
      content.append(section);
    }
    results.replaceChildren(content);
    results.scrollTop=0;
  }
  function options() {
    const selected=component.value;
    component.replaceChildren(new Option(tr("全部元件"),""));
    if (!entries) return;
    for (const key of order) {
      const group=entries.filter(row=>row.component===key);
      if (group.length) component.add(new Option(label(group[0],"component_name")+" ("+group.length+")",key));
    }
    component.value=selected;
    render();
  }
  async function load() {
    if (!panel.open || entries || request) return;
    const pending=new AbortController();
    request=pending;
    source=base;
    retry.hidden=true;
    ui(count,"正在读取故障知识库…");
    try {
      const data=await api("/api/knowledge/faults",{signal:pending.signal,timeout:15000});
      if (!Array.isArray(data.entries) || !data.entries.length || !data.entries.every(row=>
        order.includes(row.component) && Object.hasOwn(types,row.case_type) &&
        ["id","fault_id","code","name","name_en","component_name","component_name_en"].every(key=>typeof row[key]==="string") &&
        Array.isArray(row.aliases) && row.aliases.every(alias=>typeof alias==="string"))) throw new Error("Invalid fault catalogue");
      if (pending!==request || base!==source) return;
      entries=data.entries;
      component.disabled=search.disabled=false;
      options();
    } catch {
      if (pending!==request || base!==source) return;
      ui(count,"无法读取故障知识库，请检查后端连接和访问权限。");
      retry.hidden=false;
    } finally {
      if (request===pending) request=null;
    }
  }
  panel.addEventListener("toggle",load);
  component.addEventListener("change",render);
  search.addEventListener("input",render);
  reset.addEventListener("click",()=>{
    search.value=component.value="";
    render();
    search.focus();
  });
  retry.addEventListener("click",load);
  document.addEventListener("buck-language-change",options);
  // The catalogue belongs to the connected backend. Discard any late response after switching.
  document.getElementById("settings-form")?.addEventListener("submit",()=>{
    if (source===null || source===base) return;
    request?.abort();
    request=entries=source=null;
    search.value="";
    component.disabled=search.disabled=reset.hidden=retry.hidden=true;
    results.replaceChildren();
    options();
    panel.open=false;
  });
});
