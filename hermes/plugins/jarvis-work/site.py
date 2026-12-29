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
import zlib
from urllib.parse import urljoin,urlsplit,parse_qsl,unquote,quote


class PageError(ValueError):
    """A permanent read failure. Never include remote content in the message."""
    def __init__(self,kind,message,status=None):
        self.kind=kind
        self.status=status
        super().__init__(message)


class TemporaryFailure(OSError):
    def __init__(self,kind,message,status=None):
        self.kind=kind
        self.status=status
        super().__init__(message)


class RateLimited(RuntimeError):
    kind="rate_limit"
    status=429


class ResourceLimit(PageError):
    def __init__(self,message):
        super().__init__("limit",message)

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


def _destination(url):
    # Check raw input before urlsplit strips controls or normalizes the authority.
    invalid=PageError("url","Use a valid public HTTPS URL without credentials or fragments.")
    if (not isinstance(url,str) or len(url)>8192 or not url.startswith("https://")
            or re.search(r"[\s\x00-\x1f\x7f\\#]",url)):
        raise invalid
    try:
        parsed=urlsplit(url)
        host=parsed.hostname
    except ValueError:
        raise invalid from None
    if (not host or parsed.netloc!=host or len(host)>253
            or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",host)
            or host.endswith((".localhost",".local",".internal",".home.arpa",".onion"))
            or parsed.path.startswith("//") or re.search(r"%(?![a-fA-F0-9]{2})",url)
            or re.search(r"(?i)%(?:0[0-9a-f]|1[0-9a-f]|7f|5c)",url)):
        raise invalid
    return "https://"+host


def origin(url):
    site=_destination(url)
    if not url.startswith(site+"/") or "?" in url:
        raise PageError("url","Use a public HTTPS URL on the connected site with no query string")
    return site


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


def _public_address(value):
    addr=ipaddress.ip_address(value)
    return (addr.is_global and not addr.is_multicast and not addr.is_reserved
            and not addr.is_loopback and not addr.is_link_local and not addr.is_unspecified
            and not (addr.version==6 and (addr.ipv4_mapped or addr.sixtofour or addr.teredo)))


def _response_body(res,limit,deadline):
    if res.length is not None and res.length>limit:
        raise ResourceLimit("Response exceeds limit")
    data=bytearray()
    while len(data)<=limit:
        if time.monotonic()>=deadline:raise TimeoutError()
        chunk=res.read1(min(65536,limit+1-len(data)))
        if not chunk:break
        data.extend(chunk)
    if len(data)>limit:raise ResourceLimit("Response exceeds limit")
    if res.length:raise http.client.IncompleteRead(b"",res.length)
    encoding=res.getheader("Content-Encoding","identity").strip().lower()
    if encoding in ("gzip","deflate"):
        try:
            decoder=zlib.decompressobj(31 if encoding=="gzip" else 15)
            data=decoder.decompress(data,limit+1)
        except zlib.error:
            raise PageError("encoding","Invalid compressed response.") from None
        if len(data)>limit:raise ResourceLimit("Response exceeds limit")
        if not decoder.eof or decoder.unused_data:
            raise PageError("encoding","Incomplete or ambiguous compressed response.")
    elif encoding not in ("","identity"):
        raise PageError("encoding","Unsupported response encoding.")
    return data


def request(site,req,body,*,deadline=None):
    if _destination(req["url"])!=site or req["method"] not in ("GET","POST") or (req["method"]=="GET" and body):
        raise PageError("destination","Request outside the permitted site or method.")
    u=urlsplit(req["url"])
    name=urlsplit(site).hostname
    deadline=min(deadline or float("inf"),time.monotonic()+10)
    try:
        addresses=socket.getaddrinfo(name,443,type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        if exc.errno==socket.EAI_NONAME:
            raise PageError("dns","Site name does not resolve.") from None
        raise
    if not addresses or any(not _public_address(x[4][0]) for x in addresses):
        raise PageError("destination","No public destination")
    # Fail over only while connecting, before TLS or any HTTP bytes. Keep SNI
    # and certificate validation bound to the original name, never resolve again.
    def dial(*args,**kwargs):
        error=TimeoutError()
        for family,kind,proto,_,address in addresses[:4]:
            left=deadline-time.monotonic()
            if left<=0:break
            try:
                sock=socket.socket(family,kind,proto)
                try:
                    sock.settimeout(min(3,left))
                    sock.connect(address)
                    sock.settimeout(max(.01,deadline-time.monotonic()))
                    return sock
                except Exception:
                    sock.close()
                    raise
            except OSError as exc:
                error=exc
        raise error
    client=http.client.HTTPSConnection(name,timeout=10,context=ssl.create_default_context())
    client._create_connection=dial
    allowed={"cookie","user-agent","accept","accept-language","content-type","origin","referer","authorization","x-csrf-token","x-xsrf-token"}
    headers={k:v for k,v in req["headers"].items() if k.lower() in allowed}
    headers["accept-encoding"]="gzip, deflate"
    try:
        target=(u.path or "/")+("?"+u.query if u.query else "")
        client.request(req["method"],quote(target,safe="/?:@!$&'()*+,;=%-._~[]"),body or None,headers)
        res=client.getresponse()
        limit=4_000_000 if req.get("resource")=="script" or (req.get("static_workday") and name.endswith(".myworkdaycdn.com")) else 2_000_000
        if sum(len(k)+len(v) for k,v in res.getheaders())>65536:
            raise ResourceLimit("Response headers exceed limit")
        if len(res.headers.get_all("location",[]))>1:
            raise PageError("redirect","Ambiguous redirect destination.")
        data=_response_body(res,limit,deadline)
        return dict(status=res.status,headers={k.lower():v for k,v in res.getheaders()
                  if k.lower() in ("location","content-type","set-cookie","content-security-policy",
                                   "x-content-type-options","x-frame-options","referrer-policy","retry-after")
                  or (req.get("static_workday") and k.lower()=="access-control-allow-origin")},
                  body=base64.b64encode(data).decode())
    except ssl.SSLCertVerificationError:
        raise PageError("tls","Site certificate verification failed.") from None
    finally:
        client.close()


def generation(root,site):
    marker=locations(root,site)[1].with_suffix(".connected")
    return marker.stat().st_mtime_ns if marker.is_file() else 0


def public_origin(url):
    site=_destination(url)
    parts=urlsplit(url)
    invalid=PageError("url","Use a direct public page without private or unsupported URL parameters.")
    try:
        path=unquote(parts.path,errors="strict")
    except UnicodeError:
        raise invalid from None
    if (len(url)>2048 or re.search(r"(?i)%(?:2f|25|3f|23)",parts.path)
            or any(segment in (".","..") for segment in path.split("/"))
            or re.search(r"(?i)(?:^|[/;])(?:jsessionid|sessionid|token|access_token|password|api[_-]?key)[=/]",path)):
        raise invalid
    if "?" not in url or re.fullmatch(r"(?:jobSeqNo|jobId|job_id|requisitionId)=[A-Za-z0-9_-]{1,90}",parts.query):
        return site
    # A narrow public search/pagination vocabulary. Private reads and all
    # submission/receipt URLs still go through the query-free origin().
    if not parts.query or len(parts.query)>512 or parts.query.count("&")>=6:
        raise invalid
    seen=set()
    for field in parts.query.split("&"):
        key,_,value=field.partition("=")
        try:
            value=unquote(value,errors="strict")
        except UnicodeError:
            raise invalid from None
        if (key in seen or key not in {"q","query","search","page","p","sort","order","lang","category","location","limit","offset"}
                or not value.strip() or not re.fullmatch(r"[\w .+,~-]{1,120}",value)
                or (key in {"page","p","limit","offset"} and not re.fullmatch(r"[0-9]{1,7}",value))):
            raise invalid
        seen.add(key)
    return site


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


_REDIRECTS={301,302,303,307,308}
_MAX_REQUESTS=75
_MAX_BYTES=16_000_000
_MAX_FRAME=750_000


def _redirect(site,url,response,seen,public):
    location=response["headers"].get("location","")
    try:
        if (not isinstance(location,str) or not location or location.startswith("///") or len(location)>2048
                or re.search(r"[\x00-\x20\x7f\\#]",location)):
            raise ValueError()
        target=urljoin(url,location)
        if public_origin(target)!=site or (not public and origin(target)!=site):
            raise ValueError()
        if re.search(r"(?i)(?:^|/)(?:log[-_]?out|sign[-_]?out|unsubscribe|delete|revoke|remove|checkout)(?:[/.;]|$)",
                     unquote(urlsplit(target).path)):
            raise ValueError()
    except ValueError:
        raise PageError("redirect","Blocked an unsafe or off-site redirect.",response["status"]) from None
    if target==site:target+="/"
    if target in seen or len(seen)>=5:
        raise PageError("redirect","Redirect loop or too many redirects.",response["status"])
    seen.add(target)
    return target


def _check_status(site,outcome,public):
    status=outcome["status"]
    if 200<=status<300:return
    if status in (401,403,429,503):
        sample=base64.b64decode(outcome.get("body","")[:66668]).lower()
        if any(t in sample for t in (b"security check",b"verify you are human",b"complete the captcha",
                                     b"checking your browser",b"just a moment...")):
            raise HumanStep(site,"challenge")
    if status==429:
        raise RateLimited("The site rate-limited this request. Wait before trying again.")
    if status==401 or (status==403 and not public):
        raise HumanStep(site,"login")
    if status in (408,425,500,502,503,504):
        if outcome.get("headers",{}).get("retry-after"):
            raise TemporaryFailure("retry_after",f"Site requested a later retry (HTTP {status}).",status)
        raise TemporaryFailure("http",f"Temporary site error (HTTP {status}).",status)
    kind={403:"forbidden",404:"not_found",410:"gone"}.get(status,"http")
    raise PageError(kind,f"Page unavailable (HTTP {status}).",status)


class _Budget:
    """One allowance across browser restarts, redirects and Workday assets."""
    def __init__(self,transport):
        self.transport=transport
        self.deadline=time.monotonic()+50
        self.requests=0
        self.frames=0
        self.remaining=_MAX_BYTES

    def fetch(self,site,req,body):
        if time.monotonic()>=self.deadline:raise TimeoutError()
        if self.requests>=_MAX_REQUESTS or self.remaining<=0:
            raise ResourceLimit("Browser request or download limit reached.")
        self.requests+=1
        if self.transport is None:
            response=request(site,req,body,deadline=self.deadline)
        else:
            response=self.transport(site,req,body)
        encoded=response.get("body","")
        self.remaining-=len(encoded)//4*3-encoded[-2:].count("=")
        if self.remaining<0:raise ResourceLimit("Browser download limit reached.")
        return response


@contextlib.contextmanager
def _worker(command,budget,spec):
    # Bound both directions, including partial lines and a stalled pipe reader.
    proc=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,bufsize=0)
    try:
        os.set_blocking(proc.stdin.fileno(),False)
        os.set_blocking(proc.stdout.fileno(),False)
        with selectors.DefaultSelector() as selector:
            def exchange(payload):
                budget.frames+=1
                if budget.frames>200:raise ResourceLimit("Browser message limit reached.")
                deadline=min(budget.deadline,time.monotonic()+(32 if spec.get("post") else 18))
                def wait(stream,event):
                    selector.register(stream,event)
                    try:
                        left=deadline-time.monotonic()
                        if left<=0 or not selector.select(left):raise TimeoutError()
                    finally:
                        selector.unregister(stream)
                data=memoryview((json.dumps(payload)+"\n").encode())
                if len(data)>8_000_000:raise ResourceLimit("Browser input exceeds limit.")
                while data:
                    wait(proc.stdin,selectors.EVENT_WRITE)
                    data=data[os.write(proc.stdin.fileno(),data):]
                line=bytearray()
                limit=7_500_000 if spec.get("post") and spec.get("pdf_bytes") else _MAX_FRAME
                while not line.endswith(b"\n"):
                    wait(proc.stdout,selectors.EVENT_READ)
                    chunk=os.read(proc.stdout.fileno(),65536)
                    if not chunk:raise TemporaryFailure("worker","Browser stopped before completing the page.")
                    line.extend(chunk)
                    if len(line)>limit:raise ResourceLimit("Browser output exceeds limit.")
                message=json.loads(line)
                if not isinstance(message,dict):raise ValueError()
                if len(line)>_MAX_FRAME and message.get("request",{}).get("method")!="POST":
                    raise ResourceLimit("Browser output exceeds limit.")
                return message
            yield exchange
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def _asset(budget,site,spec,req,cdn):
    """The only off-origin exception. No cookies, per-page headers or state."""
    url=req["url"]
    locale=req.get("resource") in ("fetch","xhr")
    headers={"origin":site} if locale else {}
    def get(target):
        return budget.fetch(cdn,dict(url=target,method="GET",headers=headers,static_workday=True),b"")
    asset=get(url)
    if asset["status"] in _REDIRECTS:
        target=urljoin(url,asset["headers"].get("location",""))
        if (target==url or workday_asset(site,spec,dict(req,url=target))!=cdn
                or re.sub(r"/[0-9]+(?:\.[0-9]+){1,4}/","/",urlsplit(target).path)!=urlsplit(url).path):
            return dict(deny=True)
        asset=get(target)
    mime=asset["headers"].get("content-type","").split(";")[0].strip().lower()
    cors=asset["headers"].get("access-control-allow-origin")
    if locale and asset["status"]==200 and mime=="application/json" and cors in (site,"*"):
        return dict(asset,headers={"content-type":mime,"access-control-allow-origin":cors})
    if not locale and asset["status"]==200 and mime in ("text/css","text/javascript","application/javascript"):
        return dict(asset,headers={"content-type":mime})
    return dict(deny=True)


@contextlib.contextmanager
def _session(root,site,spec):
    # Stateless reads never open a private session. Keep the per-site lock
    # for submissions and receipt checks even when the form is anonymous.
    if spec.get("public") and not spec.get("post") and not spec.get("receipt_only") and "generation" not in spec:
        yield 0,{"cookies":[],"origins":[]}
        return
    _,path=locations(root,site)
    with open(str(path)+".lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if "generation" in spec and spec["generation"]!=generation(root,site):
            raise HumanStep(site,"login")
        yield (0,{"cookies":[],"origins":[]}) if spec.get("public") else read_state(root,site)


def browser_command():
    return ["docker","run","--rm","-i","--network=none","--read-only","--cap-drop=ALL",
        "--security-opt=no-new-privileges","--memory=768m","--cpus=1","--pids-limit=180",
        "--shm-size=128m","--tmpfs=/tmp:rw,nosuid,nodev,size=192m",
        "--entrypoint","python","q-private-web:1","-B","-c",
        Path(__file__).with_name("page_worker.py").read_text()]


def run(root,spec,transport=None,*,before_post=None,resolve_fields=None):
    # Only the campaign host can supply a resolver. A page never chooses values.
    if type(spec.get("public",False)) is not bool:
        raise PageError("scope","Invalid session scope.")
    public=spec.get("public",False)
    read_only=not spec.get("post") and not spec.get("receipt_only")
    if spec.get("receipt_only") and (spec.get("post") or spec["url"]!=spec.get("verify_url")):
        raise ValueError("Receipt checks are read-only and bound to one destination")
    if resolve_fields and not (before_post and spec.get("application") and spec.get("post")):
        raise ValueError("Missing application scope")
    if public and spec.get("post") and not (spec.get("application") and before_post):
        raise ValueError("Public applications require a live authorization")
    site=public_origin(spec["url"]) if public and read_only else origin(spec["url"])
    if "follow" in spec:
        steps=spec["follow"]
        if (not read_only or spec.get("account_check") or spec.get("application")
                or not isinstance(steps,list) or len(steps)>3):
            raise HumanStep(site,"manual")
        try:
            if any(origin(step)!=site for step in steps) or len(set([spec["url"],*steps]))!=1+len(steps):
                raise ValueError()
        except ValueError:
            raise HumanStep(site,"manual") from None
    if not read_only and any(origin(spec[k])!=site for k in ("post","verify_url") if k in spec):
        raise ValueError("All form pages must use the connected site")
    spec=dict(spec,dynamic=resolve_fields is not None)
    if not urlsplit(spec["url"]).path:
        spec["url"]=site+"/"+spec["url"][len(site):]
    command=browser_command()
    with _session(root,site,spec) as (expires,state):
        vault_binding=state.pop("vault_binding",None)
        budget=_Budget(transport)
        seen={spec["url"]}
        posted=False
        retried=False
        while True:
            armed=False
            active=spec.copy()
            path=[spec["url"],*spec["follow"]] if spec.get("follow") else []
            if vault_binding and (retried or len(seen)>1) and vault_request(root,site).get("binding")!=vault_binding:
                raise HumanStep(site,"login")
            try:
                with _worker(command,budget,spec) as exchange:
                    response=exchange(dict(spec,origin=site,state=state))
                    while True:
                        if "pause" in response:
                            raise HumanStep(site,response["pause"])
                        if "error" in response:
                            if response["error"] in ("timeout","navigation"):
                                raise TemporaryFailure(response["error"],"Browser navigation did not finish.")
                            raise PageError("layout","The browser could not verify this page.")
                        if "discover" in response and resolve_fields and not armed:
                            meta=response["discover"]
                            if meta.get("action")!=spec["post"] or meta.get("method")!="post":
                                raise HumanStep(site,"manual")
                            resolved=resolve_fields(active,meta)
                            if not resolved:raise HumanStep(site,"manual")
                            active.update(resolved)
                            response=exchange(resolved)
                            continue
                        if response.get("ready") is True and spec.get("post") and not armed:
                            if resolve_fields and not resolve_fields(active,None):
                                raise HumanStep(site,"manual")
                            armed=True
                            response=exchange(dict(ready=True))
                            continue
                        if "result" in response:
                            if path or bool(spec.get("post"))!=posted or not isinstance(response["result"],dict):
                                raise PageError("protocol","Unexpected browser result.")
                            if vault_binding and vault_request(root,site).get("binding")!=vault_binding:
                                raise PageError("session","Connection changed")
                            if not public:write_state(root,site,response["state"],expires,vault_binding)
                            return response["result"]
                        req=response["request"]
                        url=req["url"]
                        document=req.get("resource","document")=="document"
                        main=document and req.get("main") is not False
                        if main and spec.get("follow"):
                            if not path or url!=path.pop(0) or req["method"]!="GET" or req["body"]:
                                raise HumanStep(site,"manual")
                        cdn=workday_asset(site,spec,req) if not spec.get("follow") else None
                        if cdn:
                            try:
                                outcome=_asset(budget,site,spec,req,cdn)
                            except ResourceLimit:
                                raise
                            except (OSError,ValueError,http.client.HTTPException):
                                outcome=dict(deny=True)
                            response=exchange(outcome)
                            continue
                        if main and public and read_only:
                            if public_origin(url)!=site:
                                raise PageError("destination","Blocked off-site page navigation.")
                        try:
                            allowed=_destination(url)==site
                        except ValueError:
                            allowed=False
                        if not allowed or req["method"] not in ("GET","POST"):
                            response=exchange(dict(deny=True))
                            continue
                        body=base64.b64decode(req["body"],validate=True)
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
                        elif body:
                            response=exchange(dict(deny=True))
                            continue
                        if public and not spec.get("post"):
                            req=dict(req,headers={k:v for k,v in req["headers"].items()
                                     if k.lower() in ("accept","accept-language","user-agent","origin","referer")})
                        optional=read_only and not main
                        try:
                            outcome=budget.fetch(site,req,body)
                        except ResourceLimit:
                            raise
                        except (OSError,http.client.HTTPException,PageError):
                            if not optional:raise
                            response=exchange(dict(deny=True))
                            continue
                        status=outcome["status"]
                        if optional and not 200<=status<300:
                            response=exchange(dict(deny=True))
                            continue
                        if status in _REDIRECTS:
                            # Never hand an unchecked Location to Chromium. Start a new
                            # document so relative links and cookie paths use the final URL.
                            if not read_only or spec.get("account_check") or spec.get("follow") or url!=spec["url"]:
                                raise PageError("redirect","Redirect outside the approved read.",status)
                            spec["url"]=_redirect(site,url,outcome,seen,public)
                            break
                        _check_status(site,outcome,public)
                        response=exchange(outcome)
            except Exception as exc:
                if posted:
                    raise Uncertain("Submission uncertain. Do not repeat.") from exc
                if isinstance(exc,(PageError,HumanStep,Uncertain,RateLimited)):
                    raise
                if isinstance(exc,TemporaryFailure) and exc.kind=="retry_after":
                    raise
                if isinstance(exc,(ValueError,KeyError,TypeError,AttributeError,RecursionError)):
                    raise PageError("protocol","Invalid browser message or page data.") from None
                if not isinstance(exc,(OSError,http.client.HTTPException)):
                    raise
                if armed or retried or time.monotonic()+.25>=budget.deadline:
                    if isinstance(exc,TemporaryFailure):raise
                    if isinstance(exc,TimeoutError):
                        raise TemporaryFailure("timeout","The browser or site timed out.") from None
                    raise TemporaryFailure("network","Browser or site temporarily unavailable.") from None
                retried=True
                time.sleep(.25)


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


def browser_page(w,url,*,follow=None):
    """Public read with no saved session or credentials."""
    public_origin(url)
    if follow and careers_view(url):raise ValueError("Open the individual career listing.")
    spec=dict(url=url,public=True)
    if follow:spec["follow"]=follow
    data=rendered_careers(url) if careers_view(url) else run(w.ROOT,spec)
    if w.SECRET.search(json.dumps(data)):raise ValueError("Sensitive page withheld")
    return data


def inspect(w,url,*,job_listing=False,follow=None):
    # Worker MCP site_read and Telegram use one policy. Existing job flows
    # have their own application and receipt checks.
    if not job_listing and not careers_view(url) and hasattr(w,'access'):
        return w.access.read(w,url,follow=follow)
    return browser_read(w,url,job_listing=job_listing,follow=follow)


def browser_read(w,url,*,job_listing=False,follow=None):
    if careers_view(url):return {"untrusted_page":browser_page(w,url,follow=follow)}
    site=origin(url)
    spec=dict(url=url)
    if follow:spec["follow"]=follow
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
                AND w.origin='q' AND (w.expires IS NULL OR w.expires>?)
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
    seen={url}
    deadline=time.monotonic()+20
    try:
        while True:
            response=request(site,dict(url=url,method="GET",headers={"accept":"text/html"}),b"",deadline=deadline)
            info["http_status"]=response["status"]
            if response["status"] not in _REDIRECTS:break
            url=_redirect(site,url,response,seen,True)
        _check_status(site,response,True)
    except HumanStep as step:
        return dict(info,reason="authentication requested" if step.kind=="login" else "access restricted",failure=step.kind)
    except (PageError,TemporaryFailure,RateLimited) as exc:
        return dict(info,reason=str(exc),failure=exc.kind)
    except (OSError,ValueError,http.client.HTTPException):
        return dict(info,reason="network",failure="network")
    if response["status"]!=200:
        return dict(info,reason="unavailable",failure="http")
    mime=response.get("headers",{}).get("content-type","").split(";")[0].strip().lower()
    if mime not in ("","text/html","application/xhtml+xml","text/plain"):
        return dict(info,reason="unsupported page type",failure="content_type")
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
    # Public markup is untrusted. A login form cannot opt a task into Vault.
    # Only job_page's task/revision-bound resume may select a saved session.
    row["job_recheck"]=True
    return {"site":page["origin"],"http_status":page.get("http_status"),"unavailable":True,
            "reason":page.get("reason","sign-in required"),
            "next":"Look for the same requisition on another official employer page. Do not assume credentials are missing."}
