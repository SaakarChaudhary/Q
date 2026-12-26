"""Exercise the local boundary with disposable notes and a real Unix socket."""
import asyncio
import hashlib
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load

m=load('memory_fixture',PLUGIN/'project_memory.py')


async def check(root):
    row=dict(id='one',project='orbit',revision='1',text='Cedar trim for the building',expires=None)
    raw=json.dumps({'notes/test':row}).encode()
    (root/'manifest.json').write_bytes(raw)
    cfg=dict(project='orbit',mode='shadow',aliases=['Orbit'],index=hashlib.sha256(raw).hexdigest())
    config=root/'config.json'
    def apply():
        config.write_text(json.dumps(cfg))
        config.chmod(0o600)
    apply()
    text='What did Orbit decide about cedar?'
    for prompt in ('Hey','Orbit','What changed in Vault Orbit?', 'What did Atlas decide?', 'Send Orbit history'):
        assert not m.eligible(root,prompt)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(root/'brain.sock'))
        server.listen(2)
        def receive():
            for _ in range(2):
                with server.accept()[0] as client:
                    data=json.loads(client.recv(2048))
                    assert data==dict(index=cfg['index'],terms=['cedar'])
                    client.sendall(b'["notes/test"]\n')
        thread=threading.Thread(target=receive,daemon=True)
        thread.start()
        assert m.start(root,text) is None
        await asyncio.gather(*list(m._tasks))
        assert not m.context(root,'1','2',text)
        cfg.update(mode='assist',reviewed_index=cfg['index'])
        apply()
        assert await m.bind(m.start(root,text),'1','2')
        thread.join(1)
        assert not thread.is_alive()
        assert 'Cedar trim' in m.context(root,'1','2',text)
        assert not m.context(root,'2','2',text) and not m.context(root,'1','3',text)
        assert not m.context(root,'1','2',text+' more')
        cfg['suppressed']=['one']
        apply()
        assert not m.context(root,'1','2',text)
        assert not m.search(root,'orbit',text)
    cfg.pop('suppressed')
    apply()
    assert not m.search(root,'orbit',text)
    with patch.object(m,'search',side_effect=lambda *_:time.sleep(.4)):
        start=time.monotonic()
        assert not await m.bind(m.start(root,text),'1','4')
        assert time.monotonic()-start<.32
    (root/'manifest.json').write_bytes(b'{}')
    assert not m.context(root,'1','2',text)
    cfg['mode']='off'
    apply()
    assert not m.start(root,text)


if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:asyncio.run(check(Path(tmp)))
    print('PASS read-only project search, scope, shadow isolation, deadline, suppression and revision checks')
