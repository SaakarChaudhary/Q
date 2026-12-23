"""Exercise private Telegram selection, approval, and real Chromium with only synthetic HTTP."""
import base64,json,shutil,sqlite3,tempfile,time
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

with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch("socket.socket.connect",side_effect=AssertionError):
    check(Path(d))
