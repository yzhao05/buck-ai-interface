/* L/C knowledge references are versioned with the device, never sent as circuit parameters. */
"use strict";
function createBaselineManuals() {
  const panel = $("baseline-manuals"), controls = {};
  const text = (zh,en) => BuckI18n.language==="en" ? en : zh;
  const types = ["L","C"];
  let catalog = null;
  function build(kind, saved) {
    const section = document.createElement("div");
    panel.append(section);
    const unit = kind==="L" ? "µH" : "µF";
    function field(name, label, number=false, parent=section) {
      const row=document.createElement("label"), input=document.createElement(number?"input":"select");
      input.id="manual-"+kind+"-"+name;
      if (number) {
        input.type="number"; input.step="any"; input.min="0.000001"; input.max=name==="drop"?"100":"10000";
        input.required=true;
      }
      row.append(label,input); parent.append(row);
      return input;
    }
    const manual=field("source",kind+" · "+text("知识库手册","Knowledge base manual"));
    manual.add(new Option(text("不使用手册","No manual"),""));
    for(const m of catalog[kind]) manual.add(new Option(m.title,m.id));
    const details=document.createElement("div");
    details.className="manual-settings"; section.append(details);
    const note=document.createElement("p"); note.className="field-note"; details.append(note);
    const part=field("part",text("料号与标称值","Part and nominal value"),false,details);
    const apply=document.createElement("button");
    apply.type="button"; apply.className="text-button";
    apply.textContent=text("将标称值填入基准","Use nominal value as baseline"); details.append(apply);
    const basis=field("basis",text("阈值依据","Threshold source"),false,details);
    basis.add(new Option(text("工程预警 · 可调整","Engineering alert · editable"),"engineering"));
    const limits=document.createElement("div"); limits.className="manual-limits"; details.append(limits);
    const drop=field("drop",kind+text(" 下降 (%)"," decrease (%)"),true,limits);
    const rise=field("rise",kind+text(" 增长 (%)"," increase (%)"),true,limits);
    const esr=kind==="C"?field("esr",text("ESR 增长 (%)","ESR increase (%)"),true,limits):null;
    const hint=document.createElement("p"); hint.className="field-note"; details.append(hint);
    const ref=() => catalog[kind].find(x=>x.id===manual.value);
    const selected=() => ref()?.parts.find(p=>p.id===part.value);
    const baseField=$("baseline-"+kind+"_u"+(kind==="L"?"H":"F"));
    function describe() {
      const p=selected(), m=ref();
      if (!m) return;
      apply.hidden=!p;
      note.textContent=m.file+" · "+(p?.locator || m.locator)+" — "+m.note;
      hint.textContent=(basis.value==="engineering" ?
        text("工程预警值，需按实测工况确认。出厂容差和饱和降感不等同于老化。","Confirm alert limits under operating conditions. Tolerance and saturation are not aging limits.") :
        text("FR-A 耐久试验按初始实测容量比较，须核对额定电压和试验条件。","FR-A endurance uses initial measured capacitance. Check rated voltage and test conditions."))+
        (esr?text(" ESR 增长仅为工程预警。"," ESR growth is an engineering alert only."):"");
    }
    function preset() {
      const value={engineering:20,fra_low:30,fra_standard:25}[basis.value];
      drop.value=rise.value=value;
      drop.readOnly=rise.readOnly=basis.value!=="engineering";
      describe();
    }
    function partChanged() {
      const p=selected();
      basis.options.length=1;
      if (manual.value==="02" && kind==="C") {
        if (!p?.voltage || p.voltage<=10) basis.add(new Option("FR-A · 6.3–10 V · ±30%","fra_low"));
        if (!p?.voltage || p.voltage>10) basis.add(new Option("FR-A · >10 V · ±25%","fra_standard"));
      }
      basis.value=basis.options[1] && p?.voltage ? basis.options[1].value : "engineering";
      preset();
    }
    function change() {
      const m=ref();
      details.hidden=!m;
      for (const input of details.querySelectorAll("input,select,button")) input.disabled=!m;
      if (!m) return;
      part.replaceChildren(new Option(text("沿用设备实测基准","Keep measured baseline"),""));
      for(const p of m.parts) part.add(new Option(p.name+" · "+p.value+" "+unit+(p.voltage?" · "+p.voltage+" V":""),p.id));
      part.parentElement.hidden=!m.parts.length;
      if (esr) esr.value=100;
      partChanged();
    }
    manual.onchange=change;
    part.onchange=partChanged;
    basis.onchange=preset;
    apply.onclick=()=>{
      if (!selected()) return;
      baseField.value=selected().value;
      baseField.dispatchEvent(new Event("input",{bubbles:true}));
      if (basis.value!=="engineering") { basis.value="engineering"; preset(); }
    };
    manual.value=saved?.manual_id || "";
    change();
    if(saved && ref()){
      part.value=saved.part_id || ""; partChanged();
      basis.value=saved.basis || "engineering"; preset();
      drop.value=saved.decrease_pct; rise.value=saved.increase_pct;
      if(esr) esr.value=saved.esr_increase_pct ?? 100;
    }
    controls[kind]=()=>manual.value?{manual_id:manual.value, part_id:part.value||null,
      basis:basis.value, decrease_pct:drop.valueAsNumber, increase_pct:rise.valueAsNumber,
      ...(esr?{esr_increase_pct:esr.valueAsNumber}:{})}:null;
  }
  function render(data, saved) {
    panel.replaceChildren();
    const valid = types.every(k => Array.isArray(data?.[k]) && data[k].every(m =>
      m?.id && Array.isArray(m.parts) && m.parts.every(p=>p?.id)) &&
      (!saved?.[k] || data[k].some(m=>m.id===saved[k].manual_id &&
        (!saved[k].part_id || m.parts.some(p=>p.id===saved[k].part_id)))));
    if (valid) {
      catalog=data;
      try {
        for (const k of types) build(k,saved?.[k]);
        return;
      } catch (error) {
        console.warn("Could not display baseline manuals",error.name);
      }
    }
    // Omit manuals on save so a broken catalogue cannot clear stored limits.
    catalog=null;
    panel.replaceChildren(text("手册不可用，原有选择会保留。","Manuals unavailable. Saved references will be retained."));
  }
  const values=()=>catalog?Object.fromEntries(types.map(k=>[k,controls[k]()])):undefined;
  document.addEventListener("buck-language-change",()=>{if(catalog) render(catalog,values());});
  return {render, values, reset(){catalog=null;panel.replaceChildren();}};
}
