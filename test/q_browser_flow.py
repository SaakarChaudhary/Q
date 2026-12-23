"""Exercise private Telegram selection, approval, and real Chromium with only synthetic HTTP."""
import base64,hashlib,json,shutil,sqlite3,tempfile,time
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load

def check(root):
    h=root/".hermes"
    q=h/"profiles/q"
    docs=q/"cache/documents"
    docs.mkdir(parents=True)
    (q/"config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,h/"jarvis-work")
    plugin=load("plugin",PLUGIN/"__init__.py")
    w=plugin.work
    pdf=b"%PDF-1.4\n"+b"Synthetic resume\n"*4800+b"%%EOF"
    file=docs/"Sample_Resume.pdf"
    file.write_bytes(pdf)
    with sqlite3.connect(q/"state.db") as c:
        c.executescript("CREATE TABLE sessions(id,source); CREATE TABLE messages(session_id,role,content); INSERT INTO sessions VALUES(1,'telegram')")
        c.execute("INSERT INTO messages VALUES(1,'user',?)",(file.name,))
    source=Obj(platform=Obj(value="telegram"),chat_type="dm",chat_id="777",user_id="777",profile="q",is_bot=False)
    gateway=Obj(_is_user_authorized_for_source=lambda *a,**k:True)
    address="https://example.org"
    sent={"777:40":{"ts":int(time.time())-30,"t":"Job openings\n- Example — Engineer, City. [Listing](https://example.org/jobs/1)"}}
    plugin.sent=lambda origin:sent
    def event(mid,msg,reply=None,body=""):
        return plugin.incoming(Obj(source=source,internal=False,message_id=str(mid),reply_to_message_id=reply,
            reply_to_is_own_message=bool(reply),reply_to_text=body,text=msg),gateway)
    assert "1 unique" in event(41,"apply")["text"]
    task=w.manage("q","777","41",dict(action="list"))[0]["id"]
    job=w.claim(task)
    def review(_):
        return dict(reviews=[dict(identity="example",state="eligible",detail="Fixture")])
    w.finish(job,w.shortlist.run(w,job,3,review))
    plugin.identity=lambda:("q","777","41")
    with patch.object(w.connected,"mailbox",return_value=(None,"fixture")):
        offer=json.loads(plugin.handle(dict(action="job_profile",task=task,account="owner@gmail.com",name="Test Applicant",
                   phone="1234567890",resume="uploaded",roles=["Engineer"],locations=["City"],domains=["example.org"],
                   forms=True,target=1,message="One submission only.")))
    body=offer["show_exactly"]
    assert file.name in body and "Attach this PDF" in body and "No application emails" in body
    sent["777:42"]={"ts":time.time(),"t":body}
    with patch("subprocess.run") as wake:
        assert event(43,"approve","42",body)["action"]=="skip"
        wake.assert_called_once()
        with w.db() as c:
            assert c.execute("SELECT state FROM approvals WHERE id=?",(offer["id"],)).fetchone()[0]=="ready"
    w.operations.process(w)
    received=[]
    def transport(site,req,content):
        assert site==address and req["url"].startswith(address+"/")
        if req["method"]=="POST":
            assert req["url"]==address+"/apply" and pdf in content and b"owner@gmail.com" in content
            received.append(content)
            html="<h1>We have received your application</h1>"
        elif req["url"].endswith("/jobs/1"):
            job={"@type":"JobPosting","title":"Engineer","validThrough":"2099-12-01T00:00:00Z",
                 "hiringOrganization":{"name":"Example","url":address+"/"},"jobLocation":{"address":{"addressLocality":"City"}}}
            html='<script type="application/ld+json">'+json.dumps(job)+'</script><a href="/apply">Apply online</a>'
        else:
            html="""<h1>Engineer</h1><form method="post" action="/apply" enctype="multipart/form-data">
            <input name="full_name" required><input name="email" type="email" required>
            <input name="phone" type="tel"><textarea name="message"></textarea>
            <input name="resume" type="file" required><button>Apply</button></form>"""
        return dict(status=200,headers={"content-type":"text/html"},body=base64.b64encode(html.encode()).decode())
    original=w.site.run
    with patch.object(w.site,"request",side_effect=transport),patch.object(w.site,"run",side_effect=lambda root,spec,**k:original(root,spec,transport,**k)):
        w.campaign.tick(w)
        assert not received
        w.operations.process(w)
        w.campaign.tick(w)
        w.operations.process(w)
    latest=w.manage("q","777","44",dict(action="get",id=task))
    assert len(received)==1 and latest["quantity"]["confirmed"]==1 and latest["status"]=="completed",latest["quantity"]
    print("PASS Telegram shortlist to one approved browser upload, confirmed once with no public CV link")

    # A one-off application uses the approved upload and a single site. Run
    # the actual browser twice against this transport, with no live network.
    task=w.create("q",dict(source_id="reconnect",title="Recover application",instructions="Apply with my uploaded CV.",
                     target=1,metric="applications",allow_proposals=["web_form"]),"777","51")["id"]
    site="https://second.example.org"
    posting=site+"/engineer"
    url=site+"/apply"
    candidate=dict(label="Second",source=posting,detail="Engineer")
    w.finish(w.claim(task),dict(state="watch",summary="Review",signal="found",evidence="Fixture",items=[candidate]))
    attempts=[]
    def local(host,request,content):
        assert host==site and request["url"]==url
        attempts.append(request["method"])
        if len(attempts)==1:
            return dict(status=403,headers={},body=base64.b64encode(b"Verify you are human").decode())
        assert "fixture=connected" in str(request["headers"]).lower()
        if request["method"]=="POST":
            assert pdf in content and b"fixture@example.org" in content
            html="<h1>We have received your application</h1>"
        else:
            html="""<h1>Engineer</h1><p>Signed in as fixture@example.org</p>
                <form method="post" action="/apply" enctype="multipart/form-data">
                <input name="full_name" required><input name="email" type="email" required>
                <input name="resume" type="file" required><button>Submit Application</button></form>"""
        return dict(status=200,headers={"content-type":"text/html"},body=base64.b64encode(html.encode()).decode())
    def dispatch(mid):
        with w.db() as c:c.execute("UPDATE work SET due=? WHERE id=?",(int(time.time()),task))
        job=w.claim(task)
        form=dict(action="web_form",employer="Second",source=posting,title="Engineer",url=url,post=url,
                  expected="Application received — Engineer",verify_url=url,fields=json.dumps(
                  {"full_name":"Synthetic Applicant","email":"fixture@example.org"}),resume="uploaded",pdf_field="resume")
        result=dict(plan=dict(step="propose",proposal=form),state="watch",summary="Review",signal="preview",evidence="Fixture")
        w.planner.prepare(w,job,result)
        assert result["_prepared"]
        w.finish(job,result)
        shown=[]
        w.planner.deliver_previews(w,lambda body:shown.append(body) or mid)
        assert len(shown)==1 and ("connected" in shown[0].lower())==(mid=="53")
        with w.db() as c:assert w.operations.confirm(w,c,"q",shown[0],mid,"approve")
        w.operations.process(w)
    with patch.object(w.site,"run",side_effect=lambda root,spec,**k:original(root,spec,local,**k)):
        dispatch("52")
        with w.db() as c:
            assert w.goals.ledger(c,task)[0]["stage"]=="connection"
        assert attempts==["GET"],attempts
        cookie=dict(name="fixture",value="connected",domain="second.example.org",path="/",secure=True)
        w.site.write_state(h,site,dict(cookies=[cookie]),time.time()+3600)
        w.site.locations(h,site)[1].with_suffix(".connected").touch()
        w.batches.reconnect(w)
        w.operations.process(w)
        assert attempts==["GET"]
        dispatch("53")
        w.operations.process(w)
    assert attempts==["GET","GET","POST"],attempts
    with w.db() as c:assert w.goals.context(c,task)["confirmed"]==1
    # A different signed-in account may contain the approved address as a suffix.
    def wrong_account(origin,request,content):
        assert request["method"]=="GET"
        data=local(origin,request,content)
        data["body"]=base64.b64encode(base64.b64decode(data["body"]).replace(
            b"fixture@example.org",b"otherfixture@example.org")).decode()
        return data
    armed=[]
    probe=dict(url=url,post=url,verify_url=url,inline=True,application="Engineer",
               application_account="fixture@example.org",expected="Application received — Engineer",
               values={"full_name":"Synthetic Applicant","email":"fixture@example.org"},pdf_field="resume",
               pdf_bytes=base64.b64encode(pdf).decode(),pdf_sha256=hashlib.sha256(pdf).hexdigest())
    try:original(h,probe,wrong_account,before_post=lambda:armed.append(True))
    except w.site.HumanStep as step:assert step.kind=="manual"
    else:raise AssertionError("Mismatched signed-in account")
    assert not armed
    print("PASS An approved address inside another account cannot arm the form")
    print("PASS Chromium pauses before upload, restores the exact session and posts once after fresh approval")

with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch("socket.socket.connect",side_effect=AssertionError):
    check(Path(d))
