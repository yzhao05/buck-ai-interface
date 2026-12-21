"""Bind displayed comparison rows to authoritative paired PANN fits."""

import json
from types import SimpleNamespace

import pytest

from backend.fault_v2_fit import match_fits
from backend.full_stage import PARTS
from backend.schemas import Mapping


def native_result(dataset, mapping, fit, *, vin=28., resistance_ohm=6., frequency_hz=100000.):
    """Represent a V2 fit using the server's identification result field names."""
    def metrics(values):
        return dict(current_nrmse_pct=values["iL"], voltage_nrmse_pct=values["vo"])

    start, split, end = fit["window_s"]
    keys = [k for k, *_ in PARTS]
    weak = fit["weak_parameters"]
    options = dict(method="pann", mode="FULL_STAGE", pwm_source="measured", vin=vin,
                   frequency_hz=frequency_hz, resistance_ohm=resistance_ohm, start_s=start, end_s=end,
                   train_fraction=.7, epochs=fit["epoch_budget"], **{field: None for _,field,*_ in PARTS})
    training = dict(trainable_parameters=keys, training_end_s=split, parameter_at_bound=fit["at_bound"],
                    completed_epochs=fit["completed_epochs"], accepted_updates=fit["accepted_updates"],
                    stop_reason="epoch_budget", best_epoch=fit.get("best_epoch"))
    diagnostics = dict(pann=training, weak_parameters=weak, parameter_at_bound=fit["at_bound"],
                       parameter_status=dict.fromkeys(keys,"estimate"), drive_source="measured PWM",
                       identifiability_condition_number=fit.get("condition_number"))
    reasons = []
    if fit.get("condition_number", 0) > 100:
        reasons.append({"code":"condition_number"})
    if fit["completed_epochs"] < 42:
        reasons.append({"code":"pann_insufficient_history"})
    if weak:
        reasons.append({"code":"weak_circuit_parameters"})
    return dict(method="pann", options=options, file_sha256=dataset.sha256, mapping=mapping.model_dump(),
                parameters={**fit["parameters"], "R_ohm":resistance_ohm}, diagnostics=diagnostics,
                training_metrics=metrics(fit["train_nrmse_pct"]), metrics=metrics(fit["holdout_nrmse_pct"]),
                train_start_s=start, train_end_s=split, validation_end_s=end,
                quality="需复核" if reasons else "模型内拟合一致", review_reasons=reasons)


DISPLAY = {"L_H":("µH",1e6), "C_F":("µF",1e6), "Cw_F":("pF",1e12), "ESL_H":("nH",1e9)}


def selected_pair(a,b):
    """Build the minimal comparison-actions.js agentPair JSON structure."""
    results = [a,b]
    waves = [dict(id=side, filename="", sha256=r["file_sha256"], signals=list(r["mapping"].values()))
             for side,r in zip(("A","B"),results)]
    runs = []
    for w,r in zip(waves,results):
        training = r["diagnostics"]["pann"]
        runs.append(dict(**w, method=r["method"], pwm_source=r["options"]["pwm_source"],
                         mode=r["options"]["mode"], train_end_s=r["train_end_s"], **r["metrics"],
                         pann_stop_reason=training["stop_reason"], pann_completed_epochs=training["completed_epochs"],
                         quality=r["quality"], review_reasons=[reason["code"] for reason in r["review_reasons"]]))
    parameters = []
    for key in a["parameters"]:
        unit,scale = DISPLAY.get(key, ("Ω",1.))
        value = dict(key=key, unit=unit, label=key)
        for side,r in zip(("A","B"), results):
            value[side.lower()] = r["parameters"][key]*scale
            value["status"+side] = ("fixed" if key=="R_ohm" else
                                     "weak" if key in r["diagnostics"]["weak_parameters"] else "estimated")
        parameters.append(value)
    return dict(workspace=dict(id="",name=""), waves=waves, runs=runs,
                parameters=parameters, assessment=dict(reference_healthy=True))


@pytest.fixture
def pair():
    a = SimpleNamespace(sha256="a"*64)
    b = SimpleNamespace(sha256="b"*64)
    ma = Mapping(time="t", current="iL", voltage="v", pwm="pwm", time_unit="us")
    mb = Mapping(time="time", current="i", voltage="vo", pwm="g", current_unit="mA")
    fit = dict(parameters=dict(L_H=80e-6, rL_ohm=.3, Cw_F=40e-12, C_F=420e-6, rC_ohm=.12, ESL_H=20e-9,
                               Ron_ohm=.062),
               window_s=[.0005, .00071, .0008], weak_parameters=["ESL_H"],
               epoch_budget=15, completed_epochs=15, accepted_updates=10, at_bound=False,
               condition_number=5298., train_nrmse_pct=dict(iL=1., vo=2.), holdout_nrmse_pct=dict(iL=3., vo=4.))
    target = dict(fit, parameters=dict(fit["parameters"],rC_ohm=.25), weak_parameters=["Cw_F"])
    return (b, mb, a, ma, {"event_time_s": .0004}), [native_result(a,ma,fit),native_result(b,mb,target)]


def resolve(pair, snapshot=None, jobs=None):
    inputs, records = pair
    if snapshot is None:
        snapshot = selected_pair(*records)
    return match_fits(*inputs, saved_pair=json.dumps(snapshot), results=iter(records if jobs is None else jobs))


def test_browser_si_and_weak_directions(pair):
    b,a,reason = resolve(pair)
    assert reason is None
    assert a["weak_parameters"] == ["ESL_H"] and b["weak_parameters"] == ["Cw_F"]
    assert b["parameters"]["rC_ohm"] == .25 and a["parameters"]["rC_ohm"] == .12
    assert a["parameters"]["L_H"] == 80e-6 and a["parameters"]["Cw_F"] == 40e-12
    assert b["parameters"]["C_F"] == 420e-6 and b["parameters"]["ESL_H"] == 20e-9
    assert "R_ohm" not in a["parameters"] and len(a["parameters"]) == 7
    assert a["train_nrmse_pct"] == {"iL":1., "vo":2.}
    assert b["holdout_nrmse_pct"] == {"iL":3., "vo":4.}
    assert a["accepted_updates"] == 10 and a["valid"] and not a["at_bound"]


def test_si_snapshot_and_greek_micro(pair):
    a,b = pair[1]
    snapshot = selected_pair(a,b)
    snapshot["parameters"].pop()  # optional R_ohm
    for p in snapshot["parameters"]:
        if p["key"] == "L_H":
            p.update(unit="H", a=80e-6, b=80e-6)
        if p["key"] == "C_F":
            p["unit"] = "μF"
    assert resolve(pair,snapshot)[2] is None


def test_no_silent_pair_or_substitution(pair):
    inputs, results = pair
    assert match_fits(*inputs, results=results) == (None,None,"no_pair")
    assert resolve(pair, jobs=[]) == (None,None,"unverified_pair")
    assert resolve(pair, jobs=results[:1]) == (None,None,"unverified_pair")
    assert resolve(pair, jobs=results[::-1])[2] is None
    for bad in ("null", "{", "", 1):
        assert match_fits(*inputs, results=results, saved_pair=bad) == (None,None,"review_only")


@pytest.mark.parametrize("side",[0,1])
@pytest.mark.parametrize("field,value",[
    ("train_end_s",.00054), ("quality","模型内拟合一致"), ("review_reasons",[]),
    ("current_nrmse_pct",.02), ("voltage_nrmse_pct",.03), ("pann_completed_epochs",12),
    ("pann_stop_reason","numerical_stationarity"), ("method","circuit_fit"),
    ("mode","LC"), ("pwm_source","controller"), ("pann_fit_end_s",.00031),
])
def test_cannot_forge_fit_claims(pair,side,field,value):
    snapshot = selected_pair(*pair[1])
    snapshot["runs"][side][field] = value
    assert resolve(pair,snapshot)[:2] == (None,None)


@pytest.mark.parametrize("field,value",[("a",100),("b",1e-6),("unit","nH"),("unit","H"),
                                        ("statusA","weak"),("statusB","fixed")])
def test_cannot_substitute_values_or_units(pair,field,value):
    snapshot = selected_pair(*pair[1])
    snapshot["parameters"][0][field] = value
    assert resolve(pair,snapshot) == (None,None,"unverified_pair")


def test_complete_distinct_parameters(pair):
    for operation in ("drop","duplicate","unknown"):
        snapshot = selected_pair(*pair[1])
        p = snapshot["parameters"]
        if operation == "drop":
            p.pop(1)
        elif operation == "duplicate":
            p.append(dict(p[1]))
        else:
            p[1]["key"] = "unknown"
        assert resolve(pair,snapshot) == (None,None,"unverified_pair")


@pytest.mark.parametrize("side",[0,1])
def test_all_mapping_columns_and_units_bound(pair,side):
    for i in range(7):
        snapshot = selected_pair(*pair[1])
        for field in ("waves","runs"):
            snapshot[field][side]["signals"][i] = "changed"
        assert resolve(pair,snapshot)[2] == "file_or_mapping_mismatch"
    snapshot = selected_pair(*pair[1])
    for field in ("waves","runs"):
        snapshot[field][side]["sha256"] = "f"*64
    assert resolve(pair,snapshot)[2] == "file_or_mapping_mismatch"
    snapshot = selected_pair(*pair[1])
    snapshot["assessment"]["reference_healthy"] = False
    assert resolve(pair,snapshot)[2] == "file_or_mapping_mismatch"


@pytest.mark.parametrize("metric",["training_metrics","metrics"])
@pytest.mark.parametrize("channel",["current_nrmse_pct","voltage_nrmse_pct"])
def test_replay_limits_include_training_and_holdout(pair,metric,channel):
    a,b = pair[1]
    for side in (a,b):
        value = side[metric][channel]
        side[metric][channel] = 5.
        assert resolve(pair)[2] is None
        for bad in [5.00001,-.01,float("inf"),float("nan"),None]:
            side[metric][channel] = bad
            assert resolve(pair)[:2] == (None,None)
        side[metric][channel] = value


@pytest.mark.parametrize("location,field,value",[
    ("diagnostics","parameter_at_bound",True),
    ("pann","parameter_at_bound",True),
    ("pann","trainable_parameters",["L_H","C_F"]),
    ("pann","accepted_updates",0),
    ("pann","accepted_updates",True),
    ("pann","stop_reason","time_budget"),
    ("pann","training_end_s",.00032),
    ("pann","fault_window",{"fit_end_s":.0003}),
    ("diagnostics","weak_parameters",["unknown"]),
    ("diagnostics","unobservable_parameters",["C_F"]),
    ("options","capacitor_esr_ohm",.22),
    ("parameters","ESL_H",0.),
])
def test_replay_quality_and_joint_training(pair,location,field,value):
    row = pair[1][1]
    target = row["diagnostics"]["pann"] if location == "pann" else row[location]
    target[field] = value
    assert resolve(pair)[:2] == (None,None)


def test_pre_event_and_model_warnings(pair):
    inputs, records = pair
    inputs[-1]["event_time_s"] = .00071
    assert resolve(pair)[2] == "pre_event_only"
    inputs[-1]["event_time_s"] = .0004
    records[0]["review_reasons"].append({"code":"pwm_edge_resolution"})
    assert resolve(pair)[2] == "review_only"


@pytest.mark.parametrize("key,value",[("vin",30.),("resistance_ohm",10.),("frequency_hz",80000.),
                                     ("train_fraction",.6),("start_s",.00012)])
def test_incompatible_settings(pair,key,value):
    pair[1][1]["options"][key] = value
    assert resolve(pair)[2] == "condition_mismatch"


def test_bad_latest_match_cannot_fall_back_to_better_fit(pair):
    a,b = pair[1]
    bad = dict(b, training_metrics=dict(b["training_metrics"], voltage_nrmse_pct=11.))
    assert resolve(pair,jobs=[bad,a,b])[2] == "review_only"
    b["validation_end_s"] = .001
    assert resolve(pair)[2] == "condition_mismatch"


def test_native_identification_pair():
    """Exercise the trainer, CSV reader and actual native result without an adapter fixture."""
    import io

    import numpy as np

    from backend.data import read_csv
    from backend.full_stage_circuit import simulate
    from backend.identification import identify
    from backend.pann_adapter import available
    from backend.schemas import FitOptions

    if not available():
        pytest.skip("Requires local or configured PyTorch")
    options = FitOptions(mode="FULL_STAGE", method="pann", pwm_source="measured", epochs=10)
    mapping = Mapping(time="time", current="iL", voltage="vo", pwm="pwm")
    # Sample every 100 ns and add the last 2 ns tick before each measured edge.
    ticks = np.arange(0, 180001, 100)
    edges = ticks[(ticks % 10000 == 0) | (ticks % 10000 == 4500)]
    ticks = np.sort(np.r_[ticks, edges[1:]-2])
    t, gate = ticks * 1e-9, (ticks % 10000 < 4500).astype(float)

    def identify_wave(esr):
        truth = [53e-6, .27, 51e-12, 385e-6, esr, 19e-9, .07]
        y = simulate(t, gate, options.vin, options.resistance_ohm, truth, options.frequency_hz)
        stream = io.BytesIO()
        np.savetxt(stream, np.column_stack((t,y,gate)), delimiter=",", header="time,iL,vo,pwm", comments="")
        dataset = read_csv(stream.getvalue(), "wave.csv")
        return dataset, identify(dataset,mapping,options)

    a,ref = identify_wave(.17)
    b,subject = identify_wave(.24)
    inputs = (b,mapping,a,mapping,{"event_time_s":None})
    fit,baseline,reason = resolve((inputs,[ref,subject]))
    assert reason is None, (reason,ref["review_reasons"],subject["review_reasons"])
    for result,expected in ((fit,subject),(baseline,ref)):
        assert result["valid"]
        assert result["weak_parameters"] == expected["diagnostics"]["weak_parameters"]
        assert result["parameters"] == {k:expected["parameters"][k] for k,*_ in PARTS}
        assert result["accepted_updates"] == expected["diagnostics"]["pann"]["accepted_updates"]
        assert result["train_nrmse_pct"]["iL"] == expected["training_metrics"]["current_nrmse_pct"]
        assert result["holdout_nrmse_pct"]["vo"] == expected["metrics"]["voltage_nrmse_pct"]
