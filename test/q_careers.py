"""Public job-page renderer policy, integration and no-write checks. No network."""
from types import SimpleNamespace
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load
import json,shutil,tempfile
from pathlib import Path

reader=load("careers_reader",PLUGIN/"careers_reader.py")
role=reader.ORIGIN+"/in/en/job/P-101528/Data-Engineer"
apply=reader.ORIGIN+"/in/en/apply?jobSeqNo=GGXGGZINP101528ENIN"
assert reader.kind(role)=="listing" and reader.kind(apply)=="application"
for url in (role+"?auth=a",apply+"&user=foo",reader.ORIGIN+"/in/en/login",role.replace(".com/",".com.invalid/"),
            role.replace("https:","http:"),apply+"#part",apply+"%0a",role.replace("https://","https://a@")):
    assert not reader.kind(url)
assert reader.same_page(apply,apply+"&step=1&stepname=profile")
for dest in (apply+"&email=x",apply+"&jobSeqNo=other",apply+"&step=1&step=2",apply+"x",role):
    assert not reader.same_page(apply,dest)
print("PASS Exact job binding survives a form step and rejects changed IDs and private links")
assert reader.allowed(reader.ORIGIN+"/widgets","POST","xhr",dict(ddoKey="canvasGetWidgetContent",pageName="job"))
assert reader.allowed("https://cdn.phenompeople.com/a.js","GET","script")
assert not reader.allowed("https://evil.example/a.js","GET","script")
for path,body in (("/widgets",dict(ddoKey="submitApplication")),("/widgets",dict(ddoKey="canvasGetWidgetContent",email="x")),
                  ("/applySubmit",{}),("/login",{}),("/upload",{}),("/widgets",None)):
    assert not reader.allowed(reader.ORIGIN+path,"POST","xhr",body)
print("PASS Public rendering allows page configuration and disallows submissions, logins and uploads")
with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)):
    h=Path(tmp)/".hermes"
    shutil.copytree(PLUGIN,h/"jarvis-work")
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    plugin=load("fixture",PLUGIN/"__init__.py")
    plugin.identity=lambda:("q","777","1")
    w=plugin.work
    def render(cmd,**kwargs):
        assert "--read-only" in cmd and "-v" not in cmd and "--mount" not in cmd
        data=json.loads(kwargs["input"])
        assert set(data)=={"url"} and data["url"] in (role,apply)
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(available=True,view=reader.kind(data["url"]),
            read_only=True,text="Data Engineer",status=200,links=[[apply,"Apply Now"]],fields=[{"label":"Name","required":True}])))
    with patch.object(w.site.subprocess,"run",side_effect=render),patch.object(w.site,"connect",side_effect=AssertionError):
        for action,url in [("site_read",role),("public_page",apply)]:
            assert json.loads(plugin.handle(dict(action=action,url=url)))["untrusted_page"]["read_only"]
        task=w.create("q",dict(title="Check employer",source_id="check",instructions="Inspect",
                     links=[dict(kind="site",id=apply)]),"777","1")
        assert w.coord.linked_context(w,w.claim(task["id"]))[0]["untrusted_page"]["view"]=="application"
        with w.db() as c:
            assert not c.execute("select * from approvals").fetchone()
    partial=SimpleNamespace(returncode=0,stdout=json.dumps(dict(available=False,incomplete=True,status=200)))
    denied=SimpleNamespace(returncode=0,stdout=json.dumps(dict(available=False,status=403)))
    with patch.object(w.site.subprocess,"run",side_effect=[partial,denied]) as browser:
        result=json.loads(plugin.handle(dict(action="public_page",url=role)))
        assert browser.call_count==2 and "HTTP 403" in result["error"]
    with patch.object(w.site.subprocess,"run",return_value=denied) as browser:
        result=json.loads(plugin.handle(dict(action="site_read",url=apply)))
        assert browser.call_count==1 and "HTTP 403" in result["error"]
    print("PASS One retry for an incomplete render, no retries after an access denial")
    assert not w.site.careers_view("https://example.org/jobs")
    print("PASS Chat and background both read the form without a session, Vault access or write approval")
    import time
    now=int(time.time())
    with w.db() as c:
        c.execute("UPDATE work SET title=?,status='completed',due=NULL,evidence=? WHERE id=?",
                  ("Apply to Godrej Agrovet Data Engineer role","external:gmail:"+"a"*64,task["id"]))
        c.execute("INSERT INTO job_writes VALUES(?,?,?,?,?,?)",
                  ("external:gmail:"+"a"*64,task["id"],"godrejagrovet",role,now,"external_confirmed"))
    def status():
        return json.loads(plugin.handle({"action":"job_status"}))
    assert status()["profile"] is None and status()["cases"]==[]
    got=status()["external_confirmations"][0]
    assert got["source"]==role and got["submitted_by_q"] is False and got["screening_received_at"] is None
    with w.db() as c:
        c.execute("INSERT INTO journal VALUES(?,?,?,?,?)",(task["id"],1,"screening_confirmed","external:gmail:"+"b"*64,now+60))
    assert status()["external_confirmations"][0]["screening_received_at"]==now+60
    def context(message,platform="telegram"):
        return (plugin.before_turn(platform=platform,user_message=message,session_id="one",turn_id="one") or {}).get("context","")
    for message in ("What happened to Godrej?", "Did you submit the Agrovet application?", "apply to P-101528"):
        note=context(message)
        assert "external_confirmed" in note and "P-101528" in note and "screening_received_at" in note
        assert "external:gmail" not in note
    assert "P-101528" not in context("Wassup") and "P-101528" not in context("Godrej","cron")
    with patch.object(plugin,"identity",side_effect=ValueError):
        assert "P-101528" not in context("Godrej")
    print("PASS Verified external application and screening surface without an active search, only for the private owner")

site=load('public_site',PLUGIN/'site.py')
tenant='https://sample.wd5.myworkdayjobs.com'
asset=dict(url='https://wd5.myworkdaycdn.com/wday/asset/candidate-experience-jobs/cx-jobs.min.js',
           resource='script',method='GET',body='')
assert site.workday_asset(tenant,{'public':True},asset)=='https://wd5.myworkdaycdn.com'
for case in [dict(asset,method='POST'),dict(asset,resource='xhr'),dict(asset,url=asset['url']+'?private=123'),
             dict(asset,url=asset['url'].replace('.com/','.com.example/')),dict(asset,body='payload')]:
    assert not site.workday_asset(tenant,{'public':True},case)
assert not site.workday_asset(tenant,{},asset)
assert not site.workday_asset(tenant,{'public':True,'post':tenant+'/submit'},asset)
assert not site.workday_asset('https://sample.example',{'public':True},asset)
print('PASS Only anonymous public Workday pages may load allowlisted presentation assets')
vendor='https://www.myworkday.com/wday/asset/uic-shared-vendors/'
for name in ('shared-vendors.min.js','2.390.0/shared-vendors.min.js'):
    assert site.workday_asset(tenant,{'public':True},dict(asset,url=vendor+name))=='https://www.myworkday.com'
assert not site.workday_asset(tenant,{'public':True},dict(asset,url=vendor+'2.390.0/other.js'))
assert not site.workday_asset(tenant,{'public':True},dict(asset,url=vendor+'shared-vendors.min.js?state=private'))
regional=vendor.replace("www.", "wd5.")+"shared-vendors.min.js"
assert site.workday_asset(tenant,{'public':True},dict(asset,url=regional))=="https://wd5.myworkday.com"
for other in (regional.replace('wd5.','wd2.'),regional+'?id=42',regional.replace('.com/','.com.evil/')):
    assert not site.workday_asset(tenant,{'public':True},dict(asset,url=other))
assert not site.workday_asset(tenant,{},dict(asset,url=regional))
print('PASS Workday vendor scripts retain exact path, version and query constraints')

labels='https://www.myworkdaycdn.com/wday/asset/candidate-experience-jobs/'
for ver in ('','2026.50.40/'):
    url=labels+ver+'compiled-lang/cxs_account_creation/en-US.json'
    query=dict(asset,url=url,resource='fetch')
    assert site.workday_asset(tenant,{'public':True},query)=='https://www.myworkdaycdn.com'
    for bad in [dict(query,body="private"),dict(query,method="POST"),dict(query,url=url+'?callback=foo'),
                dict(query,url=url.replace('compiled-lang','employee')),dict(query,url=url.replace('.json','.js'))]:
        assert not site.workday_asset(tenant,{'public':True},bad)
    assert not site.workday_asset(tenant,{'public':False},query)
    assert not site.workday_asset(tenant,{'public':True,'post':tenant+'/send'},query)
print('PASS Anonymous Workday translation resources are limited to supported public locale paths')
