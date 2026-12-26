"""Guest-side serial RPC, invoked as unprivileged desk."""
from collections import deque
import json, os, resource, signal, subprocess, sys, tempfile, time, uuid

resource.setrlimit(resource.RLIMIT_FSIZE,(32<<20,32<<20))
jobs={}
finished=deque(maxlen=24)
def run(req):
    for key,proc in list(jobs.items()):
        status=proc.poll()
        if status is not None:
            jobs.pop(key)
            finished.appendleft(dict(job=key,exit=status,log='job-'+key+'.log',observed=int(time.time())))
    action=req['action']
    if action=='status':
        return dict(running=list(jobs),finished=list(finished),desktop=os.path.exists('/tmp/.X11-unix/X0'),
            uptime=open('/proc/uptime').read().split()[0],free_bytes=os.statvfs('.').f_bavail*4096)
    if action=='stop':
        proc=jobs.get(req['job'])
        if not proc:
            prior=next((row for row in finished if row["job"]==req["job"]),None)
            if prior:return dict(already_finished=True,**prior)
            return dict(error='No such running job')
        os.killpg(proc.pid,signal.SIGTERM)
        return dict(signal_sent=True)
    if action not in ('run','start'):return dict(error='Unknown action')
    if action=='start' and len(jobs)>=8:return dict(error='Eight jobs already running')
    job=uuid.uuid4().hex[:12]
    name='job-'+job+'.log'
    with (open(name,'xb') if action=='start' else tempfile.TemporaryFile()) as log:
        proc=subprocess.Popen(['/bin/bash','-c',req['command']],stdin=subprocess.DEVNULL,stdout=log,
            stderr=subprocess.STDOUT,start_new_session=True)
        if action=='start':
            jobs[job]=proc
            return dict(job=job,log=name)
        try:proc.wait(timeout=35)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid,signal.SIGKILL)
            proc.wait()
        log.seek(0)
        return dict(exit=proc.returncode,output=log.read(8000).decode('utf8','replace'),truncated=bool(log.read(1)))

while True:
    try:
        line=sys.stdin.buffer.readline(65536)
        if not line:break
        req=json.loads(line)
        try:result=run(req)
        except Exception:result=dict(error='Guest operation failed')
        print(json.dumps(dict(id=req['id'],result=result)),flush=True)
    except (KeyError,ValueError,TypeError):pass
