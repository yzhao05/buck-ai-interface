/* IDs are display metadata. Keep the existing API keys in saved assessments. */
"use strict";
const BuckScenarios = (() => {
  const faults = [
    ["电容故障", [
      ["F01","capacitor_leakage","电容漏电"],
      ["F02","capacitor_short","电容短路"],
      ["F03","capacitor_open","电容开路"],
      ["F04","intermittent_contact","电容接触不良"]
    ]],
    ["电感故障", [
      ["F05","winding_open","电感断路"],
      ["F06","shorted_turns","电感内部线圈短路"],
      ["F07","core_damage","电感量突降"]
    ]],
    ["MOSFET 故障", [
      ["F08","mosfet_open","MOSFET 无法导通"],
      ["F09","mosfet_short","MOSFET 漏源短路"],
      ["F13","gate_source_damage","MOSFET Vgs 过低"]
    ]],
    ["二极管故障", [
      ["F10","diode_open","续流二极管开路"],
      ["F11","diode_short","续流二极管短路"]
    ]],
    ["驱动电路故障", [["F12","gate_drive_loss","MOSFET 驱动信号丢失"]]],
    ["工况变化", [["T01","output_load_step","负载突增"]]]
  ];
  const maintenance = [
    ["电容退化", [
      ["M01","capacitance_loss","电容量下降","C ↓"],
      ["M02","capacitor_esr","电容内阻增大","ESR ↑"],
      ["M03","capacitance_loss_esr_rise","电容量下降且内阻增大","C ↓  ESR ↑"]
    ]],
    ["电感退化", [
      ["M04","inductance_loss","电感量下降","L ↓"],
      ["M05","winding_resistance_rise","电感绕组电阻增大","DCR ↑"],
      ["M06","inductance_loss_dcr_rise","电感量下降且绕组电阻增大","L ↓  DCR ↑"]
    ]],
    ["联合退化", [["M07","lc_loss","电感和电容同时退化","L ↓  C ↓  DCR ↑  ESR ↑"]]]
  ];
  const rows = groups => groups.flatMap(([,items])=>items);
  const maintenanceById = Object.fromEntries(rows(maintenance).map(([id,,name])=>[id,name]));
  const candidates = {
    ...Object.fromEntries(rows(faults).map(([,key,name])=>[key,name])),
    // C01/C02 use the same keys as M01/M02 but describe abrupt events.
    capacitance_loss:"电容量突降", capacitor_esr:"电容 ESR 突增", unresolved:"原因待定"
  };
  return {faults,maintenance,maintenanceById,candidates:Object.freeze(candidates)};
})();
