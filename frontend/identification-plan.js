/* Explicit, bounded chat plans. Numerical jobs still use the normal validated API. */
"use strict";
const identificationPlans=new Map();
function validFourRuns(plan){
  const pairs=['measured:weighted_integral','measured:pann','controller:weighted_integral','controller:pann'];
  return Array.isArray(plan?.runs) && plan.runs.length===4
    && plan.runs.every((run,index)=>run && `${run.pwm_source}:${run.method}`===pairs[index]);
}
function currentPlanParser(plan){return ['deepseek','gpt-6.1-terra'].includes(plan?.parser) && (plan.version===2 || (plan.version===3 && validFourRuns(plan)));}
function planRuns(plan){
  const source=plan.changes?.pwm_source;
  return plan.version===3 ? plan.runs : plan.methods.map(method=>({method,pwm_source:source&&source!=='auto'?source:plan.pwmSource}));
}
function planRunLabel(run){return `${tr(run.pwm_source==='controller'?'重建 PWM':'实测 PWM')} · ${run.method==='pann'?'PANN':tr('抗噪加权积分')}`;}
function identificationPlanSource(plan){
  if(plan.version===3)return tr("PWM 来源：实际 PWM 与控制器重建，共四组辨识");
  const source=planRuns(plan)[0]?.pwm_source;
  if(!source && !currentPlanParser(plan))return tr("PWM 来源：请查看已保存的实验结果");
  return tr(source==='measured' ? "PWM 来源：CSV 实际开关状态（已知 PWM）"
    : source==='controller' ? "PWM 来源：已知控制器重建" : "PWM 来源：沿用当前设置");
}
function validStoredIdentificationPlan(plan){
  return plan && typeof plan==='object' && ['queued','running','paused','complete','cancelled'].includes(plan.status)
    && Array.isArray(plan.methods) && plan.methods.length===2 && new Set(plan.methods).size===2
    && plan.methods.every(m=>['weighted_integral','pann'].includes(m))
    && (plan.version!==3 || validFourRuns(plan))
    && Array.isArray(plan.done) && plan.done.length<=planRuns(plan).length
    && plan.done.every((r,index)=>r && r.method===planRuns(plan)[index].method && typeof r.job_id==='string'
      && (plan.version!==3 || r.pwm_source===plan.runs[index].pwm_source))
    && plan.changes && typeof plan.changes==='object' && !Array.isArray(plan.changes)
    && (plan.filename===null || typeof plan.filename==='string');
}
function identificationPlanKey(){
  if (!activeConversation) return null;
  const device=BuckDevices.current().id;
  return `buck-plan:${base}:${conversationPrefix}:${activeConversation.id}`+(device?":"+encodeURIComponent(device):"");
}
function hostedDevicePlans(){
  const saved=$("identification-plan-state").value;
  if (!saved) return new Map();
  const parsed=JSON.parse(saved);
  return new Map(parsed?.devicePlans || [["",parsed]]);
}
function currentIdentificationPlan(){
  const key=identificationPlanKey();if(!key)return null;
  if(!identificationPlans.has(key)){
    let plan=null;
    try{plan=serverArchiveOnly() ? hostedDevicePlans().get(BuckDevices.current().id) : JSON.parse(sessionStorage.getItem(key));}catch{}
    if(!validStoredIdentificationPlan(plan))plan=null;
    if(plan && !["complete","cancelled"].includes(plan.status)){
      if(!currentPlanParser(plan)){
        plan.status="cancelled";plan.note="旧版计划已停止，请重新发送指令生成新计划。已提交的计算仍会保存到实验历史。";
      }else{plan.status="paused";plan.note="页面已恢复，请检查当前设置后继续计划。";}
    }
    identificationPlans.set(key,plan);
  }
  return identificationPlans.get(key);
}
function saveIdentificationPlan(plan){
  const key=identificationPlanKey();
  // Persist before starting a job, so refreshing cannot silently start it twice.
  if (serverArchiveOnly()){
    identificationPlans.set(key,plan);
    const device=BuckDevices.current().id, plans=hostedDevicePlans();
    plans.set(device,plan);
    $("identification-plan-state").value=JSON.stringify(plans.size===1 && !device ? plan : {devicePlans:[...plans]});
    persistConversation();
    return;
  }
  try{sessionStorage.setItem(key,JSON.stringify(plan));}
  catch{throw new Error("无法保存计划进度。请检查浏览器存储；已提交的任务请在实验历史中核对后再继续。");}
  identificationPlans.set(key,plan);
}
function renderIdentificationPlan(){
  const box=$("identification-plan");if(!box)return;
  const plan=currentIdentificationPlan();
  const finished=plan && ["complete","cancelled"].includes(plan.status);
  box.hidden=!plan || (finished && plan.dismissed===true);
  if(box.hidden)return;
  $("plan-close").hidden=!finished;
  $("plan-progress").textContent=`${tr(plan.version===3?"四组参数辨识计划":"两种方法辨识计划")} · ${plan.done.length} / ${planRuns(plan).length}`;
  $("plan-file").textContent=plan.filename || state.dataset?.filename || tr("当前 CSV");
  $("plan-source").textContent=identificationPlanSource(plan);
  $("plan-note").textContent=tr(plan.note || "正在检查 CSV 与实验条件…");
  if(plan.version===3 && plan.status==='running' && plan.done.length<4)$("plan-note").append(' '+planRunLabel(plan.runs[plan.done.length]));
  $("plan-runs").replaceChildren();
  for(const item of plan.done){
    const row=document.createElement("li");
    row.textContent=`${plan.version===3?planRunLabel(item):item.method==='pann'?'PANN':tr('抗噪加权积分')} · ${tr('已完成')}${item.report_name ? ' · '+item.report_name : ''}`;
    $("plan-runs").append(row);
  }
  $("plan-continue").hidden=plan.status!=="paused";
  $("plan-continue").disabled=historyLocked() || !state.connected;
  $("plan-cancel").hidden=["complete","cancelled"].includes(plan.status);
}
async function acceptIdentificationPlan(action,context){
  if(!currentPlanParser(action))throw new Error("计划解析版本不兼容，请更新前后端并重新发送指令。");
  if(!Array.isArray(action.methods) || action.methods.length!==2 || new Set(action.methods).size!==2 || action.methods.some(m=>!["pann","weighted_integral"].includes(m))
      || !(action.filename===null || (typeof action.filename==='string' && action.filename.length<=255 && /\.csv$/i.test(action.filename) && !/[\\/]/.test(action.filename))))throw new Error("配置操作格式无效。");
  const c=action.changes;
  if(!validConfigurationChanges(c) || !validConfigurationExtras(action))throw new Error("配置操作格式无效。");
  const selectionQuestion=executionSelectionQuestion(action.execution_selection,action.methods,
    action.version===3?['measured','controller']:[c.pwm_source==='auto'||!c.pwm_source?pwmSource():c.pwm_source],
    {allowAuto:action.version!==3&&(c.pwm_source||$('pwm-source').value)==='auto'});
  if(selectionQuestion)return selectionQuestion;
  if(action.assets?.result_id||Object.keys(action.analysis||{}).length)throw new Error('请在辨识完成后单独设置真值、诊断参考或选择历史结果。');
  if(('pwm_source' in c && !["auto","measured","controller"].includes(c.pwm_source))
      || (c.mode && !["LC","LCR","LC_RL_RC"].includes(c.mode)) || (c.pwm_source==='controller' && !['LC','LC_RL_RC'].includes(c.mode))
      || ('resistance_ohm' in c && !(typeof c.resistance_ohm==='number' && Number.isFinite(c.resistance_ohm) && c.resistance_ohm>.01 && c.resistance_ohm<=100000)))throw new Error("配置操作格式无效。");
  if(action.version===3 && (!['LC','LC_RL_RC'].includes(c.mode) || 'pwm_source' in c))throw new Error("配置操作格式无效。");
  const key=`buck-ui-action:${sessionId}:${action.id}`;
  if(sessionStorage.getItem(key))return tr("此操作已处理，未重复应用或启动。");
  const previous=currentIdentificationPlan();
  if(previous && !["complete","cancelled"].includes(previous.status))return tr("已有辨识计划，请先继续或取消该计划。");
  if(state.busy || state.syncBusy || state.job)return tr("已有任务或同步正在进行，本次未修改配置或启动新实验。");
  const active=await api('/api/jobs/active',{timeout:10000});
  if(configurationFingerprint()!==context.fingerprint)return tr("会话、数据或设置已变化，本次操作未应用。请按当前界面重新发送指令。");
  if(active.job || state.busy || state.syncBusy || state.job)return tr("已有任务或同步正在进行，本次未修改配置或启动新实验。");
  saveIdentificationPlan({...action,status:'queued',done:[],jobId:null,note:"正在检查 CSV 与实验条件…"});
  sessionStorage.setItem(key,'processed');
  toggleSection("toggle-experiment","experiment-content","实验配置",true);setIdentificationOpen(true);
  return tr(action.version===3
    ? "DeepSeek 已解析四组辨识计划：实际 PWM 和重建 PWM 分别运行加权积分、PANN。开始前检查全部条件，四份结果分别保存。"
    : "DeepSeek 已解析两种方法的执行计划：先加权积分，再 PANN。缺少条件会显示在计划卡片中，补齐后点击继续；结果分别保存在本会话。").replace("DeepSeek",action.parser==="gpt-6.1-terra"?"GPT-6.1 Terra":"DeepSeek")+'\n\n'+identificationPlanSource(action);
}
function startQueuedIdentificationPlan(){
  if(currentIdentificationPlan()?.status==='queued' && !historyLocked())void continueIdentificationPlan();
}
function affectsPlanInputs(id) {
  return !id.startsWith('seed-') && !['fit-method','selected-result','chat-images','chat-pdf','controller-image','reasoning-mode'].includes(id);
}
function planInputs(){
  return JSON.stringify({sha256:state.dataset?.sha256,mapping:state.mapping,
    fields:experimentFields.filter(affectsPlanInputs).map(id=>[id,$(id).value])});
}
function planInputsMatch(saved){
  const current=planInputs();
  if(saved===current)return true;
  try{
    const previous=JSON.parse(saved);
    // Older fingerprints also stored the chat mode or CircuitFit-only starting values.
    previous.fields=previous.fields.filter(([id])=>affectsPlanInputs(id));
    return JSON.stringify(previous)===current;
  }catch{return false;}
}
async function continueIdentificationPlan(){
  const plan=currentIdentificationPlan();
  if(!plan || !['queued','paused'].includes(plan.status) || historyLocked())return;
  if(!currentPlanParser(plan)){
    plan.status='cancelled';plan.note="旧版计划已停止，请重新发送指令生成新计划。已提交的计算仍会保存到实验历史。";
    saveIdentificationPlan(plan);renderIdentificationPlan();return;
  }
  const owner=identificationPlanKey();
  const batch=taskBatch;
  state.planRunning=true;plan.status='running';plan.note="正在检查 CSV 与实验条件…";
  try{
    saveIdentificationPlan(plan);controls();
    toggleSection('toggle-experiment','experiment-content','实验配置',true);setIdentificationOpen(true);
    if(!state.connected)throw new Error("请先连接分析后端。");
    // Once a job has been submitted, reject edits before asking for new circuit
    // confirmation or validating a different configuration.
    if((plan.inputs || plan.done.length || plan.jobId) && !planInputsMatch(plan.inputs))throw new Error("计划的数据或参数已更改。请恢复原设置，或取消计划后重新发出指令。");
    const c=plan.changes;
    if((c.mode || $('fit-mode').value)==='FULL_STAGE')throw new Error(tr('七参数模式不支持加权积分与 PANN 的批量对照。运行两种方法前请明确选择简化模型。'));
    if(!plan.done.length && !plan.jobId && !plan.settingsApplied){
      if(!validConfigurationChanges(c)||plan.assets?.result_id||Object.keys(plan.analysis||{}).length)throw new Error('配置操作格式无效。');
      const context={fingerprint:configurationFingerprint()};
      context.catalog=await configurationCatalog({includeRemote:Boolean(plan.filename||plan.assets?.csv_id)});
      batch.controller.signal.throwIfAborted();
      addLocalCsvSelections(context.catalog,plan);
      const action={...plan,assets:{...plan.assets}};
      if(plan.filename&&!action.assets.csv_id&&state.dataset?.filename.toLowerCase()!==plan.filename.toLowerCase()){
        const candidates=[...context.catalog.values()].filter(item=>item.kind==='csv'&&item.name.toLowerCase()===plan.filename.toLowerCase());
        if(candidates.length>1)throw new Error('找到同名但内容不同的 CSV。请在历史 CSV 列表中明确选择文件，再继续计划。');
        if(context.catalog.incomplete)throw new Error('历史 CSV 查询不完整。请手动选择目标 CSV，再继续计划。');
        if(!candidates.length)throw new Error('没有找到指定 CSV。请上传或从历史列表选择计划中的文件，再点击继续。');
        action.assets.csv_id=candidates[0].id;
      }
      if(plan.filename&&action.assets.csv_id&&context.catalog.get(action.assets.csv_id)?.name.toLowerCase()!==plan.filename.toLowerCase())throw new Error('文件名与所选 CSV 不一致，请重新选择。');
      if(!state.dataset&&!action.assets.csv_id){toggleSection('toggle-import','import-content','导入波形',true);throw new Error('请先上传 CSV；本次未启动实验。');}
      const staged=await prepareConfigurationExtras(action,context);
      batch.controller.signal.throwIfAborted();
      await applyConfigurationExtras(action,staged);
      applyConfigurationChanges(c,{resetConfirmation:Boolean(staged.dataset||staged.mappingChanged||staged.imageChanged)});controls();persistConversation();
      plan.settingsApplied=true;
      if(plan.version===3)$('pwm-source').value=plan.runs[0].pwm_source;
    }
    if(!state.dataset){toggleSection('toggle-import','import-content','导入波形',true);throw new Error('请先上传 CSV；本次未启动实验。');}
    // A paused, not-yet-started plan still owns its explicit PWM choice.
    // Recheck prerequisites against that choice, not an unrelated form edit.
    if(plan.version!==3 && c.pwm_source)$('pwm-source').value=c.pwm_source;
    if(plan.version!==3)plan.pwmSource=pwmSource();
    const runs=planRuns(plan);
    const selectionQuestion=executionSelectionQuestion(plan.execution_selection,runs.map(run=>run.method),runs.map(run=>run.pwm_source),
      {allowAuto:plan.version!==3&&$('pwm-source').value==='auto'});
    if(selectionQuestion)throw new Error(selectionQuestion);
    const executionSelection=plan.execution_selection.pwm_sources.includes('auto')
      ? {...plan.execution_selection,pwm_sources:[...new Set(runs.map(run=>run.pwm_source))]} : plan.execution_selection;
    if(!state.mapping){$('mapping-details').open=true;throw new Error("请补齐并应用时间、电流、电压列映射；本次未启动实验。");}
    if(plan.version===3 && !state.mapping.pwm)throw new Error("四组计划需要实际 PWM 列及已确认的控制器配置；请先补齐实际 PWM 列，本次未启动实验。");
    if(plan.version===3 && $('controller-confirmed').value!=='yes'){
      if(!plan.done.length && !plan.jobId)$('pwm-source').value='controller';
      throw new Error("四组计划包含重建 PWM，请先核对并确认控制电路与当前参数一致；本次未启动实验。");
    }
    if(pwmSource()==='controller' && $('controller-confirmed').value!=='yes')throw new Error("请核对并确认控制电路与当前参数一致；本次未启动实验。");
    if(pwmSource()==='measured' && !state.mapping.pwm)throw new Error(c.pwm_source==='measured'
      ? "请映射实际 PWM 列后继续计划；如需改用重建 PWM，请取消本计划并重新发送指令。"
      : "请映射实际 PWM 列，或手动选择并确认控制器重建；本次未启动实验。");
    if($('fit-method').querySelector('[value="pann"]').disabled)throw new Error("后端未安装 PyTorch，未切换方法或启动实验。");
    const previousMethod=$('fit-method').value,previousSource=$('pwm-source').value;
    try{
      $('fit-method').value='pann';
      for(const run of runs){
        if(run.pwm_source)$('pwm-source').value=run.pwm_source;
        const opts=options();
        if(plan.version===3 && run.pwm_source==='controller' && (opts.start_s!==0 || opts.end_s===null || opts.end_s>=.001))
          throw new Error("四组计划的重建区间需从 0 ms 开始并结束于 1 ms 前；请先调整区间。");
      }
    }finally{$('fit-method').value=previousMethod;$('pwm-source').value=previousSource;}
    const active=await api('/api/jobs/active',{timeout:10000});
    if(active.job && active.job.job_id!==plan.jobId)throw new Error("已有任务或同步正在进行，本次未修改配置或启动新实验。");
    if(plan.uncertain)throw new Error("上次提交状态未确认。请先查看实验历史与当前任务，取消此计划后再决定是否重试，避免重复计算。");
    plan.inputs=planInputs();saveIdentificationPlan(plan);
    while(plan.done.length<runs.length && plan.status!=='cancelled'){
      if(owner!==identificationPlanKey())throw new Error("计划的数据或参数已更改。请恢复原设置，或取消计划后重新发出指令。");
      const runSpec=runs[plan.done.length],method=runSpec.method;$('fit-method').value=method;
      // Keep the user's auto setting in the form and recovery fingerprint.
      // options() resolves it from the mapping when submitting each fit.
      if(runSpec.pwm_source && c.pwm_source!=='auto')$('pwm-source').value=runSpec.pwm_source;
      plan.inputs=planInputs();
      plan.note=plan.version===3?"正在按计划执行四组辨识，完成的结果会分别保存。"
        :method==='pann'?"正在运行 PANN，完成后将分别保留两份结果。":"正在运行抗噪加权积分，完成后继续 PANN。";saveIdentificationPlan(plan);controls();
      let outcome;
      if(plan.jobId){
        const job=await api(`/api/jobs/${plan.jobId}`);
        outcome=job.status==='failed' ? {status:'failed',error:job.error} : await watchJob(plan.jobId);
      }else if(resultMatchesCurrent(state.result))outcome={status:'complete',job_id:state.resultId};
      else outcome=await startFit({fromChat:true,executionSelection,waitForCompletion:true,onSubmitted:id=>{plan.jobId=id;saveIdentificationPlan(plan);}});
      if(outcome?.status!=='complete'){
        if(outcome?.status==='failed')plan.jobId=null;
        plan.uncertain=Boolean(outcome?.uncertain);
        throw new Error(outcome?.error || tr("未能启动实验：")+tr("请检查当前任务和输入设置。"));
      }
      // Save the completed snapshot before a later job replaces the result card.
      if(!persistConversation())throw new Error("当前会话尚未完整保存，已保留在本页；请先重试保存或同步。");
      const run=activeConversation.experiments?.find(r=>r.id===outcome.job_id);
      if(!run || (run.result.method || run.result.options?.method)!==method || run.result.options?.pwm_source!==runSpec.pwm_source
          || plan.done.some(previous=>previous.job_id===run.id)){
        throw new Error('当前步骤没有对应的独立结果记录，请核对实验历史后继续。');
      }
      plan.done.push({method,pwm_source:runSpec.pwm_source,job_id:run.id,report_name:experimentReportName(run),parameters:{...run.result.parameters}});
      plan.jobId=null;saveIdentificationPlan(plan);
    }
    if(plan.status!=='cancelled'){
      plan.status='complete';plan.note=plan.version===3?"四组辨识均已完成。可从参数辨识下拉列表查看和导出各自结果。":"两种方法均已完成。可从参数辨识下拉列表查看和导出各自结果。";
      const text=tr(plan.note)+'\n\n'+plan.done.map(r=>`- **${plan.version===3?planRunLabel(r):r.method==='pann'?'PANN':tr('抗噪加权积分')}**: L = ${fmt(r.parameters.L_H*1e6,6)} μH, C = ${fmt(r.parameters.C_F*1e6,6)} μF, R = ${fmt(r.parameters.R_ohm,6)} Ω`).join('\n');
      message('assistant',text,'辨识任务');rememberMessage('assistant',text,null,'辨识任务');
    }
  }catch(error){if(plan.status!=='cancelled'){
    plan.status='paused';plan.note=error.message;
    if(!plan.done.length&&!plan.jobId&&/确认控制电路/.test(error.message)){
      pendingConfigurationStart={fingerprint:configurationFingerprint()};
      plan.note+='\n请确认当前接线和参数一致；回复“确认”后继续此计划。';
    }
    // Every blocking prerequisite belongs in the main conversation as well.
    const text=tr(plan.note);
    message('assistant',text,'任务状态');rememberMessage('assistant',text,null,'任务状态');
  }}
  finally{
    if(batch!==taskBatch)return;
    state.planRunning=false;
    try{saveIdentificationPlan(plan);}catch(error){
      if(!['complete','cancelled'].includes(plan.status))plan.status='paused';
      plan.note=error.message;identificationPlans.set(owner,plan);
    }
    try{persistConversation();}finally{controls();}
  }
}
document.addEventListener('buck-language-change',()=>renderIdentificationPlan());
document.addEventListener('click',event=>{
  if(event.target.closest('#plan-close')){
    const plan=currentIdentificationPlan();
    if(!plan || !["complete","cancelled"].includes(plan.status))return;
    plan.dismissed=true;
    try{saveIdentificationPlan(plan);}catch(error){plan.dismissed=false;notice(error.message);return;}
    renderIdentificationPlan();
    $("chat-input").focus();
    return;
  }
  if(event.target.closest('#plan-continue'))void continueIdentificationPlan();
  if(event.target.closest('#plan-cancel')){
    const plan=currentIdentificationPlan();if(!plan)return;
    plan.status='cancelled';plan.note="已取消后续任务；已提交的计算仍会完成并保存。";
    try{saveIdentificationPlan(plan);}catch(error){notice(error.message);}
    renderIdentificationPlan();
  }
});
