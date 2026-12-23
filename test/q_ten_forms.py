"""Exercise Q's actual isolated browser with local fixtures. No real employer, mailbox or Telegram traffic."""
import argparse,base64,json,sqlite3,shutil,tempfile,time,socket
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load

def exercise(tmp,mixed):
    target=20 if mixed else 10
    home=tmp/".hermes"
    q=home/"profiles/q"
    docs=q/"cache/documents"
    docs.mkdir(parents=True)
    (q/"config.yaml").touch()
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,home/"jarvis-work")
    pdf=b"%PDF-1.4\n"+b"Synthetic applicant only\n"*1200+b"%%EOF"
    file=docs/"Synthetic_Resume.pdf"
    file.write_bytes(pdf)
    with sqlite3.connect(q/"state.db") as c:
        c.executescript("CREATE TABLE sessions(id,source); CREATE TABLE messages(session_id,role,content); INSERT INTO sessions VALUES(1,'telegram')")
        c.execute("INSERT INTO messages VALUES(1,'user',?)",(file.name,))
    plugin=load("trial",home/"jarvis-work/__init__.py")
    plugin.identity=lambda:("q","777","42")
    w=plugin.work
    firms={f"example{i}.org":f"Example{i}" for i in range(1,target+1)}
    if mixed:firms={"blocked.example.org":"Paused",**firms}
    with patch.object(w.connected,"mailbox",return_value=(None,"fixture")):
        offer=json.loads(plugin.handle(dict(action="job_profile",target=target,account="fixture@gmail.com",
            name="Fictional Candidate",resume="uploaded",roles=["Data Engineer"],locations=["Example City"],
            forms=True,domains=list(firms),min_lpa=15,max_lpa=20,start_now=not mixed)))
    with w.db() as c:
        assert w.operations.confirm(w,c,"q",offer["show_exactly"],"43","approve")
    w.operations.process(w)
    if mixed:
        src=Obj(platform=Obj(value="telegram"),chat_type="dm",chat_id="777",user_id="777",profile="q",is_bot=False)
        gw=Obj(_is_user_authorized_for_source=lambda *a,**kw:True)
        def ask(mid,text):
            event=Obj(source=src,internal=False,message_id=str(mid),reply_to_message_id=None,
                      reply_to_is_own_message=False,text=text)
            return plugin.incoming(event,gw)
        with patch.object(plugin,"sent",return_value={}):
            assert not ask(49,"If I ask you to apply to 20 jobs for me, what happens?")
            assert not ask(50,"Apply to 20 jobs except Example3")
            assert not ask(51,"Apply to 21 jobs for me")
            result=ask(52,"Apply to 20 jobs for me")
            assert result and result["_quick"]=="resume",result
            assert ask(53,"Please apply to 20 jobs for me")["_quick"]=="status"
    w.campaign.start_scheduled(w)
    with w.db() as c:
        runs=c.execute("select task from job_runs").fetchall()
        assert len(runs)==1
        task=runs[0][0]
    def status():
        return w.manage("q","777","42",dict(action="get",id=task))
    rows=[dict(label=firm,source=f"https://{host}/job",detail="Data Engineer, Example City") for host,firm in firms.items()]
    def review(prompt):
        return dict(reviews=[dict(identity=r['identity'],state="eligible",detail="Listed in test index")
                             for r in json.loads(prompt.splitlines()[-1])["assigned"]])
    def shortlist(batch):
        job=w.claim(task)
        assert job and not job["details"].get("reviews")
        w.finish(job,dict(state="watch",signal="initial",evidence="Test listing index",summary="Found matches.",items=batch+[batch[0]]))
        remaining=len(batch)
        while remaining:
            time.sleep(2)
            job=w.claim(task)
            assert job and job["details"].get("reviews"),remaining
            remaining-=len(job["details"]["reviews"])
            assert remaining>=0
            w.finish(job,w.shortlist.run(w,job,3,review))
    shortlist(rows[:target])
    sink=tmp/"form-receipts.db"
    with sqlite3.connect(sink) as c:c.execute("create table received(host text,bytes integer)")
    def transport(site,request,content):
        host=site.removeprefix('https://')
        assert host in firms and request["url"].startswith(site+"/")
        if host=="blocked.example.org":
            assert request["method"]=="GET"
            return dict(status=403,headers={},body=base64.b64encode(b"Verify you are human").decode())
        if request["method"]=="POST":
            assert request["url"]==site+"/apply" and pdf in content and b'fixture@gmail.com' in content
            if host=="example1.org":
                assert b"Fictional" in content and b"Candidate" in content and b"candidate[resume]" in content
            with sqlite3.connect(sink) as c:
                c.execute("insert into received values(?,?)",(host,len(content)))
            html="<h1>We have received your application</h1>"
        elif request["url"]==site+"/job":
            listing={"@type":"JobPosting","title":"Data Engineer","validThrough":"2099-12-01T00:00:00Z",
                     "hiringOrganization":{"name":firms[host],"url":site+"/"},
                     "baseSalary":{"currency":"INR","value":{"unitText":"YEAR","value":1750000}},
                     "jobLocation":{"address":{"addressLocality":"Example City"}}}
            html='<script type="application/ld+json">'+json.dumps(listing)+'</script><a href="/apply">Apply online</a>'
        elif host=="example1.org":
            html="""<h1>Data Engineer</h1><form method="post" action="/apply" enctype="multipart/form-data">
              <input name="candidate[firstName]" required><input name="candidate[lastName]" required>
              <button type=button onclick="this.remove();setTimeout(step,350)">Save and Continue</button></form>
              <script>function step(){document.forms[0].insertAdjacentHTML('beforeend',
              '<input name="candidate[email]" type=email required><input type=file name="candidate[resume]" required>'+
              '<button type=button onclick="review(this)">Review Application</button>')}
              function review(b){b.remove();document.forms[0].insertAdjacentHTML('beforeend','<button>Submit Application</button>')}
              </script>"""
        else:
            html="""<h1>Data Engineer</h1><form method="post" action="/apply" enctype="multipart/form-data">
             <input name="full_name" required><input name="email" type="email" required>
             <textarea name="message"></textarea><input name="resume" type="file" required>
             <button>Apply</button></form>"""
        return dict(status=200,headers={"content-type":"text/html"},body=base64.b64encode(html.encode()).decode())
    browser=w.site.run
    with patch.object(w.site,"request",side_effect=transport),patch.object(w.site,"run",side_effect=lambda root,spec,**kw:browser(root,spec,transport,**kw)):
        for iteration in range(target//3+4):
            if mixed and iteration==1:
                with w.db() as c:
                    assert c.execute("select count(*) from job_cases where stage='connection'").fetchone()[0]==1
                time.sleep(2)
                shortlist(rows[target:])
            w.campaign.tick(w)
            w.operations.process(w)
            print('pass',iteration+1,'confirmed',status()['quantity']['confirmed'],flush=True)
        assert status()['status']=='completed',status()['quantity']['confirmed']
    with sqlite3.connect(sink) as c:
        assert c.execute("select count(*),count(distinct host) from received").fetchone()==(target,target)
    assert status()['quantity']['confirmed']==target and status()['status']=='completed' and not w.due_work()
    with w.db() as c:
        assert c.execute("select count(distinct receipt) from job_cases where stage='confirmed'").fetchone()[0]==target
        assert not c.execute("select 1 from approvals where state in ('ready','sending','pending')").fetchone()
        w.campaign.deactivate(c)
        assert w.campaign.scope(c) is None
    print(f'PASS {target} unique form receipts, zero extra sends, profile off.', 'Replaced one challenged employer.' if mixed else '')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument("--mixed",action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch.object(socket.socket,"connect",side_effect=AssertionError):
        exercise(Path(d),args.mixed)
