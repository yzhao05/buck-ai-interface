"""Forward prediction on the subject's original time and measured gate samples."""
from .data import chart_data, extract, weighted_stats
from .full_stage import measured_replay_step, predict


def replay(dataset, mapping, baseline, options):
    if not mapping.pwm:
        raise ValueError("请选择待测 B 的实际门极 PWM 列。")
    samples, _ = extract(dataset, mapping)
    t = samples[:, 0]
    step = measured_replay_step(t, t)
    if t[-1] > 2_000_000 * step:
        raise ValueError("请从上电时刻导出较短的待测记录（最多 200 万个内部仿真步）。")
    parts = [baseline.L_uH * 1e-6, baseline.rL_ohm, baseline.Cw_pF * 1e-12,
             baseline.C_uF * 1e-6, baseline.rC_ohm, baseline.ESL_nH * 1e-9, baseline.Ron_ohm]
    predicted = predict(t, (t, samples[:, 3]), options, parts, step_s=step)
    residual = predicted - samples[:, 1:3]
    return {"chart": chart_data(samples, predicted), "model_reference": {
        "parameters": baseline.model_dump(), "vin": options.vin, "resistance_ohm": options.resistance_ohm,
        "frequency_hz": options.frequency_hz, "current_rmse_A": weighted_stats(t, residual[:, 0])["rms"],
        "voltage_rmse_V": weighted_stats(t, residual[:, 1])["rms"]},
        "current": weighted_stats(t, predicted[:, 0]), "voltage": weighted_stats(t, predicted[:, 1]),
        "measured_current": weighted_stats(t, samples[:, 1]), "measured_voltage": weighted_stats(t, samples[:, 2])}
