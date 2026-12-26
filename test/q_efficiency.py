"""Offline release-to-release microbenchmarks. Pass one or more Q source roots."""
from pathlib import Path
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

def report(root):
    with tempfile.TemporaryDirectory() as tmp:
        h=Path(tmp)/'.hermes'
        (h/'profiles/q').mkdir(parents=True)
        (h/'.env').write_text("TELEGRAM_HOME_CHANNEL=777\n")
        pkg=h/'jarvis-work'
        shutil.copytree(root/'hermes/plugins/jarvis-work',pkg,ignore=shutil.ignore_patterns('__pycache__'))
        env=dict(PATH=os.environ['PATH'], HOME=tmp, PYTHONPATH=str(pkg),Q_STANDALONE='1',LANG='en_US.UTF-8')
        def run(*args):
            return subprocess.check_output([sys.executable,*args],cwd=tmp,env=env,timeout=60,text=True)
        measurements=json.loads(run('-c',"""
import base64, json, statistics, time, work
with work.db() as c:
    c.executemany("INSERT INTO deliveries(task,slot,channel,target,revision,body,status,updated) VALUES(?,1,'telegram','777',1,'','accepted',1)",[(str(i),) for i in range(1000)])
mark=c.total_changes
work.due_work()
stats={'redundant_changes':c.total_changes-mark}
desk=work.component('computer')
def listing():
    return desk.dispatch(work,lambda:('q','777','42'),{'action':'list'})['files']
listing()
files={'a.txt':base64.b64encode(bytes(4<<20)).decode()}
with work.db() as c:
    c.execute('INSERT INTO computer_workspace VALUES(?,?,?,?,?)',('777','desk','fixture',int(time.time()),json.dumps(files).encode()))
def sample(fn,n=1):
    fn()
    batch=[]
    for i in range(9):
        start=time.perf_counter_ns()
        for _ in range(n):fn()
        batch.append((time.perf_counter_ns()-start)/n/1e6)
    return round(statistics.median(batch),4)
assert listing()=={'a.txt':4194304}
stats['list_files_ms']=sample(listing)
stats['load_spaces_helper_ms']=sample(lambda:work.component('spaces'),20)
work.close_db()
print(json.dumps(stats))
"""))
        # Warm bytecode and OS caches, then measure fresh interpreter launches.
        ticks=[]
        for i in range(12):
            start=time.perf_counter_ns()
            run(str(pkg/'runner.py'))
            if i:ticks.append((time.perf_counter_ns()-start)/1e6)
        measurements['empty_tick_ms']=round(statistics.median(ticks),2)
        print(json.dumps(dict(root=str(root),**measurements)),flush=True)

if __name__=='__main__':
    for root in sys.argv[1:] or [Path(__file__).resolve().parents[1]]:
        report(Path(root).resolve())
