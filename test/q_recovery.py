"""No live accounts. Exercise recovery, deliverable checks and approved file sending."""
from pathlib import Path
from unittest.mock import patch,Mock
from jarvis_work_audit import PLUGIN,load
import tempfile,shutil,sys,time,json,hashlib
from types import SimpleNamespace

def exercise(tmp):
    root=tmp/".hermes"
    shutil.copytree(PLUGIN,root/"jarvis-work")
    q=root/"profiles/q"
    folder=q/"cache/documents"
    folder.mkdir(parents=True)
    (q/"config.yaml").touch()
    (root/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    mod=load("plugin",PLUGIN/"__init__.py")
    mod.identity=lambda:("q","777","1")
    w=mod.work
    client=Mock(accounts=["live_1","live_2"])
    client.address.side_effect={"live_1":"one@example.org","live_2":"two@example.org"}.__getitem__
    client.select.side_effect={"one@example.org":"live_1","two@example.org":"live_2"}.__getitem__
    with patch.object(w.connected,"google",return_value=client):
        for item in w.connected.google_accounts()["accounts"]:
            assert w.connected.mailbox(item["account"])==w.connected.mailbox(item["address"])
            assert w.connected.preview_address(item["account"])==item["address"]
        try:w.connected.mailbox("not_connected")
        except ValueError:pass
        else:raise AssertionError("Invalid connection accepted")
    print("PASS Both account selectors reach the same verified mailbox. Unknown connections fail closed")
    def hint(tool,output):
        return mod.recovery_hint(tool_name=tool,args={},result=json.dumps(output))
    assert hint("mail_search",{"ok":True}) is None
    partial=json.loads(hint("mail_search",{"partial":True,"items":[1]}))
    assert partial["items"]==[1] and "smaller pages" in partial["q_recovery"]
    assert "Never retry" in hint("send_email",{"error":"timeout"})
    assert "Never repeat the batch" in hint("tool_call",{"error":"partial"})
    def feedback(action,data):
        return json.loads(mod.recovery_hint(tool_name="jarvis_work",args={"action":action},result=json.dumps(data)))["q_recovery"]
    assert "Do not retry" in feedback("public_page",{"unavailable":True,"gate":"challenge"})
    assert "Do not retry" in feedback("job_access",{"account_screen":"challenge","read_only":True})
    assert "another supported read" in feedback("site_read",{"unavailable":True})
    assert "background" in feedback("start_goal",{"id":"one","dispatch":"queued","found":True})
    assert "background" in feedback("create",{"id":"one","duplicate":True,"dispatch":"running","found":True})
    assert "background" not in feedback("create",{"error":"missing owner"})
    print("PASS The chat hands queued goals to the worker and distinguishes verification from a temporary read failure")
    with patch.object(mod,"identity",side_effect=ValueError):
        assert hint("mail_search",{"partial":True}) is None
    print("PASS Direct chat preserves partial reads and distinguishes uncertain writes and mixed batches")
    with patch.dict(sys.modules,{"work":w}):
        runner=load("fixture",PLUGIN/"runner.py")
    def create(title,**params):
        return w.create('q',dict(title=title,source_id=title,instructions=title,**params),'777','1')['id']
    def state(task):
        return w.manage("q","777","1",dict(action="get",id=task))
    def blocked(reason):
        return dict(state="blocked",summary="Need more information",evidence="Partial information",signal="missing",
                    plan=dict(step="ask",blocker=reason,strategy="Original route"))
    def now_due(task):
        with w.db() as c:c.execute("update work set due=? where id=?",(int(time.time())-1,task))
    t=create("Check application receipts",target=10,metric="applications")
    job=w.claim(t)
    account="owner@example.org"
    with w.db() as c:
        for n in range(10):
            firm=f"Firm{n}"
            source=f"https://shared.example/{n}"
            payload=json.dumps(dict(action="web_form",account=account,title="Analyst"))
            c.execute("INSERT INTO approvals(id,task,revision,payload,state) VALUES(?,?,1,?,'uncertain')",
                      (firm,t,payload))
            w.goals.insert(c,t,dict(label=firm,source=source),"uncertain",None,1)
            c.execute("INSERT INTO goal_attempts VALUES(?,?,?,'uncertain',1)",(t,firm.lower(),firm))
    mail=Mock()
    messages=[dict(messageId=str(i),sender="jobs@shared.example") for i in range(1,17)]
    mail.multi.return_value=dict(results=[dict(response=dict(successful=True,data=dict(messages=messages)))])
    def read_receipt(w,mail,acct,address,mid):
        if mid=="1":raise TimeoutError()
        if mid=="2":return None
        role="Analyst" if mid=="16" else "Senior Analyst"
        return "jobs@shared.example","",job["details"]["quantity"]["started"],f"Firm9 for {role}"
    with patch.object(w.connected,"mailbox",return_value=(mail,"fixture")),patch.object(
            w.campaign,"read_receipt",side_effect=read_receipt) as read:
        items=w.goals.find_confirmations(w,job)
        assert len(items)==160
        assert not w.goals.proof(w,job,dict(items=items[:150]))
        assert read.call_count==15,read.call_count
        read.reset_mock()
        proofs=w.goals.proof(w,job,dict(items=items))
        assert read.call_count==16 and [(i["label"],r) for i,r in proofs]==[("Firm9","gmail:16")]
    print("PASS 150 shared-domain matches use 15 reads. A fresh pass verifies message 16 for the correct employer and role")

    t=create("Compare two supplier quotes")
    with patch.object(runner,"examine",return_value=blocked("missing_source")):runner.run(t)
    assert state(t)["status"]=="waiting" and not w.delivery()
    now_due(t)
    def fallback(row):
        assert row["details"]["planning"]["recovery"]
        return dict(state="done",summary="Supplier B costs less.",evidence="Dated quotes for A and B",signal="compared")
    with patch.object(runner,"examine",side_effect=fallback),patch.object(runner,"review",return_value={'pass':True,'checks':['Both quotes checked']}):
        runner.run(t)
    assert state(t)["status"]=="completed" and w.delivery()["body"]=="Supplier B costs less."
    print("PASS A research setback takes a different route and verifies the result before delivery")
    t=create("Prepare a travel itinerary")
    with patch.object(runner,"examine",return_value=blocked("missing_source")):
        runner.run(t)
        now_due(t)
        runner.run(t)
        assert state(t)["status"]=="blocked" and w.delivery() and not w.delivery()
    t=create("Confirm the budget")
    with patch.object(runner,"examine",return_value=dict(blocked("owner_decision"),summary="Which budget ceiling?")):runner.run(t)
    sent=w.delivery()
    assert state(t)["status"]=="blocked" and sent
    w.record_delivery(sent,"accepted","817")
    with w.db() as c:
        assert not w.execution.resume_answer(w,c,"777","816","Under 300")
        assert not w.execution.resume_answer(w,c,"778","817","Under 300")
        assert not w.execution.resume_answer(w,c,"777","817","approve")
        assert w.execution.resume_answer(w,c,"777","817","Under 300")
        assert not w.execution.resume_answer(w,c,"777","817","Under 300")
    assert state(t)["status"]=="waiting" and 'Under 300' in state(t)["context"]["latest_event"]
    assert state(t)["planning"]["allowed_previews"]==[]
    print("PASS Only an authenticated reply to the delivered question resumes the correct task without adding authority")
    print("PASS Recovery is bounded and a real owner decision surfaces immediately")
    t=create("Use the available quotes")
    job=w.claim(t)
    w.finish(job,dict(state="watch",summary="Preparing",signal="ready",evidence="Both offers",
                      plan=dict(step="continue",wake_at="2099-01-01T00:00:00Z")))
    assert w.timestamp(state(t)["due"])<=time.time()+11 and not w.delivery()
    print("PASS Available next steps resume on the next worker tick without an idle progress message")
    row=dict(title="Prepare meeting",details=dict(links=[dict(kind="gmail",id="abc",account="fixture"),
                      dict(kind="calendar",id="def",account="fixture")]))
    with patch.object(w.connected,"thread",side_effect=TimeoutError),patch.object(w.connected,"google_calendar",return_value={"id":"def","summary":"At 4"}):
        records=w.coord.linked_context(w,row)
    assert records[0]["unavailable"] and records[1]["summary"]=="At 4"
    print("PASS A failed inbox read preserves calendar evidence")
    methods=["web_form","email"]
    t=create("Request a supplier quote",routes=methods,allow_proposals=methods)
    attempt=blocked("route_failed")
    attempt["plan"]["failed_route"]="web_form"
    with patch.object(runner,"examine",return_value=attempt):runner.run(t)
    now_due(t)
    job=w.claim(t)
    assert list(job["details"]["planning"]["routes"])==["email"]
    proposal=dict(action="email",account="owner@example.org",to="vendor@example.org",subject="Quote",body="Please quote.")
    result=dict(state="watch",plan=dict(step="propose",proposal=proposal),summary="Waiting",signal="quote",evidence="Official directory")
    assert w.execution.alternative(job,result)
    w.planner.prepare(w,job,result)
    assert result["_prepared"]
    w.finish(job,result)
    with w.db() as c:
        assert c.execute("select count(*) from approvals where task=?",(t,)).fetchone()[0]==1
        c.execute("update approvals set state='uncertain' where task=?",(t,))
    now_due(t)
    again=w.claim(t)
    assert not again["details"]["planning"]["routes"]
    assert w.outcomes.progress([methods],[dict(kind="email",state="verified",receipt="copy")])==1
    assert w.outcomes.progress([methods],[dict(kind="email",state="uncertain",receipt="copy")])==0
    assert w.outcomes.progress([methods],[dict(kind="send",state="verified",receipt="copy")])==0
    try:
        w.manage("q","777","a",dict(action="edit",id=t,revision=again["revision"],routes=methods,allow_proposals=methods))
    except ValueError:pass
    else:raise AssertionError("uncertain action must prevent replanning")
    print("PASS An unavailable form becomes one email preview. Uncertain dispatch freezes all alternative paths")
    t=create("Arrange a site visit",steps=["web_form"],allow_proposals=["web_form"])
    w.manage("q","777","a",dict(action="edit",id=t,revision=1,routes=methods,allow_proposals=methods))
    assert state(t)["outcome"]["next_action"]==methods
    try:create("Invalid route",routes=methods,allow_proposals=["web_form"])
    except ValueError:pass
    else:raise AssertionError("An unsupported route must be rejected")
    print("PASS A goal can change routes before any side effect while respecting allowed methods")
    f=folder/"Fixture_Resume.pdf"
    data=b"%PDF-1.4\n"+b"Test data "*9+b"%%EOF"
    f.write_bytes(data)
    args=dict(action="email",account="me@example.org",to="jobs@example.org",subject="Analyst",body="Attached.",resume="uploaded")
    with patch.object(w.campaign,"current_cv",return_value={"file":str(f)}):
        result=w.operations.stage(w,"q",args)
        assert f.name in result['show_exactly'] and str(folder) not in result["show_exactly"]
        with w.db() as c:
            r=c.execute('select * from approvals where id=?',(result["id"],)).fetchone()
            assert r['state']=='pending'
            assert w.operations.confirm(w,c,'q',result['show_exactly'],'12','approve')
        m=Mock()
        m.multi.return_value={"results":[{"response":{"successful":True,"data":{"messageId":"id"}}}]}
        metadata=dict(messageId="id",to=args["to"],subject=args["subject"],labelIds=["SENT"],messageText="Attached.",
                      payload={"parts":[{"filename":f.name,"mimeType":"application/pdf","body":{"attachmentId":"x","size":len(data)}}]})
        with patch.object(w.connected,'mailbox',return_value=(m,'acct')),patch.object(w.connected,'upload_pdf',return_value=dict(name=f.name,s3key='stored')) as put,patch.object(w.connected,'read',return_value=w.connected.compact(metadata)) as read:
            w.operations.process(w)
            w.operations.process(w)
            assert m.multi.call_count==put.call_count==1
            assert m.multi.call_args.args[1][0][1]['attachment']['name']==f.name
            with w.db() as c:assert c.execute("select state from approvals where id=?",(r["id"],)).fetchone()[0]=="verified"
            read.return_value=[dict(metadata,attachments=[])]
            try:w.operations.execute(w,r)
            except ValueError:pass
            else:raise AssertionError('Missing attachment verified')
            f.write_bytes(data+b'changed')
            assert w.operations.execute(w,r)[0]=='held' and put.call_count==2
        assert 'error' in json.loads(mod.handle(dict(args,resume='/etc/passwd')))
    t=create("Send a project update",steps=["email"],allow_proposals=["email"])
    job=w.claim(t)
    proposal=dict(action="email",account="owner@example.org",to="team@example.org",subject="Report",body="Ready.")
    answer=dict(state="watch",plan=dict(step="propose",proposal=proposal),summary="Waiting",signal="mail",evidence="Owner supplied recipient")
    w.planner.prepare(w,job,answer)
    w.finish(job,answer)
    previews=[]
    w.planner.deliver_previews(w,lambda text:previews.append(text) or "465")
    assert len(previews)==1 and "15 minutes" not in previews[0]
    original=state(t)["revision"]
    for update in ({"steps":["email"],"allow_proposals":["email"]},{"routes":["email","web_form"],"allow_proposals":["email","web_form"]}):
        try:w.manage("q","777","a",dict(action="edit",id=t,revision=original,**update))
        except ValueError:pass
        else:raise AssertionError("A pending draft was silently revised")
    assert state(t)["revision"]==original
    assert w.coord.tools(w,"q","777",dict(action="remember",name="style",value="Keep it short"))["saved"]
    with w.db() as c:
        w.conversation.observe(c,"777","468","465","Which one?")
        assert w.conversation.standalone(w,c,"777","470","send it").startswith("Your draft")
    fresh=load("reloaded",PLUGIN/"__init__.py")
    fresh.identity=lambda:("q","777","469")
    def context(msg):
        return fresh.before_turn(platform="telegram",user_message=msg,session_id="new",turn_id="t")["context"]
    text=context("send it")
    assert t in text and '"action_state": "pending"' in text and '"focus": "'+t+'"' in text
    assert 'Keep it short' in text and 'team@example.org' not in text and t not in context("Wassup")
    w.coord.tools(w,"q","777",dict(action="forget",name="style"))
    assert "Keep it short" not in context("what about that?")
    with w.db() as c:
        c.execute("SAVEPOINT simulate")
        assert w.conversation.standalone(w,c,"777","466","send it")=="I’m sending it now."
        assert not w.conversation.standalone(w,c,"777","466","send it")
        c.execute("ROLLBACK TO simulate")
        w.conversation.observe(c,"777","469","","Check another topic")
    assert '"focus": null' in context("What about that?")
    print("PASS Reopened chat recalls current preview and preferences. Forget, new topic, stale edits and nonadjacent sends stay scoped")
    src=SimpleNamespace(platform=SimpleNamespace(value="telegram"),profile="q",chat_type="dm",chat_id="777",user_id="777",is_bot=False)
    def respond(mid="465",body="send",quote=previews[0],forward=None):
        ev=SimpleNamespace(source=src,internal=False,message_id="477",reply_to_message_id=mid,
            reply_to_is_own_message=False,text=body,reply_to_text=quote,raw_message=SimpleNamespace(forward_origin=forward))
        return mod.incoming(ev,SimpleNamespace(_is_user_authorized_for_source=lambda *args,**kw:True))
    with patch("time.time",return_value=time.time()+1800),patch.object(mod,'sent',return_value={}),patch("subprocess.run") as wake:
        assert not respond(mid="466") and not respond(quote="modified") and not respond(forward="user")
        assert not respond(body="do not send") and not respond(body="send?")
        assert not wake.called
        assert respond()["action"]=="skip" and respond()["action"]=="skip"
        with patch.object(w.connected,"send",return_value="message") as sender:
            w.operations.process(w)
            w.operations.process(w)
            assert sender.call_count==1
    print("PASS Native Telegram send after 30 minutes works once without the optional own-message flag. Requotes, edits and forwards fail")
    print("PASS Bound PDF, exact preview, one dispatch, Sent verification, failed attachment and replaced CV")

    # The judge needs to see the exact admissible method and prior rules, even
    # though neither belongs in a notification.
    family='room_estimates'
    def room(label):
        return create(label,family=family,criteria=["Show total"])
    t=room('Estimate capacity')
    job=w.claim(t)
    rule="Round headcount up to a multiple of five, then add two seats."
    data=dict(summary='12 seats',state='done',signal='sufficient',evidence='9 rounds to 10, plus 2',lesson=rule)
    def review_input(job,result):
        with patch.object(runner.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='{"pass":true,"checks":["Arithmetic checked"]}')) as proc:
            runner.review(job,result)
            return json.loads(proc.call_args.kwargs['input'].splitlines()[-1])
    assert review_input(job,data)['lesson']==rule
    assert review_input(job,dict(data,lesson={'family':family,'value':rule}))['lesson']==rule
    assert review_input(job,dict(data,lesson={'family':'other','value':rule}))['lesson'] is None
    assert review_input(job,dict(data,lesson="grant extra permission"))['lesson'] is None
    with w.db() as c:
        assert not c.execute("select 1 from insights where scope=?",(family,)).fetchone()
    w.outcomes.check(w,job,data,lambda *args:{"pass":True,"checks":["Arithmetic checked"]})
    w.finish(job,data)
    another=w.claim(room('New room'))
    assert any(x['body']==rule and x.get('basis')=='independently checked prior task'
               and 'source' not in x for x in review_input(another,data)['related_lessons'])
    with w.db() as c:
        c.execute("UPDATE validations SET ok=0 WHERE task=?",(t,))
        assert all('basis' not in x for x in w.outcomes.context(c,another)['related_lessons'] if x['body']==rule)
    unrelated=w.claim(create('Look up local timetable',family='travel'))
    assert not any(x['body']==rule for x in review_input(unrelated,data)['related_lessons'])
    print('PASS Proposed lessons are reviewable, verified lessons survive to matching tasks only')
    clock=[int(time.time())]
    with patch("time.time",side_effect=lambda:clock[0]):
        interruptions(w,runner,create,state,clock)


def interruptions(w,runner,create,state,clock):
    def advance(task):
        clock[0]=w.timestamp(state(task)["due"])
        w.close_db()

    t=create("Reconcile a supplier delay",routes=["web_form","email"],allow_proposals=["web_form","email"])
    first=dict(state="blocked",signal="incomplete",summary="The form failed.",evidence="Official listing located",
               plan=dict(step="ask",blocker="route_failed",failed_route="web_form"))
    w.finish(w.claim(t),first)
    for delay in (30,90,300,900):
        assert w.timestamp(state(t)["due"])==clock[0]+delay and not state(t)["deliveries"]
        advance(t)
        with patch.object(runner,"examine",side_effect=TimeoutError) as worker:
            runner.run(t)
        job=worker.call_args.args[0]
        recovery=job["details"]["planning"]["recovery"]
        assert recovery["remaining_previews"]==["email"] and "web" in recovery["unused_reads"]
        assert "official email address" in recovery["next_route"]
        assert "Official listing located" in job["evidence"]
    assert state(t)["status"]=="blocked" and len(state(t)["deliveries"])==1 and not w.claim(t)
    print("PASS Restarts preserve evidence and failed routes. Mixed outages exhaust one bounded retry budget")

    t=create("Recheck a stalled comparison")
    for delay in (10,10,30,90,300,900,None):
        w.finish(w.claim(t),dict(state="watch",signal="same",summary="Working",evidence="One quote",
                                 plan=dict(step="continue",notify=False)))
        if delay:
            assert w.timestamp(state(t)["due"])==clock[0]+delay and not state(t)["deliveries"]
            advance(t)
    assert state(t)["status"]=="blocked" and len(state(t)["deliveries"])==1
    print("PASS Unchanged continuations cannot spin until the deadline")

    methods=["email","web_form"]
    t=create("Inspect an uncertain confirmation",routes=methods,allow_proposals=methods)
    w.finish(w.claim(t),dict(state="blocked",temporary=True,signal="uncertain",summary="I cannot verify dispatch.",
                             evidence="Missing receipt",plan=dict(step="wait",blocker="uncertain_write")))
    assert state(t)["status"]=="blocked" and not state(t)["due"]
    pending=dict(actions=[dict(kind="email",state="accepted",receipt="submission")],next_action=methods)
    assert not w.execution.next_routes(pending,methods)
    print("PASS An uncertain write overrides a retry request. Email acceptance alone never enables another route")

    t=create("Send one pricing inquiry",routes=methods,allow_proposals=methods)
    def draft():
        action=dict(action="email",account="owner@example.org",to="sales@example.org",subject="Pricing",body="Quote please.")
        return dict(state="watch",signal="ready",summary="Ready",evidence="Directory",
                    plan=dict(step="propose",proposal=action))
    old=w.claim(t)
    w.planner.prepare(w,old,draft())
    # Worker disappeared after staging, before the parent could checkpoint.
    clock[0]+=841
    w.close_db()
    assert t in w.due_work()
    with patch.object(runner,"examine") as examine,patch.object(w.operations,"stage") as stage:
        runner.run(t)
        assert not examine.called and not stage.called
    w.finish(old,runner.failure("late",False))
    submit=Mock(return_value="891")
    w.planner.deliver_previews(w,submit)
    w.planner.deliver_previews(w,submit)
    assert submit.call_count==1 and state(t)["status"]=="waiting"
    with w.db() as c:
        assert c.execute("SELECT count(*) FROM approvals WHERE task=?",(t,)).fetchone()[0]==1
        c.execute("UPDATE approvals SET state='uncertain' WHERE task=?",(t,))
    other=create("Send the same pricing inquiry elsewhere",routes=methods,allow_proposals=methods)
    with patch.object(runner,"examine",return_value=draft()):
        runner.run(other)
    assert state(other)["status"]=="blocked" and not state(other)["outcome"]["actions"]
    print("PASS Lost worker resumes one queued preview. Cross-task uncertainty never triggers an alternate write")

    t=create("Review shipping costs",steps=["email"],allow_proposals=["email"])
    proposal=draft()
    proposal["plan"]["proposal"]["subject"]="Shipping"
    job=w.claim(t)
    w.planner.prepare(w,job,proposal)
    w.finish(job,proposal)
    def late_receipt(preview):
        clock[0]+=181
        w.planner.deliver_previews(w,submit)
        return "892"
    w.planner.deliver_previews(w,late_receipt)
    with w.db() as c:
        row=c.execute("""SELECT a.state,d.state delivery,a.preview FROM approvals a
                         JOIN proposal_delivery d ON d.approval=a.id WHERE a.task=?""",(t,)).fetchone()
        assert row["state"]=="cancelled" and row["delivery"]=="unknown" and submit.call_count==1
        assert not w.operations.confirm(w,c,"q",row["preview"],"892","approve")
    print("PASS Interrupted preview stays closed even if a late transport receipt arrives")

    records=[dict(label="Company "+str(i),source=f"https://firm{i}.example/jobs",detail="Available") for i in range(3)]
    t=create("Inspect three companies",target=3,parallel=True)
    w.finish(w.claim(t),dict(state="watch",signal="list",summary="Candidates",evidence="Listing",items=records))
    advance(t)
    review=w.shortlist.review
    def partial(w,row,items,invoke):
        if items[0]["identity"]=="company1":
            raise RuntimeError("review thread stopped before checkpoint")
        review(w,row,items,invoke)
    def checked(prompt):
        return dict(reviews=[dict(identity=i["identity"],state="eligible",detail="Confirmed")
                             for i in json.loads(prompt.splitlines()[-1])["assigned"]])
    with patch.object(w.shortlist,"review",side_effect=partial),patch.object(runner,"public_review",side_effect=checked):
        runner.run(t)
    assert state(t)["quantity"]["queue"]=={"waiting":1,"done":2}
    with w.db() as c:
        item=c.execute("SELECT * FROM shortlist WHERE task=? AND stage='waiting'",(t,)).fetchone()
        assert item["attempts"]==1 and item["due"]==clock[0]+120 and item["claim"] is None
    advance(t)
    job=w.claim(t)
    assert job["details"]["batch"]["size"]==1 and "reviews" not in job["details"]
    w.finish(job,dict(state="watch",signal="replacement",summary="Another",evidence="Directory",
                      items=[dict(label="Other",source="https://other.example/jobs",detail="Active")]))
    advance(t)
    with patch.object(runner,"public_review",side_effect=checked) as worker:
        runner.run(t)
        assert worker.call_count==1 and '"identity": "other"' in worker.call_args.args[0]
    assert state(t)["status"]=="completed" and state(t)["quantity"]["confirmed"]==3
    print("PASS Interrupted reviewer releases only its own items. Completed siblings survive and a replacement fills the gap")

    args=dict(title="Only the chosen firm",instructions="Check this role",source_id="fixed",parallel=True,
              target=1,metric="applications")
    t=w.create("q",args,"777","1",selection=("42",records[:1],None))["id"]
    with patch.object(runner,"public_review",return_value={"reviews":[]}) as worker:
        for delay in (120,240,480,960):
            runner.run(t)
            assert w.timestamp(state(t)["due"])>=clock[0]+delay
            advance(t)
        runner.run(t)
        advance(t)
        runner.run(t)
        assert worker.call_count==5 and state(t)["quantity"]["queue"]=={"unavailable":1}
        assert not state(t)["quantity"]["confirmed"] and not state(t)["outcome"]["actions"]
    print("PASS Fixed shortlist respects review backoff, never substitutes an item or treats an outage as rejection")

    a=create("Concurrent fixture one")
    b=create("Concurrent fixture two")
    claim=w.claim
    def broken_claim(key):
        if key=="bad":raise RuntimeError("failed claim")
        return claim(key)
    with patch.object(w,"claim",side_effect=broken_claim),patch.object(sys,"stderr",new=Mock()), \
            patch.object(runner,"pump",side_effect=[RuntimeError(),None,None]) as pump, \
            patch.object(runner,"examine",side_effect=lambda row:dict(state="done",summary="Checked",signal="yes",evidence="Verified")), \
            patch.object(runner,"review",return_value={"pass":True,"checks":["Verified"]}):
        runner.run_due(["bad",a,b],3)
        assert pump.call_count==3
    assert all(state(key)["status"]=="completed" and len(state(key)["deliveries"])==1 for key in (a,b))
    print("PASS A failed claim does not interrupt independent tasks or outbox draining")

    # A slow provider must leave unclaimed work queued for a later tick.
    clock=[0.]
    def preview(*args,deadline):
        assert deadline==6
        clock[0]+=19
    def slow_delivery(d):
        clock[0]+=39
        return 'accepted','proof'
    with patch.object(runner.time,'monotonic',side_effect=lambda:clock[0]), \
         patch.object(w.planner,'deliver_previews',side_effect=preview), \
         patch.object(w,'delivery',return_value={'seq':1}) as fetch, \
         patch.object(runner,'deliver',side_effect=slow_delivery), \
         patch.object(w,'record_delivery') as receipt:
        runner.pump()
        assert fetch.call_count==receipt.call_count==1 and clock[0]==58
    print("PASS Slow previews and deliveries yield before reserving another item")

    t=create("Check revision fencing")
    def revise(row,slots):
        w.manage("q","777","1",dict(action="edit",id=t,revision=row["revision"],instructions="New objective"))
        raise RuntimeError("old worker stopped")
    with patch.object(runner,"run_claim",side_effect=revise),patch.object(sys,"stderr",new=Mock()):
        runner.run(t)
    assert state(t)["revision"]==2 and state(t)["status"]=="waiting" and not state(t)["planning"]["history"]
    assert w.claim(t)["goal"]=="New objective"
    print("PASS An interrupted pass cannot reschedule or notify against a replacement revision")

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)),patch('socket.socket.connect',side_effect=AssertionError),patch('subprocess.Popen',side_effect=AssertionError):
    exercise(Path(tmp))
