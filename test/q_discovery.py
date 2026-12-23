"""No live search, private owner data or employer writes."""
import json,base64,tempfile,shutil,time,sqlite3
from pathlib import Path
from unittest.mock import patch,Mock
from jarvis_work_audit import PLUGIN,load

with tempfile.TemporaryDirectory() as d, patch.object(Path,"home",return_value=Path(d)):
    h=Path(d)/".hermes"
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,h/"jarvis-work")
    def reload():return load("work",h/"jarvis-work/work.py")
    w=reload()
    feeds=w.discovery
    gh="https://job-boards.greenhouse.io/team/jobs/88000"
    lv="https://jobs.lever.co/startup/11ab403a-87f6-470b-b913-78705108bf18"
    ash="https://jobs.ashbyhq.com/acme/11ab403a-87f6-470b-b913-78705108bf18"
    with w.db():pass
    for bad in ("https://jobs.lever.co@internal.org/path","https://api.lever.co/jobs",
                "https://jobs.lever.co.evil.test/startup", "http://jobs.ashbyhq.com/acme",
                "https://job-boards.greenhouse.io/../secret", "https://jobs.lever.co/%2e%2e",
                "https://jobs.lever.co/img", "https://user@jobs.lever.co/startup"):
        assert not feeds.board(bad),bad
    assert feeds.observe(w,[gh,gh+"?utm_medium=test",lv,ash])==3
    print("PASS Candidate sources are restricted to public job boards and deduplicated by tenant")
    calls=[]
    ghjob=dict(title="Data Engineer",location={"name":"Mumbai, India"},id=88000,absolute_url=gh,
              company_name="Team",application_deadline="2099-11-01T00:00:00Z")
    levjob=dict(text="Analytics Engineer",hostedUrl=lv,categories={"location":"Remote, India"},
                workplaceType="remote",salaryRange=dict(currency="INR",interval="per-year",min=1600000,max=1900000))
    now=int(time.time())
    def transport(origin,req,body):
        assert req["method"]=="GET" and not body and not req["headers"]
        assert req["url"].startswith(origin+"/")
        calls.append(origin)
        if origin=="https://boards-api.greenhouse.io":
            data={"jobs":[ghjob,dict(ghjob,absolute_url=gh.replace("/team/","/other/")),
                        dict(ghjob,absolute_url=gh+"9",id=880009,application_deadline="2000-10-01T00:00:00Z")]}
        elif origin=="https://api.lever.co":data=[levjob,levjob,dict(levjob,hostedUrl="https://fake.example.org/apply")]
        else:
            assert origin=="https://api.ashbyhq.com"
            return dict(status=403,headers={},body="")
        return dict(status=200,headers={"content-type":"application/json"},body=base64.b64encode(json.dumps(data).encode()).decode())
    with patch.object(w.site,"request",side_effect=transport):
        out=feeds.search(w,"Mumbai or remote India data engineering analytics",now=now)
        assert len(calls)==3 and out["coverage"]=={"partial":2,"denied":1},out
        assert {j["url"] for j in out["leads"]}=={gh,lv},out
        assert out["leads"][0]["url"]==lv and out["leads"][0]["salary"]["max"]==1900000
        assert not out["leads"][1].get("salary")
    print("PASS Independent feeds preserve employer salary evidence and reject foreign listings, duplicates and expired jobs")
    w.close_db()
    w=reload()
    with patch.object(w.site,"request",side_effect=AssertionError):
        fresh=w.discovery.search(w,"Mumbai or remote India data engineering analytics",now=now+30)
        assert len(fresh["leads"])==2 and fresh["coverage"]==out["coverage"]
    def detail(origin,req,body):
        assert req["method"]=="GET" and not req["headers"] and not body
        if origin=="https://boards-api.greenhouse.io":
            assert req["url"]==origin+"/v1/boards/team/jobs/88000?pay_transparency=true"
            data=dict(ghjob,content="3+ years required. &lt;p&gt;Pay INR 15-20 LPA.&lt;/p&gt;",
                      pay_input_ranges=[dict(currency_type="INR",min_cents=150000000,max_cents=200000000)])
        else:
            data=dict(levjob,hostedUrl=lv.replace("startup","different"))
        return dict(status=200,headers={"content-type":"application/json"},body=base64.b64encode(json.dumps(data).encode()).decode())
    with patch.object(w.site,"request",side_effect=detail):
        ranked=w.discovery.search(w,"Mumbai or remote India data engineering analytics",inspect=True,now=now+42)
        assert len(ranked["leads"])==1,ranked
        best=ranked["leads"][0]
        assert best["salary"]["min"]==1500000 and best["salary"]["period"]=="unverified"
        assert best["experience_mentions"]==["3+ years"] and best["pay_mentions"]==["INR 15-20 LPA"],best
    with patch.object(w.site,"request",side_effect=AssertionError) as agent:
        assert w.discovery.search(w,"Mumbai or remote India data engineering analytics",inspect=True,now=now+44)==ranked
        agent.assert_not_called()
    print("PASS Read-only details verify the same role, retain pay and experience evidence and avoid repeated requests")
    with patch.object(w.site,"request",return_value=dict(status=503,headers={},body="")) as failures:
        assert not w.discovery.search(w,"Mumbai or remote India data engineering analytics",now=now+7200)["leads"]
        assert failures.call_count==2
    print("PASS A restart reuses fresh records, failed updates retire stale openings and a denied source stays on hold")
    exact={"compensationType":"Salary","interval":"1 YEAR","currencyCode":"INR","minValue":1600000,"maxValue":1850000}
    sample=dict(jobUrl=ash,location="Mumbai",title="Business Analyst",compensation={"summaryComponents":[exact]})
    result=feeds.listing("ashby","acme",sample,now)
    assert json.loads(result[5])["currency"]=="INR"
    assert not feeds.listing("ashby","acme",dict(sample,isListed=False),now)
    assert not feeds.salary("ashby",dict(sample,compensation={"summaryComponents":[exact,exact]}))
    assert not feeds.salary("lever",dict(levjob,salaryRange=dict(levjob["salaryRange"],interval="per-month")))
    print("PASS Ambiguous pay tiers, nonannual amounts and unlisted vacancies stay out of structured annual claims")
    empty=json.dumps({"success":True,"data":{"web":[]}})
    def provider(*rows):
        return Mock(return_value={"success":True,"data":{"web":[{"url":x,"title":"Public","description":"Source"} for x in rows]}})
    a,b=provider(gh,lv),provider(gh+"?utm_medium=test",ash)
    merged=json.loads(w.execution.fallback_search({"query":"public engineering jobs"},empty,a,b))
    assert len(merged["data"]["web"])==3 and a.call_count==b.call_count==1
    assert b.call_args.args[0]=="public engineering jobs" and a.call_args.args[0].startswith("!yh ")
    assert not w.execution.fallback_search({"query":"private@example.org"},empty,a,b)
    assert not w.execution.fallback_search({"query":"https://example.com/?auth=secret"},empty,a,b)
    assert a.call_count==b.call_count==1
    a.side_effect=TimeoutError()
    assert json.loads(w.execution.fallback_search({"query":"public data vacancies"},empty,a,b))["success"]
    print("PASS Empty results trigger independent providers, isolated failures and duplicate filtering without replaying sensitive queries")

    from contextvars import ContextVar
    profile=ContextVar("current_search_profile",default="other")
    def scoped(query,limit):
        assert profile.get()=="q"
        profile.set("provider-local")
        return {"success":True,"data":{"web":[{"url":gh if query.startswith("!yh") else lv}]}}
    token=profile.set("q")
    try:
        scoped_result=w.execution.fallback_search({"query":"public engineering jobs"},empty,scoped,scoped)
        assert scoped_result and len(json.loads(scoped_result)["data"]["web"])==2
        assert profile.get()=="q"
    finally:profile.reset(token)
    print("PASS Both backup providers retain the active profile and isolate worker-local changes")

    # Exercise a larger catalog than the first page, with a distant pay match.
    task=w.create("q",dict(source_id="board-rotation",title="Find five",instructions="Data engineers in Example City",
        target=5,metric="applications",parallel=True,at=w.datetime.fromtimestamp(now+2400,w.timezone.utc).isoformat()),"777","92")["id"]
    role="https://job-boards.greenhouse.io/team/jobs/"
    with w.db() as c:
        for i in range(16):
            c.execute("INSERT INTO public_roles VALUES(?,?,?,?,?,?,?)",("greenhouse","team",role+str(90000+i),
                "Data Engineer","Example City","null",now+3400))
    opened=[]
    def listing(origin,req,body):
        assert req["method"]=="GET" and not body and not req["headers"]
        posting=int(req["url"].split("?")[0].rsplit("/",1)[1])
        opened.append(posting)
        data=dict(ghjob,absolute_url=role+str(posting),location={"name":"Example City"},id=posting,
                  content="Salary ₹16–19 LPA per annum" if posting==90014 else "Apply through this site.")
        return dict(status=200,headers={"content-type":"application/json"},body=base64.b64encode(json.dumps(data).encode()).decode())
    mixed="Engineer in Example City or explicitly fully remote from India"
    with w.db() as c:
        for i,place in enumerate(("India - Bengaluru","Bengaluru · Hybrid","Remote, Poland","India · Remote","Example City, India","Other Example Cityname")):
            c.execute("INSERT INTO public_roles VALUES(?,?,?,?,?,?,?)",("greenhouse","team",role+str(91000+i),
                "Data Engineer",place,"null",now+3400))
    _,market=w.discovery.ranked_roles(w,mixed,now+90)
    assert len(market)==18 and {x[2]["location"] for x in market}=={"Example City","India · Remote","Example City, India"}
    with w.db() as c:c.execute("DELETE FROM public_roles WHERE url LIKE '%/91%'")
    print("PASS City or remote-from-country filtering excludes unrelated cities, hybrid-only roles elsewhere and foreign remote jobs")
    with patch.object(w.site,"request",side_effect=listing):
        first=w.discovery.search(w,"Data engineers in Example City",now=now+100,inspect=True)
        assert len(opened)==6
        assert w.discovery.prefetch(w,now=now+150)==0
        with w.db() as c:
            c.execute("UPDATE goals SET passes=1 WHERE task=?",(task,))
        for delay in (200,201,320,440,560):
            w.discovery.prefetch(w,now=now+delay)
        assert len(opened)==len(set(opened))==16,opened
        final=w.discovery.search(w,"Data engineers in Example City",now=now+650,inspect=True)
        assert len(opened)==16 and final["leads"][0]["url"]==role+"90014"
        with w.db() as c:
            assert c.execute("select count(*) from approvals").fetchone()[0]==0
            assert c.execute("select count(*) from goal_items where task=?",(task,)).fetchone()[0]==0
            c.execute("UPDATE work SET status='cancelled' WHERE id=?",(task,))
            c.execute("DELETE FROM public_role_details")
        w.discovery.prefetch(w,now=now+850)
        assert len(opened)==16
    print("PASS The active goal rotates beyond twelve listings, prioritizes newly discovered pay, never approves and stops on cancellation")

    with patch.object(w.site,"request",return_value=dict(status=429)) as limited:
        lead=final["leads"][0]
        assert w.discovery.role_detail(w,lead,now+890)["detail"]=="limited"
        assert w.discovery.role_detail(w,final["leads"][1],now+891)["detail"]=="limited"
        assert limited.call_count==1
        assert not w.discovery.search(w,"Data engineer",now=now+892)["leads"]
    print("PASS One rate limit pauses detail reads on the affected board across openings")

    # A feed can expire between hourly passes. Refill even an empty cache
    # without waiting for the next foreground search or consuming a goal pass.
    with w.db() as c:
        c.execute("UPDATE public_roles SET expires=?",(now+895,))
        c.execute("UPDATE public_boards SET due=? WHERE provider='lever'",(now+896,))
    with patch.object(w.site,"request",side_effect=transport) as probe:
        w.discovery.prefetch(w,now=now+900)
        probe.assert_not_called()
        second=w.create("q",dict(source_id="refill",title="Find five openings",instructions="Remote India data analytics roles",
            target=5,metric="applications",parallel=True,at=w.datetime.fromtimestamp(now+2600,w.timezone.utc).isoformat()),"777","93")["id"]
        with w.db() as c:c.execute("UPDATE goals SET passes=1 WHERE task=?",(second,))
        w.discovery.prefetch(w,now=now+910)
        with w.db(readonly=True) as c:
            assert c.execute("SELECT count(*) FROM public_roles WHERE expires>?",(now+910,)).fetchone()[0]==1
            assert c.execute("SELECT passes FROM goals WHERE task=?",(second,)).fetchone()[0]==1
        assert probe.call_count and all(a.args[0]=="https://api.lever.co" for a in probe.call_args_list)
    print("PASS Idle search refreshes expired feeds only for a live goal and respects provider holds")

    # A large feed must progress across timer turns. A temporary interruption
    # cannot drop another page of live jobs or fabricate salary information.
    from urllib.parse import urlsplit,parse_qs
    board="wideboard"
    def post(i):
        key="00000000-0000-4000-a000-"+str(i).zfill(12)
        return dict(text="Data Engineer",hostedUrl="https://jobs.lever.co/"+board+"/"+key,
                    categories={"location":"Mumbai"},descriptionPlain="A public role requiring 4 years of experience.",
                    lists=[dict(text="Compensation",content="<p>₹16–18 LPA</p>" if i==26 else "Not disclosed.")])
    with w.db() as c:
        c.execute("DELETE FROM public_boards")
        c.execute("DELETE FROM public_roles")
    w.discovery.observe(w,[post(1)["hostedUrl"]])
    def page(jobs):
        return dict(status=200,headers={"content-type":"application/json"},body=base64.b64encode(json.dumps(jobs).encode()).decode())
    reads=[]
    def feed(origin,req,body):
        assert origin=="https://api.lever.co" and req["method"]=="GET" and not req["headers"] and not body
        parts=urlsplit(req["url"])
        assert parts.path=="/v0/postings/wideboard"
        params=parse_qs(parts.query)
        size,skip=int(params["limit"][0]),int(params.get("skip",["0"])[0])
        reads.append((skip,size))
        if len(reads)==2:raise TimeoutError()
        return page([post(i) for i in range(skip,min(skip+size,29))])
    def due():
        with w.db(readonly=True) as c:
            return c.execute("SELECT due FROM public_boards WHERE tenant=?",(board,)).fetchone()[0]
    def lookup(at):
        return w.discovery.search(w,"Data engineer Mumbai",now=at,inspect=True)
    with patch.object(w.site,"request",side_effect=feed):
        first=lookup(now+930)
        assert reads==[(0,25)] and len(first["leads"])==12 and first["coverage"]=={"partial":1},reads
        assert all(x.get("experience_mentions")==["4 years"] for x in first["leads"])
        assert not any(x.get("salary") or x.get("pay_mentions") for x in first["leads"])
        interrupted=lookup(due())
        assert len(interrupted["leads"])==12 and reads[-1]==(25,25)
        assert not any(x.get("pay_mentions") for x in interrupted["leads"])
    w.close_db()
    w=reload()
    with patch.object(w.site,"request",side_effect=feed):
        recovered=lookup(due())
        assert reads==[(0,25),(25,25),(25,25)] and recovered["coverage"]=={"ok":1},reads
        assert recovered["leads"][0]["pay_mentions"]==["₹16–18 LPA"]
        assert not recovered["leads"][0]["salary"]
        with w.db(readonly=True) as c:
            assert c.execute("SELECT count(*) FROM public_roles").fetchone()[0]==29
    print("PASS A later Lever page survives read timeout and reload, keeps earlier roles and reuses public evidence")

    with patch.object(w.site,"request",side_effect=ValueError("Response exceeds limit")):
        large=lookup(due())
    with patch.object(w.site,"request",return_value=page([post(i) for i in range(12)])) as small:
        lookup(due())
        assert "limit=12&" in small.call_args.args[1]["url"]
        duplicate=lookup(due())
        assert duplicate["coverage"]=={"partial":1} and small.call_count==2
    with patch.object(w.site,"request",return_value=dict(status=429)) as limited:
        pause=due()
        lookup(pause)
        lookup(pause+300)
        assert limited.call_count==1 and due()>=pause+7200
    print("PASS Oversized responses shrink the next page, repeated pages stop and provider throttling wins")

    markup=dict(post(190),descriptionPlain="",description="<p>Experience: 5 years</p>",lists=[],
                salaryDescriptionPlain="CTC of 16.5L to 18L per year.")
    with patch.object(w.site,"request",return_value=page([markup])) as source:
        leads=lookup(due())["leads"]
        assert source.call_count==1 and len(leads)==1 and leads[0]["experience_mentions"]==["5 years"]
        assert leads[0]["pay_mentions"]==["16.5L to 18L"] and not leads[0]["salary"]
    print("PASS Public HTML and stand-alone salary descriptions inform ranking without approving an offer")
    with w.db() as c:
        for i in range(180):
            raw=post(i)
            candidate=w.discovery.listing("lever",board,raw,now+990)
            c.execute("INSERT OR REPLACE INTO public_roles VALUES(?,?,?,?,?,?,?)",candidate)
        c.execute("INSERT OR REPLACE INTO public_role_details VALUES(?,?,?,?)",
                  (post(179)["hostedUrl"],now+990,"ok",json.dumps({"pay_mentions":["18 LPA"]})))
    _,ranked=w.discovery.ranked_roles(w,"Data Engineer India",now+995)
    assert len(ranked)==160 and post(179)["hostedUrl"] in {x[2]["url"] for x in ranked}
    print("PASS A published pay signal beyond the first 160 titles survives the candidate cap")
