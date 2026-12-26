"""Offline regression checks for the serial guest and host relay."""
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

source=Path(__file__).resolve().parents[1]/'hermes/q-vm'
with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)
    # Hold the relay lock in a separate process's parent. No real VM is contacted.
    lock=root/'rpc.lock'
    relay=(source/'rpc.py').read_text().replace('/tmp/rpc.lock',str(lock))
    with lock.open('a') as fd:
        fcntl.flock(fd,fcntl.LOCK_EX)
        result=subprocess.check_output([sys.executable,'-IB','-c',relay],input=b'{}',timeout=3)
        assert json.loads(result)==dict(busy=True,dispatched=False)

    guest=(source/'agent.py').read_text().replace("open('/proc/uptime').read()", "'12.0 0'")
    with subprocess.Popen([sys.executable,'-IB','-c',guest],cwd=root,stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,text=True) as child:
        def request(action,**kwargs):
            child.stdin.write(json.dumps(dict(id='test',action=action,**kwargs))+'\n')
            child.stdin.flush()
            response=json.loads(child.stdout.readline())
            assert response['id']=='test'
            return response['result']
        def wait_for(job):
            deadline=time.monotonic()+4
            while time.monotonic()<deadline:
                status=request('status')
                if job not in status['running']:
                    return next(item for item in status['finished'] if item['job']==job)
                time.sleep(.03)
            raise AssertionError('Job did not finish')
        try:
            for code in [0,7]:
                launch=request('start',command=f'echo fixture; exit {code}')
                receipt=wait_for(launch['job'])
                assert receipt['exit']==code and receipt['log']==launch['log']
                assert (root/receipt['log']).read_text()=='fixture\n'
                assert request('stop',job=launch['job'])['already_finished']
            long=request('start',command='exec sleep 8')['job']
            assert long in request('status')['running']
            assert request('stop',job=long)['signal_sent']
            assert wait_for(long)['exit']==-15
            assert len(request('status')['finished'])==3
        finally:
            child.stdin.close()
            child.wait(timeout=3)
print('PASS concurrent request rejected before dispatch, completion receipts, failures and cancellation')
