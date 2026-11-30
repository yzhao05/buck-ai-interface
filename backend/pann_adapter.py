"""Adapt the uploaded PE-GPT PANN to this application's units and fixed Vin.

Only training samples are used. PWM uses ZOH. Window states are jointly
estimated from noisy data (Case15/16 principle), with measured-state ablation.
The optional fifth training column supplies reconstructed sensing current;
controller reconstruction and autonomous validation live in controller.py.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess

import numpy as np


def available():
    return importlib.util.find_spec("torch") is not None or bool(os.getenv("PANN_PYTHON") and Path(os.environ["PANN_PYTHON"]).is_file())


def measurement_noise_std(train):
    """Robust local residual estimate, excluding gate edges; not a noise guarantee."""
    t = train[:, 0]
    weight = (t[1:-1] - t[:-2]) / (t[2:] - t[:-2])
    residual = train[1:-1, 1:3] - ((1 - weight[:, None]) * train[:-2, 1:3] + weight[:, None] * train[2:, 1:3])
    residual /= np.sqrt(1 + weight[:, None] ** 2 + (1 - weight[:, None]) ** 2)
    same_gate = (train[:-2, 3] == train[1:-1, 3]) & (train[1:-1, 3] == train[2:, 3])
    residual = residual[same_gate]
    if len(residual) < 20:
        return np.zeros(2)
    return np.median(np.abs(residual - np.median(residual, axis=0)), axis=0) / .67448975


def training_windows(train, frequency_hz, cycles=1):
    """Bounded, disjoint windows spread across the FULL training interval.

    Interpolate only each selected window: a long trace must not be silently
    truncated to its first 50,000 samples. No held-out measurements are accepted.
    """
    if train.ndim != 2 or train.shape[1] not in (4, 5) or len(train) < 3 or not np.isfinite(train).all() or np.any(np.diff(train[:, 0]) <= 0):
        raise ValueError("PANN 训练数据必须包含递增时间、电流、电压和 PWM。")
    if not np.isin(train[:, 3], (0, 1)).all():
        raise ValueError("PANN 输入需要实测或重建的 0/1 PWM，不能直接使用开关节点电压。")
    samples_per_cycle = 500 if train.shape[1] == 5 else 200
    dt = 1 / (frequency_hz * samples_per_cycle)
    steps = cycles * samples_per_cycle
    duration = steps * dt
    span = train[-1, 0] - train[0, 0]
    count = min(40, int(np.floor(span / duration + 1e-10)))
    if count < 4:
        raise ValueError("PANN 训练窗口不足，请扩大训练区间或减小窗口长度。")
    starts = np.linspace(train[0, 0], train[-1, 0] - duration, count)
    grid = starts[:, None] + np.arange(steps + 1) * dt
    grid = np.clip(grid, train[0, 0], train[-1, 0])
    measured = np.stack([np.interp(grid, train[:, 0], train[:, c]) for c in (1, 2)], axis=-1)
    gate = train[np.clip(np.searchsorted(train[:, 0], grid[:, :-1], side="right") - 1, 0, len(train) - 1), 3]
    inputs = gate[:, :, None]
    if train.shape[1] == 5:
        sense = np.interp(grid[:, :-1], train[:, 0], train[:, 4])
        inputs = np.concatenate((inputs, sense[:, :, None]), axis=-1)
    return inputs, measured[:, 1:], measured[:, 0], starts, dt


def select_window_cycles(train, frequency_hz, requested):
    """Training-only heuristic; configurable comparison, not an optimality claim.

    Increase temporal information when estimated noise is >=0.5% of channel
    RMS. Limit length to leave at least four disjoint windows in short records.
    """
    sigma = measurement_noise_std(train)
    rms = np.sqrt(np.trapezoid(train[:, 1:3]**2, train[:, 0], axis=0) / (train[-1, 0]-train[0, 0]))
    ratio = sigma / np.maximum(rms, 1e-12)
    if requested:
        return requested, "manual", ratio
    desired = 3 if np.max(ratio) >= .005 else 1
    supported = max(1, int(np.floor((train[-1, 0]-train[0, 0])*frequency_hz/4 + 1e-10)))
    return min(desired, supported), "training noise >=0.5% RMS: prefer 3 cycles; otherwise 1; preserve >=4 windows", ratio


def run_worker(payload, executable):
    environment = {k: v for k, v in os.environ.items() if k not in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "OPENAI_RELAY_TOKEN", "APP_ACCESS_TOKEN")}
    environment["PYTHONIOENCODING"] = "utf-8"
    # Wait for the selected epoch count, however long the worker needs.
    response = subprocess.run([str(executable), "-m", "backend.pann_worker"],
        input=json.dumps(payload), text=True, encoding="utf-8", capture_output=True,
        cwd=Path(__file__).resolve().parents[1], env=environment,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if response.returncode == 2:
        try:
            error = json.loads(response.stdout).get("training_error")
        except (ValueError, AttributeError):
            error = None
        if isinstance(error, str) and error:
            raise ValueError(error)
    if response.returncode:
        raise ValueError("现有 PANN 环境运行失败，请确认该环境可导入 NumPy 和 PyTorch。")
    try:
        result = json.loads(response.stdout)
        return np.asarray(result["parameters"]), result["diagnostics"]
    except (ValueError, KeyError) as exc:
        raise ValueError("PANN 环境返回的结果格式异常。") from exc


def refine(train, initial, options):
    from .parasitics import resistances, estimated_resistances, JOINT_MODE, PARAMETER_KEYS
    rl, rc = resistances(options)
    joint_parasitics = options.mode == JOINT_MODE
    learn_resistances = estimated_resistances(options)
    # Reuse the user's existing Python/PyTorch environment without modifying it.
    # The executable is a server-side setting and cannot be chosen by the LLM.
    if importlib.util.find_spec("torch") is None and os.getenv("PANN_PYTHON"):
        executable = Path(os.environ["PANN_PYTHON"])
        if not executable.is_file():
            raise ValueError("PANN_PYTHON 指向的解释器不存在，请检查后端配置。")
        worker_fields = ("vin", "frequency_hz", "mode", "epochs", "pann_initial_state",
                         "pann_window_cycles", "include_parasitics", "inductor_resistance_ohm",
                         "capacitor_esr_ohm")
        worker_options = {key: getattr(options, key) for key in worker_fields}
        worker_options["joint_zero_is_fixed"] = getattr(options, "joint_zero_is_fixed", False)
        payload = {"train": train.tolist(), "initial": initial.tolist(), "options": worker_options}
        return run_worker(payload, executable)
    try:
        import torch
        from torch import nn
        from .vendor.pann_net import PANN, EulerCell_Buck
    except ImportError as exc:
        raise ValueError("此后端未安装 PyTorch。请选择积分辨识，或安装 requirements-pann.txt 后重启。") from exc
    # Bound CPU/memory and eliminate float32 rounding in upstream constructors.
    torch.set_num_threads(2)
    cycles, window_rule, noise_ratio = select_window_cycles(train, options.frequency_hz, options.pann_window_cycles)
    gate, measured, observed, starts, dt = training_windows(train, options.frequency_hz, cycles)
    if (joint_parasitics or rl or rc) and train.shape[1] == 5:
        next_grid = starts[:, None]+np.arange(1, gate.shape[1]+1)*dt
        next_sense = np.interp(next_grid, train[:, 0], train[:, 4])
        gate = np.concatenate((gate, next_sense[:, :, None]), axis=-1)
    u = torch.tensor(gate, dtype=torch.float64)
    target = torch.tensor(measured, dtype=torch.float64)
    observed_start = torch.tensor(observed, dtype=torch.float64)
    scale = target.reshape(-1, 2).std(dim=0).clamp_min(1e-3)
    joint = options.pann_initial_state == "joint"
    normalized_start = nn.Parameter((observed_start / scale).clamp_min(0), requires_grad=joint)
    cell = EulerCell_Buck(options.vin, dt, *initial[:3]).double()
    with torch.no_grad():
        for attr, val in zip(("Vin", "L", "Co", "Ro"), (options.vin, *initial[:3])):
            getattr(cell, attr).fill_(float(val))
    cell.Vin.requires_grad_(False)
    cell.Ro.requires_grad_(options.mode == "LCR")
    if joint_parasitics:
        if len(initial) != 5:
            raise ValueError("联合辨识的 PANN 初始化必须包含 L、C、R、rL、rC。")
        for name, seed, fixed, learn in zip(("rL", "rC"), initial[3:5], (rl, rc), learn_resistances):
            cell.register_parameter(name, nn.Parameter(torch.tensor(max(float(seed), 1e-9) if learn else fixed,
                                                                  dtype=torch.float64), requires_grad=learn))
    names = ("L", "Co", "Ro", "rL", "rC") if joint_parasitics else ("L", "Co", "Ro")
    bounds = np.array([[1e-7, .1], [1e-8, 1.], [.01, 1e5]] + ([[1e-9, 1000.], [1e-9, 1000.]] if joint_parasitics else []))
    active_indices = [i for i, name in enumerate(names) if getattr(cell, name).requires_grad]
    class Positive(nn.Module):
        def forward(self, x):
            return torch.exp(x)
        def right_inverse(self, x):
            return torch.log(x)
    for attr in names:
        if getattr(cell, attr).requires_grad:
            nn.utils.parametrize.register_parametrization(cell, attr, Positive())
    class SensingCell(nn.Module):
        def __init__(self, base):
            super().__init__()
            self.base = base

        def forward(self, inputs, states):
            predicted = self.base(inputs[:, :1], states)
            return torch.stack((predicted[:, 0], predicted[:, 1]-dt/self.base.Co*inputs[:, 1]), dim=1)

    if joint_parasitics or rl or rc:
        from .pann_parasitics import SeriesResistanceCell
        model = PANN(SeriesResistanceCell(cell, rl, rc))
    else:
        model = PANN(SensingCell(cell) if train.shape[1] == 5 else cell)
    parameters = [p for p in model.parameters() if p.requires_grad]
    groups = [{"params": parameters, "lr": 0.03}]
    if joint:
        groups.append({"params": [normalized_start], "lr": 0.05})
    # Settle noisy window states before allowing their transient mismatch to
    # move the shared component parameters. Start a fresh parameter optimizer
    # afterwards: zero LR alone would still accumulate biased Adam moments.
    warmup = 50 if joint else 0
    optimizer = torch.optim.Adam([normalized_start], lr=.05) if joint else torch.optim.Adam(groups)
    best_loss = float("inf")
    best = initial.copy()
    best_states = observed.copy()
    best_epoch = 0
    best_step = 0
    history = []
    epoch_history = []
    stop_reason = "epoch_budget"
    for step in range(warmup + options.epochs + 1):
        epoch = max(0, step-warmup)
        if joint and step == warmup:
            optimizer = torch.optim.Adam(groups)
        model.zero_grad(set_to_none=True)
        optimizer.zero_grad()
        x0 = normalized_start * scale if joint else observed_start
        prediction = model(u.clone(), x0[:, None, :])
        loss = (((prediction - target) / scale) ** 2).mean()
        if not torch.isfinite(loss):
            raise ValueError("PANN 训练发散，请检查数据或先使用积分辨识。")
        values = np.array([getattr(cell, name).item() for name in names])
        if step >= warmup:
            epoch_history.append({"epoch": epoch, "loss": loss.item(), **dict(zip(PARAMETER_KEYS, values))})
        if loss.item() < best_loss:
            best_loss, best, best_epoch = loss.item(), values.copy(), epoch
            best_step = step
            best_states = x0.detach().numpy().copy()
        if step % 10 == 0 or step == warmup + options.epochs:
            history.append({"step": step, "phase": "state_warmup" if step < warmup else "joint" if joint else "measured",
                            "epoch": epoch, "loss": loss.item(), **dict(zip(PARAMETER_KEYS, values))})
        if step < warmup + options.epochs:
            loss.backward()
            trained = [normalized_start] if step < warmup else parameters + ([normalized_start] if joint else [])
            if any(p.grad is None or not torch.isfinite(p.grad).all() for p in trained):
                raise ValueError("PANN 梯度异常，请检查数据、区间或缩短窗口。")
            torch.nn.utils.clip_grad_norm_(trained, 5)
            optimizer.step()
            with torch.no_grad():
                if joint:
                    normalized_start.clamp_(min=0)
                for name, limits in zip(names, bounds):
                    if nn.utils.parametrize.is_parametrized(cell, name):
                        getattr(cell.parametrizations, name).original.clamp_(np.log(limits[0]), np.log(limits[1]))
    active = best[active_indices]
    at_bound = bool(np.any(np.isclose(active, bounds[active_indices, 0], rtol=1e-5, atol=0)) or
                    np.any(np.isclose(active, bounds[active_indices, 1], rtol=1e-5, atol=0)))
    from .convergence import assess_training
    convergence = assess_training(epoch_history, best, best_loss, options.mode,
                                  parameter_keys=tuple(PARAMETER_KEYS[i] for i in active_indices))
    return best, {"epochs": options.epochs, "completed_epochs": epoch, "best_epoch": best_epoch,
                  "epoch_history": epoch_history, "convergence": convergence,
                  "state_warmup_epochs": min(step, warmup), "best_step": best_step,
                  "parameter_at_bound": at_bound,
                  "stop_reason": stop_reason, "best_at_budget_end": best_step == step,
                  "best_training_loss": best_loss, "history": history, "initial_parameters": initial.tolist(),
                  "dt_s": dt, "windows": len(starts), "window_cycles": cycles,
                  "requested_window_cycles": options.pann_window_cycles, "window_selection_rule": window_rule,
                  "noise_to_rms_pct_A_V": (100*noise_ratio).tolist(),
                  "window_start_times_s": starts.tolist(), "training_end_s": float(train[-1, 0]),
                  "initialization": "training-only endpoint-zero weighted integral estimator", "initial_state_mode": options.pann_initial_state,
                  "estimated_state_scalars": best_states.size if joint else 0,
                  "initial_states_A_V": best_states.tolist(), "observed_initial_states_A_V": observed.tolist(),
                  "rollout_initial_state_A_V": best_states[0].tolist(),
                  "state_correction_rms_A_V": np.sqrt(np.mean((best_states - observed) ** 2, axis=0)).tolist(),
                  "noise_std_estimate_A_V": measurement_noise_std(train).tolist(),
                  "selection": "minimum noisy training loss; parameters and window states from the same epoch",
                  "note": "窗口状态仅从训练数据估计；不使用干净初值、参数真值或留出段选轮次。训练损失低不保证参数准确。" + ("当前训练输入为控制器重建 PWM 和取样支路电流，验证使用已知控制器自主闭环模型。" if train.shape[1] == 5 else "当前仍是简化两状态模型与实测 PWM 验证，不是原完整闭环实验的复现。")}
