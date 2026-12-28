"""Run actual owner-only selection, outbox and receipt effects on a disposable ledger."""
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
import shutil
import tempfile
from jarvis_work_audit import load,PLUGIN

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
    home=Path(tmp)/'.hermes'
    shutil.copytree(PLUGIN,home/'jarvis-work')
    (home/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    w=load('live_actions_fixture',home/'jarvis-work/work.py')
    i=w.initiative
    now=int(datetime.fromisoformat('2027-01-02T11:00:00+05:30').timestamp())
    assert i.ATTENTION.fullmatch("What should I tackle first?")
    assert not i.ATTENTION.fullmatch("What's on my plate today?")
    assert not i.ATTENTION.fullmatch("What's waiting on me and email them")
    with w.db() as c:
        c.execute("""INSERT INTO work(id,origin,worker,source,kind,title,goal,chat,expires)
            VALUES('a','q','q','x','watch','Review proposal','review','777',?)""",(now+2500,))
        c.execute("""INSERT INTO approvals(id,origin,task,revision,state,expires) VALUES('a','q','a',1,'pending',?)""",(now+2200,))
        c.execute("INSERT INTO proposal_delivery VALUES('a','a',1,'88','shown',?)",(now-4200,))
        c.execute("INSERT INTO opportunity VALUES('first','deadline','First milestone',?,?)",(now,now+8000))
        i.prioritize(c,[dict(_ref='first',kind='deadline',at=now+5200,latest_safe_start=now+300)],now)
        i.due(w,c,now)
        i.due(w,c,now)
        assert c.execute("SELECT count(*) FROM q_attention").fetchone()[0]==1
        notice=c.execute("SELECT notice FROM q_attention").fetchone()[0]
        assert i.valid(w,c,{'task':notice},now)
    assert i.priorities(w,'777',now).startswith('First milestone')
    assert not i.priorities(w,'888',now)
    with w.db() as c:
        c.execute("UPDATE approvals SET state='cancelled'")
        assert not i.valid(w,c,{'task':notice},now)
        i.due(w,c,now)
        assert c.execute("SELECT status FROM deliveries WHERE task=?",(notice,)).fetchone()[0]=='cancelled'
        task=w.operations.owner_notice(c,'777','q','Document',now)
        c.execute("INSERT INTO files VALUES(?,1,?,'sha','txt',1)",(task,now))
        c.execute("UPDATE deliveries SET status='accepted',receipt='778' WHERE task=?",(task,))
        d=dict(c.execute("SELECT * FROM deliveries WHERE task=?",(task,)).fetchone())
        for _ in range(2):i.prepare(w,c,d,now)
        assert c.execute("SELECT count(*) FROM q_prepared").fetchone()[0]==1
        assert ' = 1' in i.context(c,'777',{'reply':'778'},now)
        assert not i.context(c,'888',{'reply':'778'},now)
        assert not i.context(c,'777',{'reply':'778','reply_state':'stale'},now)
    print('PASS earliest safe start, scoped decision, withdrawal, one receipt effect and owner isolation')
