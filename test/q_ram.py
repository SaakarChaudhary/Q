"""Offline sampler retention and pressure checks."""
from pathlib import Path
from runpy import run_path
import sqlite3
from contextlib import redirect_stdout
import io
q=run_path(str(Path(__file__).resolve().parents[1]/'deploy/q_ram.py'))
with sqlite3.connect(':memory:') as c,redirect_stdout(io.StringIO()) as log:
    day=86400
    row=dict(total=16000,available=1250,stall60=0,host_oom=0,groups={'gateway':{'working':800}})
    q['record'](c,0,row)
    for i in range(4):q['record'](c,31*day+i*60,row)
    assert log.getvalue().count('Persistent')==1
    q['record'](c,31*day+240,dict(row,available=8000,host_oom=1))
    assert log.getvalue().count('recovered')==1 and log.getvalue().count('new OOM')==1
    assert c.execute('select count(*) from samples').fetchone()[0]==5
    result=q['report'](c,31*day+240,1)
    assert result['samples']==5 and result['host_oom_delta']==1
    assert result['working_mib']['gateway']['max']==800
print("PASS local samples, sustained pressure, recovery, OOM delta and pruning")
