"""Signed-in fixture. No internet traffic and no real user session."""
from pathlib import Path
import os
import tempfile,sys,time,base64,importlib.util
from unittest.mock import patch
from urllib.parse import urlsplit

module=Path(__file__).resolve().parents[1]/"hermes/plugins/jarvis-work/site.py"
if os.environ.get("Q_CHECK_INSTALLED")=="1":
    module=Path.home()/".hermes/jarvis-work/site.py"
spec=importlib.util.spec_from_file_location("qsite",module)
site=importlib.util.module_from_spec(spec)
spec.loader.exec_module(site)
host="https://example.org"
def reply(html,code=200):
    return dict(status=code,headers={"content-type":"text/html"},
                body=base64.b64encode(html.encode()).decode())
with tempfile.TemporaryDirectory() as d:
    root=Path(d)
    site.write_state(root,host,dict(cookies=[dict(domain="example.org",name="qtest",value="placeholder",
                    path="/",expires=-1,httpOnly=True,secure=True,sameSite="Strict")]),time.time()+120)
    state=site.locations(root,host)[1]
    assert b"placeholder" not in state.read_bytes()
    print("PASS encrypted site session")
    calls=[]
    def mock(host,r,b):
        assert r["headers"].get("cookie")=="qtest=placeholder"
        calls.append((r["method"],urlsplit(r["url"]).path))
        if len(calls)==1:
            return reply("Retry",503)
        if r["method"]=="POST":
            assert b==b"note=Test"
            return reply("<p>Accepted</p>")
        if r["url"].endswith("/receipt"):
            return reply("<div>Confirmed fixture 42</div>" if ("POST","/submit") in calls else "<div>No results yet</div>")
        return reply('<title>Form</title><form method=post action="/submit"><input name="note"><button>Send</button></form>')
    read=site.run(root,{"url":host+"/form"},mock)
    assert read["forms"][0]["fields"]==["note"] and len(calls)==2
    print("PASS authenticated form discovery with read recovery")
    args=site.validate(dict(url=host+"/form",post=host+"/submit",fields='{"note":"Test"}',expected="Confirmed fixture 42",verify_url=host+"/receipt"))
    result=site.run(root,args,mock)
    assert result["verified"] and sum(k=="POST" for k,path in calls)==1
    print("PASS form submission once plus destination readback")
    try:site.run(root,args,mock)
    except ValueError:pass
    else:raise AssertionError("Stale confirmation permitted a repeat")
    assert sum(k=="POST" for k,path in calls)==1
    print("PASS existing confirmation stops a repeat before submission")
    calls.clear()
    calls.append(("GET","/initial"))
    def drop(host,r,b):
        result=mock(host,r,b)
        if r["method"]=="POST":raise TimeoutError()
        return result
    try:site.run(root,args,drop)
    except ValueError as e:assert "uncertain" in str(e)
    else:raise AssertionError("Missing write ambiguity")
    assert sum(k=="POST" for k,path in calls)==1
    print("PASS lost receipt does not resend")
    try:site.run(root,dict(args,post="https://example.net/submit"),mock)
    except ValueError:pass
    else:raise AssertionError("Cross-origin write")
    print("PASS different origin blocked")
    application=dict(url=host+"/apply",post=host+"/apply",verify_url=host+"/applications",
        expected="Application received — Engineer",application="Engineer",
        values=dict(name="Fixture",email="demo@example.org",resume_url="https://files.example/test"))
    writes=[]
    consent=[True]
    def vacancy(_,req,body):
        if req["url"].endswith("/applications"):
            return reply('<main><meta charset="utf-8">Application received — Engineer</main>' if writes else "No applications")
        if req["method"]=="POST":
            writes.append(body)
            return reply("Success")
        return reply('<main>Engineer demo@example.org</main><form method="post" action="/apply"><input type="email" name="email"><input name="name"><input type="url" name="resume_url"><button>Apply</button></form>'+("I agree to terms" if consent[0] else ""))
    try:site.run(root,application,vacancy)
    except site.HumanStep:pass
    else:raise AssertionError("Consent screen accepted")
    assert not writes
    consent[0]=False
    assert site.run(root,application,vacancy)["verified"] and len(writes)==1
    print("PASS Consent held, ordinary form verified from a fresh page")
    import hashlib,base64,json
    resume=b"%PDF-1.4\n"+b"temporary fixture\n"*8000+b"%%EOF"
    def app(role):
        return reply('<main>Engineer</main><form method="post" enctype="multipart/form-data" action="/apply"><input type="email" name="email"><input name="name"><input name="cv" type="file" required><button>Apply</button></form>'
                     '<a href="https://recruiting.example/role/123">Apply Now</a>'
                     '<a href="https://recruiting.example/role/456?token=private">Apply</a>'
                     '<a href="https://other.example/login">Sign in</a>')
    received=[]
    def file_form(_,r,b):
        if r["method"]=="GET":return app("Engineer")
        received.append(b)
        return reply("<h1>Thanks for applying</h1>")
    public_spec=dict(url=host+"/apply",public=True,application="Engineer",inline=True,post=host+"/apply",verify_url=host+"/apply",
                 expected="Application received",values=dict(name="Fixture",email="demo@example.org"),pdf_field="cv",
                 pdf_sha256=hashlib.sha256(resume).hexdigest(),pdf_bytes=base64.b64encode(resume).decode())
    inspected=site.run(root,dict(public=True,url=host+"/apply"),file_form)
    assert inspected["forms"][0]["files"][0]["name"]=="cv" and not received
    assert inspected["external_application_links"]==["https://recruiting.example/role/123"]
    assert all("recruiting.example" not in url for url,label in inspected["links"])
    print("PASS Offsite apply references are visible but never trusted form destinations")
    print("PASS Public browser inspection discovers a required CV without login or upload")
    assert site.public_origin(host+"/apply?jobSeqNo=PUBLIC-ID")==host
    for unsafe in ("/apply?token=example","/apply?jobId=a&token=value","/apply?jobId=a#frag"):
        try:site.public_origin(host+unsafe)
        except ValueError:pass
        else:raise AssertionError("Private query accepted")
    print("PASS Only public job identifiers allowed in browser read queries")
    for prompt,allow in [(dict(public_spec,pdf_sha256="bad"),True),(public_spec,False)]:
        try:site.run(root,prompt,file_form,before_post=lambda:allow)
        except ValueError:pass
        else:raise AssertionError("Unapproved PDF submitted")
    assert not received
    print("PASS Changed PDF and withdrawn permission both stop before dispatch")
    result=site.run(root,public_spec,file_form,before_post=lambda:True)
    assert result["verified"] and result["confirmation"]=="inline" and len(received)==1 and resume in received[0]
    print("PASS One exact PDF sent and inline employer receipt verified")
    staged=[]
    def wizard(_,r,b):
        if r["method"]=="POST":
            staged.append(b)
            return reply("<h1>Thanks for applying</h1>")
        return reply("""<h1>Engineer</h1><form method=post enctype="multipart/form-data" action="/apply">
        <section id=one><input name=name><input name=cv type=file required><button type=button
        onclick="document.getElementById('two').hidden=false;this.parentElement.hidden=true">Next</button></section>
        <section id=two hidden><input name=email role=combobox><div role=option>demo@example.org</div>
        <button>Apply</button></section></form>""")
    assert site.run(root,public_spec,wizard,before_post=lambda:True)["verified"] and len(staged)==1
    print("PASS A two-step local form with autocomplete posts exactly once")
    employer="https://example.wd5.myworkdayjobs.com"
    def registration(origin,req,body):
        assert origin==employer and req["method"]=="GET" and not body
        assert "cookie" not in req["headers"]
        return reply("""<input type=email value="fixture@example.org">
            <input type=password><input type=password>
            <label><input type=checkbox>I consent to recruitment</label>
            <button>Create Account</button>""")
    check=site.run(root,dict(url=employer+"/jobs/job/role_AP-12345/apply/autofillWithResume",
                             public=True,account_check=True),registration)
    assert check=={"gate":"signup_consent"}
    print("PASS Workday consent detection returns only the gate with no cookies, credentials or writes")

    probe=dict(url=employer+"/jobs/job/role_AP-12345/apply/autofillWithResume",public=True,account_check=True)
    def delayed(html):
        def transport(origin,req,body):
            assert origin==employer and req["method"]=="GET" and not body and "cookie" not in req["headers"]
            return reply(html)
        return site.run(root,probe,transport)
    assert delayed("""<h1>Careers</h1><script>
        setTimeout(()=>document.body.innerHTML='<input type=password>',900)
        </script>""")=={"gate":"sign_in"}
    assert delayed("""<input type=password><input type=password><button>Create Account</button>
        <script>setTimeout(()=>document.body.insertAdjacentHTML('beforeend',
        '<label><input type=checkbox>I consent to recruitment</label>'),850)</script>""")=={"gate":"signup_consent"}
    assert delayed("<h1>Careers</h1>")=={"gate":"unknown"}
    print("PASS A delayed Workday login or consent control wins over early page text, and empty shells stay unknown")

    outages=[]
    def offline(origin,req,body):
        outages.append(req["method"])
        return reply("Service unavailable",503)
    try:site.run(root,dict(url=host+"/job",public=True),offline)
    except OSError:pass
    else:raise AssertionError("Public outage must reach the scheduled retry queue")
    assert outages==["GET","GET"]
    print("PASS A persistent public outage is retryable after bounded browser reads")
    wall=[]
    def challenge(_,r,b):
        wall.append(r["method"])
        return reply("<title>Security Check</title>",429)
    try:site.run(root,dict(url=host+"/apply",public=True),challenge)
    except site.HumanStep as exc:assert exc.kind=="challenge"
    else:raise AssertionError("Challenge skipped")
    assert wall==["GET"]
    print("PASS A real verification barrier pauses without repeated requests")

    # A delayed frame hosts a custom component. Its final button uses a JS
    # listener, so requestSubmit alone would miss both the review and receipt.
    observed=[]
    def framed(_,r,b):
        if r["method"]=="POST":
            observed.append(b)
            return reply("<h2>Thanks for applying</h2>")
        if r["url"]==host+"/apply":
            return reply('<h1>Engineer</h1><iframe src="/embedded"></iframe>')
        assert r["url"]==host+"/embedded"
        return reply("""<div id=widget></div>
          <script>
          setTimeout(()=>{
            const box=document.getElementById('widget').attachShadow({mode:'open'});
            box.innerHTML='<form action=/apply method=post enctype="multipart/form-data">'+
              '<input name=name><input type=file name=cv required>'+
              '<button type=button>Next</button></form>';
            const f=box.querySelector('form');
            f.querySelector('button').onclick=e=>{
              e.target.remove();
              setTimeout(()=>{
                f.insertAdjacentHTML('beforeend','<input name=email required role=combobox aria-controls=choices>'+
                  '<div role=option>demo@example.org</div><div id=choices><div role=option>demo@example.org</div></div>'+
                  '<button type=button>Review</button>');
                f.querySelector('button').onclick=e=>{
                  e.target.remove();
                  f.insertAdjacentHTML('beforeend','<button type=button>Submit application</button>');
                  f.querySelector('button').onclick=async()=>{
                    const res=await fetch('/apply',{method:'POST',body:new FormData(f)});
                    box.innerHTML=await res.text();
                  }
                };
              },450);
            }
          },850)
          </script>""")
    info=site.run(root,dict(url=host+"/apply",public=True),framed)
    assert info["forms"][0]["fields"]==["name"] and not observed
    assert site.run(root,public_spec,framed,before_post=lambda:True)["verified"]
    assert len(observed)==1 and resume in observed[0]
    print("PASS Delayed same-site frame, shadow root, scoped picker, review and JS-only submit")

    def step_screen(_,r,b):
        if r["method"]=="POST":observed.append(b)
        return reply("""<h1>Engineer</h1><form method=post action=/apply enctype="multipart/form-data">
          <input name=name><input name=email><input name=cv type=file>
          <button type=button onclick="this.remove();document.getElementById('review').hidden=false">Review</button>
          <section hidden id=review>"""+review+"""<button>Submit</button></section></form>""")
    for review,reason in [("I certify the above","manual"),("Verify you are human","challenge"),
                          ("<button>Apply</button>","manual"),('<input type=password>',"login")]:
        try:site.run(root,public_spec,step_screen,before_post=lambda:True)
        except site.HumanStep as ex:assert ex.kind==reason,(reason,ex.kind)
        else:raise AssertionError("Unsafe review skipped")
    assert len(observed)==1
    print("PASS Late certification, verification, ambiguous buttons and sign-in all stop before dispatch")

    def component(_,r,b):
        assert r["method"]=="GET"
        return reply("""<div id=wizard data-automation-id=jobPostingPage></div>
          <script>document.getElementById("wizard").attachShadow({mode:'open'}).innerHTML=
          '<button role=combobox data-automation-id=school aria-label="School" aria-required=true></button>'+
          '<button>Save and Continue</button>'</script>""")
    view=site.run(root,dict(url=host+"/apply",public=True),component)
    assert view["workflow"]==dict(platform="workday",actions=["Save and Continue"],
        fields=[dict(name="school",label="School",type="combobox",required=True)])
    print("PASS Workday-style custom controls are discoverable without treating them as an approved form")
