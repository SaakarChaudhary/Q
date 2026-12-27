"""Scheduled work tests. No real deliveries, accounts, or profile reads."""
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load
import json,sqlite3,shutil,sys,tempfile

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
    home=Path(tmp)/'.hermes'
    folder=home/'profiles/q/cron'
    folder.mkdir(parents=True)
    (home/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    shutil.copytree(PLUGIN,home/'jarvis-work')
    plugin=load('sample',PLUGIN/'__init__.py')
    w=plugin.work
    mod=plugin.reporting
    job=next(iter(w.cron_guard.REPORTS.keys()-{w.voice.INBOX}))
    run=SimpleNamespace(job_id=job,execution_id='one')
    task=dict(id=job,deliver='telegram:777',enabled=True,schedule={'kind':'cron'},state='scheduled')
    path=folder/'jobs.json'
    path.write_text(json.dumps(dict(jobs=[task])))
    notes={}
    api=SimpleNamespace(set_note=lambda j,k,v:notes.update({(j,k):v}),get_note=lambda j,k:notes.get((j,k)))
    namespace={'cron':SimpleNamespace(notepad=api),
               'cron.execution_identity':SimpleNamespace(current_cron_execution=lambda:run),
               'hermes_constants':SimpleNamespace(get_hermes_home=lambda:folder.parent)}
    night=int(datetime.fromisoformat('2026-12-28T00:01:00+05:30').timestamp())
    day=night+6*3600
    with patch.dict(sys.modules,namespace),patch('time.time',return_value=night):
        def invoke(**kwargs):return json.loads(mod.tool(w,kwargs))
        value="A; B & C > D | example $(literal)"
        assert invoke(action='set',key='coverage',value=value)['saved']
        assert invoke(action='get',key='coverage')['value']==value
        assert 'error' in invoke(action='set',key='k',value=value,job_id='other')
        assert plugin.policy('terminal',dict(command='hermes cron notepad other set k v'),True)['action']=='block'
        assert plugin.reply_voice(platform='cron',response_text='[ SILENT ]')==mod.SILENT
        assert plugin.reply_voice(platform='cron',response_text='Report A')==mod.SILENT
        assert plugin.reply_voice(platform='cron',response_text='Report A')==mod.SILENT
        assert invoke(action='urgent',key='security',value='Security alert')['marked']
        assert mod.filter_report(w,'Security alert')=='Security alert'
        run.execution_id='two'
        assert mod.filter_report(w,'Other report')==mod.SILENT
        with w.db() as c:mod.flush(w,c,[task],night)
        assert w.delivery() is None
        w.close_db()
        with w.db() as c:mod.flush(w,c,[task],day)
        d=w.delivery()
        assert d['body']=='Report A\n\nOther report' and d['target']=='777'
        w.record_delivery(d,'accepted','fixture')
        with w.db() as c:mod.flush(w,c,[task],day)
        assert w.delivery() is None
        assert mod.filter_report(w,'Report A\n\nNew item',day)=='New item'
        run.execution_id='three'
        with patch.object(mod,'delivered',return_value={'two'}):
            assert mod.filter_report(w,'New item',day)==mod.SILENT
            assert mod.filter_report(w,'New item 2',day)=='New item 2'
        run.job_id='unknown'
        assert 'error' in invoke(action='get',key='coverage')
        assert mod.filter_report(w,'Not scoped')=='Not scoped'
        run.job_id=job
        path.write_text(json.dumps(dict(jobs=[dict(task,deliver='telegram:888')])))
        assert 'error' in invoke(action='get',key='coverage')
        w.close_db()
    stamp=lambda n:datetime.fromtimestamp(n,timezone.utc).isoformat()
    retry=dict(task,enabled_toolsets=['web','no_mcp','q-notes'],last_status='error',last_error='timeout',
               last_run_at=stamp(day-120),next_run_at=stamp(day+3600),failure_deliver='local')
    assert mod.retryable(retry,day)
    for other in [dict(enabled=False),dict(last_delivery_unverified=True),dict(last_delivery_error='timeout'),
                  dict(fire_claim=True),dict(script='write.py'),dict(enabled_toolsets=['notion']),
                  dict(last_run_at=stamp(day-990)),dict(last_error='rejected')]:
        assert not mod.retryable(dict(retry,**other),day)
    path.write_text(json.dumps(dict(jobs=[retry])))
    with patch.object(w,'component',return_value=mod),patch.object(mod,'recover') as recover,patch('time.time',return_value=day):
        w.cron_guard.notices(w)
        w.cron_guard.notices(w)
        assert recover.call_count==1 and not w.delivery()
    print('PASS scoped structured notes, quiet digest, priority binding, acknowledged dedup and bounded retry')
    w.close_db()
