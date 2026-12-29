"""Private, local sign-in broker. Requests contain only a site and operation.
No caller-supplied selectors, scripts, target URLs or password retrieval operation.
"""
import base64
from datetime import datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import socket
import socketserver
import sqlite3
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
from nacl.public import PrivateKey, SealedBox

HERE=Path(__file__).resolve().parent
import sys
sys.path.insert(0,str(HERE))
import factors
import intake
if not (HERE / "google_super.py").is_file():
    sys.path.insert(0,str(HERE.parent / "plugins" / "jarvis-work"))
from google_super import GoogleSuper
CHANNEL="/run/q-vault/grant.sock"


def grant(site):
    key=hashlib.sha256(site.encode()).hexdigest()
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
        c.settimeout(3)
        c.connect(CHANNEL)
        c.sendall(key.encode("ascii")+b"\n")
        return json.loads(c.makefile("rb").readline(20000))


def unseal(private,record,site):
    data=SealedBox(private).decrypt(base64.b64decode(record["sealed"],validate=True))
    obj=json.loads(data)
    if set(obj)-{"factor"}!={"url","user","password","binding"} or obj["binding"]!=record["binding"]:
        raise ValueError()
    u=urlsplit(obj["url"])
    if (u.scheme!="https" or "https://"+u.netloc!=site or u.query or u.fragment or
        not re.fullmatch(r"/[a-zA-Z0-9_./~-]*",u.path) or not obj["user"] or not obj["password"]):
        raise ValueError()
    factors.validate(obj)
    return obj


def job_cv(private,request):
    """Only the dedicated PDF envelope may cross this owner-only socket."""
    read=request["action"]=="job_cv_read"
    if set(request)!=({"action","binding"} if read else {"action"}):raise ValueError()
    binding=request.get("binding")
    if read and not re.fullmatch("[a-f0-9]{64}",binding):raise ValueError()
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
        c.settimeout(4)
        c.connect(CHANNEL)
        c.sendall(json.dumps(dict(action="job_cv",binding=binding)).encode()+b"\n")
        record=json.loads(c.makefile("rb").readline(6800000))
    if not record:return {"status":"none"}
    now=int(time.time()*1000)
    box=base64.b64decode(record["box"],validate=True)
    if (not now<record["expires"]<=now+86400000 or hashlib.sha256(box).hexdigest()!=record["binding"]
            or (read and binding!=record["binding"])):raise ValueError()
    content=SealedBox(private).decrypt(box)
    header,_,pdf=content.partition(b"\n")
    if len(header)>1024 or not pdf.startswith(b"%PDF-") or not 40<=len(pdf)<=5000000:raise ValueError()
    meta=json.loads(header)
    if (set(meta)!={"kind","name","rev","issued"} or meta["kind"]!="job_cv_v1" or
            not re.fullmatch(r"[A-Za-z0-9_ ().+-]{1,180}\.pdf",meta["name"],re.I) or
            meta["rev"]!=record["rev"] or not -300000<=now-meta["issued"]<86400000):raise ValueError()
    result=dict(status="ready",binding=record["binding"],name=meta["name"],sha256=hashlib.sha256(pdf).hexdigest(),
                expires=min(record["expires"],meta["issued"]+86400000)//1000)
    if read:result["pdf"]=base64.b64encode(pdf).decode()
    return result


def resolve(site):
    host=urlsplit(site).hostname
    addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(x[4][0]).is_global for x in addresses):
        raise ValueError()
    return next((x[4][0] for x in addresses if x[0]==socket.AF_INET),addresses[0][4][0])


class Notice:
    """Private per-login Google Super session. No workbench export or model access."""
    client=None

    def __call__(self,account,sender,start):
        if not self.client:
            self.client=GoogleSuper(Path(os.environ["CREDENTIALS_DIRECTORY"])/"super")
            self.account=account
            self.handle=self.client.select(account)
        if self.account!=account:
            raise ValueError()
        listing=self.client.run(self.handle,"FETCH_EMAILS",user_id="me",max_results=2,include_payload=False,
            query=f"after:{int(start)} from:{sender} to:{account} -in:spam -in:trash -in:sent",verbose=False)
        matches=listing["messages"]
        if not matches:return []
        if listing.get("nextPageToken") or listing.get("next_page_token") or len(matches)!=1:raise ValueError()
        ident=matches[0]["messageId"]
        m=self.client.run(self.handle,"FETCH_MESSAGE_BY_MESSAGE_ID",user_id="me",message_id=ident,format="metadata")
        if m["messageId"]!=ident:raise ValueError()
        ts=datetime.fromisoformat(m["messageTimestamp"].replace("Z","+00:00"))
        if not ts.tzinfo:raise ValueError()
        # The connected provider may wrap its plain preview in {subject, body}.
        # Only the body may supplement the authenticated Subject header.
        preview=m.get("preview")
        if isinstance(preview,dict):
            preview=preview.get("body")
            if not isinstance(preview,str):raise ValueError("Unusable message preview")
        if preview is not None and not isinstance(preview,str):raise ValueError("Unusable message preview")
        return [dict(id=ident,internalDate=int(ts.timestamp()*1000),labelIds=m["labelIds"],
            snippet=preview or "",payload={"headers":m["payload"]["headers"]})]


def consume(message_id):
    with sqlite3.connect(Path(os.environ["STATE_DIRECTORY"])/"attempts.db") as db:
        db.execute("CREATE TABLE IF NOT EXISTS used_notices(ref TEXT PRIMARY KEY,stamp INTEGER)")
        db.execute("DELETE FROM used_notices WHERE stamp<?",(time.time()-86400,))
        return db.execute("INSERT OR IGNORE INTO used_notices VALUES(?,?)",
            (hashlib.sha256(message_id.encode()).hexdigest(),int(time.time()))).rowcount==1


def exchange(cmd,item,site):
    # The private setup key and mailbox selector never enter Chromium.
    kind=factors.validate(item)["kind"]
    discovering=("signup" in item and item.get("signup_email") is True and kind=="manual")
    if discovering:
        kind="email"
    request={k:item[k] for k in ("url","user","password")}
    request["method"]=kind
    if "signup" in item:
        request["signup"]=item["signup"]
        request["confirm_signup"]=True
    def active():
        if "signup" in item:
            ident=item.get("registration_id")
            if not ident or not (intake.TICKETS/ident).is_file():return False
            pending=intake.check(site)
            return pending.get("pending")=="pending" and pending.get("binding")==item["binding"]
        return grant(site).get("binding")==item["binding"]
    with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as proc:
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout,selectors.EVENT_READ)
                def step(data,limit):
                    proc.stdin.write(json.dumps(data).encode()+b"\n")
                    proc.stdin.flush()
                    if not sel.select(limit):
                        raise TimeoutError()
                    return json.loads(proc.stdout.readline(262145))
                start=time.time()
                reply=step(request,52)
                if "signup" in item:
                    if reply!={"ready":"signup"} or not active():raise ValueError()
                    job=intake.ticket(item["registration_id"])
                    if job["signup"]!=item["signup"] or job["account"]!=item["user"]:raise ValueError()
                    start=time.time()
                    reply=step({"continue_signup":True},23)
                if reply=={"challenge":kind} and kind in ("email","totp"):
                    notice=Notice()
                    if discovering:
                        notice=factors.signup_notice(item,start,mail=notice,active=active)
                    pin=factors.in_session(item,kind,start,mail=notice,active=active,used=consume)
                    reply=step({"verification":pin},27)
                    if pin in json.dumps(reply):
                        raise ValueError()
                if proc.wait(timeout=5)!=0 or set(reply)!=({"cookies","origins","registered"} if "signup" in item else {"cookies","origins"}) or not reply["cookies"] or reply["origins"]:
                    raise ValueError()
                if item["password"] in json.dumps(reply):
                    raise ValueError()
                return reply
        finally:
            if proc.poll() is None:
                proc.kill()


def browser(item,site):
    ip=resolve(site)
    # Forward encrypted TLS bytes only to the one public destination, with native
    # certificate checks inside Chromium. No network interface inside the container.
    class Bridge(socketserver.BaseRequestHandler):
        def handle(self):
            with socket.create_connection((ip,443),timeout=10) as conn, selectors.DefaultSelector() as sel:
                sel.register(conn,selectors.EVENT_READ,self.request)
                sel.register(self.request,selectors.EVENT_READ,conn)
                while True:
                    events=sel.select(15)
                    if not events:return
                    for key,_ in events:
                        data=key.fileobj.recv(65536)
                        if not data:return
                        key.data.sendall(data)
    class Relay(socketserver.ThreadingUnixStreamServer):
        daemon_threads=True
        def handle_error(self,*args):pass
    with tempfile.TemporaryDirectory(dir=os.environ["RUNTIME_DIRECTORY"]) as root:
        with Relay(root+"/site",Bridge) as relay:
            os.chmod(root,0o711)
            os.chmod(root+"/site",0o666)
            threading.Thread(target=relay.serve_forever,daemon=True).start()
            cmd=["/usr/bin/docker","run","--rm","-i","--log-driver=none","--network=none","--read-only",
                 "--cap-drop=ALL","--security-opt=no-new-privileges","--pids-limit=180","--cpus=1",
                 "--memory=768m","--shm-size=128m","--tmpfs=/tmp:rw,nosuid,nodev,size=192m",
                 "-v",root+":/link:ro","--entrypoint","python",os.environ["Q_BROWSER_IMAGE"],"-B","-c",
                 (HERE/"login_worker.py").read_text()]
            try:
                return exchange(cmd,item,site)
            finally:
                relay.shutdown()



class SignIn:
    def __init__(self,db,key,lookup=grant,worker=browser):
        self.lock=threading.Lock()
        self.db=sqlite3.connect(db,check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS attempts(binding TEXT PRIMARY KEY, state TEXT, stamp INTEGER)")
        self.key,self.lookup,self.worker=key,lookup,worker

    def run(self,request):
        if request.get("action") in ("job_cv_status","job_cv_read"):
            with self.lock:return job_cv(self.key,request)
        site=request.get("site","")
        if not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]{0,244}\.[a-z]{2,}",site) or '..' in site:
            raise ValueError()
        if request.get("action")=="approved_job":
            job=intake.ticket(request.get("id",""))
            if not job["signup"].startswith(site+"/"):raise ValueError()
            def verified(address):
                GoogleSuper(Path(os.environ["CREDENTIALS_DIRECTORY"])/"super").select(address)
            return intake.register(self,job,self.worker,verified)
        if request.get("action")=="registration_status":
            state=intake.check(site)
            return {"paired":bool(state.get("pub")),"existing":bool(state.get("pending") or state.get("exists"))}
        record=self.lookup(site)
        binding=record.get("binding")
        if not binding:return {"status":"none"}
        with self.lock,self.db:
            old=self.db.execute("SELECT state,stamp FROM attempts WHERE binding=?",(binding,)).fetchone()
            now=int(time.time())
            status="ready"
            if old:
                if old[0]!="ok":status="attention"
                elif now-old[1]<300:status="recent"
            view={"status":status,"binding":binding}
            if request.get("action")!="login" or request.get("binding")!=binding or status!="ready":
                return view
            self.db.execute("INSERT OR REPLACE INTO attempts VALUES(?,'attempting',?)",(binding,now))
        try:
            state=self.worker(unseal(self.key,record,site),site)
            if self.lookup(site).get("binding")!=binding:raise ValueError()
        except Exception:
            return {"status":"attention","binding":binding}
        with self.lock,self.db:
            self.db.execute("UPDATE attempts SET state='ok',stamp=? WHERE binding=?",(int(time.time()),binding))
        return {"status":"ok","binding":binding,"state":state}


def main():
    login=SignIn(Path(os.environ["STATE_DIRECTORY"])/"attempts.db",
                 PrivateKey((Path(os.environ["CREDENTIALS_DIRECTORY"])/"key").read_bytes()))
    class Request(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(5)
            try:
                answer=login.run(json.loads(self.rfile.readline(1024)))
            except Exception:
                answer={"status":"unavailable"}
            self.wfile.write(json.dumps(answer).encode()+b"\n")
    class Socket(socketserver.ThreadingUnixStreamServer):
        daemon_threads=True
        def handle_error(self,*args):pass
    server=Socket(None,Request,bind_and_activate=False)
    server.socket.close()
    server.socket=socket.socket(fileno=3)
    server.serve_forever()


if __name__=="__main__":
    main()
