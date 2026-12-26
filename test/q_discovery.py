"""No live search, private owner data or employer writes."""
import json,base64,tempfile,shutil,time,sqlite3
from pathlib import Path
from unittest.mock import patch,Mock
from jarvis_work_audit import PLUGIN,load


def check_search(execution):
    from threading import Event
    fallback=execution.fallback_search
    args={"query":"solar eclipse","limit":3}
    def hit(path,**fields):
        return dict({"url":"https://sky.example/"+path,"title":"Solar eclipse calendar",
                     "description":"Local viewing dates and maps"},**fields)
    def result(*rows,**flags):
        return json.dumps(dict(success=True,data=dict(web=rows),**flags))
    def provider(*rows):
        return Mock(return_value=dict(success=True,data=dict(web=list(rows))))
    def web(update):
        parsed=json.loads(update)
        assert parsed["success"] is True and parsed["search_fallback"] is True
        rows=parsed["data"]["web"]
        assert [x["position"] for x in rows]==list(range(1,len(rows)+1))
        return rows

    a,b=provider(hit("a")),provider(hit("b"))
    for query in ("person＠example.org","!yh solar eclipse","api_key demo","my inbox",
                  "internal project","solar\rnotes","x%40mail.example","/Users/demo/doc",
                  "private phone","call +1 (555) 123-0000","sk-test-only","session_id demo",
                  "solar\u200beclipse","http://example.org","docs.example.org/shared/abc",
                  "192.168.1.2","a"*261):
        assert not execution.needs_search_fallback(dict(query=query),result())
        assert fallback(dict(query=query),result(),a,b) is None,query
    for invalid in (None,{},dict(args,private=True),dict(args,sensitive=True),dict(args,limit=[])):
        assert fallback(invalid,result(),a,b) is None
    for raw in (result(hit("a"),hit("b"),hit("c")),result(search_fallback=True),
                '{"error":"403 access denied"}','{"error":"invalid query"}',
                '{"error":"policy blocked"}','{"error":"401 authentication required"}',
                '{"data":{"private":true,"web":[]}}',"x"*150001):
        assert not execution.needs_search_fallback(args,raw)
        assert fallback(args,raw,a,b) is None,raw[:100]
    assert fallback(dict(args,limit=1),result(hit("a")),a,b) is None
    a.assert_not_called()
    b.assert_not_called()
    print("PASS No fallback for private, denied, repeated, oversized or already useful searches")

    for raw in ('{"success":false,"error":"read timed out"}','{"error":{"status":503}}',
                "502 Bad Gateway", '{"data":', '{"success":true,"data":{"web":{}}}',"null","not json",
                result(None,{},{"url":"https://sky.example/missing-title"}),
                result(*[hit(str(i),title="Solar panels",description="Costs") for i in range(5)]),
                result(*[hit(str(i),title="Cooking",description="Soups "*90) for i in range(6)])):
        assert execution.needs_search_fallback(args,raw)
        a.reset_mock()
        b.reset_mock()
        rows=web(fallback(dict(args,context="do not replay"),raw,a,b))
        assert [x["url"] for x in rows]==[hit("a")["url"],hit("b")["url"]]
        a.assert_called_once_with("!yh solar eclipse",limit=3)
        b.assert_called_once_with("solar eclipse",limit=3)
    a.reset_mock()
    assert web(fallback(args,'{"error":"429 Too many requests"}',a,b))[0]["url"]==hit("b")["url"]
    a.assert_not_called()
    print("PASS Transient, malformed and long irrelevant replies recover with only the public query and respect throttling")

    old=hit("events?id=7&lang=en",description="")
    richer=hit("",url="http://www.SKY.example:80/events/?lang=en&utm_Campaign=x&id=7&gclid=1#old")
    other=hit("events?id=8&lang=en")
    first=provider(hit("weak",title="Solar panels",description="Costs"),richer,other)
    second=provider(hit("events?lang=en&id=8&fbclid=1"),hit("noise",title="Fashion",description="Shoes"))
    partial=result(old,hit("keep"),hit("low",title="Solar cells",description=""),partial=True)
    assert execution.needs_search_fallback(args,result(hit("a"),hit("b"),hit("c"),partial=True))
    assert execution.needs_search_fallback(args,result(hit("a"),hit("a#top"),hit("a?utm_content=test")))
    assert execution.needs_search_fallback(args,result(hit("a")))
    rows=web(fallback(args,partial,first,second))
    assert len(rows)==3 and {x["url"] for x in rows}=={richer["url"],other["url"],hit("keep")["url"]},rows
    assert fallback(args,partial,Mock(side_effect=OSError),provider(None,{})) is None
    assert fallback(args,result(),provider(hit("weak",title="Gardening",description="Flowers"))) is None
    assert fallback(args,result(hit("a"),hit("b")),provider(hit("b"),hit("a"))) is None
    routes=web(fallback(args,result(),provider(hit("#/one"),hit("#/two"),hit("#/one"))))
    assert len(routes)==2
    print("PASS Partial evidence survives, relevance wins, richer duplicate wins and distinct functional parameters survive")

    bad=[hit("",url=url) for url in ("javascript:void(0)","https://user@sky.example/a","https://sky.example:bad",
         "https://[bad","https://127.0.0.1/a","https://localhost/a","https://x.example/ bad","https://sky.example/%xx")]
    bad.extend([None,{"title":"Example"},hit("nested",title={},description=[]),
                hit("gate",title="Access denied",description="solar eclipse"),hit("outside",url="https://sky.example.fake.org")])
    good=hit("valid",title="<b>Solar eclipse</b> "+"x"*400,description=None,snippet="eclipse "*200,extra="omit")
    only=provider(*bad,good)
    rows=web(fallback(dict(query="site:sky.example solar eclipse",limit=1),result(),only))
    assert len(rows)==1 and rows[0]["url"]==good["url"] and rows[0]["title"].startswith("Solar eclipse")
    assert len(rows[0]["title"])<=250 and len(rows[0]["description"])<=600 and "extra" not in rows[0]
    assert fallback(args,result(),provider(*bad[:-1])) is None
    large=provider(*(hit(str(i)) for i in range(45)))
    assert len(web(fallback(dict(args,limit=200),result(),large)))==10
    large.assert_called_once_with("!yh solar eclipse",limit=10)
    for raw in (None,[],{"success":False,"data":{"web":[good]}},{"success":True,"data":[]}):
        assert fallback(args,result(),Mock(return_value=raw)) is None
    print("PASS One or two providers use the same URL, site, shape, size and result limits")

    # Keep slow calls alive past the caller deadline. Check backpressure without
    # touching the real pool's slots or waiting the production timeout.
    from threading import BoundedSemaphore
    release=Event()
    started=Event()
    def slow(query,limit):
        started.set()
        release.wait(2)
        return dict(success=True,data=dict(web=[hit("late")]))
    def fast(query,limit):
        assert started.wait(1)
        return dict(success=True,data=dict(web=[hit("fast")]))
    try:
        with patch.object(execution,"_SEARCH_TIMEOUT",1),patch.object(execution,"_SEARCH_GRACE",0.03):
            before=time.monotonic()
            rows=web(fallback(args,result(),slow,fast))
            assert time.monotonic()-before<0.7 and [x["url"] for x in rows]==[hit("fast")["url"]]
    finally:release.set()
    release=Event()
    started=Event()
    slots=BoundedSemaphore(1)
    try:
        with patch.object(execution,"_SEARCH_SLOTS",slots),patch.object(execution,"_SEARCH_TIMEOUT",0.05):
            before=time.monotonic()
            assert fallback(args,result(),slow) is None
            assert started.is_set() and time.monotonic()-before<0.7
            skipped=Mock()
            assert fallback(args,result(),skipped) is None
            skipped.assert_not_called()
            release.set()
            assert slots.acquire(timeout=1)
            slots.release()
    finally:release.set()
    print("PASS Fast useful results return early, lone calls time out and outstanding work stays bounded")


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
        return Mock(return_value={"success":True,"data":{"web":[{"url":x,"title":"Data engineering jobs","description":"Source"} for x in rows]}})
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
        return {"success":True,"data":{"web":[{"url":gh if query.startswith("!yh") else lv,"title":"Engineering jobs"}]}}
    token=profile.set("q")
    try:
        scoped_result=w.execution.fallback_search({"query":"public engineering jobs"},empty,scoped,scoped)
        assert scoped_result and len(json.loads(scoped_result)["data"]["web"])==2
        assert profile.get()=="q"
    finally:profile.reset(token)
    print("PASS Both backup providers retain the active profile and isolate worker-local changes")
    check_search(w.execution)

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

    # Compare with the single-source path at a fixed wall clock. The feed clock
    # may differ, and expiry applies only to pending approvals.
    history=w.continuity
    cases=[("held",1,False),("cancelled",1,False),("expired",1,False),
           ("interrupted",1,False),("pending",-1,False),("pending",0,False),
           ("pending",1,True),("uncertain",-1,True),("sending",-1,True),
           ("verified",-1,True),("waiting",-1,True),("unknown",-1,True),
           (None,-1,True)]
    def source(i):return f"https://fixture.example/jobs/{i:05d}"
    urls=[]
    expected=[]
    with w.db() as c:
        for i,(state,offset,blocks) in enumerate(cases):
            ident=f"fixture-{i}"
            if state:
                c.execute("INSERT INTO approvals(id,state,expires) VALUES(?,?,?)",(ident,state,now+offset))
            c.execute("INSERT INTO action_identity VALUES(?,?,?)",(history.target(source(i)),ident,now))
            urls.extend([source(i),source(i)+"?utm_medium=email"])
            expected.extend([blocks,blocks])
        # A cancelled identity still has an exact write, not a ban on its aliases.
        c.execute("INSERT INTO job_writes(id,source) VALUES('literal',?)",(source(1),))
        expected[2]=True
        c.execute("INSERT INTO job_writes(id,source) VALUES('invalid','bad-url')")
        urls.extend(["bad-url","other-invalid",source(7)+"?id=2",source(7).replace("fixture","other")])
        expected.extend([True,False,False,False])
    with w.db(readonly=True) as c,patch.object(time,"time",return_value=now):
        assert list(history.seen_many(c,[]))==[]
        assert [history.seen(c,u) for u in urls]==expected
        assert list(history.seen_many(c,iter(urls*40)))==expected*40
    print("PASS Batched history preserves ambiguity, missing approvals, expiry boundaries, aliases and literal writes")

    # Force two full batches of previously written roles before the first hit.
    with w.db() as c:
        c.executemany("INSERT INTO public_roles VALUES('lever','fixture',?,'Quasar Engineer','India','{}',?)",
                      ((source(i),now+10) for i in reversed(range(1000,2500))))
        c.executemany("INSERT INTO job_writes(id,source) VALUES(?,?)",
                      ((f"write-{i}",source(i)) for i in range(1000,1320)))
    def scalar(c,sources):return (history.seen(c,u) for u in sources)
    with patch.object(history,"seen_many",scalar):
        reference=w.discovery.ranked_roles(w,"Quasar Engineer India",now)
    statements=[]
    with w.db(readonly=True) as c:
        c.set_trace_callback(statements.append)
    try:
        actual=w.discovery.ranked_roles(w,"Quasar Engineer India",now)
    finally:
        c.set_trace_callback(None)
    assert actual==reference
    assert [item["url"] for _,_,item in actual[1]]==[source(i) for i in range(1320,1480)]
    lookups=[s for s in statements if "action_identity" in s or "job_writes" in s]
    assert 0<len(lookups)<=6,len(lookups)
    print("PASS Ranking preserves exact order across skipped batches and stops querying at 160 eligible roles")
