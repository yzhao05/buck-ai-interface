"""Train the unknown log-parameters of the full switched recurrent circuit on measured PWM."""
import importlib.util
import os
from pathlib import Path

import numpy as np

from .controller import PROFILE, profile_for
from .convergence import assess_training
from .full_stage import PARTS, measured_replay_step
from .full_stage_measured import observation_rows
from .full_stage_circuit import simulate


def fit(train, options, history):
    from .identification import weak_integral_seed
    from .pann_adapter import run_worker

    given = [getattr(options, field) for _, field, _, _ in PARTS]
    free = [i for i, value in enumerate(given) if value is None]
    parts = [part[2] if value is None else value for part, value in zip(PARTS, given)]
    seed_options = options.model_copy(update={"mode": "LC", "inductor_resistance_ohm": parts[1],
                                              "capacitor_esr_ohm": parts[4]})
    seed, _ = weak_integral_seed(train, seed_options)
    parts[0], parts[3] = map(float, seed[:2])
    step_s = measured_replay_step(train[:,0], history[0])
    gate_t, gate = history
    edge = np.r_[True, np.diff(gate) != 0]
    # Bound the number of loss observations, never the gate history or integration clock.
    if len(free) > 2:
        rows = observation_rows(train[:,0], history)
    else:
        grid = np.linspace(train[0,0], train[-1,0], min(len(train), 8192))
        edge_rows = np.flatnonzero(np.diff(train[:,3]) != 0)
        rows = np.unique(np.r_[np.searchsorted(train[:,0], grid), edge_rows, edge_rows+1])
    payload = dict(free=free, step_s=step_s, train=train[rows,:3].tolist(), gate_t=gate_t[edge].tolist(), gate=gate[edge].tolist(),
                   parts=parts, vin=options.vin, load=options.resistance_ohm, frequency=options.frequency_hz,
                   epochs=options.epochs, profile=PROFILE if options.controller is None else
                   profile_for(options.model_copy(update={"include_parasitics":False})))
    if importlib.util.find_spec("torch") is None:
        executable = Path(os.getenv("PANN_PYTHON", ""))
        if not executable.is_file():
            raise ValueError("完整非理想 PANN 需要可用的 PyTorch 环境。")
        fitted, training = run_worker({"full_stage":payload}, executable)
    else:
        fitted, training = train_model(**payload)
    status = {k: "estimate" if i in free else ("fixed" if v else "ignored")
              for i, ((k,*_),v) in enumerate(zip(PARTS,parts))}
    return fitted, dict(pann=training, parameter_status=status, fixed_step_s=step_s,
                        power_stage_model="full_nonideal_buck", sampling_branch_included=True,
                        parameter_at_bound=training["parameter_at_bound"], drive_source="measured PWM",
                        method="PANN · full switched Buck · measured PWM")


def train_model(train, gate_t, gate, parts, vin, load, frequency, epochs, profile, free, step_s):
    import torch
    from torch import nn

    torch.set_num_threads(2)
    data = np.asarray(train)
    t = data[:,0]
    gate_t, gate = np.asarray(gate_t), np.asarray(gate)
    base = np.asarray(parts, dtype=float)
    free = np.asarray(free, dtype=int)
    keys = [PARTS[i][0] for i in free]
    upper = np.array([PARTS[i][3] for i in free])
    lower_log = torch.full((len(free),), np.log(1e-16), dtype=torch.float64)
    upper_log = torch.from_numpy(np.log(upper))

    def replay(q):
        values = base.copy()
        values[free] = np.exp(q)
        return simulate(t, gate, vin, load, values, frequency, profile, gate_t, step_s=step_s)

    class CircuitWaveform(torch.autograd.Function):
        @staticmethod
        def forward(ctx, log_parts):
            ctx.save_for_backward(log_parts)
            return torch.from_numpy(replay(log_parts.detach().numpy()))

        @staticmethod
        def backward(ctx, output_gradient):
            # Centered waveform sensitivities include mode transitions and algebraic projections.
            q = ctx.saved_tensors[0].detach().numpy()
            gradients = []
            for delta in np.eye(len(free))*1e-5:
                slope = (replay(q+delta) - replay(q-delta)) / 2e-5
                gradients.append(np.sum(output_gradient.numpy()*slope))
            return torch.tensor(gradients, dtype=torch.float64)

    log_parts = nn.Parameter(torch.tensor(np.log(base[free]), dtype=torch.float64))
    joint = len(free) > 2
    optimizer = torch.optim.Adam([log_parts], lr=.025 if joint else .01)
    scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=50, gamma=.8 if joint else .4)
    target = torch.from_numpy(data[:,1:3])
    scale = torch.from_numpy(np.maximum(np.ptp(data[:,1:3], axis=0),1e-6))
    dt = np.diff(t)
    weight = torch.from_numpy(np.r_[dt[0], dt[:-1]+dt[1:], dt[-1]] / (2*(t[-1]-t[0])))
    history = []
    best_loss = float("inf")
    for epoch in range(epochs+1):
        optimizer.zero_grad()
        prediction = CircuitWaveform.apply(log_parts)
        loss = (weight[:,None]*((prediction-target)/scale).square()).sum()/2
        if not torch.isfinite(loss):
            raise ValueError("完整非理想 PANN 的波形损失非有限，请核对输入与固定参数。")
        values = base.copy()
        values[free] = np.exp(log_parts.detach().numpy())
        history.append(dict(epoch=epoch, loss=loss.item(), R_ohm=load,
                            **{part[0]: float(v) for part,v in zip(PARTS,values)}))
        if loss.item() < best_loss:
            best_loss, best_epoch, best = loss.item(), epoch, values
        if epoch < epochs:
            loss.backward()
            if not torch.isfinite(log_parts.grad).all():
                raise ValueError("完整非理想 PANN 梯度非有限。")
            optimizer.step()
            with torch.no_grad():
                log_parts.clamp_(min=lower_log, max=upper_log)
            scheduler.step()
    selected = best[free]
    return best, dict(epochs=epochs, completed_epochs=epochs, best_epoch=best_epoch,
                      best_training_loss=best_loss, stop_reason="epoch_budget", dt_s=step_s,
                      best_at_budget_end=best_epoch==epochs, state_warmup_epochs=0,
                      initial_state_mode="model_power_up", initialization=("training-only weighted integral for L/C; nominal seeds for unknown parasitics"
                                      if joint else "training-only weighted integral"),
                      trainable_parameters=keys, initial_parts_SI=dict(zip((part[0] for part in PARTS), parts)),
                      initial_parameters=[parts[0],parts[3],load], epoch_history=history,
                      history=history[::10], training_end_s=float(t[-1]), loss_samples=len(t),
                      gate_transitions=len(gate)-1, parameter_at_bound=bool(np.any(selected<=1.00001e-16) or np.any(selected>=upper*.99999)),
                      convergence=assess_training(history,dict(zip(keys,selected)),best_loss,"FULL_STAGE",parameter_keys=keys))
