"""Private, single-challenge factors for an enrolled Q Vault sign-in.
No standalone command or model tool. Only the sign-in broker may request a factor.
"""
from email.utils import getaddresses
import base64
import re
import time
from urllib.parse import urlsplit

ADDRESS=re.compile(r"[a-z0-9][a-z0-9._+-]{0,63}@[a-z0-9][a-z0-9.-]{1,188}\.[a-z]{2,24}")
FORBIDDEN=re.compile(r"reset|recover|new password|change (?:your )?(?:email|password)|transfer|payment|purchase|transaction|withdraw|enrol|authorize access|security settings|link (?:your )?account",re.I)
SIGN_IN=re.compile(r"\b(?:sign[ -]?in|log[ -]?in|verify (?:your )?identity|two[ -]factor|multi[ -]factor|one[ -]time (?:passcode|password|code)|authentication code)\b",re.I)


def validate(item):
    factor=item.get("factor",{"kind":"manual"})
    kind=factor["kind"]
    if kind=="manual" and set(factor)=={"kind"}:
        return factor
    if kind=="totp" and set(factor)=={"kind","seed"}:
        seed=factor["seed"]
        if re.fullmatch("[A-Z2-7]{26,103}",seed) and 16<=len(base64.b32decode(seed+"="*(-len(seed)%8)))<=64:
            return factor
    if kind=="email" and set(factor)=={"kind","sender"}:
        sender=factor["sender"].lower()
        account=item["user"].lower()
        if not ADDRESS.fullmatch(sender) or not ADDRESS.fullmatch(account) or not account.endswith("@gmail.com"):
            raise ValueError("Check the login email and sender")
        host=urlsplit(item["url"]).hostname
        domain=sender.split("@")[1]
        if (host==domain or host.endswith("."+domain) or domain.endswith("."+host)) and domain!="gmail.com":
            return factor
    raise ValueError("Check the verification method")


REGISTRATION=re.compile(r"\b(?:sign[ -]?up|regist(?:er|ration)|new (?:candidate )?account|account (?:creation|activation|verification)|verify (?:your )?(?:email|account)|confirm (?:your )?(?:email|registration)|email verification)\b",re.I)


def signup_notice(item,start,*,mail,active):
    """Resolve one authenticated sender inside an ongoing approved signup only."""
    site=urlsplit(item["url"])
    if (item.get("signup_email") is not True or validate(item)["kind"]!="manual" or
        site.scheme!="https" or site.netloc!=site.hostname or
        not item.get("signup","").startswith("https://"+site.netloc+"/") or
        not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,24}",site.hostname) or
        site.hostname in {"gmail.com","google.com","accounts.google.com"}):
        raise ValueError("No active employer signup")
    if not 0<=time.time()-start<=60:raise ValueError("Expired signup")
    account=item["user"].casefold()
    if not ADDRESS.fullmatch(account) or not account.endswith("@gmail.com"):
        raise ValueError("Unverified account")
    deadline=min(start+85,time.time()+47)
    while time.time()<deadline and active():
        rows=mail(account,"@"+site.hostname,start)
        if not rows:
            time.sleep(4)
            continue
        if len(rows)!=1:break
        headers=rows[0]["payload"]["headers"]
        senders=getaddresses([x["value"] for x in headers if x["name"].lower()=="from"])
        if len(senders)!=1:break
        sender=senders[0][1].casefold()
        if not ADDRESS.fullmatch(sender) or sender.split("@")[1]!=site.hostname:break
        candidate=dict(item,factor=dict(kind="email",sender=sender))
        validate(candidate)
        if not matching_notice(candidate,rows[0],start,time.time()) or not active() or time.time()>deadline:
            break
        item["factor"]=candidate["factor"]
        # Reuse the identical authenticated record for the existing freshness and replay checks.
        def selected(user,address,stamp):
            if (user,address,stamp)!=(account,sender,start):raise ValueError()
            return rows
        return selected
    raise ValueError("No unique signup notice for this employer")


def matching_notice(item,message,start,now):
    """Reject forwarded, stale, ambiguous or unrelated notifications, including recovery mail."""
    if not (start<=int(message["internalDate"])/1000<=now+1 and now-start<=90):
        return False
    if set(message.get("labelIds",())) & {"SENT","TRASH","DRAFT","SPAM"}:
        return False
    headers={}
    for header in message["payload"]["headers"]:
        headers.setdefault(header["name"].lower(),[]).append(header["value"])
    def only(name):
        vs=headers.get(name,[])
        return vs[0].strip() if len(vs)==1 else ""
    def addresses(name):
        return [addr.casefold() for _,addr in getaddresses(headers.get(name,[]))]
    account=item["user"].casefold()
    sender=item["factor"]["sender"].casefold()
    if addresses("from")!=[sender] or addresses("to")!=[account] or only("delivered-to").lower()!=account:
        return False
    domain=sender.split("@")[1]
    auth=" ".join(only("authentication-results").lower().split())
    if not (auth.startswith("mx.google.com;") and "dkim=pass" in auth and
            re.search(r"\bdmarc=pass\b[^;]*\bheader\.from="+re.escape(domain)+r"(?:\s|;|$)",auth)):
        return False
    subject=only("subject")
    text=subject+" "+message.get("snippet","")
    if not subject or re.search(r"^(?:(?:re|fw|fwd)\s*:)",subject,re.I) or FORBIDDEN.search(text):
        return False
    if item.get("signup_email") is True and "signup" in item:
        if (not REGISTRATION.search(text) or re.search(r"\b(?:sign[ -]?in|log[ -]?in|existing account)\b",text,re.I)
            or not re.search(r"\bdkim=pass\b[^;]*\bheader\.(?:d=|i=[^@\s;]*@)"+re.escape(domain)+r"(?:\s|;|$)",auth)):
            return False
    elif not SIGN_IN.search(text) and not ("signup" in item and REGISTRATION.search(text)):
        return False
    # Delegated subdomains cannot use a notice intended for another tenant.
    host=urlsplit(item["url"]).hostname
    if host!=domain and not domain.endswith("."+host) and not re.search(
            r"(?<![\w.-])"+re.escape(host)+r"(?![\w.-])",text,re.I):
        return False
    if not re.search(r"\b(?:code|otp|passcode|one.time password)\b",text,re.I):
        return False
    return len(set(re.findall(r"(?<!\w)[0-9]{6}(?!\w)",text)))==1


def in_session(item,kind,start,*,mail,active,used):
    """Fail closed unless the current login and the opt-in method agree."""
    factor=validate(item)
    if kind not in ("email","totp") or factor["kind"]!=kind or not active():
        raise ValueError("No matching grant")
    if not 0<=time.time()-start<=60:
        raise ValueError("Login timed out")
    if kind=="totp":
        import pyotp
        remaining=30-time.time()%30
        if remaining<7:
            time.sleep(remaining+.2)
        if not active():raise ValueError("Login access changed")
        return pyotp.TOTP(factor["seed"]).at(time.time())
    deadline=min(start+85,time.time()+47)
    while time.time()<deadline:
        if not active():raise ValueError("Login access changed")
        notices=mail(item["user"].casefold(),factor["sender"],start)
        if notices:
            if len(notices)!=1 or not matching_notice(item,notices[0],start,time.time()):
                raise ValueError("Cannot establish the matching sign-in")
            notice=notices[0]
            if not active() or time.time()>deadline or not used(notice["id"]):
                raise ValueError("Expired or previously used notification")
            subject=next(h["value"] for h in notice["payload"]["headers"] if h["name"].lower()=="subject")
            return re.search(r"(?<!\w)[0-9]{6}(?!\w)",subject+" "+notice.get("snippet",""))[0]
        time.sleep(4)
    raise ValueError("Verified sign-in email unavailable")
