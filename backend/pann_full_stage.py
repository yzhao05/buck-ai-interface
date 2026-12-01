"""Train the unknown log-parameters of the full switched recurrent circuit on measured PWM."""
import importlib.util
import os
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares
from scipy.integrate import cumulative_trapezoid

from .controller import PROFILE, profile_for
from .convergence import assess_training
from .full_stage import PARTS, measured_replay_step
from .full_stage_measured import observation_rows
from .full_stage_circuit import simulate


def _plateau_regression(matrix, target):
    # Huber IRLS on scaled columns keeps a few late switching transients
    # from determining the power-up seed. Reject rank-deficient experiments.
    scale = np.linalg.norm(matrix, axis=0)
    if len(target) < 3 * len(scale) or not np.all(scale > 0):
        return None
    design = matrix / scale
    weights = np.ones(len(target))
    for _ in range(6):
        x, _, rank, _ = np.linalg.lstsq(design * weights[:, None], target * weights, rcond=1e-8)
        if rank < len(scale):
            return None
        residual = np.abs(design @ x - target)
        cutoff = max(1e-12, 1.5 * np.median(residual))
        weights = np.sqrt(np.minimum(1., cutoff / np.maximum(residual, 1e-18)))
    return x / scale


def _joint_seed(train, history, options, parts, free, step_s, profile):
    t, current, voltage, gate = train.T
    period = 1. / options.frequency_hz
    transitions = t[np.r_[True, np.diff(gate) != 0]]
    index = np.searchsorted(transitions, t, side="right")
    settled = ((t - transitions[index-1] > .04*period) &
               (np.r_[transitions, np.inf][index] - t > .02*period))
    seeded = {}

    def apply(indices, values, source):
        if values is None:
            return
        for i, value in zip(indices, values):
            if i in free and 1e-16 < value < PARTS[i][3]:
                parts[i] = float(value)
                seeded[PARTS[i][0]] = source

    if np.count_nonzero(settled) >= 12:
        # Away from edges Cw and ESL carry little envelope information.
        # v_o ≈ offset + Q/C + rC*i_C,  Q = integral(iL - vo/R).
        # Interpolate across excluded spikes for the charge integral only.
        branch = current - voltage/options.resistance_ohm
        envelope = np.interp(t, t[settled], voltage[settled])
        charge = cumulative_trapezoid(current-envelope/options.resistance_ohm, t, initial=0.)
        columns = [np.ones(len(t)),charge]
        v = voltage.copy()
        if 4 in free:
            columns.append(branch)
        else:
            v -= parts[4]*branch
        coefficients = _plateau_regression(np.column_stack(columns)[settled], v[settled])
        if coefficients is not None and coefficients[1] > 0:
            apply([3,4], [1./coefficients[1], *coefficients[2:]], "capacitor charge/ESR regression")

        # In CCM away from edges, s*Vin-vo = L*di/dt + rL*i + Ron*s*i.
        i_mid = (current[1:]+current[:-1])/2
        pair = settled[1:] & settled[:-1] & (gate[1:]==gate[:-1]) & (i_mid>.03*np.max(current))
        kvl = np.column_stack((np.diff(current)/np.diff(t),i_mid,gate[:-1]*i_mid))[pair]
        rhs = (gate[:-1]*options.vin-(voltage[1:]+voltage[:-1])/2)[pair]
        indices = [0,1,6]
        active = [j for j,i in enumerate(indices) if i in free]
        fixed = [j for j,i in enumerate(indices) if i not in free]
        for j in fixed:
            rhs -= kvl[:,j]*parts[indices[j]]
        apply([indices[j] for j in active], _plateau_regression(kvl[:,active], rhs), "plateau KVL")

    fast = [i for i in (2,5) if i in free]
    if not fast or t[0] != 0:
        return seeded
    # Only initialize the fast parasitics on the first 1.5 cycles. Preserve
    # native early samples but bound calibration cost for dense oscilloscope data.
    early = train[t <= 1.5*period]
    if len(early) < 12:
        return seeded
    rows = np.unique(np.r_[np.arange(min(64,len(early))),
                           np.linspace(0,len(early)-1,min(512,len(early)),dtype=int)])
    early = early[rows]
    scale = np.maximum(np.ptp(early[:,1:3], axis=0), 1e-6)
    early_gate = history[0] <= early[-1,0]
    gate_t, gate = history[0][early_gate], history[1][early_gate]
    def start_residual(log_fast):
        p = np.array(parts)
        p[fast] = np.exp(log_fast)
        prediction = simulate(early[:,0], gate, options.vin, options.resistance_ohm, p,
                              options.frequency_hz, profile, gate_t, step_s=step_s)
        return ((prediction-early[:,1:3])/scale).ravel()
    base = np.array(parts)[fast]
    best = None
    residual = start_residual(np.log(base))
    loss = residual @ residual
    for factors in (np.ones(len(fast)), np.array([.25 if i==2 else 2. for i in fast])):
        try:
            trial = least_squares(start_residual, np.log(base*factors), diff_step=1e-5,
                                  max_nfev=35, bounds=(np.log(1e-16), np.log([PARTS[i][3] for i in fast])))
        except (ValueError, FloatingPointError, np.linalg.LinAlgError):
            continue
        if 2*trial.cost < loss:
            best, loss = np.exp(trial.x), 2*trial.cost
    apply(fast, best, "startup Cw/ESL calibration")
    return seeded


def fit(train, options, history):
    from .identification import weak_integral_seed
    from .pann_adapter import run_worker

    given = [getattr(options, field) for _, field, _, _ in PARTS]
    free = [i for i, value in enumerate(given) if value is None]
    parts = [part[2] if value is None else value for part, value in zip(PARTS, given)]
    seed_sources = {PARTS[i][0]: "nominal starting scale" for i in free}
    seed_options = options.model_copy(update={"mode": "LC", "inductor_resistance_ohm": parts[1],
                                              "capacitor_esr_ohm": parts[4]})
    step_s = measured_replay_step(train[:,0], history[0])
    profile = PROFILE if options.controller is None else profile_for(options.model_copy(update={"include_parasitics":False}))
    try:
        seed, _ = weak_integral_seed(train, seed_options)
        parts[0], parts[3] = map(float, seed[:2])
        seed_sources.update(L_H="weighted integral", C_F="weighted integral")
    except (ValueError, np.linalg.LinAlgError):
        if len(free) <= 2:
            raise
    if len(free) > 2:
        seed_sources.update(_joint_seed(train, history, options, parts, free, step_s, profile))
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
                   epochs=options.epochs, profile=profile,
                   median_training_sample_step_s=float(np.median(np.diff(train[:, 0]))))
    if importlib.util.find_spec("torch") is None:
        executable = Path(os.getenv("PANN_PYTHON", ""))
        if not executable.is_file():
            raise ValueError("完整非理想 PANN 需要可用的 PyTorch 环境。")
        fitted, training = run_worker({"full_stage":payload}, executable)
    else:
        fitted, training = train_model(**payload)
    diagnostics = training.pop("local_identifiability", {})
    training["initialization_sources"] = seed_sources
    if len(free) > 2:
        training["initialization"] = " / ".join(dict.fromkeys(seed_sources.values()))
        training["waveform_seeded_parameters"] = [k for k, source in seed_sources.items()
                                                  if source != "nominal starting scale"]
    else:
        training["initialization"] = "training-only weighted integral"
    status = {k: "estimate" if i in free else ("fixed" if v else "ignored")
              for i, ((k,*_),v) in enumerate(zip(PARTS,parts))}
    return fitted, dict(pann=training, parameter_status=status, fixed_step_s=step_s, **diagnostics,
                        power_stage_model="full_nonideal_buck", sampling_branch_included=True,
                        parameter_at_bound=training["parameter_at_bound"], drive_source="measured PWM",
                        method="PANN · full switched Buck · measured PWM")


def train_model(train, gate_t, gate, parts, vin, load, frequency, epochs, profile, free, step_s,
                median_training_sample_step_s):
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
    optimizer = None if joint else torch.optim.Adam([log_parts], lr=.01)
    scheduler = None if joint else torch.optim.lr_scheduler.StepLR(optimizer, step_size=50, gamma=.4)
    target = torch.from_numpy(data[:,1:3])
    scale = torch.from_numpy(np.maximum(np.ptp(data[:,1:3], axis=0),1e-6))
    dt = np.diff(t)
    weight = torch.from_numpy(np.r_[dt[0], dt[:-1]+dt[1:], dt[-1]] / (2*(t[-1]-t[0])))
    history = []
    best_loss = float("inf")
    diagnostics = {}
    stop_reason = "epoch_budget"
    if joint:
        # Damped Gauss-Newton PANN training. The columns are derivatives of
        # the same physical recurrent waveform used by autograd above. Form
        # curvature in log coordinates, scaled by the channel/time loss.
        residual_scale = weight.sqrt()[:,None]/scale
        def residual(q):
            return ((torch.from_numpy(replay(q.numpy()))-target)*residual_scale).flatten()
        def jacobian(q):
            return torch.column_stack([(residual(q+delta)-residual(q-delta))/2e-5
                                       for delta in torch.eye(len(free),dtype=q.dtype)*1e-5])
        q = log_parts.detach().clone()
        error = residual(q)
        jac = None
        damping, accepted = .01, 0
        eye = torch.eye(len(q),dtype=q.dtype)
    for epoch in range(epochs+1):
        if joint:
            loss = error.dot(error)/2
        else:
            optimizer.zero_grad()
            prediction = CircuitWaveform.apply(log_parts)
            loss = (weight[:,None]*((prediction-target)/scale).square()).sum()/2
        if not torch.isfinite(loss):
            raise ValueError("完整非理想 PANN 的波形损失非有限，请核对输入与固定参数。")
        values = base.copy()
        values[free] = np.exp(q.numpy() if joint else log_parts.detach().numpy())
        history.append(dict(epoch=epoch, loss=loss.item(), R_ohm=load,
                            **{part[0]: float(v) for part,v in zip(PARTS,values)}))
        if loss.item() < best_loss:
            best_loss, best_epoch, best = loss.item(), epoch, values
        if epoch == epochs:
            break
        if joint:
            if jac is None:
                jac = jacobian(q)
                norms = torch.linalg.vector_norm(jac, dim=0).clamp_min(1e-16)
                scaled = jac/norms
                normal, gradient = scaled.T@scaled, scaled.T@error
            direction = torch.linalg.solve(normal+damping*eye,-gradient)/norms
            proposal = torch.clamp(q+direction.clamp(-.5,.5),min=lower_log,max=upper_log)
            if torch.equal(proposal,q):
                stop_reason = "numerical_stationarity"
                break
            try:
                candidate = residual(proposal)
                improves = candidate.dot(candidate) < 2*loss
            except (ValueError, FloatingPointError, np.linalg.LinAlgError):
                improves = False
            if improves:
                q, error = proposal, candidate
                damping, jac = max(1e-9,damping/3), None
                accepted += 1
            else:
                damping *= 4
        else:
            loss.backward()
            if not torch.isfinite(log_parts.grad).all():
                raise ValueError("完整非理想 PANN 梯度非有限。")
            optimizer.step()
            with torch.no_grad():
                log_parts.clamp_(min=lower_log, max=upper_log)
            scheduler.step()
    if joint:
        if jac is None:
            jac = jacobian(q)
        matrix = jac.numpy()
        _, singular, directions = np.linalg.svd(matrix, full_matrices=False)
        weak = np.sum(directions[singular < max(singular[0]*1e-7,1e-8)]**2,axis=0)>.05
        weak |= np.linalg.norm(matrix,axis=0)<np.linalg.norm(error.numpy())*.05
        for i,partner in ((2,0),(5,3)):
            if i in free and median_training_sample_step_s > np.pi*np.sqrt(best[i]*best[partner])/4:
                weak[free==i] = True
        diagnostics = dict(accepted_updates=accepted, optimizer="damped_gauss_newton",
                           local_identifiability=dict(weak_parameters=[k for k,w in zip(keys,weak) if w],
                               identifiability_condition_number=float(singular[0]/singular[-1])
                               if singular[-1]>1e-30*singular[0] else 1e30))
    selected = best[free]
    return best, dict(epochs=epochs, completed_epochs=history[-1]["epoch"], best_epoch=best_epoch,
                      best_training_loss=best_loss, stop_reason=stop_reason, dt_s=step_s, **diagnostics,
                      best_at_budget_end=best_epoch==epochs, state_warmup_epochs=0,
                      initial_state_mode="model_power_up", median_training_sample_step_s=median_training_sample_step_s,
                      trainable_parameters=keys, initial_parts_SI=dict(zip((part[0] for part in PARTS), parts)),
                      initial_parameters=[parts[0],parts[3],load], epoch_history=history,
                      history=history[::10], training_end_s=float(t[-1]), loss_samples=len(t),
                      gate_transitions=len(gate)-1, parameter_at_bound=bool(np.any(selected<=1.00001e-16) or np.any(selected>=upper*.99999)),
                      convergence=assess_training(history,dict(zip(keys,selected)),best_loss,"FULL_STAGE",parameter_keys=keys))
