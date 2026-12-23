"""No live search, private owner data or employer writes."""
import json,base64,tempfile,shutil,time,sqlite3
from pathlib import Path
from unittest.mock import patch,Mock
from jarvis_work_audit import PLUGIN,load

with tempfile.TemporaryDirectory() as d, patch.object(Path,"home",return_value=Path(d)):
    h=Path(d)/".hermes"
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\\n")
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
