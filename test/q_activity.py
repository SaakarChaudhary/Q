"""Prove cross-process context and negative cases using a disposable ledger."""
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime, timezone
import json
import shutil
import tempfile
import time
from jarvis_work_audit import load, PLUGIN

with tempfile.TemporaryDirectory() as tmp, patch.object(Path,"home",return_value=Path(tmp)):
    home=Path(tmp)/".hermes"
    shutil.copytree(PLUGIN,home/"jarvis-work")
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    (home/"profiles/q").mkdir(parents=True)
    (home/"profiles/q/config.yaml").touch()
    w=load("activity_test",home/"jarvis-work/work.py")
    now=int(time.time())
    w.record_activity("777","github",101,"requested","opaque",started=now-20)
    assert not w.recent_activity("777",screening=True)
    w.record_activity("777","slack",102,"observed","another")
    w.record_activity("888","github",102,"connected","other",started=now)
    assert not w.recent_activity("888")
    assert not w.recent_activity("777",screening=True)
    w.close_db()
    w=load("activity_restart",home/"jarvis-work/work.py")
    account={"status":"ACTIVE","id":"unrelated","created_at":datetime.now(timezone.utc).isoformat()}
    router=lambda:SimpleNamespace(info=lambda slug:dict(connected_account=account))
    w.recover_connections(router)
    assert not w.recent_activity("777",screening=True)
    account["id"]="opaque"
    w.recover_connections(router)
    w.recover_connections(router)
    with w.db(readonly=True) as c:
        notices=c.execute("SELECT target,body FROM deliveries WHERE channel='telegram'").fetchall()
        assert len(notices)==1 and notices[0][0]=="777" and "opaque" not in notices[0][1]
    events=w.recent_activity("777",screening=True)
    assert len(events)==1 and events[0]["kind"]=="recovered"
    for i in range(2):
        w.record_activity("777","github",101,"connected","opaque",started=now-20)
    w.record_activity("777","github",103,"repository","owner",resource="owner/project")
    w.close_db()
    other=load("activity_hourly",home/"jarvis-work/work.py")
    screen=other.component("opportunities")
    result=screen.store(other,datetime.now(timezone.utc),{}, {})["activity"]
    assert len(result)==1 and result[0]["app"]=="github" and result[0]["kind"]=="connected"
    assert 'opaque' not in json.dumps(result) and 'owner/project' not in json.dumps(result)
    routes=other.component("tool_selection")
    history=other.recent_activity("777")
    assert "owner/project" in routes.begin("777","105","show my GitHub repos",history=history)
    assert "owner/project" not in routes.begin("777","106","show my Slack channels",history=history)
    assert "ask which" in routes.begin("777","107","show my projects there",history=history).lower()
    other.record_activity("777","linear",109,"requested","pending",started=now)
    other.record_activity("777","linear",109,"closed",None)
    other.recover_connections(lambda:1/0)
    with patch.object(time,"time",return_value=now+90000):
        assert not other.recent_activity("777")
    other.close_db()
    print("PASS Owner-bound activity, restart, delayed consent, cancellation, hourly triage and ambiguity")
