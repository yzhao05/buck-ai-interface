"""Generate finite-impedance passive faults in the independent PLECS case C.
Each added component is detailed in the schematic. The four exported channels keep their
original meaning. Run from any directory with Python 3.10+.
"""
from pathlib import Path
import argparse
import re

from lab_paths import LAB as HERE, BASE as SOURCE
CASES = ['CapOpen', 'CapLeak', 'CapShort', 'WindingOpen', 'ShortedTurns', 'CoreDamage',
         'CapLoss', 'ESR', 'Intermittent']


def once(text, original, replacement):
    if text.count(original) != 1:
        raise ValueError(f'Expected exactly one occurrence of {original!r}')
    return text.replace(original, replacement)


def component(kind, name, xy, fields=(), direction='left', flipped='off', show='on'):
    out = [f'    Component {{', f'      Type          {kind}', f'      Name          "{name}"',
           f'      Show          {show}', f'      Position      [{xy[0]}, {xy[1]}]',
           f'      Direction     {direction}', f'      Flipped       {flipped}', '      LabelPosition north']
    for field, value in fields:
        out.extend(['      Parameter {', f'        Variable      "{field}"', f'        Value         "{value}"',
                    '        Show          off', '      }'])
    return '\n'.join(out + ['    }'])


def net(a, *dest, kind='Wire'):
    lines=['    Connection {', '      Type          '+kind, f'      SrcComponent  "{a[0]}"',
           f'      SrcTerminal   {a[1]}']
    for b in dest:
        if len(dest)>1: lines.append('      Branch {')
        indent='        ' if len(dest)>1 else '      '
        lines += [f'{indent}DstComponent  "{b[0]}"', f'{indent}DstTerminal   {b[1]}']
        if len(dest)>1: lines.append('      }')
    return '\n'.join(lines+['    }'])


def change_component(text, name, transform):
    pattern=r'^    Component \{\n[\s\S]*?^    \}'
    hits=[]
    def edit(match):
        raw=match.group()
        if f'      Name          "{name}"\n' not in raw: return raw
        hits.append(1)
        return transform(raw)
    out=re.sub(pattern, edit, text, flags=re.M)
    if len(hits)!=1: raise ValueError(name)
    return out


def resistor(name, value, xy):
    return component('Resistor',name,xy,[('R',value)])


def switch(name, xy, initial=0):
    return component('Switch',name,xy,[('s_init',str(initial)),('SwitchModel','1')],flipped='on')


def step(name, xy, when, before, after):
    return component('Step',name,xy,[('Time',f'{when:.12g}'),('Before',before),
                     ('After',after),('DataType','10')],direction='right')


def build(base, name, onset):
    """Create one circuit with the first injection at onset (seconds)."""
    if name not in CASES: raise ValueError(name)
    text=base
    parts=[]; wires=[]; events=[onset]
    cw_node=('C1',1); r7=('R7',1); coil=('L1',2); r6=('R6',1)
    cap_link=net(cw_node,r7); coil_link=net(coil,r6)
    def control(initial=0):
        parts.extend([switch('Fault contact',(615,105),initial),step('Injection',(615,35),onset,initial,1-initial)])
        wires.append(net(('Injection',1),('Fault contact',3),kind='Signal'))

    if name in ('CapLeak','CapShort'):
        # Inside the capacitor's ESR/ESL; short is limited by its 20 mOhm bridge.
        control()
        parts.extend([resistor('Dielectric path',12 if name=='CapLeak' else .02,(680,105)),
                      component('Ground','Fault reference',(730,145),direction='up')])
        text=once(text,cap_link,net(cw_node,r7,('Fault contact',1)))
        wires += [net(('Fault contact',2),('Dielectric path',1)),
                  net(('Dielectric path',2),('Fault reference',1))]
    elif name in ('CapOpen','WindingOpen','ESR','Intermittent'):
        # A finite off conductance gives a discharge path for stored L/ESL energy.
        # 1 kOhm is a near-open model, not an arc or a device voltage rating.
        winding=name=='WindingOpen'
        a,b=(coil,r6) if winding else (cw_node,r7)
        val={'CapOpen':1000,'WindingOpen':1000,'ESR':.60,'Intermittent':3.0}[name]
        parts.append(resistor('Fault series path',val,(630,165)))
        if name=='Intermittent':
            # Three bypass routes short the series resistor during each healthy interval.
            # The middle route has two switches in series and is closed only from 493 to 633 us.
            events.extend([onset+90e-6,onset+230e-6,onset+300e-6])
            gates=[('Before first gap',1),('After first gap',0),('Before second gap',1),('After last gap',0)]
            for i,(label,initial) in enumerate(gates):
                x,y=660+i*95,270
                parts.extend([switch(label,(x,y),initial),step('Trigger '+str(i+1),(x,y-65),events[i],initial,1-initial)])
                wires.append(net(('Trigger '+str(i+1),1),(label,3),kind='Signal'))
            s0,s1,s2,s3=(g[0] for g in gates)
            text=once(text,net(a,b),net(a,('Fault series path',1),(s0,1),(s1,1),(s3,1)))
            wires.extend([net(b,('Fault series path',2),(s0,2),(s2,2),(s3,2)),net((s1,2),(s2,1))])
        else:
            control(1)
            text=once(text,net(a,b),net(a,('Fault series path',1),('Fault contact',1)))
            wires.append(net(b,('Fault series path',2),('Fault contact',2)))
    elif name=='ShortedTurns':
        # Secondary winding with Ls=1 uH, k=0.9, and Rshort=0.08 Ohm.
        # With secondary open the healthy primary remains 82 uH.
        control()
        matrix='[varL 0.9*sqrt(varL*1e-6); 0.9*sqrt(varL*1e-6) 1e-6]'
        primary=component('MutInductor','L1',(245,60),[('Windings',2),('L',matrix),('i_init',0)])
        text=change_component(text,'L1',lambda _:primary)
        # R6 is in series with the primary; it excludes displacement current through C4.
        text=once(text,'Component     "L1"\n        Path          ""\n        Signals       {"Inductor current"}',
                  'Component     "R6"\n        Path          ""\n        Signals       {"Resistor current"}')
        parts.extend([resistor('Shorted turn resistance',.08,(695,105)),
                      component('Ground','Secondary reference',(745,145),direction='up')])
        wires.extend([net(('L1',3),('Fault contact',1)),net(('Fault contact',2),('Shorted turn resistance',1)),
                      net(('L1',4),('Shorted turn resistance',2),('Secondary reference',1))])
    elif name=='CoreDamage':
        # Switchable incremental-inductance surrogate; a crack is not a unique physical diagnosis.
        control()
        text=change_component(text,'L1',lambda raw:once(raw,'"varL"','"52e-6"'))
        parts.append(component('Inductor','Lost magnetizing inductance',(630,165),[('L','varL-52e-6'),('i_init',0)]))
        text=once(text,coil_link,net(coil,('Fault contact',1),('Lost magnetizing inductance',1)))
        wires.append(net(r6,('Fault contact',2),('Lost magnetizing inductance',2)))
    elif name=='CapLoss':
        # Disconnect one electrode section. Matching section RC constants give exactly
        # the original 470 uF / 0.18 Ohm impedance while both sections are connected.
        control(1)
        text=change_component(text,'C1',lambda raw:once(raw,'"470e-6"','"330e-6"'))
        text=change_component(text,'R7',lambda raw:once(raw,'"0.18"','"0.179"'))
        parts += [resistor('Main section ESR','0.001*470/330',(600,170)),
                  resistor('Lost section ESR','0.001*470/140',(670,105)),
                  component('Capacitor','Lost electrode section',(740,105),[('C','140e-6'),('v_init',12)]),
                  component('Ground','Section reference',(800,145),direction='up')]
        text=once(text,cap_link,net(cw_node,('Main section ESR',2)))
        wires.extend([net(r7,('Main section ESR',1),('Fault contact',1)),
                      net(('Fault contact',2),('Lost section ESR',1)),
                      net(('Lost section ESR',2),('Lost electrode section',1)),
                      net(('Lost electrode section',2),('Section reference',1))])
    text=once(text,'    Connection {\n      Type          Wire\n      SrcComponent  "D1"\n      SrcTerminal   1',
              '\n'.join(parts)+'\n    Connection {\n      Type          Wire\n      SrcComponent  "D1"\n      SrcTerminal   1')
    text=once(text,'    Annotation {','\n'.join(wires)+'\n    Annotation {')
    return text


def generate(source=SOURCE, destination=HERE/'models', onset=403e-6):
    from model_export import finalize_model
    base=source.read_text(encoding='utf8')
    destination.mkdir(exist_ok=True,parents=True)
    for key in CASES:
        model='Fault_'+key
        body=build(base,key,onset)
        final=finalize_model(body,model)
        path=destination/(model+'.plecs')
        if path.exists():
            if path.read_text(encoding='utf-8-sig') != final:
                raise FileExistsError(f'Existing model differs, retained unchanged: {path}')
        else:
            with path.open('xb') as f:
                f.write(final.encode('utf8'))
        print(path.name,flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,default=SOURCE)
    p.add_argument('--destination',type=Path,default=HERE/'models')
    p.add_argument('--onset-us',type=float,default=403)
    args=p.parse_args()
    generate(args.source,args.destination,args.onset_us*1e-6)
