"""Synthetic storage, recovery and concurrent access checks."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch
from jarvis_work_audit import stage_owner, load


def exercise(tmp):
    h=tmp/".hermes"
    stage_owner(h)
    w=load("storage_work",h/"jarvis-work/work.py")
    assert not w._modules
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(m is w.personal_tasks for m in pool.map(w.component,["personal_tasks"]*8))
    assert set(w._modules)=={"personal_tasks"}
    assert w.manage("q","777","1",dict(action="list"))==[]
    assert w.STATE.stat().st_mode & 0o777==0o600
    with w.db() as c:
        assert c.execute("PRAGMA synchronous").fetchone()[0]>=2
        assert c.execute("PRAGMA journal_mode").fetchone()[0]=="wal"
        w.conversation.observe(c,"777",1,"","locate the sailing playlist")
        w.conversation.link_output(c,"777","2",1)
        c.execute("UPDATE conversation_turns SET stamp=0")
        w.conversation.observe(c,"777",3,"","A separate question")
        for table in ("conversation_turns","conversation_outputs","conversation_words"):
            assert not c.execute(f"SELECT 1 FROM {table} WHERE anchor=1").fetchone()
    with patch.object(w,"_init_schema",side_effect=AssertionError("Repeated schema setup")):
        for _ in range(4):
            with w.db() as c:
                assert not c.execute("SELECT 1 FROM approvals").fetchone()
    try:
        with w.db(readonly=True) as c:
            c.execute("DELETE FROM work")
    except sqlite3.OperationalError:
        pass
    else:raise AssertionError("Writable reader")
    print("PASS Fresh read, durable transactions, no repeated schema setup and complete topic expiry")
    try:
        with w.db() as c:
            c.execute("INSERT INTO preferences VALUES('x','sample','q',1)")
            raise RuntimeError("rollback")
    except RuntimeError as e:
        assert str(e)=="rollback"
    def reader():
        with w.db(readonly=True) as c:
            return c.execute("SELECT count(*) FROM preferences").fetchone()[0]
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(reader).result(timeout=3)==0
        with w.db() as c:
            c.execute("INSERT INTO preferences VALUES('x','new','q',1)")
            assert pool.submit(reader).result(timeout=3)==0
        assert pool.submit(reader).result(timeout=3)==1
    assert reader()==1
    print("PASS Concurrent reader sees only committed state and rollback releases the writer")
    with w.db() as c:
        c.execute("DROP TABLE anchors")
    with w.db() as c:
        assert not c.execute("SELECT 1 FROM anchors").fetchone()
        assert c.execute("PRAGMA quick_check").fetchone()[0]=="ok"
    import sys
    import time
    with patch.dict(sys.modules,{'work':w}):
        runner=load('timer_fixture',h/'jarvis-work/runner.py')
    now=int(time.time())
    idle=lambda:runner.idle_tick(w.STATE,now)
    assert not runner.idle_tick(tmp/'missing',now)
    assert not (tmp/'missing').exists()
    assert idle()
    checks=[
        ("INSERT INTO work(id,origin,source,worker,kind,goal,title,status,due) VALUES('k','q','s','q','watch','g','t','waiting',?)",(now+300,)),
        ("INSERT INTO work(id,origin,source,worker,kind,goal,title,status,lease) VALUES('k','q','s','q','watch','g','t','running',?)",(now-1,)),
        ("INSERT INTO deliveries(task,slot,status) VALUES('k',1,'queued')",()),
        ("INSERT INTO deliveries(task,slot,status,updated) VALUES('k',1,'sending',1)",()),
        ("INSERT INTO proposal_delivery(approval,state) VALUES('k','queued')",()),
        ("INSERT INTO proposal_delivery(approval,state,changed) VALUES('k','sending',1)",()),
        ("INSERT INTO previews(origin,anchor,expires) VALUES('q','1',1)",()),
        ("INSERT INTO results(task,slot,created) VALUES('k',1,1)",()),
        ("INSERT INTO artifacts(task,digest,created) VALUES('k','f',1)",()),
        ("INSERT INTO board_scans(task,checked) VALUES('k',1)",()),
    ]
    for sql,args in checks:
        table=sql.split('(')[0].split()[-1]
        with w.db() as c:c.execute(sql,args)
        assert not idle(),table
        with w.db() as c:c.execute('DELETE FROM '+table)
    with w.db() as c:
        c.execute("INSERT INTO deliveries(task,slot,status,updated,body) VALUES('k',1,'accepted',1,'purge')")
    assert not idle()
    w.due_work()
    assert idle()
    mark=c.total_changes
    w.due_work()
    assert c.total_changes==mark
    assert w.component('space_design') is w.component('space_design')
    assert w.component('app_connections') is not w.component('app_connections')
    print('PASS idle timer retains work, prefetch, recovery, outbox, cleanup and module boundaries')
    with patch.object(w,'refresh_reminders') as render:
        with w.db() as c:
            c.execute("UPDATE preferences SET value='unrelated' WHERE name='x'")
        assert not render.called
        try:
            with w.db() as c:
                c.execute("INSERT INTO work(id,origin,source,worker,kind,goal,title,status) VALUES('rm','q','r','q','reminder','x','x','waiting')")
                raise RuntimeError("rollback")
        except RuntimeError:pass
        with w.db():pass
        assert not render.called
        with w.db() as c:
            c.execute("INSERT INTO work(id,origin,source,worker,kind,goal,title,status) VALUES('rm','q','r','q','reminder','x','x','waiting')")
            c.execute("UPDATE work SET title='new' WHERE id='rm'")
        assert render.call_count==1
        with w.db() as c:
            c.execute("INSERT INTO deliveries(task,slot,status) VALUES('rm',5,'queued')")
        assert render.call_count==2
        with w.db() as c:c.execute("DELETE FROM work WHERE id='rm'")
        assert render.call_count==3
    print('PASS reminder projection follows committed changes, not unrelated writes or rollbacks')
    with patch.object(w.space_links,'sync',side_effect=[OSError(),None]) as sync:
        with w.db() as c:
            c.execute("INSERT INTO work(id,origin,source,worker,kind,goal,title,status) VALUES('rm','q','r','q','reminder','x','x','waiting')")
        with w.db():pass
        with w.db():pass
        assert sync.call_count==2
    w.close_db()
    other=load("reopened_work",h/"jarvis-work/work.py")
    with patch.object(other,"_init_schema",side_effect=AssertionError("Rebuilt identical schema")):
        with other.db() as c:
            assert c.execute("SELECT count(*) FROM sqlite_temp_master WHERE type='trigger'").fetchone()[0]==9
    assert not other._modules
    with other.db() as c:c.execute("UPDATE q_schema SET build='old'")
    other.close_db()
    with patch.object(other,"_init_schema",wraps=other._init_schema) as rebuild:
        with other.db():pass
        rebuild.assert_called_once()
    other.close_db()
    original=w.STATE
    w.STATE=original.with_name("other.sqlite3")
    assert reader()==0
    w.STATE=original
    assert reader()==1
    w.close_db()
    print("PASS Schema changes reinitialize safely and separate database files stay isolated")


with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)):
    exercise(Path(tmp))
