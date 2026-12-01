"""Generate the switch, rectifier, and operating controls from the Case C power stage."""
import json
import re
from model_export import finalize_model
from lab_paths import BASE, LAB as ROOT

EVENT='403e-6'
CASES={
    'Healthy':'No fault. Original 6 ohm load and controller.',
    'LoadStep':'S1 connects 12.18 ohm to the 6 ohm output at injection. Normal external load step.',
    'MOSShort':'T1 drain-source terminals acquire an independent 0.05 ohm short. D2 and actual gate retained.',
    'MOSOpen':'T1 forward channel path opens while D2 remains directly across the original MOS terminals. 100 kohm across disconnect regularizes the isolated node.',
    'GateLost':'Gate-drive output becomes low. The saved T1 gate is the actual post-disable signal.',
    'GateSourceFault':'Terminal-level equivalent of a gate-source clamp strong enough to prevent turn-on; effective gate low. Digital gate model intentionally yields the same observations as lost drive. Gate leakage and driver current are not modeled.',
    'DiodeOpen':'D1 has a 100 kohm series open-fault equivalent. Preserves its one-way nature and a finite leakage return. No avalanche-clamp model.',
    'DiodeShort':'A 0.05 ohm bypass appears across D1 independent of diode polarity; finite fault resistance limits shoot-through.',
}

def component(kind,name,xy,parameters,dir='left',flip='on'):
    p=''.join(f'      Parameter {{\n        Variable      "{var}"\n        Value         "{val}"\n        Show          off\n      }}\n' for var,val in parameters.items())
    return f'    Component {{\n      Type          {kind}\n      Name          "{name}"\n      Show          on\n      Position      [{xy[0]}, {xy[1]}]\n      Direction     {dir}\n      Flipped       {flip}\n      LabelPosition south\n{p}    }}\n'

def branches(endpoints,level):
    indent=' '*level
    res=''
    for name,terminal,pts in endpoints:
        res+=indent+'Branch {\n'
        res+=endpoint(name,terminal,pts,level+2)
        res+=indent+'}\n'
    return res

def endpoint(name, terminal, pts, level):
    indent=' '*level
    ps=(indent+f'Points        [{pts}]\n') if pts else ''
    return ps+indent+f'DstComponent  "{name}"\n'+indent+f'DstTerminal   {terminal}\n'

def connect(kind,src,term,ends,junction=''):
    s=f'    Connection {{\n      Type          {kind}\n      SrcComponent  "{src}"\n      SrcTerminal   {term}\n'
    if junction:s+=f'      Points        [{junction}]\n'
    s+=endpoint(*ends[0],6) if len(ends)==1 else branches(ends,6)
    return s+'    }\n'

def node_patch(text, src, terminal, tap=None, renamed=None):
    patt=(r'(?ms)^    Connection \{\n      Type +Wire\n      SrcComponent  "'+re.escape(src)+
          r'"\n      SrcTerminal   '+str(terminal)+r'\n.*?^    \}\n')
    def patch(m):
        block=m[0]
        if tap:
            assert '      Branch {\n' in block
            block=block.replace('      Branch {\n',branches([tap],6)+'      Branch {\n',1)
        if renamed:
            name,term=renamed
            block=block.replace(f'SrcComponent  "{src}"\n      SrcTerminal   {terminal}',f'SrcComponent  "{name}"\n      SrcTerminal   {term}',1)
        return block
    text,n=re.subn(patt,patch,text)
    assert n==1,(src,terminal,n)
    return text

def modify_value(s, name, variable, value):
    p=r'(?ms)^    Component \{\n(?:(?!^    \}).)*?^      Name\s+"'+name+r'"(?:(?!^    \}).)*?Variable\s+"'+variable+r'"\s+Value\s+"([^"]+)"'
    m=re.search(p,s)
    assert m,name
    left,right=m.span(1)
    return s[:left]+value+s[right:]

def build(tag, original):
    s=original;blocks=[];wires=[]
    if tag=='LoadStep':
        s=modify_value(s,'R5','R','12.18')
        s=modify_value(s,'Step','Time',EVENT)
    elif tag in ('MOSShort','DiodeShort','MOSOpen','DiodeOpen'):
        mos=tag.startswith('MOS'); opened=tag.endswith('Open')
        gate='FaultControl'; sw='FaultSwitch'; resistor='FaultResistance'
        y=-65 if mos else 220
        x1,x2=(125,205) if mos else (0,55)
        blocks.append(component('Step',gate,(x2,y-40),{'Time':EVENT,'Before':'1' if opened else '0','After':'0' if opened else '1','DataType':'10'},'right','off'))
        blocks.append(component('Switch',sw,(x2,y),{'s_init':'1' if opened else '0','SwitchModel':'1','f_grid':'0'}))
        blocks.append(component('Resistor',resistor,(x1,y),{'R':'100e3' if opened else '0.05'}))
        wires.append(connect('Signal',gate,1,[(sw,3,'')]))
        if opened:
            device,term=('T1',1) if mos else ('D1',1)
            s=node_patch(s,device,term,(resistor,1,('85, 60; 85, -95; 95, -95; 95, -65' if mos else '-45, 180; -45, 220')),renamed=(sw,1))
            wires.append(connect('Wire',sw,2,[(device,term,('165, -35; 140, -35; 140, 60' if mos else '205, 220')),(resistor,2,'')],('165, -65' if mos else '26, 220')))
        else:
            if mos:
                s=node_patch(s,'T1',1,(resistor,1,'145, -28; 90, -28; 90, -65'))
                s=node_patch(s,'D1',2,(sw,1,'235, 60; 235, -65'))
            else:
                s=node_patch(s,'D1',1,(resistor,1,'-35, 180; -35, 220'))
                s=node_patch(s,'D1',2,(sw,1,'25, 60; 25, 120; 90, 120; 90, 220'))
            wires.append(connect('Wire',resistor,2,[(sw,2,'')]))
    elif tag in ('GateLost','GateSourceFault'):
        enable='GateEnable'
        blocks.append(component('Step',enable,(20,415),{'Time':EVENT,'Before':'1','After':'0','DataType':'10'},'up','off'))
        blocks.append(component('Product','EffectiveGate',(15,375),{'IconShape':'1','Inputs':'2','DataType':'10'},'right','on'))
        comp='Relational\\nOperator'
        old=f'SrcComponent  "{comp}"\n      SrcTerminal   3'
        assert s.count(old)==1
        s=s.replace(old,'SrcComponent  "EffectiveGate"\n      SrcTerminal   1')
        wires.extend([connect('Signal',comp,3,[('EffectiveGate',2,'')]),connect('Signal',enable,1,[('EffectiveGate',3,'')])])
    elif tag!='Healthy':
        raise ValueError(tag)
    pos=s.index('    Connection {\n');s=s[:pos]+''.join(blocks)+s[pos:]
    pos=s.index('    Annotation {\n');s=s[:pos]+''.join(wires)+s[pos:]
    return finalize_model(s,'CaseC_'+tag)

def main():
    models=ROOT/'models';models.mkdir(parents=True,exist_ok=True)
    base=BASE.read_text(encoding='utf-8')
    manifest={}
    key=json.loads((ROOT/'case_key.json').read_text(encoding='utf8'))
    for tag,notes in CASES.items():
        file=models/('CaseC_'+tag+'.plecs')
        output=build(tag,base)
        assert output.count('Component     "L1"')==1 and output.count('Signals       {"Resistor voltage"}')==1
        if file.exists() and file.read_text(encoding='utf-8')!=output:
            raise FileExistsError('Refusing to overwrite a modified model: '+str(file))
        if not file.exists():file.write_bytes(output.encode())
        manifest[file.stem]={'label':key[file.stem]['code'],'injection_s':None if tag=='Healthy' else .000403,'description':notes}
    (ROOT/'switch_models.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print('Generated',len(manifest),'models')
if __name__=='__main__':main()
