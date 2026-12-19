/* Both diagnosis entry points render the server's measurements and candidate evidence. */
"use strict";
const BuckFaultEvidence = (() => {
  const rendered=new WeakMap();
  const metrics = [
    ["current_mean_A", "平均电流", "A"], ["voltage_mean_V", "平均电压", "V"],
    ["current_peak_A", "最大电流", "A"], ["current_min_A", "最小电流", "A"],
    ["voltage_peak_V", "最大电压", "V"], ["voltage_min_V", "最小电压", "V"],
    ["current_pp_A", "电流峰峰值", "A"], ["voltage_pp_V", "电压峰峰值", "V"],
    ["current_ripple_A", "电流分位差", "A"], ["voltage_ripple_V", "电压分位差", "V"],
    ["on_slope_A_per_us", "门极高电平电流斜率", "A/µs"],
    ["off_slope_A_per_us", "门极低电平电流斜率", "A/µs"],
    ["dv_di_ohm", "平台 ΔVo/ΔiL", "Ω"], ["duty_pct", "占空比", "%"], ["gate_edges", "门极跳变次数", ""]
  ];
  const recoveryLabels = {
    recovered:"波形偏差已回落", persistent:"波形偏差持续至记录结束",
    insufficient_data:"后续数据不足，无法判断偏差是否回落", no_event:"未检测到持续偏差"
  };
  const scopes = {
    matched:"以下为工况 C 仿真库的候选解释，仍需验证。",
    ambiguous:"有多种可能解释，现有波形不能唯一定位。",
    out_of_domain:"当前工况超出知识库的校准范围。",
    too_distant:"波形与校准样本差异较大，暂无可靠匹配。",
    insufficient:"可比较的波形证据不足，暂不匹配故障。",
    quiet:"未检测到持续偏差。"
  };
  function node(tag, text, cls) {
    const el=document.createElement(tag);
    if (text!==undefined) el.textContent=text;
    if (cls) el.className=cls;
    return el;
  }
  function number(n) {
    return Number.isFinite(n) ? fmt(n,5) : "—";
  }
  function windowTable(key, label, segment, expanded) {
    const {start_s,end_s,cycles,observed,reference,delta}=segment;
    const details=node("details");
    details.dataset.window=key;
    details.open=expanded;
    const title=node("summary",tr(label));
    title.append(node("small",fmt(start_s*1e6,6)+"–"+fmt(end_s*1e6,6)+" µs · "+number(cycles)+" "+tr("个周期")));
    const wrapper=node("div",undefined,"fault-table-wrap");
    const table=node("table");
    table.setAttribute("aria-label",tr(label));
    const header=table.createTHead().insertRow();
    for (const name of ["特征","健康参考","待测值","待测 − 参考"]) {
      const th=node("th",tr(name));
      th.scope="col"; header.append(th);
    }
    const rows=table.createTBody();
    for (const [field,name,unit] of metrics) {
      const row=rows.insertRow();
      row.dataset.feature=field;
      const th=node("th",tr(name)+(unit ? " ("+unit+")" : ""));
      th.scope="row"; row.append(th);
      for (const values of [reference,observed,delta]) row.insertCell().textContent=number(values?.[field]);
    }
    wrapper.append(table);
    details.append(title,wrapper);
    return details;
  }
  function waveFeatures(box, data) {
    const section=node("section",undefined,"fault-features");
    section.append(node("h4",tr("波形物理特征")));
    const r=data.recovery;
    if (r && Object.hasOwn(recoveryLabels,r.status)) {
      const parts=[tr(recoveryLabels[r.status])];
      if (r.status!=="no_event") {
        if (Number.isFinite(r.abnormal_cycles) && Number.isFinite(r.observed_cycles))
          parts.push(tr("异常周期 / 观测周期")+" "+r.abnormal_cycles+" / "+r.observed_cycles);
        if (Number.isFinite(r.recovery_count)) parts.push(tr("偏差回落次数")+" "+r.recovery_count);
        if (Number.isFinite(r.first_recovery_s)) parts.push(tr("首次回落用时")+" "+fmt(r.first_recovery_s*1e6,6)+" µs");
      }
      section.append(node("p",parts.join(" · "),"fault-recovery"));
      if (r.status!=="no_event")
        section.append(node("p",tr("连续三个完整周期未见持续偏差，记为一次回落。这不能确认器件已恢复。"),"fault-note"));
    }
    const windows=[["before","异常前"],["after","异常后"],["tail","记录末段"]].filter(([key])=>data[key]);
    if (windows.length) {
      const active=data.after ? "after" : "tail";
      for (const [key,label] of windows) section.append(windowTable(key,label,data[key],key===active));
      section.append(node("p",tr("峰峰值和 5%–95% 分位差取逐周期均值。平台 ΔVo/ΔiL 不等同于 ESR。占空比差以百分点计。横线表示数据不足。"),"fault-note"));
      if (data.after && data.tail && data.after.end_s>data.tail.start_s)
        section.append(node("p",tr("异常后与末段的时间窗有重叠。"),"fault-note"));
    }
    box.append(section);
  }
  function knowledge(box, diagnosis) {
    const {knowledge_scope:scope,knowledge_evidence:items}=diagnosis;
    if (!Object.hasOwn(scopes,scope) && !items?.length) return;
    const section=node("section",undefined,"fault-knowledge");
    section.append(node("h4",tr("故障知识库匹配")));
    if (Object.hasOwn(scopes,scope)) section.append(node("p",tr(scopes[scope]),"fault-scope"));
    for (const item of items || []) {
      const field=key=>item[BuckI18n.language==="en" ? key+"_en" : key];
      const article=node("article");
      // Keep the same labels as the menu, including results from an older knowledge snapshot.
      const name=Object.hasOwn(BuckFault.candidates,item.code) ? tr(BuckFault.candidates[item.code]) : field("name") || tr("原因待定");
      article.append(node("strong",[item.fault_id,name].filter(Boolean).join(" · ")));
      if (field("mechanism")) article.append(node("p",field("mechanism")));
      const observations=field("observations");
      if (Array.isArray(observations) && observations.length) {
        const list=node("ul");
        for (const text of observations) list.append(node("li",text));
        article.append(list);
      }
      const more=node("details");
      more.append(node("summary",tr("支持与矛盾证据、易混淆工况和验证方法")));
      for (const [key,label] of [["support","支持证据"],["contradiction","矛盾证据"],
        ["alternatives","易混淆工况"],["verify","进一步验证"]]) {
        if (!field(key)) continue;
        const line=node("p");
        line.append(node("b",tr(label)),document.createTextNode(" · "+field(key)));
        more.append(line);
      }
      if (more.childElementCount>1) article.append(more);
      section.append(article);
    }
    box.append(section);
  }
  function render(box, diagnosis) {
    // Changing the manual assessment or running an explanation must keep expanded evidence open.
    const previous=rendered.get(box);
    if (previous && previous.diagnosis===diagnosis && previous.language===BuckI18n.language) return;
    rendered.set(box,{diagnosis,language:BuckI18n.language});
    box.replaceChildren();
    if (diagnosis) {
      if (diagnosis.physical_features) waveFeatures(box,diagnosis.physical_features);
      knowledge(box,diagnosis);
    }
    box.hidden=!box.childElementCount;
  }
  return {render};
})();
