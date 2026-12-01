"""Build a Case C cause library only from two independently timed PLECS calibration runs.
The 403 us and 428 us blind challenges are held out. The output contains
class-level signatures derived from 343/344 us and 463 us calibration runs.
"""
from pathlib import Path
import argparse,json,hashlib,sys
import numpy as np

from lab_paths import LAB, backend_root
sys.path.insert(0,str(backend_root()))
from backend.fault_diagnosis import compare_waveforms
from backend.data import read_csv, suggest_mapping, extract
from backend.schemas import Mapping

def waveform(p):
    d=read_csv(p.read_bytes(),'waveform.csv')
    return extract(d,Mapping(**suggest_mapping(d)))[0]

def build(manifest, output):
    cases=json.loads(manifest.read_text(encoding='utf8'))
    ref=waveform(LAB/'reference/healthy_C.csv')
    _,_,domain=compare_waveforms(ref,ref)
    feature_rows=[]; evidence=[]
    for group,t in [('calibration',343.),('calibration_late',463.)]:
        for name,info in cases.items():
            event_us=344. if group=='calibration' and name=='CaseC_MOSOpen' else t
            path=LAB/group/(name+'.csv')
            a=waveform(path)
            result, feature,_=compare_waveforms(a,ref)
            if info['code']!='healthy' and feature is None:
                raise ValueError(f'{group}/{name}: '+str(result))
            if info['code']=='healthy':
                assert result['status']=='normal', result
                continue
            detected=result['event_time_s']*1e6
            if not event_us-3 < detected < event_us+90:
                raise ValueError(f'{group}/{name}: onset {detected} (expected near {t})')
            feature_rows.append(dict(code=info['code'],feature=feature.tolist(), calibration_us=event_us))
            evidence.append(dict(model=name,calibration_us=event_us,detected_us=detected,
                                 sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    matrix=np.array([r['feature'] for r in feature_rows])
    scale=np.maximum(.18,np.quantile(abs(matrix-np.median(matrix,axis=0)),.75,axis=0))
    dist_same=[]
    for row in feature_rows:
        partner=next(r for r in feature_rows if r['calibration_us']!=row['calibration_us'] and r['code']==row['code'])
        dist_same.append(float(np.sqrt(np.mean(((np.array(row['feature'])-partner['feature'])/scale)**2))))
    limit=float(np.clip(max(dist_same)*1.25,.45,2.5))
    library=dict(version=1,scope='Matched healthy startup at the calibrated nonideal Buck case C; candidates indicate waveform similarity only.',
                 calibration_event_us=[343,344,463],domain=domain.tolist(),feature_scale=scale.tolist(),
                 distance_limit=limit,entries=feature_rows)
    output.parent.mkdir(exist_ok=True,parents=True)
    output.write_text(json.dumps(library,separators=(',',':'),allow_nan=False)+'\n',encoding='utf8')
    (LAB/'calibration_evidence.json').write_text(json.dumps(dict(records=evidence,bidirectional_class_distances=dist_same,distance_limit=limit),indent=2),encoding='utf8')
    print('Templates',len(feature_rows),'domain',domain,'distance limit',limit)
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('manifest',type=Path);p.add_argument('output',type=Path);args=p.parse_args();build(args.manifest,args.output)
