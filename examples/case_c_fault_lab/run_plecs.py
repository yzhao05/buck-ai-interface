"""Run one local PLECS test at its native clock; preserve all measured gate transitions in four-column CSV."""
from pathlib import Path
from xmlrpc.client import ServerProxy
from io import BytesIO
import argparse, hashlib, json, os, re, socket, tempfile, uuid
import numpy as np
from scipy.io import loadmat

def run(model, output, events, shift_us=0.):
    with tempfile.TemporaryDirectory(prefix='buck_plecs_fault_') as tmp:
        name='BuckFaultRun'+uuid.uuid4().hex[:12]
        src=model.read_text(encoding='utf-8-sig')
        src,count=re.subn(r'(?m)^  Name\s+"[^"]+"','  Name          "'+name+'"',src,count=1)
        assert count==1
        # Shift only Step.Time component parameters; the stock 1 ms unused load event stays outside the run.
        if shift_us:
            def shift(m):
                value=float(m[2])
                if any(abs(value-event)<1e-14 for event in events):
                    return m[1]+format(value+shift_us*1e-6,'.12g')+m[3]
                return m[0]
            src=re.sub(r'(Variable\s+"Time"\s+Value\s+")([+eE0-9.\-]+)(")',shift,src)
        private=Path(tmp)/(name+'.plecs')
        private.write_text(src,encoding='utf8')
        socket.setdefaulttimeout(180)
        with ServerProxy('http://127.0.0.1:1080/RPC2',allow_none=True) as rpc:
            rpc.plecs.load(str(private))
            try:
                response=rpc.plecs.simulate(name,{'OutputFormat':'MatFile'})
            finally:
                rpc.plecs.close(name)
        data=loadmat(BytesIO(response.data))
        if 'Time' in data and 'Values' in data:
            t=data['Time'].ravel(); values=data['Values']
            if values.shape!=(len(t),3):values=values.T
        else:
            matrices=[v for k,v in data.items() if not k.startswith('_') and isinstance(v,np.ndarray)]
            if len(matrices)!=1: raise ValueError('Unrecognized simulation channels '+str([(k,getattr(v,'shape',None)) for k,v in data.items()]))
            mat=matrices[0]
            if mat.shape[0]==4: mat=mat.T
            assert mat.ndim==2 and mat.shape[1]==4,(mat.shape,list(data))
            t,values=mat[:,0],mat[:,1:]
        assert len(t)==400001 and values.shape==(len(t),3) and np.isfinite(values).all()
        assert np.all(np.isin(values[:,2],[0,1]))
        np.testing.assert_allclose(t,np.arange(len(t))*2e-9,rtol=0,atol=2e-15)
        edges=np.flatnonzero(np.diff(values[:,2]))+1
        near=edges[:,None]+np.arange(-2,33)
        # Use identical native-resolution neighborhoods for every model, including the healthy control.
        # Do not encode the fault time in class-dependent row density.
        event_windows=np.concatenate([np.arange(round((e-1e-6)/2e-9),round((e+2e-6)/2e-9)+1) for e in np.r_[events,events-60e-6,events+60e-6]]) if len(events) else np.array([],dtype=int)
        idx=np.unique(np.clip(np.r_[np.arange(0,len(t),50),np.arange(33),len(t)-1,near.ravel(),event_windows],0,len(t)-1))
        a=np.column_stack((t[idx],values[idx]))
        np.testing.assert_array_equal(a[np.flatnonzero(np.diff(a[:,3]))+1,0],t[edges])
        output.parent.mkdir(exist_ok=True,parents=True)
        # Atomic publish with no overwrite.
        with tempfile.NamedTemporaryFile(dir=output.parent,delete=False) as handle:
            path=Path(handle.name)
        try:
            np.savetxt(path,a,delimiter=',',fmt=['%.17g','%.17g','%.17g','%d'],header='time,iL,vo,pwm',comments='')
            if output.exists():
                assert output.read_bytes()==path.read_bytes(),output
            elif os.name=='nt':path.rename(output)
            else:os.link(path,output)
        finally:path.unlink(missing_ok=True)
        print(output.name,'original',len(t),'rows',len(a),'edges',len(edges),'i/v spans',np.ptp(values[:,:2],axis=0),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('model',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--shift-us',type=float,default=0)
    args=p.parse_args()
    run(args.model,args.output,np.array([403,493,633,703])*1e-6,args.shift_us)
