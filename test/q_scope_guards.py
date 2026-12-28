"""Offline SQLite and Chromium fixtures for scoped exceptions and application dispatch."""
import json
import os
import sqlite3
from jarvis_work_audit import PLUGIN,load
import sys

execution=load("execution",PLUGIN/"execution.py")
goals=load("goals",PLUGIN/"goals.py")
campaign=load("campaign",PLUGIN/"campaign.py")


def ledger():
    c=sqlite3.connect(":memory:")
    c.row_factory=sqlite3.Row
    goals.schema(c)
    campaign.schema(c)
    c.executescript("""
        CREATE TABLE work(id PRIMARY KEY,revision,worker,origin,status,expires);
        CREATE TABLE shortlist(task,stage);
        INSERT INTO work VALUES('a',1,'first','q','waiting',500),('b',1,'second','q','running',500);
    """)
    scope=("a",1,"first","screen","role-1","duration=6")
    assert execution.bind_exception(c,*scope,expires=200,now=100)
    assert execution.exception_applies(c,*scope,now=101)
    for i,value in enumerate(("b",2,"second","submit","role-2","duration=7")):
        other=list(scope)
        other[i]=value
        assert not execution.exception_applies(c,*other,now=101)
    assert not execution.exception_applies(c,"b",1,"second",*scope[3:],now=101)
    assert not execution.exception_applies(c,*scope,now=200)
    c.execute("UPDATE work SET revision=2 WHERE id='a'")
    assert not execution.exception_applies(c,*scope,now=101)
    assert not execution.bind_exception(c,*scope,expires=200,now=101)
    print("PASS Exact exception scope, other workers, expiry and stale revisions")

    def application(task,revision,label,title):
        source=f"https://{task}.example/jobs/123"
        c.execute("INSERT INTO goals(task,target,metric,unit) VALUES(?,2,'applications','roles')",(task,))
        assert goals.insert(c,task,dict(label=label,source=source),"candidate",None,100)
        return dict(id=task,task=task,revision=revision,mid="1",payload=json.dumps(dict(
            employer=label,source=source,action="web_form",cv_pdf=True,title=title)))
    a=application("a",2,"Example Ltd","Data Engineer")
    b=application("b",1,"Example Inc.","DATA  Engineer")
    assert goals.reserve(c,a,101)
    assert not goals.reserve(c,b,102)
    goals.settle(c,None,a,"uncertain",None,103)
    assert not goals.reserve(c,b,104)
    goals.settle(c,None,a,"verified","receipt",105)
    assert not goals.reserve(c,b,106)
    other=dict(b,payload=json.dumps(dict(json.loads(b["payload"]),title="Analyst")))
    assert goals.reserve(c,other,107)
    goals.settle(c,None,other,"verified","receipt",108)
    assert c.execute("SELECT count(*) FROM goal_items WHERE receipt IS NOT NULL").fetchone()[0]==1
    assert c.execute("SELECT stage FROM goal_items WHERE task='b'").fetchone()[0]=="uncertain"
    role,ref=goals.vacancy_keys("example","Designer","R-123")
    c.execute("INSERT INTO vacancy_claims VALUES(?,?,?)",("prior",role,ref))
    assert goals.vacancy_taken(c,*goals.vacancy_keys("example","Designer II","r-123"))
    assert goals.vacancy_taken(c,*goals.vacancy_keys("example","Designer"))
    assert not goals.vacancy_taken(c,*goals.vacancy_keys("example","Designer","R-456"))
    assert not goals.vacancy_taken(c,*goals.vacancy_keys("another","Designer","R-123"))
    print("PASS Two boards, one vacancy, uncertain dispatch, separate role and duplicate receipt")


def browser():
    worker=load("page_worker",PLUGIN/"page_worker.py")
    site="https://board.example"
    url=site+"/apply"
    spec=dict(url=url,post=url,application="Engineer",public=True,expected="Application received",
              values=dict(city="East",email="fixture@example.org"))
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv("Q_TEST_CHROMIUM"),args=["--disable-background-networking"])
        page=browser.new_page(service_workers="block")
        page.route("**/*",lambda r:r.fulfill(body="<body></body>",content_type="text/html") if
                   r.request.url==url and r.request.method=="GET" else r.abort())
        page.goto(url)
        def prepare(script=""):
            page.set_content("""<h1>Engineer</h1><form method=post action=/apply>
                <input name=city><input name=email><button>Apply</button></form>"""+script)
            return worker.prepare(page,spec,site,worker.ACK,[False])
        def held(fn):
            try:fn()
            except worker.Pause as error:assert str(error)=="manual"
            else:raise AssertionError("Changed form accepted")
        held(lambda:prepare("""<script>document.forms[0].email.onblur=()=>{
            document.forms[0].city.value='West'}</script>"""))
        _,form,_,values=prepare()
        worker.recheck(page,form,spec,site,values,False)
        page.eval_on_selector("h1","x=>x.textContent='Analyst'")
        held(lambda:worker.recheck(page,form,spec,site,values,False))
        page.eval_on_selector("h1","x=>x.textContent='Engineer'")
        page.eval_on_selector("[name=city]","x=>{x.hidden=true;x.value='West'}")
        held(lambda:worker.recheck(page,form,spec,site,values,False))
        browser.close()
    print("PASS Autofill, late title change and hidden field drift hold before submission")


if __name__=="__main__":
    ledger()
    if "--browser" in sys.argv:browser()
