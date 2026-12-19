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
  function evidence(snapshot) {
    const waves=snapshot.waves.map(row => {
      if (!row) return null;
      const s=row.summary || {};
      return {...source(row), ...(row.model_reference ? {model_reference:row.model_reference} : {}), rows:s.rows, start_s:s.start_s, end_s:s.end_s,
        current_rms_A:s.current?.rms, current_min_A:s.current?.min, current_max_A:s.current?.max,
        voltage_mean_V:s.voltage?.mean, voltage_min_V:s.voltage?.min, voltage_max_V:s.voltage?.max, mean_duty:s.pwm?.mean_duty,
        display_envelope:displayEnvelope(row.chart)};
    });
    const runs=snapshot.runs.map(row => row ? {...source(row), method:row.method, mode:row.mode,
      current_rmse_A:row.metrics?.current_rmse_A, voltage_rmse_V:row.metrics?.voltage_rmse_V,
      current_nrmse_pct:row.metrics?.current_nrmse_pct, voltage_nrmse_pct:row.metrics?.voltage_nrmse_pct,
      quality:row.quality, review_reasons:row.review_reasons, pann_completed_epochs:row.pann_completed_epochs,
      pann_stop_reason:row.pann_stop_reason, pann_fit_end_s:row.pann_fit_end_s} : null);
    const {manual, manual_label, reference_healthy, diagnosis}=snapshot.assessment;
    return {workspace:snapshot.workspace, waves, runs, parameters:snapshot.parameters.map(
      ({key,label,unit,baseline,a,b,statusA,statusB}) => ({key,label,unit,baseline,a,b,statusA,statusB})),
      assessment:{manual,manual_label,reference_healthy,diagnosis,
        candidate_labels:(diagnosis?.candidates || []).map(code => tr(BuckFault.candidates[code] || code))}};
  }
  async function diagnose({waveA, waveB, signal, workspaceId}) {
    const data=new FormData();
    for (const [side,wave] of [["a",waveA],["b",waveB]]) {
      signal?.throwIfAborted();
      if (BuckDevices.current().id !== workspaceId) throw new DOMException("Workspace changed","AbortError");
      if (!wave?.mapping?.pwm) throw new Error(tr("请为两份波形都映射实际 PWM 门极列。"));
      const file=wave.file || await BuckDevices.loadFile(wave.id);
      if (await csvDigest(file) !== wave.sha256) throw new Error(tr("所选波形已不可用，请重新选择。"));
      data.append("file_"+side,file,wave.filename);
      data.append("mapping_"+side,JSON.stringify(wave.mapping));
    }
    signal?.throwIfAborted();
    return api("/api/comparisons/diagnose",{method:"POST",body:data,signal,timeout:CSV_TIMEOUT_MS});
  }
  function explain(snapshot,{signal}={}) {
    signal?.throwIfAborted();
    const summary=evidence(snapshot);
    const pairNames=records=>records.map(r=>r?.filename || "—").join(" → ");
    const question=[tr("请解释所选记录的对比结果。"),summary.workspace.name,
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
