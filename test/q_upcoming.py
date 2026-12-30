"""Synthetic owner, disposable SQLite ledger and local control queue."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

from jarvis_work_audit import PLUGIN, load


def check(home):
    q = home/'.hermes/profiles/q'
    state = q/'space-state'
    state.mkdir(parents=True)
    (q/'state').mkdir()
    (home/'.hermes/.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    w = load('upcoming_fixture', PLUGIN/'work.py')
    u = w.component('upcoming')
    now = int(time.time())
    with w.db() as c:
        for task, chat, kind, status in [('monitor','777','watch','waiting'), ('other','888','watch','waiting'),
                ('hold','777','watch','paused'), ('approve','777','action','waiting'),
                ('issue','777','watch','blocked'), ('done','777','action','completed')]:
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,due,cadence,status,chat,changed)
                VALUES(?,'q',?,'q',?,'secret',?,?,15,?,?,?)""",(task,task,kind,task,now+600,status,chat,now))
        c.execute("INSERT INTO approvals(task,revision,state,expires,preview) VALUES('approve',1,'pending',?,'secret')",(now+300,))
        c.execute('CREATE TABLE IF NOT EXISTS outcome_plans(task,rev,plan,health,coverage,last_run)')
        c.execute("INSERT INTO outcome_plans(task,rev,plan,health,coverage,last_run) VALUES('monitor',1,?,'degraded',?,?)",
                  (json.dumps({'windows':[1],'target':'secret'}),json.dumps({'posts':'ok','replies':'partial','raw':'secret'}),now-300))
    (q/'cron').mkdir()
    (q/'cron/jobs.json').write_text(json.dumps(dict(jobs=[dict(name='Routine',deliver='telegram:777',enabled=True,
        state='scheduled',schedule=dict(kind='cron')),dict(name='secret',deliver='telegram:888',enabled=True,state='scheduled')])))
    u.refresh(w)
    snapshot = json.loads((q/'spaces/.reminders').read_text())
    assert 'secret' not in str(snapshot) and 'other' not in str(snapshot)
    assert 'work' not in snapshot and snapshot['tasks']==[]
    with w.db(readonly=True) as c:
        rows = {i['title']:i for i in u.project(w,c,'777',now)['work']}
    assert set(rows)=={'Routine','monitor','approve','hold','issue','done'}
    assert rows['monitor']['coverage'] and 'edit' not in rows['monitor']['actions']
    assert 'resume' in rows['hold']['actions'] and rows['approve']['group']=='approval'
    calls = []
    def control(worker,task,revision,action,**fields):
        with worker.db() as c:
            calls.append((task,revision,action,fields))
            c.execute("UPDATE work SET revision=revision+1,status='paused' WHERE id=?",(task,))
        return dict(status='paused',revision=revision+1)
    real = w.component
    def enqueue(task,**extra):
        value = dict(task=task,revision=1,action='pause',fields={},at=now,owner='777')
        value.update(extra)
        key = hashlib.sha256(f"{task}:{value['revision']}".encode()).hexdigest()
        path = state/('.upcoming-'+key)
        path.write_text(json.dumps(dict(value=value,revision='a'*32)))
        return path
    with patch.object(w,'component',side_effect=lambda name:SimpleNamespace(control=control) if name=='authoring' else real(name)):
        for task,extra in [('other',{}),('monitor',dict(at=now-1000)),('monitor',dict(owner='888')),
                           ('approve',{}),('monitor',dict(fields={'target':'888'})),('monitor',{}),('monitor',{})]:
            enqueue(task,**extra)
            u.process(w)
        assert calls==[('monitor',1,'pause',{})],calls
    # Exercise the actual authoring callback and its independent transaction.
    w.continuity.save_reminders(w,'777','1',[(now+3600,'Test reminder')])
    reminder = json.loads((q/'spaces/.reminders').read_text())['items'][0]
    assert reminder['actions']==['edit','cancel']
    for task,rev,action,fields in [('hold',1,'resume',{}),('hold',2,'edit',dict(minutes=20)),
                                   ('hold',3,'pause',{}),('hold',4,'cancel',{}),
                                   (reminder['id'],1,'edit',dict(title='Changed',due=now+7200)),
                                   (reminder['id'],2,'cancel',{})]:
        path = enqueue(task,revision=rev,action=action,fields=fields)
        u.process(w)
        assert json.loads(path.read_text())['value']==dict(result='applied'),(task,action)
    with w.db(readonly=True) as c:
        assert tuple(c.execute("SELECT status,cadence,revision FROM work WHERE id='hold'").fetchone())==('cancelled',20,5)
        assert tuple(c.execute("SELECT status,title,revision FROM work WHERE kind='reminder'").fetchone())==('cancelled','Changed',3)
    w.close_db()


with tempfile.TemporaryDirectory() as tmp, patch.object(Path,'home',return_value=Path(tmp)):
    check(Path(tmp))
print('Upcoming projection, owner isolation, expiry, validation and replay passed')
