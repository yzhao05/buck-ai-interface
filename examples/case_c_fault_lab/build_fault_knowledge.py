"""Rebuild indexed waveform measurements from local Case C archives, never blind splits.

Run with the project interpreter and --lab <case_c_fault_lab> --workspace <ST4001>.
Raw waveforms and full file paths stay local. Only calibration summaries are bundled.
"""
from pathlib import Path
import argparse
import csv
import hashlib
import json
import sqlite3
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.fault_diagnosis import compare_waveforms, LIBRARY, template_sha256
from backend.fault_features import physical_features
from backend.pann_fault_windows import refine


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def read(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def values(p):
    with p.open(encoding="utf-8-sig") as f:
        if f.readline().strip() != "time,iL,vo,pwm":
            raise ValueError(p)
        a = np.loadtxt(f, delimiter=",")
    if (a.shape[1] != 4 or not np.isfinite(a).all() or not (np.diff(a[:,0]) > 0).all()
            or not np.isin(a[:,3],[0.,1.]).all() or a[0,0] != 0 or abs(a[-1,0]-.0008)>1e-12):
        raise ValueError(p)
    return a


def build(lab, workspace, out):
    out.mkdir(parents=True, exist_ok=True)
    evidence = load(lab / "calibration_evidence.json")["records"]
    manifest = load(lab / "case_key.json")
    library = load(LIBRARY)
    templates = {(row["code"], row["calibration_us"]):row["feature"] for row in library["entries"]}
    assert len(evidence) == len(templates) == 32
    rows, windows, calibrated = [], {}, {}
    cache = {}
    def measure(split,code,path,model,reference,expected,inject=None,estimate=None):
        h = sha(path)
        if h != expected:
            raise ValueError("Waveform does not match manifest: "+str(path))
        if reference not in cache:
            cache[reference] = values(reference)
        a, ref = values(path), cache[reference]
        ep = None
        if inject is None:
            # Different initial components do not share a healthy prefix.
            features = physical_features(a,ref,1e-5)
        else:
            detected, signature, _ = compare_waveforms(a,ref)
            features = detected["physical_features"]
            if split.startswith("calibration"):
                np.testing.assert_allclose(signature,templates[(code,inject)], rtol=1e-8,atol=1e-10)
            if code in ("intermittent_contact","capacitor_open") and detected["event_time_s"] is not None:
                # Independent test of returns in the local path, distinct from whole-waveform recovery.
                local={"period_s":features["period_s"]}
                refine(a,["intermittent_contact","capacitor_open"],local,detected["event_time_s"])
                ep=local.get("recovered_episodes")
        event=features["event_time_s"]
        tail=features["tail"]
        obs=tail["observed"]
        key=split+"/"+path.name
        windows[key]=features
        row=dict(source=split,code=code,filename=path.name,sha256=h,samples=len(a),injected_us=inject,
                 detected_us=None if event is None else round(event*1e6,6),local_returns=ep,
                 **features["recovery"],**obs,**{"delta_"+k:v for k,v in tail["delta"].items()},
                 csv_path=str(path),model_path=str(model),model_sha256=sha(model),
                 reference_path=str(reference),reference_sha256=sha(reference),
                 pann_L_uH=None,pann_C_uF=None,pann_ESR_ohm=None,pann_quality=None,pann_use=None)
        if estimate:
            for k,v in estimate.items():
                row[k]=v
        rows.append(row)
        if split.startswith("calibration"):
            subset={k:row[k] for k in ("source","filename","sha256","injected_us","detected_us","local_returns",
                    "current_mean_A","voltage_mean_V","current_min_A","current_ripple_A","voltage_ripple_V",
                    "dv_di_ohm","on_slope_A_per_us","off_slope_A_per_us","duty_pct","abnormal_cycles",
                    "observed_cycles","recovery_count")}
            subset["model"]=model.name
            subset["plot"]="plots/"+code+("_late" if split=="calibration_late" else "")+".png"
            calibrated.setdefault(code,[]).append(subset)
    ref=lab/"reference/healthy_C.csv"
    for rec in evidence:
        m, t = rec["model"],rec["calibration_us"]
        split={343:"calibration",344:"calibration",463:"calibration_late"}[t]
        measure(split,manifest[m]["code"],lab/split/(m+".csv"),lab/"models"/(m+".plecs"),ref,rec["sha256"],t)
    assert len(calibrated)==16 and all(len(items)==2 for items in calibrated.values())
    for k in calibrated:
        calibrated[k].sort(key=lambda row:row["injected_us"])
    print("Calibration vectors verified",len(rows),flush=True)
    archive=workspace/"Buck_C_19"
    for case in read(archive/"summary.csv"):
        if case["编号"] in ("F12","F13"):
            continue
        stem=case["编号"]+"_"+case["代码"]
        estimate=dict(pann_L_uH=float(case["L_µH"]),pann_C_uF=float(case["C_µF"]),pann_ESR_ohm=float(case["rC_Ω"]),
                      pann_quality=case["PANN质量"],pann_use=case["估计值用途"])
        measure("archive",case["代码"],archive/"csv"/(stem+".csv"),archive/"models"/(stem+".plecs"),
                archive/"csv/H00_healthy.csv",case["CSV_SHA256"],float(case["首次注入_us"]) if case["首次注入_us"] else None,estimate)
    old=workspace/"Buck_Maintenance_20261215"
    more=workspace/"outputs/Maintain_T05_T06"
    for r in read(more/"maintain_records.csv"):
        if not r["阶段"]:
            continue
        stem=Path(r["波形"]).stem
        folder=more if r["阶段"] in ["T05","T06"] else old
        estimate=dict(pann_L_uH=float(r["L_µH"]),pann_C_uF=float(r["C_µF"]),pann_ESR_ohm=float(r["rC_Ω"]),
                      pann_quality=r["PANN质量"],pann_use="上电前已设定参数，单独对照")
        measure("maintenance",r["组别"],folder/"csv"/r["波形"],folder/"models"/(stem+".plecs"),
                old/"csv/H00_T00_Healthy.csv",r["SHA256"],estimate=estimate)
    with (out/"features.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    def save(p,data):
        p.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+"\n",encoding="utf8")
    save(out/"windows.json",windows)
    # Keep one entry per provenance, including identical records bearing distinct labels.
    with sqlite3.connect(out/"waveform_index.sqlite3") as db:
        db.execute("CREATE TABLE IF NOT EXISTS cases (source TEXT, filename TEXT, code TEXT, sha256 TEXT, csv_path TEXT, model_path TEXT, reference_path TEXT, features_json TEXT, PRIMARY KEY(source,filename))")
        db.executemany("INSERT OR REPLACE INTO cases VALUES (?,?,?,?,?,?,?,?)",[
            tuple(r[k] for k in ("source","filename","code","sha256","csv_path","model_path","reference_path"))+
            (json.dumps(windows[r["source"]+"/"+r["filename"]],allow_nan=False),) for r in rows])
    db.close()
    healthy=physical_features(values(ref),values(ref),1e-5)["tail"]["observed"]
    # Keep the historical data separate from the two classifier templates.
    cases={}
    for r in rows:
        if r["source"] not in ("archive","maintenance"):
            continue
        keys=["filename","sha256","injected_us","detected_us","current_ripple_A","voltage_ripple_V",
              "dv_di_ohm","current_mean_A","voltage_mean_V","local_returns"]
        if r["injected_us"] is None:
            keys += ["pann_L_uH","pann_C_uF","pann_ESR_ohm","pann_quality"]
        cases.setdefault(r["source"]+"/"+r["code"],[]).append({k:r[k] for k in keys})
    # Only Git-managed JSON is normalized. CSV and model digests remain byte-exact.
    payload=dict(version=1,template_sha256=template_sha256(),reference_sha256=sha(ref),reference_tail=healthy,
                 records=calibrated,history=cases)
    save(out/"fault_measurements.json",payload)
    print("Records",len(rows),"distinct hashes",len({r['sha256'] for r in rows}),"calibration labels",len(calibrated),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab",type=Path,required=True)
    parser.add_argument("--workspace",type=Path,required=True)
    args=parser.parse_args()
    build(args.lab,args.workspace,args.workspace/"outputs/Fault_Knowledge")
