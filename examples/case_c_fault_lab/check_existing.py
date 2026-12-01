"""Apply the unmodified web parameter-identification path to one waveform (independent of its label)."""
import json, os, sys
from pathlib import Path
root=Path(sys.argv[1]); src=Path(sys.argv[2]); out=Path(sys.argv[3]); sys.path.insert(0,str(root))
from backend.data import read_csv,suggest_mapping,analyze
from backend.identification import identify
from backend.schemas import Mapping,FitOptions
d=read_csv(src.read_bytes(),'untagged.csv')
m=Mapping(**suggest_mapping(d))
stats=analyze(d,m)
opts=FitOptions(mode='FULL_STAGE',method='pann',pwm_source='measured',epochs=200,vin=28.,frequency_hz=100000.,resistance_ohm=6.,start_s=0.,end_s=.0008,train_fraction=.7)
ev={'original_analyze_has_fault_status':('fault' in stats or 'event_time_s' in stats),'sha256':d.sha256,'requested_epochs':opts.epochs}
try:
    r=identify(d,m,opts)
    ev.update(result=r,quality=r['quality'],review_reasons=r['review_reasons'],metrics=r['metrics'],parameters=r['parameters'],
              weak=r['diagnostics'].get('weak_parameters'),completed_epochs=r['diagnostics']['pann']['completed_epochs'],elapsed_s=r['elapsed_s'])
except Exception as exc:
    ev.update(error=type(exc).__name__+': '+str(exc))
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(json.dumps(ev,ensure_ascii=False,indent=2),encoding='utf8')
print(src.name,ev.get('quality',ev.get('error')),flush=True)
