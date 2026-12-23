"""An opt-in origin per owner login. No browser secrets in model or chat transport."""
import base64
import contextlib
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import socket
import ssl
import subprocess
import tempfile
import time
from urllib.parse import urlsplit,parse_qsl

class HumanStep(ValueError):
    def __init__(self,site,kind):
        self.site=site
        self.kind=kind
        msg={
            "login":"Save or update this site’s exact login page in Q Vault. If the site requires a human step, use Connect Q.",
            "challenge":"Complete the site’s verification in Connect Q on your Mac.",
            "manual":"The form needs your review. No submission was attempted.",
            "existing":"That confirmation already exists. I held the submission."
        }[kind]
        super().__init__(site+" · "+msg)


class Uncertain(ValueError):
    pass


def matches(body,headers,values):
    """Accept just the reviewed flat payload. Do not broaden authorization on retries."""
    mime=headers.get("content-type","").split(";")[0].strip().lower()
    if mime=="application/json":
        pairs=json.loads(body.decode(),object_pairs_hook=list)
        if not body.lstrip().startswith(b"{") or not isinstance(pairs,list):
            return False
    elif mime=="application/x-www-form-urlencoded":
        pairs=parse_qsl(body.decode(),keep_blank_values=True,strict_parsing=True)
    else:
        return False
    if any(not isinstance(v,str) for _,v in pairs) or len({k for k,v in pairs})!=len(pairs):
        return False
    csrf={"csrf","csrf_token","_csrf","_token","authenticity_token","csrfmiddlewaretoken"}
    if any(k.lower() in csrf for k in values):
        return False
    return {k:v for k,v in pairs if k.lower() not in csrf}==values


def matches_pdf(body,headers,spec):
    """Accept the exact form and one pinned PDF. Reject other multipart fields or files."""
    from email.parser import BytesParser
    from email.policy import default
    mime=headers.get("content-type","")
    if not re.fullmatch(r'multipart/form-data;\s*boundary="?[-a-zA-Z0-9_]{8,100}"?',mime):
        return False
    msg=BytesParser(policy=default).parsebytes(b"Content-Type: "+mime.encode("ascii")+b"\r\n\r\n"+body)
    if not msg.is_multipart() or msg.defects or msg.preamble or msg.epilogue:
        return False
    fields={}
    file_ok=False
    seen=set()
    for part in msg.iter_parts():
        name=part.get_param("name",header="content-disposition")
        if (not name or name in seen or part.get_content_disposition()!="form-data"
            or part.is_multipart() or part.defects or part.get("Content-Transfer-Encoding")):
            return False
        seen.add(name)
        value=part.get_payload(decode=True)
        if part.get_filename() is not None:
            if (file_ok or name!=spec["pdf_field"] or part.get_filename()!="Resume.pdf"
                or part.get_content_type()!="application/pdf" or not value.startswith(b"%PDF-")
                or hashlib.sha256(value).hexdigest()!=spec["pdf_sha256"]):
                return False
            file_ok=True
        elif name.lower() not in {"csrf","csrf_token","_csrf","_token","authenticity_token","csrfmiddlewaretoken"}:
            fields[name]=value.decode("utf8").replace("\r\n","\n")
    return file_ok and fields==spec["values"]


def origin(url):
    parsed=urlsplit(url)
    if (parsed.scheme!="https" or not parsed.hostname or parsed.port not in (443,None)
          or parsed.username or parsed.password or parsed.fragment or parsed.query
          or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}",parsed.hostname) or
          not url.startswith("https://"+parsed.hostname+"/") or "\\" in url
          or re.search(r"[\x00-\x20]",url)):
        raise ValueError("Use a public HTTPS URL on the connected site with no query string")
    return "https://"+parsed.hostname


def locations(root,site):
    folder=root/"private-web"
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    if folder.stat().st_mode&0o077 or folder.is_symlink():
        raise ValueError("Private storage unavailable")
    path=folder/(hashlib.sha256(site.encode()).hexdigest()+".session")
    return folder,path


def cipher(folder):
    from cryptography.fernet import Fernet
    key=folder/".key"
    if not key.exists():
        with os.fdopen(os.open(key,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"wb") as f:
            f.write(Fernet.generate_key())
    if key.stat().st_mode&0o077 or key.is_symlink():
        raise ValueError("Private storage unavailable")
    return Fernet(key.read_bytes())


def vault_request(root,site,binding=None):
    # This socket is local to the deployment and never part of any model tool.
    if not (root/"jarvis-work/vault-enabled").is_file():
        return {"status":"none"}
    data={"site":site,"action":"status"}
    if binding:
        data.update(action="login",binding=binding)
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(145 if binding else 5)
            sock.connect("/run/q-signin.sock")
            sock.sendall(json.dumps(data).encode()+b"\n")
            return json.loads(sock.makefile("rb").readline(300000))
    except (OSError,ValueError):
        return {"status":"unavailable"}


def write_state(root,site,state,expiry,binding=None):
    folder,path=locations(root,site)
    host=urlsplit(site).hostname
    state={"cookies":[x for x in state.get("cookies",[]) if x["domain"].lstrip(".")==host or
                      (x["domain"].startswith(".") and host.endswith(x["domain"]))],
           "origins":[x for x in state.get("origins",[]) if x["origin"]==site]}
    if binding:
        state["vault_binding"]=binding
    data=cipher(folder).encrypt(json.dumps([site,expiry,state]).encode())
    with tempfile.NamedTemporaryFile(dir=folder,delete=False) as f:
        f.write(data)
    os.replace(f.name,path)


def stored(root,site):
    folder,path=locations(root,site)
    if path.is_file():
        name,expires,state=json.loads(cipher(folder).decrypt(path.read_bytes()))
        if name==site:
            return expires,state
    return 0,{}


def read_state(root,site):
    expires,state=stored(root,site)
    if expires<=time.time():
        raise HumanStep(site,"login")
    binding=state.get("vault_binding")
    if binding:
        current=vault_request(root,site)
        if current.get("binding")!=binding or current.get("status")=="attention":
            if current["status"]!="unavailable":
                locations(root,site)[1].unlink(missing_ok=True)
            raise HumanStep(site,"login")
    return expires,state


def connect(root,site,*,force=False):
    """Only called from private reads or a saved task waiting for this site."""
    folder,path=locations(root,site)
    with open(str(path)+".lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        expires,state=stored(root,site)
        grant=vault_request(root,site)
        version=grant.get("binding")
        if not force and expires>time.time() and (not state.get("vault_binding") or version==state.get("vault_binding")):
            return False
        if not version or grant.get("status")!="ready":
            return False
        reply=vault_request(root,site,version)
        if reply.get("status")!="ok" or reply.get("binding")!=version:
            return False
        if vault_request(root,site).get("binding")!=version:
            return False
        write_state(root,site,reply["state"],time.time()+86400*7,version)
        path.with_suffix(".connected").touch(mode=0o600)
        return True


def prune(root):
    folder=root/"private-web"
    if not folder.exists() or not (root/"jarvis-work/vault-enabled").is_file():
        return
    for path in folder.glob("*.session"):
        try:
            with open(str(path)+".lock","a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                site,expires,state=json.loads(cipher(folder).decrypt(path.read_bytes()))
                binding=state.get("vault_binding")
                if not binding:
                    continue
                grant=vault_request(root,site)
                if grant["status"]!="unavailable" and (grant.get("binding")!=binding or expires<=time.time()):
                    path.unlink(missing_ok=True)
                    path.with_suffix(".connected").unlink(missing_ok=True)
        except (OSError,ValueError,KeyError):
            continue


def request(site,req,body):
    u=urlsplit(req["url"])
    name=urlsplit(site).hostname
    addresses=socket.getaddrinfo(name,443,type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(x[4][0]).is_global for x in addresses):
        raise ValueError("No public destination")
    client=http.client.HTTPSConnection(name,timeout=10,context=ssl.create_default_context())
    client._create_connection=lambda *a,**kw:socket.create_connection((addresses[0][4][0],443),timeout=10)
    allowed={"cookie","user-agent","accept","content-type","origin","referer","authorization","x-csrf-token","x-xsrf-token"}
    headers={k:v for k,v in req["headers"].items() if k.lower() in allowed}
    try:
        client.request(req["method"],(u.path or "/")+("?"+u.query if u.query else ""),body or None,headers)
        res=client.getresponse()
        limit=4_000_000 if req.get("static_workday") and name.endswith(".myworkdaycdn.com") else 2_000_000
        data=res.read(limit+1)
        if len(data)>limit:
            raise ValueError("Response exceeds limit")
        return dict(status=res.status,headers={k.lower():v for k,v in res.getheaders()
                  if k.lower() in ("location","content-type","set-cookie","content-security-policy","content-encoding") or (req.get("static_workday") and k.lower()=="access-control-allow-origin")},
                  body=base64.b64encode(data).decode())
    finally:
        client.close()


def generation(root,site):
    marker=locations(root,site)[1].with_suffix(".connected")
    return marker.stat().st_mtime_ns if marker.is_file() else 0


def public_origin(url):
    parts=urlsplit(url)
    if parts.query and re.fullmatch(r"(?:jobSeqNo|jobId|job_id|requisitionId)=[A-Za-z0-9_-]{1,90}",parts.query) and not parts.fragment:
        return origin(url.split("?",1)[0])
    return origin(url)


def waiting_challenge(w,url):
    """Stop repeated chat reads of a challenged vacancy until the session changes."""
    site=public_origin(url)
    if not site.endswith(".myworkdayjobs.com"):return False
    fp=w.continuity.target(url)
    generation_now=generation(w.ROOT,site)
    with w.db(readonly=True) as c:
        rows=c.execute("""SELECT p.links FROM site_pauses s JOIN work w ON w.id=s.task
            AND w.revision=s.revision JOIN plans p ON p.task=w.id
            WHERE s.site=? AND s.resumed IS NULL AND s.reason='challenge' AND s.generation>=?
            AND w.origin='q' AND w.status='blocked' AND (w.expires IS NULL OR w.expires>?)""",
            (site,generation_now,time.time()))
        return any(x.get("kind")=="site" and w.continuity.target(x.get("id"))==fp
                   for row in rows for x in json.loads(row[0]))


def workday_asset(site,spec,req):
    """Only anonymous GETs for Workday's public renderer. No form or private state."""
    if (not site.endswith('.myworkdayjobs.com') or spec.get('public') is not True
            or spec.get('post') or spec.get('receipt_only') or req.get("method")!="GET"
            or req.get("body")):return
    if req.get("resource") in ("fetch","xhr"):
        label=re.fullmatch(r"(https://(?:www|wd[0-9]+)\.myworkdaycdn\.com)/wday/asset/candidate-experience-(?:jobs|apply-flow)/"
                           r"(?:[0-9]+(?:\.[0-9]+){1,4}/)?compiled-lang/[a-z0-9_-]{1,72}/[a-z]{2,3}(?:-[A-Za-z]{2,4})?\.json",req["url"])
        return label[1] if label else None
    if req.get('resource') not in ('script','stylesheet'):return
    vendor=re.fullmatch(r"https://(www|wd[0-9]+)\.myworkday\.com/wday/asset/uic-shared-vendors/(?:[0-9]+(?:\.[0-9]+){1,4}/)?shared-vendors\.min\.js",req["url"])
    if vendor and (vendor[1]=="www" or site.endswith("."+vendor[1]+".myworkdayjobs.com")):
        return "https://"+vendor[1]+".myworkday.com"
    match=re.fullmatch(r"(https://(?:www|wd[0-9]+)\.myworkdaycdn\.com)/wday/asset/(?:[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*/)+[a-zA-Z0-9_.-]+\.(?:js|css)",req["url"])
    if match:return match[1]


def run(root,spec,transport=request,*,before_post=None,resolve_fields=None):
    # Only the campaign host can supply a resolver. A page never chooses values.
    if spec.get("receipt_only") and (spec.get("post") or spec["url"]!=spec.get("verify_url")):
        raise ValueError("Receipt checks are read-only and bound to one destination")
    spec=dict(spec,dynamic=resolve_fields is not None)
    if resolve_fields and not (before_post and spec.get("application") and spec.get("post")):
        raise ValueError("Missing application scope")
    site=(public_origin(spec["url"]) if spec.get("public") and not spec.get("post") else origin(spec["url"]))
    folder,path=locations(root,site)
    with open(str(path)+".lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        public=spec.get("public") is True
        if public and spec.get("post") and not (spec.get("application") and before_post):
            raise ValueError("Public applications require a live authorization")
        if public:
            expires,state=0,{"cookies":[],"origins":[]}
        else:
            expires,state=read_state(root,site)
        vault_binding=state.pop("vault_binding",None)
        if "generation" in spec and spec["generation"]!=generation(root,site):
            raise HumanStep(site,"login")
        command=["docker","run","--rm","-i","--network=none","--read-only","--cap-drop=ALL",
            "--security-opt=no-new-privileges","--memory=768m","--cpus=1","--pids-limit=180",
            "--shm-size=128m","--tmpfs=/tmp:rw,nosuid,nodev,size=192m",
            "--entrypoint","python","q-private-web:1","-B","-c",
            Path(__file__).with_name("page_worker.py").read_text()]
        if spec.get("post") or spec.get("receipt_only"):
            if any(origin(spec[k])!=site for k in ("post","verify_url") if k in spec):
                raise ValueError("All form pages must use the connected site")
        posted=False
        for attempt in range(2):
            armed=False
            active=spec.copy()
            proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout,selectors.EVENT_READ)
                    def exchange(payload):
                        proc.stdin.write(json.dumps(payload)+"\n")
                        proc.stdin.flush()
                        if not selector.select(32 if spec.get("post") else 18):
                            raise TimeoutError()
                        return json.loads(proc.stdout.readline())
                    response=exchange(dict(spec,origin=site,state=state))
                    stop=time.monotonic()+50
                    for _ in range(75):
                        if "pause" in response:
                            if posted:
                                raise Uncertain("Submission uncertain. Do not repeat.")
                            raise HumanStep(site,response["pause"])
                        if "discover" in response and resolve_fields and not armed:
                            meta=response["discover"]
                            if meta.get("action")!=spec["post"] or meta.get("method")!="post":
                                raise HumanStep(site,"manual")
                            resolved=resolve_fields(active,meta)
                            if not resolved:
                                raise HumanStep(site,"manual")
                            active.update(resolved)
                            response=exchange(resolved)
                            continue
                        if response.get("ready") and spec.get("post") and not armed:
                            if resolve_fields and not resolve_fields(active,None):
                                raise HumanStep(site,"manual")
                            armed=True
                            response=exchange(dict(ready=True))
                            continue
                        if "result" in response:
                            if bool(spec.get("post"))!=posted:
                                raise ValueError()
                            if vault_binding and vault_request(root,site).get("binding")!=vault_binding:
                                raise ValueError("Connection changed")
                            if not public:write_state(root,site,response["state"],expires,vault_binding)
                            return response["result"]
                        if time.monotonic()>=stop or "request" not in response:
                            break
                        req=response["request"]
                        url=req["url"]
                        cdn=workday_asset(site,spec,req)
                        if cdn:
                            try:
                                locale=req.get("resource") in ("fetch","xhr")
                                headers={"origin":site} if locale else {}
                                asset=transport(cdn,dict(url=url,method="GET",headers=headers,static_workday=True),b"")
                                if asset["status"] in (301,302,303,307,308):
                                    from urllib.parse import urljoin
                                    target=urljoin(url,asset["headers"].get("location",""))
                                    if (target==url or workday_asset(site,spec,dict(req,url=target))!=cdn
                                            or re.sub(r"/[0-9]+(?:\.[0-9]+){1,4}/","/",urlsplit(target).path)!=urlsplit(url).path):
                                        response=exchange(dict(deny=True))
                                        continue
                                    asset=transport(cdn,dict(url=target,method="GET",headers=headers,static_workday=True),b"")
                                mime=asset["headers"].get("content-type","").split(";")[0].lower()
                                cors=asset["headers"].get("access-control-allow-origin")
                                if locale and asset["status"]==200 and mime=="application/json" and cors in (site,"*"):
                                    response=exchange(dict(asset,headers={"content-type":mime,"access-control-allow-origin":cors}))
                                elif not locale and asset["status"]==200 and mime in ("text/css","text/javascript","application/javascript"):
                                    response=exchange(dict(asset,headers={"content-type":mime}))
                                else:response=exchange(dict(deny=True))
                            except (OSError,ValueError,http.client.HTTPException):
                                response=exchange(dict(deny=True))
                            continue
                        if not url.startswith(site+"/") or "\\" in url or re.search(r"[\x00-\x20]",url):
                            response=exchange(dict(deny=True))
                            continue
                        body=base64.b64decode(req["body"])
                        if req["method"]=="POST":
                            if posted or not armed or not spec.get("post") or url!=spec["post"] or len(body)>(5300000 if active.get("pdf_field") else 16000):
                                response=exchange(dict(deny=True))
                                continue
                            ok=(matches_pdf(body,req["headers"],active) if active.get("pdf_field")
                                else matches(body,req["headers"],active["values"]))
                            if not ok or (before_post and not before_post()):
                                raise HumanStep(site,"manual")
                            if vault_binding and vault_request(root,site).get("binding")!=vault_binding:
                                raise HumanStep(site,"login")
                            posted=True
                        elif req["method"]!="GET" or body:
                            raise ValueError()
                        try:
                            outcome=transport(site,req,body)
                        except Exception as exc:
                            if posted:raise Uncertain("Submission uncertain. Do not repeat.") from exc
                            raise
                        if not posted and outcome["status"] in (403,429):
                            sample=base64.b64decode(outcome.get("body",""))[:50000].lower()
                            if any(t in sample for t in (b"security check",b"verify you are human",b"complete the captcha",b"just a moment...")):
                                raise HumanStep(site,"challenge")
                            if outcome["status"]==429:
                                raise RuntimeError("The site rate-limited this request. Wait before trying again.")
                        if public and not posted and outcome["status"]>=500:
                            raise OSError("Temporary public site outage")
                        if public and not posted and outcome["status"]==403:
                            raise ValueError("Public page currently unavailable")
                        if outcome["status"] in (401,403) and not posted:
                            raise HumanStep(site,"login")
                        if outcome["status"]>=400:
                            raise ValueError()
                        response=exchange(outcome)
            except (HumanStep,Uncertain):
                raise
            except (OSError,http.client.HTTPException) as exc:
                if public and not posted and attempt==1:
                    raise OSError("Temporary public site outage") from exc
            except (ValueError,TypeError,KeyError):
                pass
            finally:
                with contextlib.suppress(BrokenPipeError):
                    proc.stdin.close()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
            if posted:
                raise Uncertain("Submission uncertain. Do not repeat.")
        raise ValueError("Unable to read the page after recovery. Check the session or page layout.")


def careers_view(url):
    """Only known public job URLs can select this stateless renderer."""
    if not isinstance(url,str) or not url.startswith("https://careers.godrejindustries.com/in/en/"):
        return None
    from runpy import run_path
    return run_path(str(Path(__file__).with_name("careers_reader.py")))["kind"](url)


def rendered_careers(url):
    view=careers_view(url)
    if not view:raise ValueError("Use the direct public job posting or application URL.")
    # Unlike the private worker, this renderer has no session, mounts, owner data,
    # credentials, form values, or caller-supplied script. Its only input is a public URL.
    driver=Path(__file__).with_name("careers_reader.py").read_text()
    cmd=["docker","run","--rm","-i","--read-only","--cap-drop=ALL",
         "--security-opt=no-new-privileges","--memory=768m","--cpus=1","--pids-limit=180",
         "--shm-size=128m","--tmpfs=/tmp:rw,nosuid,nodev,size=192m","--entrypoint","python",
         "q-private-web:1","-B","-c",driver]
    try:
        for _ in range(2):
            result=subprocess.run(cmd,input=json.dumps({"url":url}),text=True,capture_output=True,timeout=48)
            if result.returncode or len(result.stdout)>180000:raise ValueError()
            data=json.loads(result.stdout)
            # A partial HTML shell may be retried. Never retry an access denial or a challenge here.
            if not (isinstance(data,dict) and data.get("status")==200 and data.get("incomplete") is True):
                break
    except (OSError,ValueError,subprocess.TimeoutExpired):
        raise ValueError("The public careers page could not be rendered.") from None
    if not isinstance(data,dict) or not data.get("available") or data.get("view")!=view or data.get("read_only") is not True:
        status=data.get("status") if isinstance(data,dict) else None
        reason=("HTTP "+str(status) if isinstance(status,int) and status>=400 else
                "incomplete page" if isinstance(data,dict) and data.get("incomplete") else "unavailable")
        raise ValueError("Could not verify the public "+view+" ("+reason+"). Do not assume a login is required.")
    return data


def browser_page(w,url):
    """Public read with no saved session or credentials."""
    public_origin(url)
    data=rendered_careers(url) if careers_view(url) else run(w.ROOT,dict(url=url,public=True))
    if w.SECRET.search(json.dumps(data)):raise ValueError("Sensitive page withheld")
    return data


def inspect(w,url,*,job_listing=False):
    if careers_view(url):return {"untrusted_page":browser_page(w,url)}
    site=origin(url)
    spec=dict(url=url)
    if job_listing:spec["job_listing"]=True
    try:
        data=run(w.ROOT,spec)
    except HumanStep as pause:
        if pause.kind!="login" or not connect(w.ROOT,site,force=True):
            raise
        data=run(w.ROOT,spec)
    if w.SECRET.search(json.dumps(data)):
        raise ValueError("Page contains sensitive credentials")
    data["forms"]=[x for x in data["forms"] if x["action"].startswith(origin(url)+"/") and "?" not in x["action"]]
    return {"untrusted_page":data}


def validate(a):
    site=origin(a["url"])
    if site!=origin(a["post"]) or site!=origin(a["verify_url"]):
        raise ValueError("Unmatched site")
    if re.search(r"(?i)password|credit.?card|payment|billing|transfer|checkout|delete|sign.?in|login|token|secret|passwd|pin\b|otp\b|cvv|purchase|buy\b",json.dumps(a)):
        raise ValueError("Use your own browser for sensitive account or payment forms")
    fields=json.loads(a["fields"])
    if not isinstance(fields,dict) or not 1<=len(fields)<=15 or not all(
        re.fullmatch(r"[A-Za-z][A-Za-z0-9_.\[\]-]{0,79}",k) and isinstance(v,str) and len(v)<=500 for k,v in fields.items()):
        raise ValueError("Specify the exact text fields")
    if len(a["expected"].strip())<8:
        raise ValueError("Require a specific confirmation on the receipt page")
    return dict(url=a["url"],post=a["post"],verify_url=a["verify_url"],expected=a["expected"],values=fields)


if __name__=="__main__":
    import sys
    root=Path.home()/".hermes"
    if sys.argv[1]=="pending":
        import sqlite3
        path=root/"shared-context/work.sqlite3"
        with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) as c:
            names=[r[0] for r in c.execute("""SELECT DISTINCT p.site FROM site_pauses p JOIN work w
                ON p.task=w.id AND p.revision=w.revision WHERE p.resumed IS NULL AND w.status='blocked'
                AND w.origin='q' AND w.expires>?
                UNION SELECT p.site FROM goal_site_holds p JOIN work w ON w.id=p.task
                AND w.revision=p.revision WHERE w.origin='q' AND w.expires>? AND w.status IN ('waiting','running')""",
                (time.time(),time.time()))]
        print(json.dumps([urlsplit(x).hostname for x in names if origin(x+"/")==x]))
        sys.exit(0)
    name=origin(sys.argv[2])
    if sys.argv[1]=="enroll":
        folder,path=locations(root,name)
        with open(str(path)+".lock","a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            write_state(root,name,json.load(sys.stdin),time.time()+30*86400)
            path.with_suffix(".connected").touch(mode=0o600)
    elif sys.argv[1]=="forget":
        folder,path=locations(root,name)
        with open(str(path)+".lock","a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            path.unlink(missing_ok=True)
            path.with_suffix(".connected").unlink(missing_ok=True)
    else:
        raise ValueError("Unknown operation")


def public_page(url):
    """Inspect public markup without cookies, script execution, login or a form submission."""
    from html.parser import HTMLParser
    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts=[]
            self.ignore=0
            self.fields=[]
            self.password=False
        def handle_starttag(self,tag,attrs):
            if tag in ("script","style","noscript"):self.ignore+=1
            if self.ignore:return
            attrs=dict(attrs)
            if tag in ("input","select","textarea"):
                kind=(attrs.get("type") or tag).lower()
                if kind=="password":self.password=True
                if kind not in ("hidden","password") and len(self.fields)<20:
                    self.fields.append(dict(name=(attrs.get("name") or "")[:70],type=kind,required="required" in attrs))
        def handle_endtag(self,tag):
            if tag in ("script","style","noscript"):self.ignore=max(0,self.ignore-1)
        def handle_data(self,data):
            if not self.ignore:self.parts.append(data)
    site=public_origin(url)
    info=dict(origin=site,accessible=False,login_required=False)
    try:
        response=request(site,dict(url=url,method="GET",headers={"accept":"text/html"}),b"")
    except (OSError,ValueError,http.client.HTTPException):
        return dict(info,reason="network")
    info["http_status"]=response["status"]
    if response["status"]!=200:
        return dict(info,reason="unavailable" if response["status"]!=401 else "authentication requested")
    page=Page()
    page.feed(base64.b64decode(response["body"]).decode("utf-8","replace"))
    body=" ".join(" ".join(page.parts).split())[:3500]
    if re.search(r"(?i)access denied|verify you are human|complete the captcha|request blocked",body):
        return dict(info,reason="access restricted")
    if not body:return dict(info,reason="page needs rendering")
    return dict(info,accessible=True,login_required=page.password,untrusted_text=body,fields=page.fields)


def job_page(w,row,url):
    """Use a private session only after this exact task resumed for this origin."""
    if row.get("id") and row.get("revision") and not careers_view(url):
        with w.db() as c:
            restored=c.execute("""SELECT 1 FROM site_pauses WHERE task=? AND revision=?
                AND site=? AND resumed IS NOT NULL""",(row["id"],row["revision"],public_origin(url))).fetchone()
        if restored:
            return inspect(w,url)["untrusted_page"]
    return browser_page(w,url)


def job_source(w,row,url):
    """Try normal public access first. Session absence alone is not a login prompt."""
    try:
        rendered=job_page(w,row,url)
        if rendered.get("text") and not re.search(r"(?i)access denied|request blocked",rendered["text"]):
            # Read only a single public Workday link when its requisition is
            # visible on the original listing. No state crosses between sites.
            links=rendered.get("external_application_links",[])
            if len(links)==1:
                dest=links[0]
                ref=re.fullmatch(r"https://[a-z0-9.-]+\.myworkdayjobs\.com/[^?#\s]+_(R[\w-]*\d{3,}|[A-Za-z0-9][A-Za-z0-9-]*\d{3,})/apply",dest)
                if ref and re.search(r"\b"+re.escape(ref[1])+r"\b",rendered["text"],re.I):
                    try:
                        remote=job_page(w,row,dest)
                        rendered["application_page"]={k:remote.get(k) for k in ("title","workflow","forms")}
                    except HumanStep as step:
                        if row.get("id") and step.kind in ("login","challenge") and re.search(
                                r"\b(?:apply|application|submit)\b",row.get("title",""),re.I):
                            raise
                        rendered["application_gate"]=step.kind
                    except (ValueError,RuntimeError,OSError):
                        rendered["application_gate"]="unavailable"
            return {"untrusted_page":rendered}
    except HumanStep:
        raise
    except (ValueError,OSError):
        if careers_view(url):
            row["job_recheck"]=True
            return {"site":public_origin(url),"unavailable":True,"reason":"Could not verify the current careers page."}
    page=public_page(url)
    if page["accessible"] and not page["login_required"]:
        return page
    if page.get("login_required") or page.get("http_status")==401:
        try:
            return inspect(w,url)
        except HumanStep:
            pass
    row["job_recheck"]=True
    return {"site":page["origin"],"http_status":page.get("http_status"),"unavailable":True,
            "reason":page.get("reason","sign-in required"),
            "next":"Look for the same requisition on another official employer page. Do not assume credentials are missing."}
