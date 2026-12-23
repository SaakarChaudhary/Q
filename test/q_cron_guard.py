"""No services, live jobs or messages. Check restart safety and incident lifetimes."""
from pathlib import Path
import fcntl,json,sqlite3,tempfile,shutil
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load

with tempfile.TemporaryDirectory() as tmp, patch.object(Path,"home",return_value=Path(tmp)):
    h=Path(tmp)/".hermes"
    shutil.copytree(PLUGIN,h/"jarvis-work")
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    w=load("fixture",h/"jarvis-work/work.py")
    guard=w.cron_guard
    guard.REPORTS={"inbox-a":"inbox check","news-b":"technology update"}
    cron=h/"profiles/q/cron"
    cron.mkdir(parents=True)
    jobs=[dict(id=k,enabled=True,last_status="ok",failure_deliver="local") for k in ('inbox-a','news-b')]
    def save():
        (cron/"jobs.json").write_text(json.dumps(dict(jobs=jobs)))
    save()
    with guard.quiet_window(h,timeout=0):
        with (cron/".tick.lock").open("a+") as contender:
            try:fcntl.flock(contender,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:pass
            else:raise AssertionError("Scheduler not fenced")
    print("PASS Deployment owns the tick lock only inside the restart window")
    def refused():
        try:
            with guard.quiet_window(h,timeout=0):raise AssertionError("Allowed busy restart")
        except RuntimeError:pass
    jobs[0]["fire_claim"]={"owner":"test"}
    save()
    refused()
    def finish(_):
        jobs[0].pop("fire_claim")
        save()
    with patch.object(guard.time,"sleep",side_effect=finish) as slept:
        assert guard.drain(h) and slept.call_count==1
    with sqlite3.connect(cron/"executions.db") as c:
        c.execute("create table executions(status text)")
        c.execute("insert into executions values ('running')")
    refused()
    with sqlite3.connect(cron/"executions.db") as c:c.execute("update executions set status='completed'")
    with guard.quiet_window(h,timeout=0):pass
    print("PASS Stop waits for claims, live execution alone also blocks restart")
    for j in jobs:j.update(last_status="error",last_error="technical error /private/path")
    save()
    with patch.object(guard.time,"time",return_value=1800000000):
        guard.notices(w)
        assert w.delivery() is None
    with patch.object(guard.time,"time",return_value=1800000200):
        guard.notices(w)
        first=w.delivery()
        assert first and first["target"]=="777" and "inbox check" in first["body"] and "technology update" in first["body"]
        assert "private" not in first["body"] and "cron" not in first["body"].lower()
        for j in jobs:j["last_error"]="ownership lost"
        save()
        guard.notices(w)
        assert w.delivery() is None
        for j in jobs:j["last_status"]="ok"
        save()
        guard.notices(w)
        with w.db() as c:assert not c.execute("select 1 from q_report_issues").fetchone()
    print("PASS Four failure signatures produce one private alert, and recovery clears it")
    from datetime import datetime,timezone
    now=1800000200
    one=dict(id='ab23cc44de12',state='completed',enabled=False,last_status='ok',schedule=dict(kind='once'),
        last_run_at=datetime.fromtimestamp(now,timezone.utc).isoformat(),deliver='origin',
        origin=dict(platform='telegram',chat_id='777',user_id='777'),name='Review your list',prompt='Remind me to review my list.')
    folder=cron/'output'/one['id']
    folder.mkdir(parents=True)
    (folder/'once.md').write_text('Run\n## Response\n\n[SILENT]\n')
    jobs.append(one)
    save()
    with patch.object(guard.time,'time',return_value=now):
        guard.notices(w)
        guard.notices(w)
        record=w.delivery()
        assert record and record['target']=='777' and 'Review your list' in record['body'] and not w.delivery()
    assert guard.silent_reminder(w,cron,dict(one,prompt='Remind me to check only if something changed.'),now) is None
    assert guard.silent_reminder(w,cron,dict(one,origin=dict(platform='telegram',chat_id='778')),now) is None
    assert guard.silent_reminder(w,cron,one,now+130) is None
    print('PASS Silent one-off reminder is recovered once, restricted to the owner and a recent unconditional request')
