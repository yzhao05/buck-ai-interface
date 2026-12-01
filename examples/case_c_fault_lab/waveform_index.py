"""Immutable per-waveform provenance for the local PLECS experiments."""
import hashlib
import json
from pathlib import Path
import re
import sqlite3

import numpy as np


def sha256_file(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def model_physics_hash(path):
    # PLECS .plecs has a top-level Script block for manual GUI export. Native
    # RPC does not execute it. Preserve every component, wire and solver setting.
    text=path.read_text(encoding='utf-8-sig')
    text=re.sub(r'(?ms)^  Script \{\n.*?^  \}\n','',text)
    text=re.sub(r'(?m)^DemoSignature ".*"\s*$','',text)
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def recipe(lab, model, shift_us, events):
    return dict(model=model.name,model_physics_sha256=model_physics_hash(model),
                exporter_sha256=sha256_file(lab/'run_plecs.py'),
                native_step_s=2e-9,source_event_times_us=[round(float(x*1e6),8) for x in events],
                event_shift_us=shift_us)


def verify_csv(path):
    with path.open('rb') as f:
        if f.readline().rstrip(b'\r\n')!=b'time,iL,vo,pwm':
            raise ValueError(f'Unexpected CSV header: {path}')
        a=np.loadtxt(f,delimiter=',',ndmin=2)
    if a.shape[1]!=4 or not 8001<=len(a)<=400001 or not np.isfinite(a).all():
        raise ValueError(f'Unexpected number of rows, columns, or non-finite data: {path}')
    t=a[:,0]
    if t[0]!=0 or abs(t[-1]-.0008)>2e-15 or np.any(np.diff(t)<=0):
        raise ValueError(f'Unexpected waveform time interval: {path}')
    if (np.any(abs(t/(2e-9)-np.rint(t/(2e-9)))>1e-6)
            or np.max(np.diff(t))>100e-9+1e-15 or not np.isin(a[:,3],[0,1]).all()):
        raise ValueError(f'Unexpected sample clock or gate values: {path}')
    return len(a)


class WaveformIndex:
    def __init__(self, folder, read_only=False):
        self.folder=Path(folder).resolve()
        path=self.folder/'waveform_index.sqlite3'
        if read_only and not path.is_file():
            raise FileNotFoundError(f'Missing waveform verification index: {path}')
        self.db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) if read_only else sqlite3.connect(path)
        if not read_only:
            with self.db:
                self.db.execute("""CREATE TABLE IF NOT EXISTS waveforms(
                    path TEXT PRIMARY KEY, recipe TEXT NOT NULL, csv_sha256 TEXT NOT NULL,
                    rows INTEGER NOT NULL, provenance TEXT NOT NULL)""")

    def close(self):
        self.db.close()

    def _read(self, path):
        key=path.resolve().relative_to(self.folder).as_posix()
        row=self.db.execute('SELECT recipe,csv_sha256 FROM waveforms WHERE path=?',(key,)).fetchone()
        return key,row

    def verify(self, path, expected):
        _,row=self._read(path)
        if row is None:
            return False
        if not path.is_file() or json.loads(row[0])!=expected or sha256_file(path)!=row[1]:
            raise ValueError(f'Indexed model, solver/export settings, or CSV changed: {path}; no files overwritten')
        return True

    def record(self, path, expected, source):
        key,_=self._read(path)
        digest=sha256_file(path)
        count=verify_csv(path)
        if digest!=sha256_file(path):
            raise ValueError(f'CSV was changed during validation: {path}')
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO waveforms VALUES (?,?,?,?,?)',
                            (key,json.dumps(expected,sort_keys=True),digest,count,source))
        self.verify(path,expected)
