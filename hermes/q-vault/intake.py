"""Registration for an owner-approved, verified job posting. No public signup endpoint."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import time
from urllib.parse import urlsplit
from nacl.public import PublicKey,SealedBox

TICKETS=Path("/var/lib/q-job-requests")
SOCKET="/run/q-vault/grant.sock"


def request(payload):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect(SOCKET)
        sock.sendall(json.dumps(payload).encode()+b"\n")
        return json.loads(sock.makefile("rb").readline(5000))


def key(site):
    return hashlib.sha256(site.encode()).hexdigest()


def check(site):
    return request(dict(action="check",site=key(site)))


def ticket(ident):
    if not re.fullmatch("[a-f0-9]{32}",ident):
        raise ValueError()
    with os.fdopen(os.open(TICKETS/ident,os.O_RDONLY|os.O_NOFOLLOW)) as f:
        meta=os.fstat(f.fileno())
        if (not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1 or meta.st_size>4096 or
            meta.st_uid!=TICKETS.stat().st_uid or meta.st_mode&0o037):
            raise ValueError()
        obj=json.loads(f.read(4096))
        if set(obj)-{"id","created","expires","signup","source","login","account","sender","signup_email"}:
            raise ValueError()
    if not 0<obj["expires"]-obj["created"]<=60 or obj["id"]!=ident or not 0<=time.time()-obj["created"]<=60 or obj["expires"]<=time.time():
        raise ValueError()
    return obj


def password():
    alphabet="abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    parts=[secrets.choice(alphabet) for _ in range(19)]
    parts+=[secrets.choice(chars) for chars in ["abcdef","QWERTY","23456789","!-_+@"]]
    secrets.SystemRandom().shuffle(parts)
    return "".join(parts)


def seal(public,item):
    return base64.b64encode(SealedBox(public).encrypt(json.dumps(item).encode())).decode()


def register(service,job,worker,account_check):
    join=job["signup"]
    site="https://"+urlsplit(join).netloc
    for url in [job["source"],join,job["login"]]:
        if not url.startswith(site+"/") or not re.fullmatch(r"https://[a-z0-9.-]+\.[a-z]{2,}/[\w./~-]*",url,re.ASCII):
            raise ValueError()
    if not re.search(r"(?i)(?:register|registration|create[-_]?account|sign[-_]?up)",urlsplit(join).path):
        raise ValueError()
    if job["login"]==join or not re.fullmatch(r"[\w.+-]+@gmail\.com",job["account"]):
        raise ValueError()
    status=check(site)
    if status.get("exists") or status.get("pending") or service.lookup(site):
        return {"status":"existing"}
    if not status.get("pub"):
        return {"status":"unlock"}
    account_check(job["account"])
    if time.time()>=job["expires"]:raise ValueError()
    # Only the Vault has the private key for this inbox. A second box is for future sign-in.
    identity=secrets.token_hex(16)
    item=dict(url=job["login"],user=job["account"],password=password(),binding=identity,
              factor={"kind":"email","sender":job["sender"]} if job.get("sender") else {"kind":"manual"})
    result=request(dict(action="reserve",site=key(site),binding=identity,pub=status["pub"],
        box=seal(PublicKey(base64.b64decode(status["pub"],validate=True)),item),
        grantBox=seal(service.key.public_key,item)))
    if result.get("reserved") is not True:
        return {"status":"held"}
    state="uncertain"
    completion={}
    try:
        if job["expires"]>time.time():
            session=dict(item,signup=join,signup_email=job.get("signup_email") is True and not job.get("sender"),
                         registration_id=job.get("id"))
            result=worker(session,site)
            if result.get("cookies") and result.get("registered") is True:
                # Only a verified registration may persist a newly matched sender.
                if session["signup_email"] and session["factor"]["kind"]=="email":
                    saved_item=dict(item,factor=session["factor"])
                    completion=dict(pub=status["pub"],box=seal(PublicKey(base64.b64decode(status["pub"],validate=True)),saved_item),
                                    grantBox=seal(service.key.public_key,saved_item))
                state="verified"
    except Exception:
        pass
    saved=request(dict(action="finish",site=key(site),binding=identity,state=state,**completion))
    if state!="verified" or not saved.get("saved"):
        return {"status":"uncertain"}
    return dict(status="verified",binding=identity,state={"cookies":result["cookies"],"origins":[]})
