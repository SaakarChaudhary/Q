"""Offline, fake-clock integration checks. No broker, external messages or applications."""
from datetime import datetime, timezone
from pathlib import Path
import json
import shutil
import sys
import tempfile
from types import SimpleNamespace as Obj
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load

now=[1800000000]


def exercise(root):
    home=root/".hermes"
    (home/"profiles/q").mkdir(parents=True)
    (home/"profiles/q/config.yaml").touch()
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,home/"jarvis-work")
    def restart():
        plugin=load("fixture",PLUGIN/"__init__.py")
        return plugin,plugin.work
    q,w=restart()
    def make(name,target=100,metric="applications",**kw):
        return w.create("q",dict(source_id=name,title=name,instructions="Fixture only",
                       target=target,metric=metric,**kw),"777","1")["id"]
    def state(t):
        return w.manage("q","777","a",dict(action="get",id=t))
    def candidate(i,**kw):
        return dict(label=f"Firm {i}",source=f"https://firm{i}.example/jobs",detail="Test listing",**kw)
    def receive(mid,body,**kw):
        src=Obj(platform=Obj(value="telegram"),chat_type="dm",chat_id="777",user_id="777",profile="q",is_bot=False)
        event=Obj(source=src,internal=False,message_id=str(now[0]),reply_to_message_id=mid,
                  reply_to_is_own_message=True,reply_to_text="",text=body,**kw)
        return q.incoming(event,Obj(_is_user_authorized_for_source=lambda *a,**k:True))
    def finish(job,items=(),confirmed=()):
        far=datetime.fromtimestamp(job["expires"]+100,timezone.utc).isoformat()
        w.finish(job,dict(state="done",signal="test",summary="All done",evidence="test",
                 items=list(items),plan=dict(step="wait",wake_at=far,notify=False)),
                 proofs=[(candidate(i),f"fixture-{i}") for i in confirmed])
    def advance(task):
        now[0]=w.timestamp(state(task)["due"])
        return w.claim(task)
    def delivered(mid):
        delivery=w.delivery()
        assert delivery and delivery["target"]=="777" and delivery["slot"]<0
        w.record_delivery(delivery,"accepted",mid)
        return delivery["body"]

    # Run the real scheduling, worker, mailbox-proof and delivery code, with only
    # model responses and Composio reads replaced by local fixtures.
    task=make("Across the day")
    with patch.dict(sys.modules,{"work":w}):
        runner=load("runner",PLUGIN/"runner.py")
    start=now[0]
    def mail(client,account,mid,thread):
        number=mid.split("-")[1]
        return [dict(messageId=mid,labelIds=["INBOX"],sender=f"hr@firm{number}.example",
                     messageTimestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat(),
                     subject="Application received",messageText=f"Thanks for applying at Firm {number}.")]
    def fake_worker(cmd,**params):
        assert "--oneshot" in cmd and "details.batch" in params["input"]
        tick=round((now[0]-start)/1800)
        records=[candidate(i,account="example@example.org",message_id=f"fixture-{i}")
                 for i in range(tick*5,tick*5+5)]
        if tick==0:
            records.append(candidate(500,needs="availability"))
        if tick==3:
            assert "Next Monday" in params["input"]
        return Obj(returncode=0,stdout=json.dumps(dict(state="done",summary="Fixture",signal="test",
            evidence="Fixture",items=records,plan=dict(step="continue",notify=False,
              wake_at=datetime.fromtimestamp(now[0]+1800,timezone.utc).isoformat()))))
    with patch.object(w.connected,"mailbox",return_value=(None,"fixture")), \
         patch.object(w.connected,"read",side_effect=mail),patch.object(runner.subprocess,"run",side_effect=fake_worker):
        for tick in range(20):
            assert task in w.due_work()
            if tick==3:
                assert "recorded" in receive("100","Next Monday")["text"]
            runner.run(task)
            assert state(task)["quantity"]["confirmed"]==5*(tick+1)
            if tick==0:
                delivered("100")
            now[0]+=1800
        assert task not in w.due_work() and state(task)["status"]=="completed"
        assert "100 of 100" in w.delivery()["body"] and not w.delivery()
    print("PASS 20 simulated worker passes over ten hours, 100 mailbox fixtures, one question and one final update")

    task=make("Day")
    job=w.claim(task)
    assert 0<job["details"]["batch"]["size"]<100
    blocked=[candidate(1,needs="notice_period"),candidate(2,needs="relocation")]
    finish(job,blocked+[candidate(3)],range(4,21))
    assert state(task)["quantity"]["confirmed"]==17
    assert 0<w.timestamp(state(task)["due"])-now[0]<=3600
    body=delivered("101")
    assert "Firm 1" in body and "Firm 2" in body
    assert w.delivery() is None
    q,w=restart()
    job=advance(task)
    finish(job,blocked+[candidate(1)],range(18,35))
    assert state(task)["quantity"]["confirmed"]==31
    assert w.delivery() is None
    print("PASS 17 to 31 distinct confirmations across restart while two questions stay open")
    assert not receive("101","1. 2 weeks",raw_message=Obj(forward_origin="someone"))
    assert not receive("111","1. 2 weeks")
    assert "No answer" in receive("101","1. 2 weeks\n2. approve")["text"]
    assert task not in w.due_work()
    job=advance(task)
    assert not job["details"]["batch"]["answers"]
    now[0]+=15
    assert "recorded" in receive("101","1. 2 weeks\n2. skip")["text"]
    finish(job,blocked,range(35,44))
    assert task in w.due_work()
    job=w.claim(task)
    assert job["details"]["batch"]["answers"]==[dict(identity="firm1",field="notice_period",answer="2 weeks")]
    assert job["details"]["batch"]["available_slots"]==60
    assert "closed" in receive("101","1. 8 weeks")["text"]
    finish(job,blocked,[1,*range(44,106)])
    report=state(task)
    assert report["quantity"]["confirmed"]==100 and not report["due"] and not w.claim(task)
    assert "closed" in receive("101","1. 1 week")["text"]
    assert "2 weeks" not in w.coord.tools(w,"q","777",dict(action="document",task=task))["body"]
    assert w.delivery()["slot"]>0 and w.delivery() is None
    with w.db() as c:
        assert not c.execute("SELECT 1 FROM approvals").fetchone()
    print("PASS Mid-pass answer resumes one item, skip stays out, cap 100, no outbound authority")
    task=make("Research",2,"research")
    finish(w.claim(task),[candidate(1,needs="location"),candidate(2)])
    assert state(task)["quantity"]["confirmed"]==1
    delivered("102")
    finish(advance(task),[candidate(1),candidate(3)])
    assert state(task)["quantity"]["confirmed"]==2
    assert {i["identity"] for i in state(task)["quantity"]["items"] if i["stage"]=="confirmed"}=={"firm2","firm3"}
    assert "closed" in receive("102","Mumbai")["text"]
    assert w.delivery()["slot"]>0
    print("PASS Replacement finishes research without counting held or late answers")
    task=make("Common question",3)
    finish(w.claim(task),[candidate(5,needs="skills"),candidate(6,needs="skills")])
    assert delivered("143").count("Which tools")==1
    agenda=w.batches.agenda(w,"777")
    assert len(agenda["needs_you"])==2
    assert "recorded" in receive("143","Python and SQL")["text"]
    common=w.claim(task)
    assert len(common["details"]["batch"]["answers"])==2 and not w.batches.agenda(w,"777")["needs_you"]
    w.manage("q","777","a",dict(action="stop",id=task,revision=1))
    print("PASS One shared question, two scoped answers, resolved agenda")
    task=make("Cancel")
    finish(w.claim(task),[candidate(8,needs="work_mode")])
    delivered("104")
    assert receive("104","cancel") is None
    w.manage("q","777","a",dict(action="stop",id=task,revision=1))
    assert "closed" in receive("104","Hybrid")["text"] and not w.claim(task)
    print("PASS Cancellation wins over a late answer")

    # A lost response reserves only one slot. Another preview needs its own approval.
    task=make("Separate",2,allow_proposals=["email"])
    finish(w.claim(task),[candidate(1),candidate(2),candidate(3)])
    def propose(job,i):
        proposal=dict(action="email",employer="Firm "+str(i),account="fixture@example.org",
                      to=f"hr@firm{i}.example",body="Fixture",subject="Fixture")
        return w.operations.stage(w,"q",dict(proposal,task=task),job=job)
    job=advance(task)
    first=propose(job,1)
    finish(job)
    w.planner.deliver_previews(w,lambda _: "105")
    with w.db() as c:
        assert w.operations.confirm(w,c,"q",first["show_exactly"],"105","approve")
    with patch.object(w.operations,"execute",side_effect=TimeoutError) as action:
        w.operations.process(w)
        assert action.call_count==1
    assert state(task)["status"]=="waiting"
    job=advance(task)
    assert job["details"]["batch"]["available_slots"]==1
    assert propose(job,2)["state"]=="pending"
    try:
        propose(job,3)
        raise AssertionError("Third proposal exceeded remaining capacity")
    except ValueError:
        pass
    finish(job)
    w.manage("q","777","a",dict(action="stop",id=task,revision=1))
    assert "verify" in w.delivery()["body"]
    print("PASS Lost approval response reserves one slot without stopping the others")

    task=make("Sites",links=[dict(kind="site",id=f"https://{s}.example/jobs") for s in ("a","b")])
    calls=[]
    def inspect(w,url):
        calls.append(url)
        if "a.example" in url:
            raise w.site.HumanStep("https://a.example","challenge")
        return dict(verified="Fixture B")
    with patch.object(w.site,"inspect",side_effect=inspect):
        for i in range(2):
            job=advance(task)
            result=w.coord.linked_context(w,job)
            assert result[0]["unavailable"] and result[1]["verified"]=="Fixture B"
            finish(job,[candidate(1)])
            assert state(task)["status"]=="waiting"
    assert len(calls)==3
    assert "continue" in w.delivery()["body"] and w.delivery() is None
    with patch.object(w.site,"generation",return_value=10):
        w.batches.reconnect(w)
    assert task in w.due_work()
    print("PASS One portal challenge, two reads of another site, one notice and early wake on reconnect")
    task=make("Deadline",3)
    finish(w.claim(task),[candidate(1,needs="location")],[2])
    delivered("103")
    now[0]=w.timestamp(state(task)["expires"])
    assert "closed" in receive("103","Mumbai")["text"]
    finish(w.claim(task),confirmed=[1,3])
    assert "2 short at the deadline" in state(task)["summary"]
    print("PASS Expired answer cannot restart work or change shortfall")

    task=make("Manual application previews",2,allow_proposals=["web_form"])
    finish(w.claim(task),[candidate(61),candidate(62)])
    pdf=home/"profiles/q/cache/documents/Fixture_Resume.pdf"
    pdf.parent.mkdir(parents=True,exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4"+b"demo"*100)
    def proposal(i):
        host=f"https://firm{i}.example"
        return dict(action="web_form",employer=f"Firm {i}",title="Analyst",url=host+"/apply",post=host+"/apply",
                    expected="Application received — Analyst",verify_url=host+"/apply",
                    fields=json.dumps({"name":"Fixture","email":"fixture@example.org"}),resume="uploaded",pdf_field="resume")
    with patch.object(w.campaign,"current_cv",return_value={"file":str(pdf)}):
        for i in (61,62):
            job=advance(task)
            assert "web_form" in job["details"]["planning"]["routes"]
            for bad in (dict(proposal(i),employer="Firm 10"),dict(proposal(i),pdf_field="unrelated"),
                        dict(proposal(i),employer="Firm 62" if i==61 else "Firm 61")):
                try:w.operations.stage(w,"q",dict(bad,task=task),job=job)
                except ValueError:pass
                else:raise AssertionError("Mismatched candidate or attachment")
            result={"plan":{"step":"propose","proposal":proposal(i)}}
            w.planner.prepare(w,job,result)
            assert result["_prepared"]
            finish(job)
            previews=[]
            w.planner.deliver_previews(w,lambda body:previews.append(body) or str(700+i))
            assert len(previews)==1 and pdf.name in previews[0] and 'Firm '+str(i) in previews[0]
            with w.db() as c:
                assert not w.operations.confirm(w,c,"q",previews[0],"wrong","approve")
                assert w.operations.confirm(w,c,"q",previews[0],str(700+i),"approve")
            def submit(root,spec,*,before_post):
                assert before_post() and spec["pdf_field"]=="resume" and spec["public"] and spec["application"]=="Analyst"
                assert spec["pdf_sha256"]==w.campaign.approved_cv(w)["sha256"]
                return {"verified":True}
            with patch.object(w.site,"run",side_effect=submit) as sent:
                w.operations.process(w)
                w.operations.process(w)
                assert sent.call_count==1
            assert state(task)["quantity"]["confirmed"]==i-60
        assert state(task)["status"]=="completed"
        print("PASS Two owner-approved upload forms bind exact employers and CV, count distinct receipts and never repeat")

        # One-off application batches do not have a recurring job profile.
        batch=make("Independent form recovery",2,allow_proposals=["web_form"])
        finish(w.claim(batch),[candidate(71),candidate(72)])
        limit=state(batch)["expires"]
        def preview(i,mid):
            job=advance(batch)
            with patch.object(w.campaign,"current_cv",return_value={"file":str(pdf)}):
                plan={"plan":{"step":"propose","proposal":proposal(i)}}
                w.planner.prepare(w,job,plan)
                assert plan["_prepared"]
            finish(job)
            shown=[]
            w.planner.deliver_previews(w,lambda body:shown.append(body) or mid)
            assert len(shown)==1
            return shown[0]
        def approve_form(body,mid):
            with w.db() as c:assert w.operations.confirm(w,c,"q",body,mid,"approve")
        original=preview(71,"801")
        approve_form(original,"801")
        with patch.object(w.site,"run",side_effect=w.site.HumanStep("https://firm71.example","challenge")) as challenged:
            w.operations.process(w)
            w.operations.process(w)
            assert challenged.call_count==1
        def stages():
            return {i["label"]:i["stage"] for i in state(batch)["quantity"]["items"]}
        assert stages()=={"Firm 71":"connection","Firm 72":"candidate"},stages()
        assert state(batch)["status"]=="waiting" and state(batch)["expires"]==limit
        with w.db() as c:
            assert not w.goals.committed(c,batch)
            assert not c.execute("SELECT 1 FROM goal_attempts WHERE task=?",(batch,)).fetchone()
            assert not c.execute("SELECT 1 FROM job_writes WHERE task=?",(batch,)).fetchone()
        approve_form(preview(72,"802"),"802")
        with patch.object(w.site,"run",return_value={"verified":True}):
            w.operations.process(w)
        assert stages()=={"Firm 71":"connection","Firm 72":"confirmed"}
        old=q,w
        q,w=restart()
        with patch.object(w.site,"generation",side_effect=lambda root,site:10 if "firm72" in site else 0):
            w.batches.reconnect(w)
            assert stages()["Firm 71"]=="connection"
        with patch.object(w.site,"generation",return_value=12),patch.object(w.site,"read_state",
                side_effect=w.site.HumanStep("https://firm71.example","login")):
            w.batches.reconnect(w)
            assert stages()["Firm 71"]=="connection"
        with patch.object(w.site,"generation",return_value=12),patch.object(w.site,"read_state",return_value=(now[0]+3600,{})):
            w.batches.reconnect(w)
            assert stages()["Firm 71"]=="candidate" and state(batch)["expires"]==limit
            with patch.object(w.site,"run",side_effect=AssertionError):
                w.operations.process(w)
            fresh=preview(71,"803")
            assert fresh!=original and "connected" in fresh.lower()
            with w.db() as c:
                assert not w.operations.confirm(w,c,"q",original,"801","approve")
            approve_form(fresh,"803")
            def authenticated(root,spec,*,before_post):
                assert not spec["public"] and spec["generation"]==12 and before_post()
                return {"verified":True}
            with patch.object(w.site,"run",side_effect=authenticated) as attempt:
                w.operations.process(w)
                w.operations.process(w)
                assert attempt.call_count==1
        assert state(batch)["status"]=="completed" and state(batch)["quantity"]["confirmed"]==2
        print("PASS One-off form challenge survives restart, releases one slot and requires a new preview after exact reconnection")

        q,w=old
        manual=make("Late form receipt",1,allow_proposals=["web_form"])
        finish(w.claim(manual),[candidate(67)])
        job=advance(manual)
        approve={"plan":{"step":"propose","proposal":proposal(67)}}
        w.planner.prepare(w,job,approve)
        finish(job)
        previews=[]
        w.planner.deliver_previews(w,lambda body:previews.append(body) or "770")
        with w.db() as c:
            assert w.operations.confirm(w,c,"q",previews[0],"770","approve")
        with patch.object(w.site,"run",side_effect=w.site.Uncertain()) as website:
            w.operations.process(w)
            w.operations.process(w)
            assert website.call_count==1
        assert state(manual)["quantity"]["confirmed"]==0
        now[0]+=300
        q,w=restart()
        row=state(manual)
        resumed=dict(id=manual,expires=w.timestamp(row["expires"]),details=dict(quantity=row["quantity"]))
        item=candidate(67,account="fixture@example.org",message_id="delayed-receipt")
        msg=dict(messageId=item["message_id"],labelIds=["INBOX"],sender="hr@firm67.example",
                 messageTimestamp=datetime.fromtimestamp(now[0],timezone.utc).isoformat(),
                 subject="Application received",messageText="Thanks for applying to Firm 67 for Analyst.")
        with patch.object(w.connected,"mailbox",return_value=(None,"fixture")),patch.object(w.connected,"read") as read:
            read.return_value=[msg]
            for wrong in (dict(item,account="different@example.org"),dict(item,source=item["source"]+"/different"),
                          dict(item,label="Firm 68")):
                assert not w.goals.proof(w,resumed,dict(items=[wrong])),wrong
            read.assert_not_called()
            for wrong in (dict(msg,messageText="Thanks for applying to Firm 67 for Designer."),
                          dict(msg,messageText="Thanks for applying to Firm 67 for Senior Analyst."),
                          dict(msg,messageText="Thanks for applying to Firm 67 for Analyst II."),
                          dict(msg,messageText="Thanks for applying to Firm 67 for Analyst. We won’t be moving forward."),
                          dict(msg,messageText="Thanks for applying to Firm 67 for Analyst. Submission was not successful."),
                          dict(msg,sender="hr@firm67.example.invalid"),dict(msg,labelIds=["SENT"])):
                read.return_value=[wrong]
                assert not w.goals.proof(w,resumed,dict(items=[item])),wrong
            read.return_value=[msg]
            proofs=w.goals.proof(w,resumed,dict(items=[item]))
            assert len(proofs)==1
            with w.db() as c:
                active=c.execute("SELECT * FROM work WHERE id=?",(manual,)).fetchone()
                w.goals.progress(c,w,active,{},proofs,now[0])
                status=c.execute("""SELECT a.state,a.receipt,t.state,s.due FROM approvals a JOIN goal_attempts t
                    ON a.id=t.approval JOIN site_checks s ON s.approval=a.id WHERE a.task=?""",(manual,)).fetchone()
                assert tuple(status)==("verified","gmail:delayed-receipt","confirmed",None),tuple(status)
            assert state(manual)["status"]=="completed" and state(manual)["quantity"]["confirmed"]==1
            assert not w.goals.proof(w,resumed,dict(items=[item]))
        with patch.object(w.site,"run",side_effect=AssertionError):
            w.resume.reconcile(w)
            w.operations.process(w)
        print("PASS A delayed receipt after restart must match the approved form, employer, role and mailbox and settles once")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)), \
            patch("time.time",side_effect=lambda:now[0]),patch("socket.socket.connect",side_effect=AssertionError), \
            patch("subprocess.Popen",side_effect=AssertionError):
        exercise(Path(tmp))
