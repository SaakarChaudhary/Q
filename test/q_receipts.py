"""Networkless Chromium checks for preflight, verification and receipt-only recovery."""
import base64
import importlib.util
import os
from pathlib import Path
import tempfile

module=Path(__file__).resolve().parents[1]/"hermes/plugins/jarvis-work/site.py"
if os.environ.get("Q_CHECK_INSTALLED")=="1":
    module=Path.home()/".hermes/jarvis-work/site.py"
loader=importlib.util.spec_from_file_location("receipt_site",module)
site=importlib.util.module_from_spec(loader)
loader.loader.exec_module(site)
HOST="https://company.example"
FORM='''<h1>Engineer</h1><form method=post action=/apply><input name=name>
<input type=email name=email><button>Apply</button></form>'''
TITLE="Application received for Engineer"
CONFIRM="<p>"+TITLE+"</p>"
EMPTY="<p>No applications</p>"
LATE="""<div>My applications</div><script>
setTimeout(()=>document.body.insertAdjacentHTML("beforeend","<p>Application received for Engineer</p>"),850)</script>"""
SPEC=dict(url=HOST+"/apply",post=HOST+"/apply",verify_url=HOST+"/receipt",public=True,
          expected=TITLE,application="Engineer",application_account="applicant@example.org",
          values=dict(name="Test Candidate",email="applicant@example.org"))


def check(root,label,want,writes,*,history=None,response="",after=None,read=False,inline=False,form=FORM):
    events=[]
    def mock(host,req,body):
        assert host==HOST
        events.append(req["method"])
        if req["method"]=="POST":
            assert req["url"]==SPEC["post"]
            content=response
        elif req["url"]==HOST+"/receipt":
            content=after if after is not None and "POST" in events else history
        else:
            assert req["url"]==HOST+"/apply"
            content=form
        return dict(status=200,headers={"content-type":"text/html; charset=utf-8"},
                    body=base64.b64encode(content.encode()).decode())
    spec=dict(SPEC,inline=inline)
    if inline:spec["verify_url"]=spec["url"]
    if read:
        spec.pop("post")
        spec.update(url=spec["verify_url"],receipt_only=True)
    try:
        got=site.run(root,spec,mock,before_post=lambda:True)["verified"]
    except site.Uncertain:
        got="uncertain"
    except site.HumanStep as ex:
        got=ex.kind
    assert (got,events.count("POST"))==(want,writes),(label,got,events)
    print("PASS",label,flush=True)


with tempfile.TemporaryDirectory() as td:
    root=Path(td)
    check(root,"Late prior receipt blocks dispatch","existing",0,history=LATE)
    check(root,"Hidden first match cannot hide an existing receipt","existing",0,
          history="<div hidden>"+CONFIRM+"</div>"+CONFIRM)
    check(root,"A loading history is unresolved","manual",0,history="<main aria-busy=true>My applications</main>")
    check(root,"Delayed read-only receipt succeeds",True,0,history=LATE,read=True)
    check(root,"Two matches cannot verify one role",False,0,history=CONFIRM*2,read=True)
    check(root,"Delayed fresh status after one write",True,1,history=EMPTY,after=LATE,response="Saved")
    for label,body in [
        ("Explicit rejection","<main>Application received? No. Submission failed. Nothing was saved.</main>"),
        ("Conflicting status","<h1>Thanks for applying</h1><p>Submission failed.</p>"),
        ("Help text","<p>How do I know if my application was received?</p>"),
        ("Question split across elements","<p><strong>Application received</strong>? No.</p>"),
        ("Unrelated frame",'<iframe srcdoc="<p>Thanks for applying</p>"></iframe>'),
        ("Missing proof","<p>Check status</p>")]:
        check(root,label,"uncertain",1,inline=True,response=body)
    check(root,"Fresh inline acknowledgement",True,1,inline=True,response="<h1>Thanks for applying</h1>")
    check(root,"Generic acknowledgement is insufficient on reload",False,0,read=True,inline=True,
          form="<h1>Thanks for applying</h1>")
    check(root,"Wrong applicant cannot verify a lost response",False,0,read=True,inline=True,
          form="<p>other@example.org</p>"+CONFIRM)
    check(root,"A substring of another address cannot count",False,0,read=True,
          history="<p>anotherapplicant@example.org</p>"+CONFIRM)
    check(root,"Account and role bound recovery",True,0,read=True,inline=True,
          form="<p>applicant@example.org</p>"+CONFIRM)

    check(root,"Unresolved and confirmed together cannot count",False,0,history=CONFIRM+EMPTY,read=True)
    check(root,"Wrong account on status page cannot count",False,0,history=CONFIRM+"<p>other@example.org</p>",read=True)
    fake_success=FORM+"""<script>document.forms[0].onsubmit=async e=>{
        e.preventDefault();
        await fetch('/apply',{method:'POST',body:new URLSearchParams(new FormData(e.target))});
        document.body.innerHTML='<h1>Thanks for applying</h1>';
    }</script>"""
    check(root,"A client-side success cannot override a rejected request","uncertain",1,
          form=fake_success,inline=True,response="Submission failed")
    wd="https://fixture.wd3.myworkdayjobs.com"
    for page,reason in [("<html><body></body></html>","manual"),("<title>Security Check</title>","challenge")]:
        calls=[]
        def workday(host,req,body):
            assert host==wd and req["method"]=="GET"
            calls.append(req["method"])
            return dict(status=200,headers={"content-type":"text/html"},body=base64.b64encode(page.encode()).decode())
        try:site.run(root,dict(public=True,url=wd+"/job/Engineer_R7425"),workday)
        except site.HumanStep as step:assert step.kind==reason
        else:raise AssertionError("Workday access incorrectly marked usable")
        assert calls==["GET"]
    print("PASS Empty Workday shells and challenge pages cannot count as usable form access")

with tempfile.TemporaryDirectory() as td:
    import json
    origin='https://sample.wd1.myworkdayjobs.com'
    def public_listing(host,req,body):
        assert req['method']=='GET' and not body
        if host!=origin:
            assert host=='https://www.myworkdaycdn.com' and not req['headers']
            if "/2026.50.40/" not in req["url"]:
                return dict(status=307,headers={"location":"/wday/asset/candidate-experience-jobs/2026.50.40/cx-jobs.min.js"},body="")
            return dict(status=200,headers={'content-type':'application/javascript'},
                        body=base64.b64encode(b"document.body.innerHTML='<h1>Engineer R12345</h1><button>Apply</button>'").decode())
        content='<body><script src="https://www.myworkdaycdn.com/wday/asset/candidate-experience-jobs/cx-jobs.min.js"></script></body>'
        if 'Metadata' in req['url']:
            data={'@type':'JobPosting','identifier':{'value':'R12345'},'title':'Engineer','description':'<p>Warehouse analytics</p>'}
            content='<script type="application/ld+json">'+json.dumps(data)+'</script>'
        return dict(status=200,headers={'content-type':'text/html'},body=base64.b64encode(content.encode()).decode())
    view=site.run(Path(td),dict(public=True,url=origin+'/job/Engineer_R12345'),public_listing)
    assert 'Apply' in view['workflow']['actions'] and 'Engineer' in view['text']
    listing=site.run(Path(td),dict(public=True,url=origin+'/job/Metadata_R12345-1'),public_listing)
    assert listing['listing_only'] and not listing['forms'] and 'Warehouse analytics' in listing['text']
    try:site.run(Path(td),dict(public=True,url=origin+'/job/Metadata_R98765'),public_listing)
    except site.HumanStep:pass
    else:raise AssertionError('posting from a different requisition')
    print('PASS Workday assets, matching metadata and wrong requisition refusal')

    # The public JS shell loads both listing and application labels through
    # redirected JSON. Refuse data when the CDN does not allow this origin.
    for allow in (True,False):
        calls=[]
        def labels(host,req,body):
            assert req['method']=='GET' and not body
            if host==origin:
                html='''<body>Loading<script>
                    fetch('https://www.myworkdaycdn.com/wday/asset/candidate-experience-apply-flow/compiled-lang/cxs_apply_flow/en-US.json')
                        .then(r=>r.json()).then(x=>document.body.innerHTML='<button>'+x.label+'</button>')
                        .catch(()=>document.body.innerText='Translation unavailable')
                </script></body>'''
                return dict(status=200,headers={'content-type':'text/html'},body=base64.b64encode(html.encode()).decode())
            assert host=='https://www.myworkdaycdn.com' and req['headers']=={'origin':origin}
            calls.append(req['url'])
            if len(calls)==1:
                return dict(status=307,headers={'location':req['url'].replace('/compiled-lang/','/2026.50.40/compiled-lang/')},body='')
            headers={'content-type':'application/json'}
            if allow:headers['access-control-allow-origin']=origin
            return dict(status=200,headers=headers,body=base64.b64encode(b'{"label":"Apply Manually"}').decode())
        view=site.run(Path(td),dict(public=True,url=origin+'/job/Engineer_R12345/apply'),labels)
        assert len(calls)==2 and ('Apply Manually' in view['workflow']['actions'])==allow
    print('PASS Workday application translation GETs respect the origin returned by the CDN')
