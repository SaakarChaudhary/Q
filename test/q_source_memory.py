"""No provider calls. A tiny child models per-session MCP initialization."""
import sys
from pathlib import Path
import time
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'hermes/plugins/jarvis-work'))
import sources

stub="""import sys,json,os,time
ready=False
for line in sys.stdin:
    r=json.loads(line)
    if r['method']=='initialize':ready=True
    assert ready
    if r['method']=='tools/call':time.sleep(.09)
    print(json.dumps(dict(id=r['id'],result=dict(pid=os.getpid(),tools=[dict(name='obsidian_obsidian_read'),dict(name='write')]))),flush=True)
"""
b=sources.Bridge([sys.executable,'-IB','-c',stub],idle=.06)
def call(method,tool='',seq=1):
    return b.request(dict(method=method,id=seq,params=dict(name=tool)))
try:
    assert call('tools/call','write')['error'] and b.proc is None
    call('initialize')
    child=b.proc
    tools=call('tools/list')['result']['tools']
    assert child.poll()==0 and b.proc is None
    assert {t['name'] for t in tools}==sources.LOCAL_READS|{'obsidian_obsidian_read'}
    assert call('tools/list',seq=8)['id']==8 and call('ping')['result']=={} and b.proc is None
    with patch.object(sources,'read',return_value=[]):
        assert call('tools/call','google_accounts')['result']['content'] and b.proc is None
    assert call('tools/call','obsidian_obsidian_read')['result']['pid']
    active=b.proc
    assert call('tools/call','obsidian_obsidian_read')['result']['pid']==active.pid
    active.wait(timeout=4)
    assert call('tools/call','obsidian_obsidian_read',seq=5)['id']==5 and b.proc is not active
finally:b.close()
print("PASS read-only source discovery, no idle worker, local reads, in-flight protection and reconnect")
