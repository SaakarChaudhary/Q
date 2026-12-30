"""No network. Cross-route and recovery checks use temporary owner stores."""
from datetime import datetime,timezone,timedelta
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
    plugin.wake_work=Mock()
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
    event={"url":"https://events.example/calendar","title":"Public event calendar","description":"Upcoming public events"}
    search=Mock(return_value=dict(success=True,data=dict(web=[event])))
    empty='{"success":true,"data":{"web":[]}}'
    recovered=json.loads(w.execution.fallback_search(dict(query="public event"),empty,search))
    assert recovered["search_fallback"] and recovered["data"]["web"]==[dict(event,position=1)]
    for query in ("!yh public event","owner@example.org","token abc123"):
        assert not w.execution.fallback_search(dict(query=query),empty,search)
    assert search.call_count==1
    assert w.campaign.pay_matches({"description":"Annual base pay range ₹15–20 lakh"},dict(min_lpa=15,max_lpa=20))
    assert not w.campaign.pay_matches({"description":"Estimated annual salary ₹15–20 lakh"},dict(min_lpa=15,max_lpa=20))
    print("PASS One search fallback only, no requery for sensitive inputs, estimated pay never accepted")
    url="https://company.wd1.myworkdayjobs.com/Jobs/job/City/Engineer_R12345"
    alt=url.replace("R12345","AP-12345")
    route=alt+"/apply/autofillWithResume?q=City"
    assert w.continuity.target(alt)==w.continuity.target(route)
    assert w.continuity.target(alt)!=w.continuity.target(route.replace("AP-12345","AP-12346"))
    assert w.continuity.target(alt)!=w.continuity.target(route.replace("company.","different."))
    with w.db() as c:
        c.execute("INSERT INTO job_writes VALUES('older','prior','example',?,10,'job_portal')",(route,))
        c.execute("DELETE FROM continuity_version WHERE version=2")
        w.continuity.schema(c)
        assert w.continuity.seen(c,alt)
        assert not w.continuity.seen(c,url)
    print("PASS Historical Workday autofill routes and listing URLs share one tenant-specific receipt")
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
    waiting=goal("Apply for a sample job",links=[{"kind":"site","id":alt}])
    with w.db() as c:
        assert w.resume.pause(w,c,waiting,1,w.site.HumanStep(site,"challenge"),now)
    with patch.object(w.site,"run",side_effect=AssertionError),patch.object(w.site,"public_page",side_effect=AssertionError):
        response=call("public_page",url=alt+"/apply")
        assert response.get("gate")=="challenge",response
        assert call("site_read",url=alt)["gate"]=="challenge"
        with patch.object(w.campaign,"workday_account",return_value="no_match"):
            assert call("job_access",url=alt,account="owner@example.org")["account_screen"]=="challenge"
        assert not w.site.waiting_challenge(w,url)
        with patch.object(w.site,"generation",return_value=100):
            assert not w.site.waiting_challenge(w,alt)
    with patch.object(w.site,"browser_page",side_effect=w.site.HumanStep(site,"challenge")),             patch.object(w.site,"public_page",side_effect=AssertionError):
        assert call("public_page",url=url)["gate"]=="challenge"
    print("PASS Workday challenge survives route changes without fallback traffic or blocking another job")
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
    full=dict(reply,to="owner@example.org",messageText="We received your application.")
    with patch.object(w.connected,'mailbox',return_value=(mail,'acct')),patch.object(w.connected,"read") as reread:
        for wrong in (dict(full,sender="other@company.example"),dict(full,to="second@example.org"),
                      dict(full,messageId="changed"),dict(full,labelIds=["TRASH"]),dict(full,truncated=True),
                      dict(full,subject="Re: Another position"),
                      dict(full,messageText="We received your application. We decided not to move forward.")):
            reread.return_value=[wrong]
            assert not w.continuity.replies(w)[0]
            assert call("goal_status",id=a["task"])["status"]=="waiting"
        reread.side_effect=TimeoutError()
        assert w.continuity.replies(w)==({},"partial")
        reread.side_effect=None
        reread.return_value=[full]
        assert len(w.continuity.replies(w)[0])==1
        assert not w.continuity.replies(w)[0]
    print("PASS A positive inbox snippet requires an independent matching provider record before closing an application")
    assert call("goal_status",id=a["task"])["status"]=="completed"
    assert call("job_status")["tracked"][0]["acknowledged"]
    with w.db() as c:assert w.continuity.seen(c,url+"/apply")
    assert not w.due_work() or a["task"] not in w.due_work()
    print("PASS Direct application becomes a goal, stays open after send and closes only on matched receipt")


with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    exercise(Path(d))

def parallel_requests(root):
    h=root/'.hermes'
    (h/'profiles/q').mkdir(parents=True)
    (h/'profiles/q/config.yaml').touch()
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    shutil.copytree(PLUGIN,h/'jarvis-work')
    plug=load('parallel_tasks',PLUGIN/'__init__.py')
    plug.identity=lambda:('q','777','90')
    def request(title):return json.loads(plug.handle(dict(action='start_goal',title=title,instructions=title)))
    with patch.object(plug,'wake_work') as wake:
        a=request('Compare two venues')
        b=request('Research a train route')
        assert a['id']!=b['id'] and request('Compare two venues')['duplicate']
        assert wake.call_count==2
    print('PASS Separate goals in one Telegram turn start immediately, replays reuse the original')

with tempfile.TemporaryDirectory() as folder,patch.object(Path,'home',return_value=Path(folder)):
    parallel_requests(Path(folder))

def routine(folder):
    home=folder/'.hermes'
    (home/'profiles/q').mkdir(parents=True)
    (home/'profiles/q/config.yaml').touch()
    (home/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    shutil.copytree(PLUGIN,home/'jarvis-work')
    w=load('first',PLUGIN/'__init__.py').work
    settings=dict(title='Weekly inventory outlook',instructions='Compare demand to available inventory',
                  source_id='weekly',minutes=10080,until_stopped=True,mode='each')
    started=w.create('q',settings,'777','12')
    key=started['id']
    assert w.create('q',dict(settings,source_id='repeat'),'777','13')['duplicate']
    for extra in (dict(allow_proposals=['send']),dict(minutes=0),dict(format='pdf')):
        try:w.create('q',dict(settings,**extra),'777','12')
        except ValueError:pass
        else:raise AssertionError('wrong scope for recurring routine')
    job=w.claim(key)
    done=dict(state='done',signal='match',summary='Inventory covered',evidence='Verified against supplier record')
    failure=dict(state='blocked',signal='temporary',temporary=True,summary='Source offline',evidence='No data')
    w.finish(job,failure)
    with w.db() as c:
        due=c.execute("select due from work where id=?",(key,)).fetchone()[0]
        assert due<=time.time()+31
    with patch('time.time',return_value=due+1):
        attempt=w.claim(key)
        w.finish(attempt,done.copy())
    w.close_db()
    w=load('second',PLUGIN/'__init__.py').work
    with w.db() as c:
        item=c.execute("select * from work where id=?",(key,)).fetchone()
        assert item['status']=='waiting' and not item['expires'] and item['due']==job['due']+604800
        c.execute("update work set due=? where id=?",(int(time.time())-20,key))
    job=w.claim(key)
    w.manage('q','777','14',dict(action='stop',id=key,revision=job['revision']))
    w.finish(job,done.copy())
    assert key not in w.due_work()
    with w.db() as c:
        assert c.execute('select status from work where id=?',(key,)).fetchone()[0]=='cancelled'
    print('PASS Open-ended routine keeps weekly cadence through reload, deduplicates, respects cancellation')
    key=w.create('q',dict(title='Plan weekend',instructions='Compare trail closures',source_id='research'),'777','15')['id']
    for i,method in enumerate(['web','notes','mail']):
        with w.db() as c:c.execute("update work set due=? where id=?",(int(time.time())-100+i,key))
        job=w.claim(key)
        assert job
        if i:assert len(job['details']['planning']['recovery']['already_tried'])==i
        w.finish(job,dict(state='blocked',signal='gap',summary='Missing source',evidence='One record',
                          plan=dict(step='ask',blocker='missing_source',failed_route=method)))
        w.close_db()
        w=load('again',PLUGIN/'__init__.py').work
    with w.db() as c:c.execute("update work set due=? where id=?",(int(time.time())-10,key))
    job=w.claim(key)
    w.finish(job,done.copy())
    assert w.manage('q','777','15',dict(action='get',id=key))['status']=='completed'
    print('PASS Three different failed reads survive restarts before another route succeeds')

with tempfile.TemporaryDirectory() as d,patch.object(Path,'home',return_value=Path(d)):
    routine(Path(d))

def structured_mail():
    connected=load('mail',PLUGIN/'connected.py')
    campaign=load('mailclass',PLUGIN/'campaign.py')
    msg=dict(subject='Your application',preview=dict(subject='Your application',body='We received your application.'),
             messageText='<style>'+('x'*2000)+'</style>')
    assert campaign.response_kind(msg)=='acknowledgement'
    small=connected.compact(msg)[0]
    assert campaign.response_kind(small)=='acknowledgement' and isinstance(small['preview'],str)
    assert campaign.response_kind(dict(msg,messageText='Submission failed.'))!='acknowledgement'
    long_reply=dict(msg,messageText="We received your application."+" "*1700+"We will not move forward.")
    assert connected.compact(long_reply)[0]["truncated"]
    complete=connected.compact(long_reply,full_message=True)[0]
    assert not complete["truncated"] and not campaign.acknowledgement(complete["messageText"])
    assert connected.compact(dict(msg,messageText="a"*24001),full_message=True)[0]["truncated"]
    print('PASS Structured and reopened mail agree, and contradictory mail never counts')
structured_mail()


def proactive(root):
    home=root/".hermes"
    shutil.copytree(PLUGIN,home/"jarvis-work")
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    w=load("screening_fixture",home/"jarvis-work/work.py")
    op=w.component("opportunities")
    now=datetime(2027,1,12,10,tzinfo=op.IST)
    stamp=int(now.timestamp())
    day=now.date().isoformat()
    def event(title,start,end,**kw):
        def at(minutes):
            return {"dateTime":(now+timedelta(minutes=minutes)).astimezone(timezone.utc).isoformat()}
        return dict(summary=title,start=at(start),end=at(end),**kw)
    def detect(events,items=(),work=(),priorities=()):
        return op.detect(w,now,[events],items,work,priorities)
    def kinds(records):
        return [x["kind"] for x in records.values()]

    review=event("Atlas renewal review",30,90)
    demo=event("Demo",45,60)
    blocker=dict(task="a",title="Atlas quotes",state="blocked",changed=stamp-10,decision="Choose a supplier")
    priority="Atlas renewal"
    records=detect([review,demo,dict(review,summary=" Atlas  renewal REVIEW ")],
                   [dict(title="Prepare ticket",id="x",dueDate=day)],
                   [dict(blocker,title="Quotes")],[priority,"Weekly review"])
    assert sorted(kinds(records))==["blocked","conflict","deadline","prepare","priority"]
    conflict=next(r for r in records.values() if r["kind"]=="conflict")
    assert all(s in conflict["summary"] for s in ("10:45 IST","11:00 IST",priority))
    assert conflict["expires"]==stamp+3600
    assert "opening example" in str(records)
    assert kinds(detect([review],work=[blocker]))==["prepare"]
    linked=detect([review],work=[blocker],priorities=[priority])
    assert kinds(linked)==["priority"] and "Choose a supplier" in str(linked)
    assert linked.keys()==detect([review],work=[dict(blocker,changed=stamp)],priorities=[priority]).keys()
    assert linked.keys()!=detect([review],work=[dict(blocker,decision="Confirm pricing")],priorities=[priority]).keys()
    assert "Check progress" in str(detect([review],work=[dict(blocker,state="waiting",due=stamp)]))
    assert not detect([event("Weekly team review",5,30)],priorities=["Atlas weekly review"])
    assert not detect([event("Atlasian meeting",5,30)],priorities=["Atlas"])
    unrelated=detect([event("Beacon supplier review",5,30)],work=[dict(blocker,title="Atlas supplier quotes")],
                     priorities=["Atlas supplier review"])
    assert kinds(unrelated)==["blocked"]
    print("PASS Preparations use relevant open decisions, avoid generic matches and preserve meaningful changes")

    ongoing=event("Planning",-20,25)
    next_event=event("Catch up",5,30)
    same_start=event("Another booking",5,30)
    assert detect([next_event,same_start])==detect([same_start,next_event])
    noisy=[ongoing,next_event,event("Adjacent",30,45),event("Cancelled interview",9,25,status="cancelled"),
           event("Free demo",9,15,transparency="transparent"),event("Past",-30,-23),
           event("Declined",15,25,attendees=[{"self":True,"responseStatus":"declined"}]),
           dict(summary="Holiday",start=dict(date=day),end=dict(date="2027-01-13")),
           dict(demo,start=dict(dateTime=day+"T10:55:00")),None,{}]
    assert kinds(detect(noisy))==["conflict"]
    original=dict(demo,id="slot",updated="2027-01-12T03:10:00Z")
    cancelled=dict(id="slot",status="cancelled",updated="2027-01-12T03:20:00Z")
    assert not detect([cancelled,original])
    moved=dict(event("Demo",80,110),id="slot",updated="2027-01-12T03:30:00Z")
    assert detect([moved,original,cancelled])==detect([moved])
    due=dict(title="Choose venue",id="s",due=day)
    assert not detect([],[dict(due,completed=True),due])
    assert not detect([event("Demo token=hidden",30,40),event("Send to name@example.org",40,45)],
        [dict(title="Very old",due="2026-01-01"),dict(title="Impossible",due="2027-01-00"),
         dict(title="Finished",due=day,completed=True),dict(title="password=hidden",due=day),None],
        [dict(blocker,changed=stamp-8*86400),dict(blocker,changed=stamp+60),dict(blocker,expires=stamp),
         dict(blocker,state="completed"),dict(blocker,state="cancelled")])
    tasks=[dict(title="First task",raw="📅 "+day),dict(title="Second task",due=day)]
    assert kinds(detect([],tasks+tasks))==["deadline","deadline"]
    info=detect([event("Atlas call",10,30)],[dict(title="Atlas terms",due=day)])
    assert kinds(info)==["prepare"] and "Atlas terms" in str(info) and day in str(info)
    separate=detect([event("Atlas call",1440,1470)],[dict(title="Atlas terms",due=day)],priorities=["Atlas"])
    assert sorted(kinds(separate))==["deadline","priority"]
    late=now.replace(hour=23)
    early=event("Interview",20*60,21*60)
    assert not detect([early]) and kinds(op.detect(w,late,[[early]],[],[],[]))==["prepare"]
    print("PASS Availability, time zones, early starts, private labels and stale or malformed records are handled")

    with patch("time.time",return_value=stamp),w.db() as c:
        for key,status,chat,expires in [("active","blocked","777",stamp+1200),("done","completed","777",None),
                                        ("other","blocked","888",None),("expired","blocked","777",stamp)]:
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,changed,chat,expires)
                    VALUES(?,'q',?,'q','watch','Fixture',?,?,?,?,?)""",
                    (key,key,"Atlas "+key,status,stamp,chat,expires))
        for body,expires in [(priority,stamp+600),("Demo",stamp-1)]:
            w.outcomes.save(c,"priority","general",body,"owner",expires)
    with patch.object(op,"datetime",wraps=datetime) as clock,patch.object(w.personal_tasks,"list_rows",return_value=tasks) as read_tasks, \
         patch.object(w.connected,"google",return_value=Mock(accounts=["fixture"])) as google, \
         patch.object(w.connected,"primary_calendar_window",return_value=dict(events=[review,demo],partial=False)) as read, \
         patch.object(w.coord,"pg",side_effect=AssertionError) as projection:
        clock.now.return_value=now
        when,status,calendars,items,work,priorities=op.agenda_sources(w)
        google.assert_called_once()
        read.assert_called_once()
        read_tasks.assert_called_once()
        projection.assert_not_called()
        assert when==now and status==dict(calendar0="ok",tasks="ok",commitments="ok")
        assert [r["task"] for r in work]==["active"] and list(priorities)==[priority]
        current=op.detect(w,when,calendars,items,work,priorities)
        assert next(r for r in current.values() if r["kind"]=="priority")["expires"]==stamp+600
    with patch("time.time",return_value=stamp):
        answer=w.continuity.agenda_reply(w,"777","My agenda")
        assert answer.count("overlaps")==2 and "priority" in answer and "Atlas active" in answer
        assert all(s not in answer for s in ("Atlas other","Atlas done","Atlas expired"))
        assert "Atlas" not in w.continuity.agenda_reply(w,"888","My agenda")
    with patch("time.time",return_value=stamp+601):
        assert "priority" not in w.continuity.agenda_reply(w,"777","My agenda")
    with patch("time.time",return_value=stamp+5401):
        assert "Atlas" not in w.continuity.agenda_reply(w,"777","My agenda")
    print("PASS Owner-only local commitments, expiring priorities and conflict hints use existing source reads")

    def store(minutes,rows):
        return op.store(w,now+timedelta(minutes=minutes),status,rows)["untrusted_candidates"]
    mail={"mail-fixture":dict(kind="reply",summary="Fixture reply")}
    initial=store(0,{**current,**mail})
    assert all(r["first_seen"] for r in initial) and initial[0]["kind"]=="reply"
    assert not any(r["first_seen"] for r in store(1,current))
    assert "priority" not in [r["kind"] for r in store(12,current)]
    assert not store(15,{})
    assert not store(13,current)
    with w.db() as c:
        assert list(map(tuple,c.execute("SELECT kind FROM opportunity")))==[("reply",)]
        assert not c.execute("SELECT 1 FROM deliveries").fetchone()
        assert not c.execute("SELECT 1 FROM work WHERE kind='reminder'").fetchone()
    later=now+timedelta(hours=3)
    replay=op.detect(w,later,[],tasks+[dict(title="First task",due="2027-01-13")],[],[])
    assert sorted(r["first_seen"] for r in store(180,replay))==[False,False,True]
    crowded=op.detect(w,later,[[event("Pitch",185,200)]+[event("Booking "+str(i),420,450) for i in range(7)]],[],[],[])
    brief=op.store(w,later,status,crowded)
    assert len(brief["untrusted_candidates"])==18 and brief["remaining"]==4
    assert brief["untrusted_candidates"][0]["kind"]=="prepare"
    delayed=op.store(w,later,status,crowded,as_of=later+timedelta(minutes=6))
    assert all(r["kind"]=="conflict" for r in delayed["untrusted_candidates"])
    print("PASS Replaced and late scans retire stale suggestions, preserve independent mail and dedup across gaps")

    ok=dict(calendar0="ok",tasks="ok")
    w.continuity.save_agenda(w,later,ok,[noisy],[dict(title="Impossible",due="2027-02-30")],until=later+timedelta(days=2))
    w.continuity.save_agenda(w,now,dict(calendar0="ok",tasks="ok"),[[review]],tasks)
    with patch("time.time",return_value=int(later.timestamp())):
        assert not w.continuity.agenda_reply(w,"777","Anything tomorrow?")
        assert "Incomplete" in w.continuity.agenda_reply(w,"777","My agenda")
        with w.db() as c:c.execute("UPDATE agenda_cache SET summary='{'")
        assert "recent" in w.continuity.agenda_reply(w,"777","My agenda")
    w.close_db()
    print("PASS Malformed or superseded snapshots cannot establish availability")


with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)), \
        patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    proactive(Path(d))
