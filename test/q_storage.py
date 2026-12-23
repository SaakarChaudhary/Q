"""Synthetic storage, recovery and concurrent access checks."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import sqlite3
import tempfile
from unittest.mock import patch
from jarvis_work_audit import load, PLUGIN


def exercise(tmp):
    h=tmp/".hermes"
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,h/"jarvis-work")
    w=load("storage_work",h/"jarvis-work/work.py")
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
    original=w.STATE
    w.STATE=original.with_name("other.sqlite3")
    assert reader()==0
    w.STATE=original
    assert reader()==1
    w.close_db()
    print("PASS Schema changes reinitialize safely and separate database files stay isolated")


with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)):
    exercise(Path(tmp))
