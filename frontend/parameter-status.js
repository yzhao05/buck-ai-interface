/* Status of components in a saved identification result. */
"use strict";
function fullStageStatus(result,key,option) {
  const options=result.options, value=options[option], diagnostics=result.diagnostics || {};
  const status=diagnostics.parameter_status?.[key];
  if (status==="ignored" || value===0) return "忽略";
  if (status==="fixed" || value>0) return "固定";
  if (status==="unobservable" || diagnostics.unobservable_parameters?.includes(key) ||
      (options.capacitance_f===0 && (key==="rC_ohm" || key==="ESL_H")) ||
      (options.inductance_h===0 && options.inductor_resistance_ohm===0 && key==="Cw_F")) return "不可辨识";
  return diagnostics.weak_parameters?.includes(key) ? "弱可辨识" : "估计";
}

function seriesResistanceEstimated(result,key,option) {
  const options=result.options;
  return result.diagnostics?.parasitics?.estimated?.[key] ??
    (options[option]==null || (options[option]===0 && !options.joint_zero_is_fixed));
}
