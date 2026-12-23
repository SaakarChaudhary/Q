"""End-to-end browser handoff. A local HTTP server accepts real writes to a temporary database.
The broker maps only the reserved portal.example origin to this fixture, never to a public site.
"""
import base64
import http.client
import json
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from jarvis_work_audit import PLUGIN, load, check, findings

ORIGIN="https://portal.example"
NOW=[1800000000]


def exercise(root):
    home=root/".hermes"
    (home/"profiles/q").mkdir(parents=True)
    (home/"profiles/q/config.yaml").touch()
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,home/"jarvis-work")
    # The browser needs only the script file and the fake session inside its isolated container.
    w=load("work",home/"jarvis-work/work.py")
    with patch.dict(sys.modules,{"work":w}):
        runner=load("runner",home/"jarvis-work/runner.py")
    site=w.site
    def make(name):
        return w.create("q",dict(source_id=name,title=name,instructions="Check this fixture",
                allow_proposals=["web_form"],steps=["web_form"],
                links=[dict(kind="site",id=ORIGIN+"/form")]),"777",name)["id"]
    def get(t):
        return w.manage("q","777","a",dict(action="get",id=t))
    t=make("Supplier")
    runner.run(t)
    runner.run(t)
    check("Missing login holds only this task",get(t)["status"]=="blocked" and t not in w.due_work())
    with w.db() as c:
        check("Single owner request",c.execute("SELECT count(*) FROM deliveries").fetchone()[0]==1)
    stop=make("Cancelled")
    runner.run(stop)
    w.manage("q","777","a",dict(action="stop",id=stop,revision=1))
    def enroll():
        site.write_state(home,ORIGIN,dict(cookies=[dict(domain="portal.example",name="fixture",value="owner",
                         path="/",expires=-1,httpOnly=True,secure=True,sameSite="Strict")]),NOW[0]+86400)
        site.locations(home,ORIGIN)[1].with_suffix(".connected").touch()
    enroll()
    w.resume.resume_connected(w)
    check("New session resumes the original task",t in w.due_work() and get(t)["revision"]==1)
    check("Cancelled workflow stays closed",stop not in w.due_work())
    check("Reconnection never grants consent",get(t)["outcome"]["actions"]==[])
    fixture=root/"portal.sqlite"
    with sqlite3.connect(fixture) as db:
        db.execute("CREATE TABLE submissions(body TEXT)")
    challenge=[True]
    class Portal(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def reply(self,html):
            self.send_response(200)
            self.send_header("Content-Type","text/html")
            self.end_headers()
            self.wfile.write(html.encode())
        def do_GET(self):
            if not self.headers.get("Cookie")=="fixture=owner":
                return self.send_error(401)
            if challenge[0]:
                return self.reply("<h1>Verify you are human</h1>")
            if self.path=="/receipt":
                with sqlite3.connect(fixture) as c:
                    count=c.execute("SELECT count(*) FROM submissions").fetchone()[0]
                return self.reply("<p>Reference EX-99</p>" if count else "<p>No records</p>")
            self.reply("""<form method="post" action="/submit">
                <input name="name" required>
                <input type="radio" name="day" value="fri">
                <input type="radio" name="day" value="mon">
                <input type="checkbox" name="copy" value="yes">
                <select name="time"><option value="am">Morning</option><option value="pm">Afternoon</option></select>
                <button type="submit">Submit</button></form>
                <script>document.forms[0].onsubmit=e=>{e.preventDefault();fetch('/submit',
                {method:'POST',headers:{'Content-Type':'application/json'},
                body:JSON.stringify(Object.fromEntries(new FormData(e.target)))});}</script>""")
        def do_POST(self):
            if self.path!="/submit" or self.headers.get("Cookie")!="fixture=owner":
                return self.send_error(403)
            body=self.rfile.read(int(self.headers["content-length"]))
            with sqlite3.connect(fixture) as c:
                c.execute("INSERT INTO submissions VALUES(?)",(body.decode(),))
            self.reply("<p>Submitted</p>")

    server=ThreadingHTTPServer(("127.0.0.1",0),Portal)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    def transport(origin,req,body):
        assert origin==ORIGIN and urlsplit(req["url"]).hostname=="portal.example"
        conn=http.client.HTTPConnection(*server.server_address,timeout=5)
        try:
            conn.request(req["method"],urlsplit(req["url"]).path,body,headers={"cookie":req["headers"]["cookie"]})
            res=conn.getresponse()
            data=res.read()
            if req["method"]=="POST":
                raise TimeoutError("Lost the receipt after the database commit")
            return dict(headers={"content-type":"text/html"},body=base64.b64encode(data).decode(),status=res.status)
        finally:
            conn.close()
    run=site.run
    try:
        with patch.object(site,"run",side_effect=lambda root,spec:run(root,spec,transport)):
            runner.run(t)
            check("Challenge paused without attempting a submission",get(t)["status"]=="blocked" and "verification" in get(t)["summary"])
            challenge[0]=False
            enroll()
            w.resume.resume_connected(w)
            job=w.claim(t)
            check("Saved page reopened",w.coord.linked_context(w,job)[0]["untrusted_page"]["forms"][0]["fields"]==["name","day","copy","time"])
            args=dict(name="Fixture",day="mon",copy="yes",time="pm")
            a=dict(action="web_form",url=ORIGIN+"/form",post=ORIGIN+"/submit",fields=json.dumps(args),
                   verify_url=ORIGIN+"/receipt",expected="Reference EX-99")
            result=dict(state="watch",summary="Review submission",evidence="Portal form",signal="preview",plan=dict(step="propose",proposal=a))
            w.planner.prepare(w,job,result)
            w.finish(job,result)
            previews=[]
            w.planner.deliver_previews(w,lambda p:previews.append(p) or "123")
            with w.db() as c:
                w.operations.confirm(w,c,"q",previews[0],"123","approve")
            w.operations.process(w)
            check("Lost response leaves an uncertain action",get(t)["outcome"]["actions"][0]["state"]=="uncertain")
            NOW[0]+=90
            w.resume.reconcile(w)
            w.resume.reconcile(w)
            check("Read-only recovery verifies the receipt",get(t)["outcome"]["actions"][0]["state"]=="verified")
            check("Remaining work resumes without another POST",get(t)["status"]=="waiting" and get(t)["outcome"]["next_action"] is None)
            with sqlite3.connect(fixture) as db:
                rows=db.execute("SELECT body FROM submissions").fetchall()
            check("One committed record and all four approved fields",len(rows)==1 and json.loads(rows[0][0])==args)
            check("Extra request fields rejected",not site.matches(b'{"name":"A","extra":"B"}',{"content-type":"application/json"},{"name":"A"}))
    finally:
        server.shutdown()
        server.server_close()


with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)),patch("time.time",side_effect=lambda:NOW[0]):
    exercise(Path(d))
sys.exit(bool(findings))
