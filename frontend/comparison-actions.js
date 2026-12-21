/* Read-only operations on the displayed selections, independent of the active fit form. */
"use strict";
window.BuckComparisonActions = (() => {
  const channelFields = ["time", "current", "voltage", "pwm", "time_unit", "current_unit", "voltage_unit"];
  function source(row) {
    return {id:row.id, filename:row.filename, sha256:row.sha256 || "",
      signals:row.mapping ? channelFields.map(k => row.mapping[k] ?? null) : []};
  }
  function displayEnvelope(chart) {
    if (!chart?.time_s || chart.time_s.length < 2) return [];
    const t=chart.time_s, start=t[0], end=t[t.length-1], bands=[];
    const width=(end-start)/8;
    if (!(width>0)) return [];
    for (let i=0;i<t.length;i++) {
      const slot=Math.min(7,Math.floor((t[i]-start)/width));
      const current=chart.current_A[i], voltage=chart.voltage_V[i];
      const band=bands[slot];
      if (band) {
        band.current_min_A=Math.min(band.current_min_A,current);
        band.current_max_A=Math.max(band.current_max_A,current);
        band.voltage_min_V=Math.min(band.voltage_min_V,voltage);
        band.voltage_max_V=Math.max(band.voltage_max_V,voltage);
      } else bands[slot]={start_s:start+slot*width,end_s:start+(slot+1)*width,
        current_min_A:current,current_max_A:current,voltage_min_V:voltage,voltage_max_V:voltage};
    }
    return bands.filter(Boolean);
  }
  function runEvidence(row) {
    return {...source(row), method:row.method, mode:row.mode,
      current_rmse_A:row.metrics?.current_rmse_A, voltage_rmse_V:row.metrics?.voltage_rmse_V,
      current_nrmse_pct:row.metrics?.current_nrmse_pct, voltage_nrmse_pct:row.metrics?.voltage_nrmse_pct,
      quality:row.quality, review_reasons:row.review_reasons, pann_completed_epochs:row.pann_completed_epochs,
      pann_stop_reason:row.pann_stop_reason, pann_fit_end_s:row.pann_fit_end_s};
  }
  function evidence(snapshot) {
    const waves=snapshot.waves.map(row => {
      if (!row) return null;
      const s=row.summary || {};
      return {...source(row), ...(row.model_reference ? {model_reference:row.model_reference} : {}), rows:s.rows, start_s:s.start_s, end_s:s.end_s,
        current_rms_A:s.current?.rms, current_min_A:s.current?.min, current_max_A:s.current?.max,
        voltage_mean_V:s.voltage?.mean, voltage_min_V:s.voltage?.min, voltage_max_V:s.voltage?.max, mean_duty:s.pwm?.mean_duty,
        display_envelope:displayEnvelope(row.chart)};
    });
    const runs=snapshot.runs.map(row => row ? runEvidence(row) : null);
    const {manual, manual_label, reference_healthy, diagnosis}=snapshot.assessment;
    return {workspace:snapshot.workspace, waves, runs, parameters:snapshot.parameters.map(
      ({key,label,unit,baseline,a,b,statusA,statusB}) => ({key,label,unit,baseline,a,b,statusA,statusB})),
      assessment:{manual,manual_label,reference_healthy,diagnosis,
        candidate_labels:(diagnosis?.candidates || []).map(code => tr(BuckFault.candidates[code] || code))}};
  }
  // Only the local backend needs the hashes and mappings for its independent A/B check.
  function pannPair({waves,runs,parameters,assessment}) {
    const record=(row,i)=>({...row,id:i===0 ? "A" : "B",filename:""});
    return {workspace:{id:"",name:""},waves:waves.map(source).map(record),
      runs:runs.map((row,i)=>({...record(runEvidence(row),i),train_end_s:row.train_end_s,pwm_source:row.pwm_source})),
      parameters:parameters.map(({key,label,unit,a,b,statusA,statusB})=>({key,label,unit,a,b,statusA,statusB})),
      assessment:{reference_healthy:assessment.reference_healthy===true}};
  }
  async function diagnose({waveA, waveB, signal, workspaceId, useAgent, pann}) {
    const data=new FormData();
    signal?.throwIfAborted();
    if (BuckDevices.current().id !== workspaceId) throw new DOMException("Workspace changed","AbortError");
    if (!waveA?.mapping?.pwm || !waveB?.mapping?.pwm) throw new Error(tr("请为两份波形都映射实际 PWM 门极列。"));
    if (useAgent) {
      data.append("use_agent","true");
      data.append("agent_language",BuckI18n.language);
    }
    // Local fusion uses the selected pair even when model review is disabled.
    if (pann) data.append(useAgent ? "agent_pair" : "pann_pair",JSON.stringify(pannPair(pann)));
    return BuckDevices.comparisonRequest("diagnose",[waveA,waveB],data,
      {signal,timeout:useAgent ? BuckFault.agentTimeout : CSV_TIMEOUT_MS});
  }
  function explain(snapshot,{signal}={}) {
    signal?.throwIfAborted();
    const summary=evidence(snapshot);
    const pairNames=records=>records.map(r=>r?.filename || "—").join(" → ");
    const prompt=summary.assessment.diagnosis?.v2?.version==="V2"
      ? "请解释 V2 诊断结论和证据，保留已有判断及不确定性。"
      : "请解释所选记录的对比结果。";
    const question=[tr(prompt),summary.workspace.name,
      summary.waves.length ? tr("波形对比")+" · "+pairNames(summary.waves) : "",
      summary.runs.length ? tr("辨识记录")+" · "+pairNames(summary.runs) : ""].filter(Boolean).join("\n");
    return sendMessage(question,{deviceComparison:summary,signal});
  }
  async function exportReport(snapshot,{signal}={}) {
    signal?.throwIfAborted();
    const exported_at=new Date().toISOString(), comparison=evidence(snapshot);
    const charts=snapshot.waves.map(row => {
      if (!row?.chart) return null;
      const {time_s,current_A,voltage_V,pwm}=row.chart;
      return {time_s,current_A,voltage_V,pwm};
    });
    const language=BuckI18n.language;
    const pdf=await api("/api/reports/comparison/pdf",{method:"POST",asBlob:true,signal,
      body:{language,exported_at,comparison,charts}});
    signal?.throwIfAborted();
    const stamp=exported_at.replace(/[^0-9]/g,"").slice(0,17);
    const stem="buck-comparison-"+stamp;
    const json=new Blob([JSON.stringify({format:"buck-device-comparison-v1",language,exported_at,...snapshot,
      assessment:comparison.assessment},null,2)],
      {type:"application/json;charset=utf-8"});
    const files={pdfUrl:URL.createObjectURL(pdf), jsonUrl:URL.createObjectURL(json), pdfName:stem+".pdf", jsonName:stem+".json"};
    const link=document.createElement("a");
    link.href=files.pdfUrl; link.download=files.pdfName; link.click();
    return files;
  }
  return {diagnose,explain,exportReport};
})();
