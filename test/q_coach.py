"""Disposable coaching provider, private outbox and scheduler boundaries."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load


def at(clock):
    return int(datetime.fromisoformat('2026-12-28T'+clock+'+05:30').timestamp())


with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
    h=Path(tmp)/'.hermes'
    shutil.copytree(PLUGIN,h/'jarvis-work')
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    (h/'profiles/q').mkdir(parents=True)
    w=load('coach_work',h/'jarvis-work/work.py')
    coach=w.component('coach')
    def put(key,when):
        return coach.enqueue(w,'777',key,'Synthetic update',at(when))

    assert put('wind-down:night','03:17')=='suppressed'
    assert put('before-bed:night','04:02')=='suppressed'
    assert put('before-bed:alone','05:59:59')=='suppressed'
    assert put('morning:today','05:00')=='deferred'
    assert put('workout:one','02:00')=='deferred'
    w.close_db()
    assert put('workout:one','05:55')=='deferred'
    with patch('time.time',return_value=at('05:30')):
        assert w.delivery() is None
        with w.db() as c:
            w.operations.notice(w,c,'q','Explicit reminder',int(at('05:30')))
        item=w.delivery()
        assert item['body']=='Explicit reminder' and w.current(item)
        w.record_delivery(item,'accepted','1')
    with patch('time.time',return_value=at('06:00')):
        for i in range(2):
            d=w.delivery()
            assert d['body']=='Synthetic update' and d['target']=='777' and w.current(d)
            w.record_delivery(d,'accepted',str(i+2))
        assert w.delivery() is None
    assert put('wind-down:dusk','21:59')=='queued'
    with patch('time.time',return_value=at('22:00')):
        assert w.delivery() is None
    with patch('time.time',return_value=at('06:00')+86400):
        assert w.delivery() is None
    assert put('wind-down:early','19:00')=='queued'
    with patch('time.time',return_value=at('19:08')):
        assert w.delivery() is None
    try:
        coach.enqueue(w,'888','workout:bad','Fixture',at('11:00'))
    except ValueError:pass
    else:raise AssertionError('Wrong recipient')
    state=dict(chat_id='777',activated='active',last_attempt=0)
    persisted=[]
    sync=SimpleNamespace(read_json=lambda p:dict(state),atomic_json=lambda p,s:persisted.append(json.loads(json.dumps(s))))
    provider=SimpleNamespace(STATE=h/'state.json',TZ=w.reporting.ZONE,MIN_FETCH_SECONDS=45,FALLBACK_SECONDS=600,
        load_sync=lambda:sync,stamp=lambda value:1,event_watermark=lambda:2,
        refresh_notices=lambda *args:[('workout:replay','Sample recap')],
        bedtime_notices=lambda *args:[])
    with patch('time.time',return_value=at('14:00')):
        coach.poll(w,provider)
        w.close_db()
        coach.poll(w,provider)
        d=w.delivery()
        assert d['body']=='Sample recap' and w.current(d) and w.delivery() is None
        assert persisted[-1]['seen']['workout:replay']['status']=='queued'
    w.close_db()
    print('PASS coaching owner, bedtime suppression, morning release, stale expiry, reminder priority and replay')
