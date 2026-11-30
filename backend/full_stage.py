"""Switched Buck waveform fit. The CSV current is the winding current, vo is terminal voltage."""
import numpy as np
from functools import partial
from .full_stage_circuit import STEP, TICK_TOLERANCE, simulate
from .controller import PROFILE, profile_for
from scipy.optimize import least_squares

# Result key, option (SI), numerical starting scale, upper search limit.
PARTS = (
    ("L_H", "inductance_h", 1e-4, 1.),
    ("rL_ohm", "inductor_resistance_ohm", .1, 1000.),
    ("Cw_F", "winding_capacitance_f", 1e-10, 1e-3),
    ("C_F", "capacitance_f", 1e-4, 1.),
    ("rC_ohm", "capacitor_esr_ohm", .1, 1000.),
    ("ESL_H", "capacitor_esl_h", 1e-8, .1),
    ("Ron_ohm", "switch_resistance_ohm", .05, 1000.),
)


def predict(t, history, options, parts, *, step_s=STEP):
    times, gate = history if history is not None else (None, None)
    profile = PROFILE if options.controller is None else profile_for(options.model_copy(update={"include_parasitics": False}))
    return simulate(t, gate, options.vin, options.resistance_ohm, parts,
                    options.frequency_hz, profile=profile, gate_times=times, step_s=step_s)


def measured_replay_step(observation_times, gate_times):
    """Use a 1 ns clock when training inputs contain samples between 2 ns ticks."""
    ticks = np.concatenate((observation_times, gate_times)) / (STEP / 2)
    nearest = np.rint(ticks)
    if np.all(np.abs(ticks - nearest) <= TICK_TOLERANCE) and np.any(nearest % 2 == 1):
        return STEP / 2
    return STEP


def unobservable_keys(settings):
    """Unknown components in open or shorted branches, in result order."""
    inactive = set()
    if settings.get("capacitance_f") == 0:
        inactive.update(("rC_ohm", "ESL_H"))
    if settings.get("inductance_h") == 0 and settings.get("inductor_resistance_ohm") == 0:
        inactive.add("Cw_F")
    return [key for key, field, _, _ in PARTS if key in inactive and settings.get(field) is None]


def fit(train, options, history):
    given = [getattr(options, field) for _,field,_,_ in PARTS]
    unavailable = unobservable_keys(options.model_dump())
    disconnected = {i for i, part in enumerate(PARTS) if part[0] in unavailable}
    free = np.array([i for i,v in enumerate(given) if v is None and i not in disconnected], dtype=int)
    parts = np.array([default if v is None else v for v,(_,_,default,_) in zip(given,PARTS)])
    status = {key: ("estimate" if v is None else "ignored" if v==0 else "fixed")
              for v,(key,*_) in zip(given,PARTS)}
    diagnostics = {"power_stage_model":"full_nonideal_buck", "parameter_status":status,
                   "method":"Switched-circuit waveform least squares", "drive_source": "measured PWM" if history is not None else "PLECS RC closed loop",
                   "fixed_step_s": STEP, "sampling_branch_included": True,
                   "identifiability_condition_number":1., "parameter_at_bound":False}
    if history is not None:
        diagnostics["fixed_step_s"] = measured_replay_step(train[:,0], history[0])
    replay = partial(predict, step_s=diagnostics["fixed_step_s"])
    for i in disconnected:
        parts[i] = 0.  # Numerical placeholder used only by the simulator.
        status[PARTS[i][0]] = "unobservable"
    diagnostics["unobservable_parameters"] = unavailable
    diagnostics["weak_parameters"] = unavailable
    if not len(free):
        return parts,diagnostics
    data = train[:,1:3]
    scale = np.maximum(np.ptp(data,axis=0),[1e-6,1e-6])
    dt = np.diff(train[:,0])
    weight = np.sqrt(np.r_[dt[0],(dt[:-1]+dt[1:])/2,dt[-1]] / np.mean(dt))
    def residual(log_values, t=train[:,0], target=data, channel_scale=scale, time_weight=weight):
        p = parts.copy()
        p[free] = np.exp(log_values)
        predicted = replay(t,history,options,p)
        return (((predicted-target)/channel_scale)*time_weight[:,None]).ravel()
    bounds = (np.log([1e-16]*len(free)), np.log([PARTS[i][3] for i in free]))
    def optimize(seed):
        return least_squares(residual, np.log(seed[free]), bounds=bounds, diff_step=1e-5, max_nfev=120)

    # In closed loop a distant seed can change PWM edges across the entire
    # waveform. Seed the unknown parameter(s) from the startup transient.
    startup_result = None
    closed_loop_lc = history is None and np.array_equal(free, [0, 3])
    use_startup = closed_loop_lc or (history is None and len(free) == 1 and not disconnected)
    if use_startup and train[0,0] == 0:
        count = np.searchsorted(train[:,0], .25/options.frequency_hz, side="right")
        if 5 <= count < len(train):
            startup = data[:count]
            startup_weight = weight[:count].copy()
            startup_weight[-1] = np.sqrt(dt[count-2] / np.mean(dt))
            diagnostics["startup_window_samples"] = int(count)
            diagnostics["startup_window_end_s"] = float(train[count-1,0])
            try:
                seed_fit = least_squares(residual, np.log(parts[free]), bounds=bounds,
                    args=(train[:count,0], startup, np.maximum(np.ptp(startup,axis=0),1e-6), startup_weight),
                    diff_step=1e-5, max_nfev=50, gtol=1e-13, ftol=1e-13, xtol=1e-12)
                if seed_fit.success:
                    seed = parts.copy()
                    seed[free] = np.exp(seed_fit.x)
                    startup_result = optimize(seed)
                    if startup_result.success:
                        diagnostics["startup_parameter_seeds_SI"] = {PARTS[i][0]: float(seed[i]) for i in free}
                        if closed_loop_lc:
                            diagnostics["startup_LC_seed_SI"] = seed[free].tolist()
            except (ValueError, np.linalg.LinAlgError, FloatingPointError):
                pass  # The standard full-window initialization remains available.
    varying_resonance = 2 in free or 5 in free
    measured_lc = history is not None and 0 in free and 3 in free
    joint_closed = history is None and 0 in free and 3 in free and len(free)>2
    try:
        if measured_lc:
            from .full_stage_measured import measured_lc_fit
            result, diagnostics["multistart"] = measured_lc_fit(train, history, options, parts,
                free, bounds, replay, [part[0] for part in PARTS])
        elif joint_closed:
            from .full_stage_closed import closed_loop_joint_fit
            result, diagnostics["multistart"] = closed_loop_joint_fit(train, options, parts, free,
                bounds, residual, [part[0] for part in PARTS])
            diagnostics["closed_loop_joint_strategy"] = (
                "startup_continuation" if diagnostics["multistart"]["startup_windows_s"] else "full_window_multistart")
        elif startup_result is not None and startup_result.success and np.sqrt(np.mean(startup_result.fun**2)) <= 1e-7:
            result = startup_result
        else:
            result = optimize(parts)
    except (ValueError, np.linalg.LinAlgError, FloatingPointError):
        if measured_lc or joint_closed or (not varying_resonance and not (startup_result is not None and startup_result.success)):
            raise
        result = None
    if startup_result is not None and startup_result.success and (
            result is None or not result.success or startup_result.cost < result.cost):
        result = startup_result
    # If the initial resonance is outside the measurement bandwidth, try a
    # second basin whose capacitive/inductive reactance equals the load at
    # the sampling Nyquist frequency. Fixed and omitted values stay intact.
    alternate = None
    if not (measured_lc or joint_closed) and varying_resonance and (result is None or not result.success or np.sqrt(np.mean(result.fun**2)) > 1e-5):
        seed = parts.copy()
        omega = np.pi / np.median(dt)
        for i, value in ((2, 1/(omega*options.resistance_ohm)), (5, options.resistance_ohm/omega)):
            if i in free:
                seed[i] = np.clip(value, 1e-16, PARTS[i][3])
        try:
            alternate = optimize(seed)
        except (ValueError, np.linalg.LinAlgError, FloatingPointError):
            if result is None or not result.success:
                raise
        else:
            if alternate.success and (result is None or not result.success or alternate.cost < result.cost):
                result = alternate
    if result is None or not result.success:
        raise ValueError("七参数拟合未收敛，请检查单位、PWM 对齐和初始状态，或固定已知器件值。")
    if use_startup:
        initialization = "startup_transient" if result is startup_result else "default"
        if result is alternate:
            initialization = "resonance"
        diagnostics["initialization_used"] = initialization
        if closed_loop_lc:
            diagnostics["lc_initialization_used"] = initialization
    parts[free] = np.exp(result.x)
    # Log sensitivities compare proportional changes across H, F and ohms.
    _,s,vh = np.linalg.svd(result.jac,full_matrices=False)
    tol = max(s[0]*1e-7,1e-8*np.sqrt(len(result.fun)/2))
    weak = np.sum(vh[s<tol]**2,axis=0)>.05
    weak |= result.active_mask!=0
    if joint_closed or measured_lc:
        spans = diagnostics["multistart"]["parameter_span_pct"]
        weak |= np.array([spans.get(PARTS[i][0],0)>5 for i in free])
    # A small normalized sensitivity relative to the residual also indicates
    # poor practical resolution even if the Jacobian is mathematically full rank.
    weak |= np.linalg.norm(result.jac,axis=0) < np.linalg.norm(result.fun)*.05
    # Flag small parasitics whose resonance is poorly resolved in this trace.
    for i, partner in ((2,0),(5,3)):
        if i in free and parts[partner]>0 and np.median(dt)>np.pi*np.sqrt(parts[i]*parts[partner])/4:
            weak[free==i] = True
    # Use the same finite reporting ceiling for a rank-zero Jacobian as for
    # rank-deficient matrices with some nonzero sensitivity.
    condition = 1e30 if s[-1] <= 1e-30*s[0] else float(s[0]/s[-1])
    diagnostics.update(weak_parameters=unavailable+[PARTS[i][0] for i in free[weak]],
                       identifiability_condition_number=condition,
                       parameter_at_bound=bool(np.any(result.active_mask)),evaluations=result.nfev)
    return parts,diagnostics

