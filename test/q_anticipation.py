"""Synthetic inbox and agenda against a temporary real work ledger."""
from datetime import datetime,timedelta
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load


def exercise(root):
    home=root/".hermes"
    shutil.copytree(PLUGIN,home/"jarvis-work")
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    w=load("anticipation_fixture",home/"jarvis-work/work.py")
    op=w.component("opportunities")
    now=datetime(2027,2,1,10,tzinfo=op.IST)
    stamp=int(now.timestamp())
    def at(minutes):
        return (now+timedelta(minutes=minutes)).isoformat()
    task=dict(id="one",title="Submit report",due=at(90),duration_minutes=80)
    event=dict(summary="Interview",start=dict(dateTime=at(120)),prep_minutes=15)
    args=w,now,[[event]],[task],[],{}
    rows=op.detect(*args,anticipation=True)
    deadline,meeting=rows.values()
    assert deadline["latest_safe_start"]==stamp+600
    assert meeting["latest_safe_start"] is None
    assert set(meeting["unknown"])=={"travel","meeting_duration"}
    assert "arrival" not in str(meeting).lower()
    event.update(end=dict(dateTime=at(150)),travel_minutes=30)
    assert list(op.detect(*args,anticipation=True).values())[1]["latest_safe_start"]==stamp+75*60
    assert w.continuity.latest_safe_start(None,False,-1)["unknown"]==["deadline_time","duration","travel"]
    assert w.continuity.latest_safe_start(stamp,15,None)["latest_safe_start"] is None
    with patch("time.time",return_value=stamp):
        op.store(w,now,{},rows,anticipation=True)
        batch=op.store(w,now,{},dict(rows,mail=dict(kind="reply",summary="Routine")),anticipation=True)
        first=batch["untrusted_candidates"][0]
        assert not first["first_seen"] and first["kind"]=="deadline"
    proposal={}
    with patch.object(op,"agenda_sources",return_value=(now,{},*args[2:])):
        original=op.collect(w)
        assert op.collect(w,shadow=proposal)==original
        assert proposal[next(iter(rows))]["latest_safe_start"]==stamp+600
        assert all("summary" not in item for item in proposal.values())
    print("PASS Older deadline outranks fresh mail and incomplete estimates stay explicit")

    account="owner@example.org"
    recipient="jobs@firm.example"
    subject="Application for analyst"
    with w.db() as c:
        c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,chat,changed)
                     VALUES('task','q','fixture','q','action','Apply','Analyst','777',?)""",(stamp-60,))
        c.execute("INSERT INTO followups VALUES('a','task',1,?,?,?,?,?,'application',NULL)",
                  (account,recipient,subject,stamp-60,stamp+86400))
        row=c.execute("SELECT * FROM followups WHERE approval='a'").fetchone()
    match=w.continuity.match_submission
    assert match([row],account,recipient,"Re: "+subject,stamp) is row
    assert not match([row,row],account,recipient,subject,stamp)
    assert not match([row],account,recipient,subject,stamp-70)
    assert not match([row],"other@example.org",recipient,subject,stamp)
    def message(mid,text):
        return dict(messageId=mid,messageTimestamp=at(-0.5),sender=recipient,to=account,
                    subject="Re: "+subject,labelIds=["INBOX"],preview=text,messageText=text)
    receipt=message("receipt","We received your application.")
    human=message("human","Thanks for sharing. I'll review your CV.")
    rejection=message("rejection","We decided not to move forward.")
    screening=message("screening","Please complete the screening.")
    class Inbox:
        def run(self,acct,action,**kwargs):
            assert action=="FETCH_EMAILS"
            return dict(messages=[receipt,human,rejection,screening,screening,
                dict(screening,messageId="wrong",subject="Another role"),
                dict(rejection,messageId="unrelated",sender="news@firm.example")])
    shadow={}
    with patch("time.time",return_value=stamp),patch.object(w.connected,"mailbox",return_value=(Inbox(),"acct")), \
         patch.object(w.connected,"read",return_value=[receipt]),patch.object(op,"agenda_sources",return_value=(now,{},*args[2:])):
        _,coverage,events=op.collect(w,anticipation=True,shadow=shadow)
        assert coverage["tracked_mail"]=="ok"
        assert {e["response_type"] for e in events.values() if e["kind"]=="reply"}=={"rejection","screening"}
        assert {e["response_type"] for e in shadow.values() if "response_type" in e}=={
            "receipt","human_acknowledgement","rejection","screening"}
        assert shadow[w.key(account,"receipt")]["interrupt"] is False
        assert shadow[w.key(account,"human")]["interrupt"] is False
        assert shadow[next(iter(rows))]["rank"]==1
        assert recipient not in str(shadow) and "CV" not in str(shadow)
        assert w.continuity.replies(w,anticipation=True)==({},"ok")
        with w.db() as c:
            assert c.execute("SELECT count(*) FROM followup_events").fetchone()[0]==4
            assert c.execute("SELECT status FROM work WHERE id='task'").fetchone()[0]=="completed"
            assert not c.execute("SELECT 1 FROM deliveries").fetchone()
    w.close_db()
    print("PASS Exact attachment, quiet receipts, material decisions, opaque shadow and replay dedup")


with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)), \
     patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    exercise(Path(d))
