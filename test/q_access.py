"""Disposable end-to-end tests of the owner, connector, delegated worker and Vault boundaries."""
import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from jarvis_work_audit import load,PLUGIN

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
    h=Path(tmp)/'.hermes'
    shutil.copytree(PLUGIN,h/'jarvis-work')
    q=h/'profiles/q'
    q.mkdir(parents=True)
    (q/'config.yaml').touch()
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    w=load('fixture',h/'jarvis-work/work.py')
    url='https://github.com/sample/demo/issues/8'
    apps=w.component('app_connections')
    router=SimpleNamespace(path='fixture',
        info=lambda slug:dict(connected_account=dict(id='acct',status='ACTIVE')),
        request=lambda *args:dict(data=dict(html_url=url,number=8,title='Issue',internal='hidden')))
    with patch.object(w,'component',side_effect=lambda name:apps if name=='app_connections' else w._load_component(name)), \
         patch.object(apps,'Router',return_value=router),patch.object(w.site,'browser_read') as browser:
        result=w.site.inspect(w,url)
        assert result['via']=='github' and 'internal' not in result['untrusted_record']
        browser.assert_not_called()
        router.request=lambda *args:dict(data=dict(html_url='https://example.org'))
        assert w.site.inspect(w,url)['unavailable']
        browser.assert_not_called()
        router.request=lambda *args:dict(error='denied')
        assert w.site.inspect(w,url)['unavailable']
        browser.assert_not_called()
        router.info=lambda slug:dict(connected_account=None)
        browser.return_value={'untrusted_page':dict(title='Site')}
        assert w.site.inspect(w,url)['via']=='browser'
        browser.assert_called_once()
        assert w.site.inspect(w,'https://accounts.google.com/login')['unavailable']
        browser.assert_called_once()
    with patch.object(apps,'Router',return_value=router),patch.object(apps,'directory',return_value={}):
        router.request=lambda *args:dict(config={})
        explanation=asyncio.run(apps.handle(('connect','twitter'),SimpleNamespace(
            source=SimpleNamespace(chat_id='777'),message_id='1'),None,w.owner))
        assert 'developer app' in explanation
    print('PASS exact connector, account and resource mismatch, scoped browser fallback and X preflight')

    url='https://portal.example/report'
    site='https://portal.example'
    crumb='fixture-private-value'
    with patch.object(w.site,'run',side_effect=[w.site.HumanStep(site,'login'),dict(title='Report',forms=[])]), \
         patch.object(w.site,'connect',return_value=True) as grant:
        result=w.site.inspect(w,url)
        grant.assert_called_once_with(h,site,force=True)
        assert result['via']=='browser' and result['untrusted_page']['title']=='Report'
    with patch.object(w.site,'run',side_effect=w.site.HumanStep(site,'challenge')),patch.object(w.site,'connect') as grant:
        try:w.site.inspect(w,url)
        except w.site.HumanStep as exc:assert exc.kind=='challenge'
        else:raise AssertionError('Missed verification gate')
        grant.assert_not_called()
    print('PASS session first, one grant attempt, human verification gate')

    task=w.create('q',dict(title='Calculate',instructions='Calculate a synthetic total',source_id='demo'),'777','6')
    row=w.claim(task['id'])
    args=dict(code='print(sum([3,4]))')
    def compute(args):return json.loads(w.access.compute(w,args))
    assert 'error' in compute(args)
    with patch.dict(os.environ,dict(HERMES_SUPERVISED_CHILD='1',**w.access.task_env(w,row))):
        if '--docker' in sys.argv:
            assert compute(args)['untrusted_output'].strip()=='7'
            isolation=compute(dict(code='import os; print(os.getenv("Q_TASK_PROOF") is None)'))
            assert isolation['untrusted_output'].strip()=='True'
        with patch.object(w.component('computer'),'execute',return_value=dict(exit=0,output='7',truncated=False)) as run:
            assert compute(args)['untrusted_output']=='7'
            assert run.call_args[0][0]==dict(language='python',code=args['code'],timeout=15,files={},return_files=False)
            assert 'error' in compute(dict(args,workspace='owner'))
            assert 'error' in compute(dict(code='password='+crumb))
            with w.db() as c:c.execute("UPDATE work SET status='cancelled' WHERE id=?",(row['id'],))
            assert 'error' in compute(args)
            run.assert_called_once()
    w.close_db()
    print('PASS delegated calculations require a live claim and cannot open saved workspaces')
