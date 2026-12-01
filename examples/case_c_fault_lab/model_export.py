"""Keep PLECS native output near injection and recovery in waveform exports."""
import base64
import re
from textwrap import wrap


def finalize_model(text, model_name):
    text,count=re.subn(r'(?m)^(  Name\s+)"[^"]+"',lambda m:m[1]+'"'+model_name+'"',text,count=1)
    assert count==1
    text=text.replace('Buck PANN - Measured PWM',model_name.replace('_',' '))
    pattern=r'(Name\s+"Export compact PANN CSV"\s+Script\s+base64 )("[^"]+"(?:\r?\n"[^"]+")*)'
    def change(match):
        original=''.join(re.findall(r'"([^"]+)"',match[2]))
        script=base64.b64decode(original).decode()
        original_name="'PANN_C_MeasuredGate_compact'"
        assert original_name in script
        script=script.replace(original_name,repr(model_name+'_compact'))
        script=script.replace('original rows for PANN.', 'original rows for fault diagnosis.')
        marker='idx = idx(idx >= 1 & idx <= numel(t));'
        assert marker in script
        # The full fixed schedule is shared across calibration, challenge, health, and every fault.
        # Using the event list for this particular case would leak its class in the sample times.
        centers=sorted({center+shift for center in (403,493,633,703) for shift in (-60,0,60)})
        times=', '.join(f'{v}e-6' for v in centers)
        keep=("for ev = ["+times+"]\n"
              "  first = 1 + round((ev - 1e-6 - t(1)) / dt);\n"
              "  last = 1 + round((ev + 2e-6 - t(1)) / dt);\n"
              "  idx = union(idx(:), (first:last).');\n"
              "end\n")
        script=script.replace(marker,keep+marker)
        payload=base64.b64encode(script.encode()).decode()
        header=match[1].replace('Export compact PANN CSV','Export compact fault CSV')
        return header+'\n'.join('"'+chunk+'"' for chunk in wrap(payload,76))
    text,count=re.subn(pattern,change,text)
    assert count==1
    return text
