"""No network. Cross-route and recovery checks use temporary owner stores."""
from datetime import datetime,timezone
import json,shutil,sqlite3,tempfile,time
from unittest.mock import Mock,patch
from pathlib import Path
from jarvis_work_audit import PLUGIN,load


def exercise(root):
    h=root/".hermes"
    q=h/"profiles/q"
    q.mkdir(parents=True)
    (q/"config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,h/"jarvis-work")
    plugin=load("fixture",PLUGIN/"__init__.py")
    plugin.identity=lambda:("q","777","91")
    w=plugin.work
    now=int(time.time())
    def call(action,**k):
        return json.loads(plugin.handle(dict(action=action,**k)))
    def goal(title,**kw):
        return call("start_goal",title=title,source_id=title,instructions=title,**kw)["id"]
    with w.db() as c:
        c.execute("DROP TABLE job_writes")
        c.execute("DELETE FROM continuity_version")
        c.execute("CREATE TABLE job_writes(id TEXT PRIMARY KEY,task TEXT,employer TEXT UNIQUE,source TEXT UNIQUE,stamp INTEGER,kind TEXT)")
        c.execute("INSERT INTO job_writes VALUES('one','t','fixture','https://fixture.example/jobs/1',?,'external_confirmed')",(now-86400,))
    with w.db() as c:
        assert w.continuity.seen(c,"https://www.fixture.example/jobs/1/?utm_medium=email")
        assert not w.continuity.seen(c,"https://fixture.example/jobs/2")
        c.execute("INSERT INTO job_writes VALUES('two','t','fixture','https://fixture.example/jobs/2',?,'email')",(now,))
        assert c.execute("SELECT count(*) FROM job_writes").fetchone()[0]==2
    print("PASS Migration preserves earlier receipts and allows distinct requisitions from the same firm")
    common=dict(account="owner@example.org",to="hiring@fixture.example",body="Hello",subject="Application for A")
    dup=call("email",**common,source="https://fixture.example/jobs/1?utm_source=social")
    assert dup["duplicate"] and "show_exactly" not in dup
    target=goal("Research freight suppliers",target=3,metric="research",unit="vendors")
    assert call("goal_status",id=target)["remaining"]==3
    job=w.claim(target)
    assert job["details"]["goal_state"]["objective"]=="Research freight suppliers"
    w.finish(job,dict(state="watch",signal="first",summary="One source",evidence="official",
                      items=[dict(label="Example",source="https://example.org",detail="Evidence")]))
    assert call("goal_status",id=target)["remaining"]==2
    assert call("timeline",id=target) and call("overview")
    print("PASS Goals expose evidence and measured progress across task categories")
    task=goal("Follow up with the vendor")
    preview=call("email",**common,task=task,track_reply=True)
    with w.db() as c:
        assert w.operations.confirm(w,c,"q",preview["show_exactly"],'20','approve')
    with patch.object(w.connected,'send',side_effect=TimeoutError):
        w.operations.process(w)
    with w.db() as c:assert c.execute("select state from approvals where id=?",(preview["id"],)).fetchone()[0]=="uncertain"
    msg=dict(messageId="match",messageTimestamp=datetime.now(timezone.utc).isoformat(),subject=common["subject"])
    mail=Mock()
    mail.run.return_value={"messages":[msg,dict(msg,messageId='duplicate')]}
    with patch.object(w.connected,'mailbox',return_value=(mail,'acct')),patch.object(w.connected,'read',return_value=[
            dict(messageId="match",subject=common["subject"],messageText="Hello",to=common["to"],labelIds=["SENT"])]),patch.object(w.connected,'send',side_effect=AssertionError):
        w.continuity.recover_mail(w,now+10)
        assert call("goal_status",id=task)["verified_actions"]==0
        mail.run.return_value={"messages":[msg]}
        w.continuity.recover_mail(w,now+210)
        assert call("goal_status",id=task)["verified_actions"]==1
        reply=dict(msg,messageId="reply1",labelIds=["INBOX"],sender=common["to"],subject="Re: "+common["subject"],preview="Please schedule an interview.")
        mail.run.return_value={"messages":[dict(reply,sender="fake@invalid.example",messageId="spoof"),reply]}
        events,coverage=w.continuity.replies(w)
        assert coverage=="ok" and len(events)==1 and not w.continuity.replies(w)[0]
        assert call("get",id=task)["replies"][0]["kind"]=="interview"
    print("PASS Sent recovery is read only, rejects ambiguity and tracks a second-thread reply without an active campaign")
    with w.db() as c:
        c.execute("update approvals set payload=NULL,preview=NULL where id=?",(preview["id"],))
    assert call("email",**common,task=task,track_reply=True)["duplicate"]
    print("PASS Removing the message body leaves a permanent dispatch fingerprint")
    with patch('time.time',return_value=now):
        assert w.continuity.direct(w,"777","992","Remind me in five minutes to check the itinerary")
        assert w.continuity.direct(w,"777","992","Remind me in five minutes to check the itinerary")
        assert not w.continuity.direct(w,"777","993","Remind me every day about my itinerary")
    with patch("time.time",return_value=now+301):
        w.continuity.reminders(w)
        w.continuity.reminders(w)
    with w.db() as c:
        assert c.execute("select count(*) from deliveries where body='check the itinerary'").fetchone()[0]==1
        task=c.execute("SELECT id FROM work WHERE kind='reminder'").fetchone()[0]
        assert c.execute("select status from work where id=?",(task,)).fetchone()[0]=="running"
        c.execute("UPDATE deliveries SET status='accepted',receipt='mock-delivery' WHERE task=?",(task,))
    assert call('goal_status',id=task)['status']=='completed'
    print("PASS Deterministic reminders survive repeated delivery ticks without model latency")
    search=Mock(return_value=dict(success=True,data=dict(web=[{"title":"Example"}])))
    empty='{"success":true,"data":{"web":[]}}'
    assert json.loads(w.execution.fallback_search(dict(query="public event"),empty,search))["search_fallback"]
    for query in ("!yh public event","owner@example.org","token abc123"):
        assert not w.execution.fallback_search(dict(query=query),empty,search)
    assert search.call_count==1
    assert w.campaign.pay_matches({"description":"Annual base pay range ₹15–20 lakh"},dict(min_lpa=15,max_lpa=20))
    assert not w.campaign.pay_matches({"description":"Estimated annual salary ₹15–20 lakh"},dict(min_lpa=15,max_lpa=20))
    print("PASS One search fallback only, no requery for sensitive inputs, estimated pay never accepted")
    url="https://company.wd1.myworkdayjobs.com/Jobs/job/City/Engineer_R12345"
    assert w.continuity.target(url)==w.continuity.target(url+"/apply")
    assert w.continuity.target(url)!=w.continuity.target(url.replace("company.","other."))
    with patch.object(w.site,"browser_page",side_effect=[{"text":"Engineer R12345","external_application_links":[url+"/apply"]},
        {"workflow":{"platform":"workday","fields":[{"name":"school"}]}}]) as browser:
        page=w.site.job_source(w,{},"https://company.example/careers")
        assert page["untrusted_page"]["application_page"]["workflow"]["platform"]=="workday" and browser.call_count==2
    print("PASS Workday listing carries a matching public apply step across origins without a write")
    listing={"text":"Engineer R12345","external_application_links":[url+"/apply"]}
    row=dict(id="isolated",revision=1,title="Apply for Engineer")
    site=w.site.origin(url)
    with patch.object(w.site,"browser_page",side_effect=[listing,w.site.HumanStep(site,"challenge")]):
        try:w.site.job_source(w,row,"https://company.example/careers")
        except w.site.HumanStep as step:assert step.kind=="challenge" and step.site==site
        else:raise AssertionError("Missing pause")
    with w.db() as c:
        c.execute("INSERT INTO site_pauses VALUES(?,?,?,?,?,?,?)",(row["id"],1,site,"challenge",0,now,now))
    with patch.object(w.site,"browser_page",return_value=listing) as public,patch.object(w.site,"inspect",
            return_value={"untrusted_page":{"workflow":{"platform":"workday"}}}) as private:
        w.site.job_source(w,row,"https://company.example/careers")
        private.assert_called_once_with(w,url+"/apply")
        public.assert_called_once_with(w,"https://company.example/careers")
        public.return_value={"text":"Any other visit"}
        w.site.job_source(w,dict(row,revision=2),url)
        assert private.call_count==1
    print("PASS Workday handoff resumes only the same task revision on the exact connected site")
    assert w.continuity.target("https://careers.example/job/P-24680/Title")==w.continuity.target(
        "https://careers.example/apply?jobSeqNo=XXP24680EN")
    cv=q/"cache/documents/Fixture_Resume.pdf"
    cv.parent.mkdir(parents=True)
    cv.write_bytes(b"%PDF-1.4\n"+b"fixture only "*8+b"%%EOF")
    with patch.object(w.campaign,"current_cv",return_value={"file":str(cv)}):
        a=call("email",account="owner@example.org",to="recruiter@company.example",
               subject="Application for Engineer",body="My CV is attached.",resume="uploaded",source=url)
    assert call("goal_status",id=a["task"])["next_step"]=="owner approval"
    with w.db() as c:
        assert w.operations.confirm(w,c,"q",a["show_exactly"],"21","approve")
    with patch.object(w.connected,"send",return_value="sent-id"):
        w.operations.process(w)
    assert call("goal_status",id=a["task"])["status"]=="waiting"
    reply=dict(msg,messageId="receipt",messageTimestamp=datetime.now(timezone.utc).isoformat(),
               labelIds=["INBOX"],sender="recruiter@company.example",
               subject="Re: Application for Engineer",preview="We received your application.")
    assert w.campaign.response_kind(dict(reply,preview="Application received? No. Submission failed."))!="acknowledgement"
    mail.run.return_value={"messages":[reply]}
    with patch.object(w.connected,'mailbox',return_value=(mail,'acct')):
        assert len(w.continuity.replies(w)[0])==1
        assert not w.continuity.replies(w)[0]
    assert call("goal_status",id=a["task"])["status"]=="completed"
    assert call("job_status")["tracked"][0]["acknowledged"]
    with w.db() as c:assert w.continuity.seen(c,url+"/apply")
    assert not w.due_work() or a["task"] not in w.due_work()
    print("PASS Direct application becomes a goal, stays open after send and closes only on matched receipt")


with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    exercise(Path(d))
