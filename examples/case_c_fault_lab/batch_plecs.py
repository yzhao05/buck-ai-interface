"""Native Case C PLECS batch with verified resume and immutable waveform digests."""
import argparse
import json

import numpy as np
from lab_paths import BASE, LAB, blind_id
from run_plecs import run
from waveform_index import WaveformIndex, recipe
EVENTS=np.array([403,493,633,703])*1e-6


def jobs(selected, groups):
    cases = json.loads((LAB / 'case_key.json').read_text(encoding='utf8'))
    unknown = set(selected) - cases.keys()
    if unknown:
        raise ValueError(f'Unknown model(s): {sorted(unknown)}')
    models = [LAB / 'models' / (name + '.plecs') for name in sorted(selected or cases)]
    missing = [path.name for path in [BASE, *models] if not path.is_file()]
    if missing:
        raise FileNotFoundError(f'Missing models: {missing}. Run passive_models.py and switch_models.py first.')
    yield BASE,LAB/'reference'/'healthy_C.csv',0.
    for model in models:
        for group,shift in groups:
            # At 343 us the native solver reports zero-crossing iterations.
            # Keep the standard 2 ns physical clock and shift just this calibration to 344 us.
            delta=-59. if group=='calibration' and model.stem=='CaseC_MOSOpen' else shift
            filename=blind_id(model.stem) if group.startswith('blind') else model.stem
            yield model,LAB/group/(filename+'.csv'),delta


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    channel=parser.add_mutually_exclusive_group()
    channel.add_argument('--phase-only',action='store_true',help='Use the additional 428 us challenge')
    channel.add_argument('--all',action='store_true',help='Include both challenge times')
    parser.add_argument('--verify',action='store_true',help='Verify existing immutable entries; never simulate')
    parser.add_argument('models',nargs='*')
    args=parser.parse_args()
    defaults=[('calibration',-60.),('blind',0.),('calibration_late',60.)]
    phase=[('blind_phase',25.)]
    groups=phase if args.phase_only else defaults+phase if args.all else defaults
    idx=WaveformIndex(LAB,read_only=args.verify)
    try:
        for model,path,shift in jobs(args.models,groups):
            settings=recipe(LAB,model,shift,EVENTS)
            if idx.verify(path,settings):
                print('verified',path.relative_to(LAB),flush=True)
                continue
            if args.verify:
                raise ValueError(f'No verified record for {path}')
            if path.exists():
                raise FileExistsError(f'Unindexed waveform already exists; retained unchanged: {path}')
            print('running',path.relative_to(LAB),flush=True)
            run(model,path,EVENTS,shift)
            if settings!=recipe(LAB,model,shift,EVENTS):
                raise RuntimeError(f'Model or export settings changed during simulation: {path}')
            idx.record(path,settings,'captured during native simulation')
    finally:
        idx.close()


if __name__=='__main__':
    main()
