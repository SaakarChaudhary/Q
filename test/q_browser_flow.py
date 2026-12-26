"""Exercise private Telegram selection, approval, and real Chromium with only synthetic HTTP."""
import base64,hashlib,json,shutil,sqlite3,tempfile,time
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load


def check_navigation(root,site):
    """All browser requests stay in this synthetic transport, including failed cases."""
    host="https://reader.example.org"
    start=host+"/index"
    details=host+"/reports/42"
    guide=host+"/guide"
    calls=[]
    pages={
        start:r"""<title>Portal</title><nav><a href="/guide">Guide</a></nav>
        <main aria-label="Reports"><form method=get action="/reports">
        <span id=region>Work</span><span id=label>email</span>
        <input aria-labelledby="region label" name=email value=DO_NOT_EXPORT required>
        <input type=hidden name=csrf value=PRIVATE_CSRF></form>
        <article aria-busy=true><h1>Loading…</h1></article></main>
        <iframe src="/panel"></iframe>
        <a hidden href="/hidden">Hidden</a><a aria-hidden=true href="/ghost">Ghost</a>
        <a href="/disabled" aria-disabled=true>Disabled</a>
        <a href="/download.pdf" download>File</a>
        <a href="/sign-out">Exit</a><a href="/settings">Delete account</a>
        <a href="/foo?token=PRIVATE_LINK">Dashboard</a>
        <a href="/read#part">Section</a><a href="//elsewhere.example.org/a">Other</a>
        <a href="javascript:void(0)">Run</a><a href="/remove" data-method="post">Remove</a>
        <script>
        setTimeout(()=>{
            const card=document.querySelector('article');
            card.innerHTML='<h2>Quarterly report</h2><a href="/reports/42" onclick="fetch(\'/clicked\')">Read more</a>';
            card.removeAttribute('aria-busy');
            document.querySelector('form').insertAdjacentHTML('beforeend',
                '<fieldset><legend>Filters</legend><label>City<select name=city><option value=PRIVATE_ID>Delhi</option></select></label></fieldset>');
        },3500);
        </script>""",
        host+"/panel":"""<div id=widget></div><script>
            document.getElementById('widget').attachShadow({mode:'open'}).innerHTML=
            '<span id=label>Department</span><button role=combobox aria-labelledby=label aria-required=true disabled></button>'+
            '<a href="/help" aria-label="Help center"><span>?</span></a>';
            </script>""",
        details:"""<div role=heading aria-level=3>Totals</div><a href="/guide">Next page</a>
            <script>fetch('/changed',{method:'POST'}).catch(()=>{});
            fetch('/logout').catch(()=>{});fetch('/data').then(r=>r.text()).then(t=>{
                document.body.insertAdjacentHTML('beforeend','<p role=status>'+t+'</p>')})</script>""",
        host+"/data":"Report ready",
        guide:"""<title>Guide</title><h1>Directory</h1><a href="/index">Previous</a>
            <a href="/barrier">Private</a><a href="/jump">Jump</a>
            <a href="/about">About</a><a href="/about">About</a>
            <table><caption>Directory</caption><tr><th>Office</th><th>City</th></tr></table>""",
        host+"/about":"<nav>"+("Menu "*900)+"</nav><main><h1>About the team</h1></main>",
        host+"/barrier":"<input type=password>",
        host+"/waiting":'<main aria-busy=true><a href="/guide">Guide</a><p role=status>Loading</p></main>',
    }
    def transport(origin,req,body):
        assert origin==host and req["method"]=="GET" and not body
        url=req["url"]
        calls.append(url)
        if url==host+"/jump":
            return dict(status=302,headers={"location":host+"/logout"},body="")
        assert url in pages,url
        return dict(status=200,headers={"content-type":"text/html; charset=utf-8"},
                    body=base64.b64encode(pages[url].encode()).decode())

    def read(url,**options):
        return site.run(root,dict(url=url,public=True,**options),transport)

    view=read(start)
    assert calls==[start,host+"/panel"] and view["settled"]
    assert view["navigation"]["links"]==[[details,"Quarterly report — Read more"],
                                         [guide,"Guide"],[host+"/help","Help center"]],view["navigation"]
    assert view["headings"]==[dict(level=2,text="Quarterly report")]
    assert dict(role="main",label="Reports") in view["landmarks"]
    assert view["forms"][0]["controls"][0]["label"]=="Work email"
    fields={x["label"]:x for x in view["controls"]}
    assert fields["Department"]["disabled"] and fields["Department"]["required"]
    assert fields["City"]["options"]==["Delhi"] and fields["City"]["group"]=="Filters"
    assert not any(secret in json.dumps(view) for secret in ("PRIVATE_CSRF","DO_NOT_EXPORT","PRIVATE_LINK","PRIVATE_ID"))
    print("PASS Delayed hydration, accessible names, shadow frame and contextual links without field values")

    calls.clear()
    result=read(start,follow=[details,guide])
    assert calls==[start,host+"/panel",details,host+"/data",guide],calls
    assert result["url"]==guide and result["title"]=="Guide"
    assert result["tables"]==[dict(label="Directory",headers=["Office","City"])]
    assert result["navigation"]["visited"]==[start,details,guide]
    assert result["navigation"]["links"]==[[host+"/barrier","Private"],[host+"/jump","Jump"],[host+"/about","About"]]

    def blocked(path,kind="manual",**options):
        calls.clear()
        try:read(guide,follow=path,**options)
        except site.HumanStep as exc:assert exc.kind==kind,(path,exc.kind)
        else:raise AssertionError(("Unexpected read",path))
    for invalid in (["https://other.example.org/guide"],[host+"/signOut"],[host+"/%64elete"],
                    [host+"/a?key=secret"],[guide],[start,details,host+"/one",host+"/two"],
                    [{"script":"document.body.click()"}],"javascript:alert(1)"):
        blocked(invalid)
        assert not calls
    blocked([start],account_check=True)
    assert not calls
    try:site.run(root,dict(url=guide,follow=[start],post=guide,verify_url=guide),transport)
    except site.HumanStep as exc:assert exc.kind=="manual"
    else:raise AssertionError("Combined read path and submission")
    assert not calls
    blocked([details])
    assert calls==[guide]
    blocked([host+"/barrier"],"login")
    assert calls==[guide,host+"/barrier"]
    calls.clear()
    try:read(guide,follow=[host+"/jump"])
    except ValueError:pass
    else:raise AssertionError("Followed a redirect outside the selected path")
    assert host+"/logout" not in calls
    calls.clear()
    waiting=read(host+"/waiting")
    assert not waiting["settled"] and waiting["status"]==["Loading"]
    assert not waiting["navigation"]["links"] and calls==[host+"/waiting"]
    print("PASS Only visible selected GETs, bounded paths, no clicks, off-site hops, redirects or writes")

    calls.clear()
    def private(origin,req,body):
        assert req["headers"].get("cookie")=="fixture=reader"
        return transport(origin,req,body)
    cookie=dict(name="fixture",value="reader",domain="reader.example.org",path="/",secure=True)
    site.write_state(root,host,dict(cookies=[cookie]),time.time()+3600)
    view=site.run(root,dict(url=guide,follow=[host+"/about"]),private)
    assert calls==[guide,host+"/about"] and "fixture=reader" not in json.dumps(view)
    assert view["truncated"] and len(view["text"])==4200 and view["main_text"]=="About the team"
    print("PASS A private read preserves the session and surfaces main content beyond a long menu")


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
    check_navigation(h,w.site)

with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch("socket.socket.connect",side_effect=AssertionError):
    check(Path(d))
