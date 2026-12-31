"""Cross-project context must never implicitly authorize a write."""
import json,hashlib,tempfile,time
from pathlib import Path
from unittest.mock import patch
from jarvis_work_audit import load,PLUGIN
flow=load('flow',PLUGIN/'work_memory.py')
pm=load('pm',PLUGIN/'project_memory.py')
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    rows={k:dict(id=k,revision=1780000000000000,kind='outcome',source='codex',project=k,text=t,expires=None)
          for k,t in [('a','Prepared analytics'),('b','Launch plan'),('c','Other information')]}
    raw=json.dumps(rows).encode()
    cfg=dict(mode='live',owner_enabled=True,valid_until=time.time()+120,projects={'a':['Alpha'],'b':['Beta'],'c':['Gamma']},
             index=hashlib.sha256(raw).hexdigest())
    (p/'manifest.json').write_bytes(raw)
    (p/'config.json').write_text(json.dumps(cfg))
    (p/'config.json').chmod(0o600)
    def get(q):return flow.related(pm,p,q)
    assert 'Prepared analytics' in get('Compare Alpha and Beta')
    assert 'Launch plan' in get('Compare Alpha and Beta')
    assert 'Other information' not in get('Compare Alpha and Beta')
    assert 'Launch plan' not in get('What next for Alpha?')
    assert not get('Alpha and Beta')
    assert not get('Compare Alpha Beta and Gamma')
    assert not get('Compare Alpha and Beta private credentials')
    assert not get('Send the report about both Alpha and Beta')
    assert not get('Compare Alpha with Beta, just answer')
    assert flow.WRITE.fullmatch('From ChatGPT for Alpha, release colour is blue')
    assert not flow.WRITE.fullmatch('could we remember the launch?')
    assert flow.READ.fullmatch('What is the history of release colour for Alpha')
    cfg['suppressed']=['b']
    (p/'config.json').write_text(json.dumps(cfg))
    assert not get('Compare Alpha and Beta')
    print('PASS cross-project comparison, single-project preparation, sensitive and ambiguous requests')

    # A warm read must still see policy, digest, expiry and replacement changes.
    cfg.pop('suppressed')
    selected=pm.scope(cfg,'Alpha')
    assert list(pm._records(p,selected))==['a']
    assert not pm._records(p,dict(selected,suppressed=['a']))
    (p/'manifest.json').write_bytes(raw.replace(b'Prepared',b'Tampered'))
    assert not pm._records(p,selected)
    (p/'manifest.json').write_bytes(raw)
    assert list(pm._records(p,selected))==['a']
    rows['a']['expires']=time.time()-1
    replaced=json.dumps(rows).encode()
    (p/'next').write_bytes(replaced)
    (p/'next').replace(p/'manifest.json')
    assert not pm._records(p,dict(selected,index=hashlib.sha256(replaced).hexdigest()))
    work=load('work_cached',PLUGIN/'work.py')
    path=p/'sent.json'
    path.write_text('{"a":1}')
    assert work.sent_index(path)=={'a':1}
    (p/'next').write_text('{"a":2}')
    (p/'next').replace(path)
    assert work.sent_index(path)=={'a':2}
    # Simulate a filesystem that reports identical metadata between writes.
    with patch.object(Path,"lstat",return_value=path.lstat()),patch.object(Path,"stat",return_value=path.stat()):
        for i in range(100):
            path.write_text(json.dumps(dict(a=i%10)))
            assert work.sent_index(path)==dict(a=i%10)
    symlink=p/"link.json"
    symlink.symlink_to(path)
    assert work.sent_index(symlink)=={}
    path.write_text('{')
    assert work.sent_index(path)=={}
    path.unlink()
    assert work.sent_index(path)=={}
    print('PASS invalidation for permissions, malformed files, withdrawals, atomic replacement and expiry')
