"""Offline production defaults, durable response alerts and attention ordering."""
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import shutil
import tempfile

from jarvis_work_audit import PLUGIN, load


def exercise(root):
    home=root/".hermes"
    shutil.copytree(PLUGIN,home/"jarvis-work")
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    w=load("live_rank_fixture",home/"jarvis-work/work.py")
    op=w.component("opportunities")
    now=datetime(2027,2,1,23,30,tzinfo=op.IST)
    stamp=int(now.timestamp())
    def at(minutes):
        return (now+timedelta(minutes=minutes)).isoformat()
    tasks=[dict(id="a",title="Review",due=at(25),duration_minutes=5),
           dict(id="b",title="Submit",due=at(90),duration_minutes=85)]
    event=dict(summary="Demo",start=dict(dateTime=at(120)),prep_minutes=10)
    sources=(now,{},[[event]],tasks,[],{})
    w.continuity.save_agenda(w,now,{"tasks":"ok"},[],tasks)
    rows=op.detect(w,now,*sources[2:])
    assert set(list(rows.values())[-1]["unknown"])=={"travel","meeting_duration"}
    op.store(w,now,{},rows)
    account="owner@example.invalid"
    sender="jobs@firm.example"
    subject="Application for designer"
    with w.db() as c:
        c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,chat,changed)
                     VALUES('t','q','fixture','q','action','Apply','Designer','777',?)""",(stamp-90,))
        c.execute("INSERT INTO followups VALUES('a','t',1,?,?,?,?,?,'application',NULL)",
                  (account,sender,subject,stamp-90,stamp+86400))
    def message(mid,text):
        return dict(messageId=mid,messageTimestamp=at(-1),sender=sender,to=account,
                    subject="Re: "+subject,labelIds=["INBOX"],preview={"body":text},messageText=text)
    receipt=message("receipt","We received your application.")
    request=message("request","Could you share your portfolio?")
    screen=message("screen","Please take our assessment.")
    assert w.campaign.response_kind({"preview":"Application received. No action required."})=="acknowledgement"
    mail=Mock()
    mail.run.return_value=dict(messages=[receipt,message("human","Thanks for sharing."),
        request,screen,screen,message("reject","Application declined."),
        dict(request,messageId="wrong-to",to="someone@example.invalid"),
        dict(request,messageId="wrong",sender="other@firm.example")])
    with patch.object(w.connected,"mailbox",return_value=(mail,"fixture")), \
         patch.object(w.connected,"read",return_value=[receipt]), \
         patch.object(op,"agenda_sources",return_value=sources):
        _,_,first=op.collect(w)
        assert len(first)==6
        mail.run.side_effect=TimeoutError()
        _,status,recovered=op.collect(w)
        assert first==recovered and status["tracked_mail"]=="partial"
        assert "portfolio" not in str(first) and sender not in str(first)
        seen=[]
        def prioritize(c,result,current):
            assert c.in_transaction and current==stamp
            seen.append([x["_ref"] for x in result])
        with patch.object(w,"initiative",SimpleNamespace(prioritize=prioritize),create=True):
            batch=op.store(w,now,status,recovered)["untrusted_candidates"]
            assert [x["id"] for x in batch]==[ref[:16] for ref in seen[0]]
            assert all("_ref" not in x for x in batch)
            assert batch[0]["latest_safe_start"]==stamp+300 and not batch[0]["first_seen"]
            replies=[x for x in batch if x["kind"]=="reply"]
            assert [x["response_type"] for x in replies]==["screening","request","rejection"]
            assert "deadline" in replies[0]["summary"] and "sharing" in replies[1]["summary"]
            op.store(w,now-timedelta(minutes=1),{},rows)
            assert len(seen)==1
        assert not any(x["kind"]=="reply" for x in op.collect(w)[2].values())
        with w.db() as c:
            assert c.execute("SELECT count(*) FROM followup_events").fetchone()[0]==5
            assert not c.execute("SELECT 1 FROM deliveries").fetchone()
    w.close_db()
    print("PASS Live cross-midnight ranking, transactional attention, quiet receipts and durable actionable replies")


with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)), \
     patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    with patch("time.time",return_value=datetime.fromisoformat("2027-02-01T23:30:00+05:30").timestamp()):
        exercise(Path(tmp))
