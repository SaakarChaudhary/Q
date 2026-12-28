"""Exercise the actual ledger with fake owner state. --docker adds real container tests."""
import base64
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load


def check(root):
    h=root/'.hermes'
    q=h/'profiles/q'
    (q/'state').mkdir(parents=True)
    (q/'config.yaml').touch()
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    shutil.copytree(PLUGIN,h/'jarvis-work')
    w=load('fixture',h/'jarvis-work/work.py')
    desk=w.component('computer')
    def owner():return ('q','777','101')
    def call(action='run',**kw):
        return json.loads(desk.handle(w,owner,dict(action=action,**kw)))
    assert 'error' in json.loads(desk.handle(w,lambda:('q','333','100'),dict(action='list')))
    assert 'error' in call('list',workspace='../home')
    assert 'error' in call(timeout=61,code='pass')
    fake=dict(exit=0,files={'a.txt':'aGk='},output='done',truncated=False)
    with patch.object(desk,'execute',return_value=fake):
        assert call(code='test')['saved']
        assert call('list')['files']=={'a.txt':2}
        assert not call('list',workspace='another')['files']
        first=call('deliver',path='a.txt')
        assert first['queued'],first
        assert call('deliver',path='a.txt')['duplicate']
        with w.db() as c:
            record=w.outcomes.file_record(w,c,first['task'],1)
            assert Path(record['attachment'][6:]).read_bytes()==b'hi'
        for bad in ['../bad','/tmp/bad','bad/../x','bad\nname','a//b']:
            fake['files']={bad:'aGk='}
            assert 'error' in call(code='fail')
        fake.update(exit=1,files={})
        assert not call(code='fail')['saved']
        assert call('list')['files']=={'a.txt':2}
    with patch.object(desk.subprocess,'run') as runner:
        assert 'error' in json.loads(desk.vm(w,lambda:('q','888','103'),dict(action='status')))
        assert 'error' in json.loads(desk.vm(w,owner,dict(action='stop',job='../invalid')))
        runner.assert_not_called()
        runner.return_value.stdout=b'{"exit":0,"output":"ok"}'
        assert json.loads(desk.vm(w,owner,dict(action='run',command='echo ok')))['guest']['output']=='ok'
        assert runner.call_args.args[0]==['docker','exec','-i','q-machine','python3','-IB','/rpc.py']
        assert json.loads(runner.call_args.kwargs['input'])['command']=='echo ok'
    if '--docker' in sys.argv:
        data=call(code="""import pandas as pd, os
assert os.getuid()==1000 and not os.path.exists('/var/run/docker.sock')
assert list(os.listdir('/sys/class/net'))==['lo']
assert not any('TOKEN' in k or 'SECRET' in k for k in os.environ)
pd.DataFrame({'amount':[2,3,5]}).to_excel('sample.xlsx',index=False)
os.symlink('/etc/passwd','link')
""")
        assert data.get('saved') and 'link' not in data['files'],data
        read=call(code="import pandas as pd;print(pd.read_excel('sample.xlsx').amount.sum())")
        assert read.get('output','').strip()=='10',read
        assert call(language='bash',code='rm sample.xlsx; exit 4')['exit']==4
        assert call(code='import time;time.sleep(5)',timeout=1)['exit']==124
        assert 'sample.xlsx' in call('list')['files']
        page=call(language="javascript",code="""require('fs').writeFileSync("index.html",
            '<meta name="viewport" content="width=device-width"><button onclick="this.textContent=42">Calculate</button>')""")
        assert page.get("saved"),page
        preview=call("preview",click="Calculate")
        assert preview.get("saved"),preview
        reports=[json.loads(line) for line in preview["output"].splitlines()]
        assert len(reports)==2 and all(r["afterClick"]=="42" and not r["horizontalOverflow"]
            and not r["errors"] and preview["files"][r["screenshot"]]>500 for r in reports),reports
        print("Node page build + Chromium desktop and mobile button checks passed")
        print('Docker isolation, spreadsheet roundtrip, rollback and timeout passed')
    w.close_db()


with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
    check(Path(tmp))
print('computer owner, paths, saved files and delivery passed')

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
    h=Path(tmp)/'.hermes'
    (h/'profiles/q').mkdir(parents=True)
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    shutil.copytree(PLUGIN,h/'jarvis-work')
    w=load('handoff_fixture',h/'jarvis-work/work.py')
    desk=w.component('computer')
    owner=lambda:('q','777','123')
    desk.request('777','123','Attach a CSV for me')
    payload=dict(exit=0,files={'a.csv':'YQo=','b.txt':'Ygo='},output='done',truncated=False)
    with patch.object(desk,'execute',return_value=payload):
        desk.dispatch(w,owner,dict(action='run',code='pass'))
        for mid,path in [('124','a.csv'),('123','b.txt'),('123','../a.csv')]:
            assert 'No new file' in desk.recover(w,lambda:('q','777',mid),'MEDIA:/work/'+path)
        assert 'queued' in desk.recover(w,owner,'MEDIA:/work/a.csv')
        assert 'queued' in desk.recover(w,owner,'MEDIA:/work/a.csv')
        assert desk.dispatch(w,owner,dict(action='deliver',path='/work/a.csv'))['duplicate']
        payload['files']['a.csv']='Ywo='
        desk.dispatch(w,lambda:('q','777','125'),dict(action='run',code='change'))
        assert 'No new file' in desk.recover(w,owner,'MEDIA:/work/a.csv')
        with w.db() as c:
            assert c.execute('SELECT count(*) FROM deliveries').fetchone()[0]==1
    print('PASS sandbox file recovery requires explicit owner request, path, format, anchor and version')
