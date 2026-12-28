"""Offline voice and correction replay. No live profile, cron or delivery."""
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from jarvis_work_audit import PLUGIN, load
import sqlite3

with TemporaryDirectory() as tmp, patch.object(Path,'home',return_value=Path(tmp)):
    w=load('tone_work',PLUGIN/'work.py')
    v,r=w.voice,w.reporting
    outcome='I couldn’t verify the time. The application is still pending.'
    assert v.render('Sure! Quick update: '+outcome+' Hope this helps!')==outcome
    assert v.render('No changes.')=='No changes.'
    assert not v.acknowledgement('Check the forecast, no progress updates.')
    for literal in ('“Sure! The date changed. Hope this helps!”','> Sure! The order failed.',
                    'Preview: Sure! I booked it. Hope that helps!', '[{"note":"NO_REPLY"}]',
                    'I saved 2 of 3 drafts. One is still pending.', 'No updates. Coverage is incomplete.'):
        assert v.render(literal)==literal
    exact='  Sure! I booked it. Hope that helps!\n[SILENT]\n'
    assert v.render(exact,verbatim=True)==exact

    c=sqlite3.connect(':memory:')
    c.row_factory=sqlite3.Row
    w._init_schema(c)
    w.owner=lambda:'777'
    w.db=lambda:nullcontext(c)
    job=next(iter(w.cron_guard.REPORTS))
    jobs=[dict(id=job,enabled=True,schedule=dict(kind='cron'),deliver='telegram:777')]
    run=SimpleNamespace(job_id=job,execution_id='fixture')
    r.scope=lambda _:run
    night=int(datetime.fromisoformat('2026-12-27T01:00:00+05:30').timestamp())
    day=night+5*3600
    assert r.quiet(day-1) and not r.quiet(day) and r.quiet(day+16*3600)
    assert r.filter_report(w,'No changes.',day)==r.SILENT
    assert r.filter_report(w,'No changes.\n\n'+outcome,day)==outcome
    assert r.filter_report(w,'No changes. Coverage incomplete.',day).endswith('Coverage incomplete.')
    c.execute("INSERT INTO report_priority VALUES(?,?,?,?)",(job,'fixture',r._exact('Check now'),night))
    assert r.filter_report(w,'Check  now',night)==r.SILENT
    assert r.filter_report(w,'Check now',night)=='Check now'

    events=w.component('watch_events')
    c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,chat,claim,lease)
        VALUES('m','q','sample','q','watch','test','test','running','777','token',?)""",(day+300,))
    row=c.execute("SELECT * FROM work WHERE id='m'").fetchone()
    plan=dict(source_url='https://example.org/news',timezone='Asia/Kolkata',display_zone='Asia/Kolkata',
              effect='reminder',granted=True,trigger='Workshop announced',title='Workshop')
    url=plan['source_url']+'/1'
    item=dict(url=url,post_id='1',published_at='2026-12-27T00:55:00+05:30',
              when='tomorrow at 4 pm',text='Workshop tomorrow at 4 pm.')
    assert events.apply(w,c,row,plan,item,night)['status']=='created'
    slot='28 Dec 2026, 16:00 IST'
    advice='Keep '+slot+' free. '+url
    others=[advice+'0',advice.replace('16:00','16:01'),advice.replace('Keep','Do not keep'),
            'The event was announced. '+url, '“'+advice+'”']
    assert r.filter_report(w,'\n\n'.join([advice]+others),night)==r.SILENT
    r.flush(w,c,jobs,day)
    def queued():
        return [x[0] for x in c.execute("SELECT body FROM deliveries WHERE status='queued'")]
    before=queued()
    assert before==['\n\n'.join([advice]+others)]
    update=dict(url=url+'2',post_id='12',published_at='2026-12-27T05:59:00+05:30',
                when='tomorrow at 5 pm',text='Correction to '+url+' Workshop tomorrow at 5 pm.')
    assert events.apply(w,c,row,plan,dict(update,corrects_url=url+'0'),day)['status']=='skipped'
    r.flush(w,c,jobs,day)
    assert queued()==before
    alternate=advice.replace('Keep','You should keep')
    claimed=advice.replace('Keep','I’d keep')
    pending=advice.replace('free','clear')
    for text in (alternate,claimed,pending):
        task=None if text==pending else w.operations.notice(w,c,'q',text,day)
        c.execute("INSERT INTO report_hold VALUES(?,?,?,?,?)",
                  (job,r.digest(text),night,text if not task else '',task))
        if text==claimed:
            c.execute("UPDATE deliveries SET status='sending' WHERE task=?",(task,))
    assert events.apply(w,c,row,plan,dict(update,corrects_url=url),day)['status']=='updated'
    r.flush(w,c,jobs,day)
    assert queued()==['\n\n'.join(others)]
    assert c.execute("SELECT body FROM deliveries WHERE status='sending'").fetchone()[0]==claimed
    assert c.execute("SELECT body FROM deliveries WHERE status='cancelled'").fetchone()[0]==''
    assert not c.execute("SELECT 1 FROM report_hold WHERE delivery IS NULL").fetchone()
    r.flush(w,c,jobs,day)
    assert queued()==['\n\n'.join(others)]
    assert r.filter_report(w,advice,day)==r.SILENT
    assert r.filter_report(w,advice.replace('16:00','17:00'),day).startswith('Keep')
    c.close()
print('PASS outcome voice, literal data, quiet boundaries and verified correction of one queued paragraph')
