"""Validate rollouts without connecting to any index or reading any user state."""
from pathlib import Path
import json
import socket
import sys
import tempfile
from unittest.mock import patch
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'deploy'))
import q_brain_control as ctl


def test(folder):
    root=folder/'live'
    source=folder/'generation'
    (source/'ipc').mkdir(parents=True)
    (source/'index').mkdir()
    (source/'index/manifest.json').write_text(json.dumps({'notes/test':dict(project='orbit')}))
    def command(*args):
        with patch.object(sys,'argv',['ctl','--root',str(root),*map(str,args)]):
            ctl.main()
        return json.loads((root/'config.json').read_text())
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(source/'ipc/brain.sock'))
        cfg=command('--attach',source,'--alias','Orbit')
        assert cfg['mode']=='shadow'
    review=folder/'review'
    review.write_text(json.dumps(dict(index=cfg['index'],suppressed=[],owner_approved=True,
        evaluated=120,baseline=.6,grounded=.8,p95_ms=125,violations=0,regressions=0,routine_lookups=0)))
    for i in range(2):
        try:command('--review',review)
        except ValueError:pass
        else:raise AssertionError("Early activation")
        (root/'metrics.jsonl').write_text((json.dumps([cfg['since'],'hit',1,125])+'\n')*30)
    with patch.object(time,'time',return_value=cfg['since']+8*86400):
        assert command('--review',review)['mode']=='assist'
        assert command('--suppress','test')['mode']=='shadow'
        try:command('--review',review)
        except ValueError:pass
        else:raise AssertionError("Old review reused")
    assert command('--off')['mode']=='off'


if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir='/tmp') as d:test(Path(d))
    print('PASS promotion, minimum samples, expiry, invalidation and disable')
