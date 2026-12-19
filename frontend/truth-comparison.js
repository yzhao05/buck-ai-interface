/* Reference values belong to a completed identification result. */
const truthParts = [...BuckCircuit.parts, ["R_ohm","resistance_ohm","","负载电阻 R","Ω",1]]
  .map(([key,option,,label,unit,scale])=>{
    const symbol=key.split("_")[0];
    return {key,option,label,unit,scale,symbol,id:symbol.toLowerCase()};
  });

function truthIsNonideal(result) {
  const options=result?.options;
  return options?.mode==="FULL_STAGE" || options?.mode==="LC_RL_RC" || options?.include_parasitics===true;
}

function truthFields(result) {
  const options=result?.options || {};
  return truthParts.filter(({key,option})=>{
    if (result && !Number.isFinite(result.parameters?.[key])) return false;
    if (options.mode==="FULL_STAGE") {
      return key!=="R_ohm" && ["估计","弱可辨识"].includes(fullStageStatus(result,key,option));
    }
    if (key==="L_H" || key==="C_F") return true;
    if (key==="R_ohm") return options.include_parasitics && result.R_estimated;
    if (options.mode!=="LC_RL_RC" || !["rL_ohm","rC_ohm"].includes(key)) return false;
    return seriesResistanceEstimated(result,key,option);
  });
}

function validTruthValue(part,value) {
  const positive=["L_H","C_F","R_ohm"].includes(part.key);
  return Number.isFinite(value) && value<=1e30 && (positive ? value>0 : value>=0);
}

function parseTruthDraft(result,draft) {
  const truth={}, partial=truthIsNonideal(result);
  for (const part of truthFields(result)) {
    const raw=String(draft?.[part.id] ?? "").trim();
    if (!raw && partial) continue;
    const value=Number(raw)/part.scale;
    if (!raw || !validTruthValue(part,value)) {
      return {truth:null,error:partial ? "请检查真值及单位。电感、电容和负载须大于 0，寄生参数可为 0。" :
        "真实电感和真实电容必须是大于 0 的有限数值，请检查单位。"};
    }
    truth[part.key]=value;
  }
  if (!Object.keys(truth).length) return {truth:null,error:"请至少填写一个待辨识参数的真值。"};
  return {truth,error:""};
}

function truthSnapshot(result,truth,resultId) {
  const parameters=Object.fromEntries(Object.keys(truth).map(key=>[key,result.parameters[key]]));
  return {result_id:resultId,parameters,ground_truth:truth};
}

function restoreTruthValues(result,values,resultId) {
  state.truthDraft={}; state.truthComparison=null; state.truthError="";
  if (!values) return;
  const truth={};
  for (const part of truthFields(result)) {
    const value=values[part.key];
    if (!validTruthValue(part,value)) continue;
    truth[part.key]=value;
    state.truthDraft[part.id]=String(value*part.scale);
  }
  if (!parseTruthDraft(result,state.truthDraft).error) state.truthComparison=truthSnapshot(result,truth,resultId);
}

function parameterComparison(result=state.result) {
  const saved=state.truthComparison;
  if (!result || !saved?.ground_truth || saved.result_id!==state.resultId) return null;
  const {truth}=parseTruthDraft(result,state.truthDraft);
  if (!truth || Object.keys(truth).length!==Object.keys(saved.ground_truth).length) return null;
  const errors={};
  for (const part of truthFields(result)) {
    if (!(part.key in truth)) continue;
    const reference=saved.ground_truth[part.key], estimate=result.parameters[part.key];
    if (!validTruthValue(part,reference) || saved.parameters?.[part.key]!==estimate) return null;
    // Restoring a saved SI value through display units can round its last bit.
    if (Math.abs(reference-truth[part.key]) > Math.abs(reference)*Number.EPSILON*2) return null;
    const error=reference===0 ? null : Math.abs(estimate/reference-1)*100;
    if (error!==null && !Number.isFinite(error)) return null;
    errors[part.symbol]=error;
  }
  return {ground_truth:{...saved.ground_truth},relative_error_pct:errors,source:"user_provided"};
}

function parameterErrorNote() {
  if (parameterComparison()) return "已对照所填参数的真值，相对误差仅评价这些参数。";
  return truthIsNonideal(state.result) ? "可填写待辨识参数的真值并计算相对误差。" :
    "未计算参数真值误差；请填写真实电感、电容并点击计算。波形误差不等于参数误差。";
}

function displayTruthComparison() {
  const fields=truthFields(state.result), form=$("truth-fields"), results=$("parameter-error-values");
  const signature=fields.map(part=>part.key).join(",");
  $("truth-comparison").hidden=!fields.length;
  $("truth-hint").hidden=!truthIsNonideal(state.result);
  if (form.dataset.fields!==signature) {
    form.replaceChildren(); results.replaceChildren();
    for (const part of fields) {
      const {id,label,unit,symbol}=part;
      const name=id==="l" ? "真实电感 L" : id==="c" ? "真实电容 C" : "真实"+label;
      const field=document.createElement("label"), wrapper=document.createElement("div"), input=document.createElement("input");
      wrapper.className="unit-input";
      input.id="truth-"+id; input.dataset.truth=id; input.type="number"; input.step="any"; input.min="0";
      input.disabled=!state.result || historyLocked();
      if (id==="l" || id==="c") BuckI18n.attr(input,"placeholder",id==="l"?"输入真实电感":"输入真实电容");
      const units=document.createElement("span"); units.textContent=unit;
      wrapper.append(input,units); field.append(BuckI18n.node(name),wrapper); form.append(field);
      const cell=document.createElement("div"), caption=document.createElement("span"), value=document.createElement("strong");
      ui(caption,id==="l" ? "电感相对误差" : id==="c" ? "电容相对误差" : symbol+" 相对误差");
      value.id="parameter-error-"+id; cell.append(caption,value); results.append(cell);
    }
    form.dataset.fields=signature;
  }
  const comparison=parameterComparison();
  results.hidden=!comparison;
  for (const {id,symbol} of fields) {
    const input=$("truth-"+id), raw=state.truthDraft[id] ?? "";
    if (raw!=="invalid" && (input.value!==raw || input.validity.badInput)) input.value=raw;
    const value=$("parameter-error-"+id), errors=comparison?.relative_error_pct || {};
    value.parentElement.hidden=!(symbol in errors);
    ui(value,errors[symbol]===null ? "不适用（真值为 0）" : symbol in errors ? fmt(errors[symbol],6)+"%" : "—");
  }
  $("truth-error").hidden=!state.truthError; ui($("truth-error"),state.truthError);
}

function calculateParameterError({fromChat=false}={}) {
  if (!state.result || (fromChat ? state.busy||state.syncBusy||state.job : historyLocked())) return;
  const {truth,error}=parseTruthDraft(state.result,state.truthDraft);
  state.truthComparison=truth ? truthSnapshot(state.result,truth,state.resultId) : null;
  state.truthError=error;
  if (truth && !parameterComparison()) {
    state.truthComparison=null; state.truthError="数值超出可计算范围，请检查真实值及单位。";
  }
  captureExperiment({updateTruth:true}); displayResult({preserveZoom:true}); controls(); persistConversation();
}

function restoreTruthComparison(attachment) {
  state.truthDraft={...attachment.truthDraft}; state.truthComparison=attachment.truthComparison || null; state.truthError="";
  const saved=readConversation(activeConversation.id)?.experiments?.find(run=>run.id===state.resultId);
  if (saved) {
    const values=saved.ground_truth;
    if (!values) state.truthComparison=null;
    else if (truthFields(state.result).every(({key})=>saved.result?.parameters?.[key]===state.result.parameters[key])) {
      const current=parameterComparison()?.ground_truth;
      if (!current || truthFields(state.result).some(({key})=>current[key]!==values[key]))
        restoreTruthValues(state.result,values,state.resultId);
    }
  }
  if (!parameterComparison()) state.truthComparison=null;
}
