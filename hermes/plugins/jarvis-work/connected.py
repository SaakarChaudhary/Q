"""Resolve a single account by verified provider identity before every operation."""
from pathlib import Path
import re
import json
import runpy
from functools import cache
from contextlib import contextmanager
from contextvars import ContextVar
import urllib.parse
import urllib.request
from datetime import datetime


@cache
def _google_class():
    # The transport shares verified identity and session metadata across readers.
    return runpy.run_path(str(Path(__file__).with_name("google_super.py")))["GoogleSuper"]


_screening = ContextVar("google_screening_session", default=None)


@contextmanager
def screening_reads():
    """Reuse account discovery only inside one read-only scheduled pass."""
    token = _screening.set({})
    try:
        yield
    finally:
        _screening.reset(token)


def google():
    scope = _screening.get()
    if scope is None:
        return _google_class()()
    if "client" not in scope:
        scope["client"] = _google_class()(cache_profiles=True)
    return scope["client"]


def _calendar_page(data):
    if not isinstance(data, dict):
        raise ValueError("Malformed calendar page")
    page = data.get("event", data.get("event_data", data))
    if not isinstance(page, dict) or not isinstance(page.get("items"), list):
        raise ValueError("Missing calendar items")
    for event in page["items"]:
        if (not isinstance(event, dict) or not isinstance(event.get("id"), str)
                or not event["id"].strip()):
            raise ValueError("Malformed calendar event")
    # A wrapped response can carry pagination alongside the event data.
    token = page.get("nextPageToken")
    outer = data.get("nextPageToken")
    if token is None:
        token = outer
    if token is not None and (not isinstance(token, str) or not token.strip()):
        raise ValueError("Malformed calendar page token")
    if outer is not None and outer != token:
        raise ValueError("Malformed calendar page token")
    incomplete = any(p.get("partial") or p.get("truncated") for p in (data, page))
    return page["items"], token, incomplete


def primary_calendar_window(client, acct, window):
    """Read this active connection's primary calendar, without selecting by address."""
    start,end=window
    x,y=map(datetime.fromisoformat,window)
    if not x.tzinfo or not y.tzinfo or not 0<(y-x).total_seconds()<=31*86400:
        raise ValueError("Use a window up to 31 days with timezone offsets")
    events, seen_ids, seen_tokens = [], set(), set()
    partial = False
    page = {}
    for _ in range(5):
        data=client.run(acct,"EVENTS_LIST",calendarId="primary",timeMin=start,timeMax=end,
                 singleEvents=True,orderBy="startTime",maxResults=15,
                 fields="items(id,summary,start,end,location,status,updated),nextPageToken",**page)
        items, token, incomplete = _calendar_page(data)
        partial = partial or incomplete
        for event in items:
            if event["id"] in seen_ids:
                partial = True
                continue
            seen_ids.add(event["id"])
            events.append(event)
        if token is None:
            return {"events": events, "partial": partial}
        if token in seen_tokens:
            break
        seen_tokens.add(token)
        page = {"pageToken": token}
    return {"events":events,"partial":True}


HOUR_QUERY = re.compile(
    r"(?i)(?:(?:can|could|would) you |please )?"
    r"(?:(?:check|look at) (?:both (?:of )?)?(?:my )?(?:google )?calendars? (?:and |to )?(?:see |tell me )?(?:if )?)?"
    r"(?:(?:do i|i) have (?:a |any )?(?:meetings?|events?)|am i free|i(?: am|[’']m) free|"
    r"(?:any |what )?(?:meetings?|events?)|what(?:[’']s| is) on my calendar) "
    r"(?:in|for|over) the next (?:hour|60 minutes)[?.!]?"
)


def calendar_hour(w, both):
    """Only claim an empty window after a complete read of every primary calendar."""
    from datetime import datetime, timedelta
    from concurrent.futures import ThreadPoolExecutor
    now = datetime.now(w.continuity.ZONE)
    end = now + timedelta(hours=1)
    window = (now.isoformat(), end.isoformat())
    client = google()
    accounts = list(dict.fromkeys(client.accounts))
    if not accounts or (both and len(accounts) != 2):
        return "I couldn’t verify the requested calendars."

    def read(account):
        try:
            return primary_calendar_window(client, account, window)
        except Exception:
            return {"events": [], "partial": True}

    with ThreadPoolExecutor(max_workers=min(4,len(accounts))) as pool:
        pages = list(pool.map(read,accounts))
    events, malformed = w.continuity.agenda_events(w,now,[page["events"] for page in pages],end)
    partial = malformed or any(page["partial"] for page in pages)

    def clock(value):
        return value.strftime("%I:%M %p").lstrip("0").lower()

    span = f"{clock(now)} to {clock(end)} IST"
    scope = "both Google calendars" if len(accounts)==2 else f"{len(accounts)} Google calendar"+("s" if len(accounts)>1 else "")
    if not events and not partial:
        return f"No events on {scope} from {span}."
    lines = [f"From {span}"]
    for start,stop,day,title,busy in events[:5]:
        label = "All Day" if day else clock(datetime.fromtimestamp(start,w.continuity.ZONE))
        lines.append(f"{label} · {title}")
    if len(events)>5:
        lines.append(f"Plus {len(events)-5} more.")
    if partial:
        lines.append("Some calendar data was unavailable. I can’t confirm the full hour.")
    return "\n".join(lines)


def calendar_on(client,acct,account,event_id,changes=None,*,create=False,window=None):
    if (create or changes) and getattr(client, "_profile_cache", None) is not None:
        raise ValueError("Screening connections are read-only")
    cal=client.run(acct,"GET_CALENDAR",calendar_id="primary")
    calendar = cal.get("calendar_data", cal)
    identity = calendar.get("id") if isinstance(calendar, dict) else None
    if not isinstance(identity, str) or identity.casefold() != account.strip().casefold():
        raise ValueError("Calendar identity mismatch")
    def run(slug,**args):
        data=client.run(acct,slug,**args)
        return data.get("event",data.get("event_data",data))
    if window:
        return primary_calendar_window(client, acct, window)
    if not event_id:
        return True
    if not re.fullmatch(r"[a-zA-Z0-9_]{4,180}",event_id):
        raise ValueError("Invalid calendar event identifier")
    if create:
        return run("CREATE_EVENT",calendar_id="primary",summary=changes["subject"],
                   start_datetime=changes["start"],end_datetime=changes["end"],
                   exclude_organizer=True,create_meeting_room=False,send_updates="none",visibility="private")
    if changes:
        return run("PATCH_EVENT",calendar_id="primary",event_id=event_id,
                   start_time=changes["start"],end_time=changes["end"],send_updates="all")
    return run("EVENTS_GET",calendar_id="primary",event_id=event_id)


def google_calendar(account,event_id,changes=None,*,create=False,window=None):
    client, acct = _write_mailbox(account) if create or changes else mailbox(account)
    address=client.address(acct) if account==acct and "@" not in account else account
    return calendar_on(client,acct,address,event_id,changes,create=create,window=window)


def _fresh_google():
    token = _screening.set(None)
    try:
        client = google()
        if getattr(client,"_cache",None) is not None:
            client._fresh = True
            if client._reused:
                client._connect(force=True)
        return client
    finally:
        _screening.reset(token)


def google_accounts():
    """One live lookup for all connected inboxes. Keep failed lookups visible."""
    from concurrent.futures import ThreadPoolExecutor
    client=_fresh_google()
    def resolve(acct):
        try:
            return {"address":client.address(acct),"account":acct}
        except (OSError,ValueError,KeyError,TypeError,IndexError,RuntimeError):
            return {"unavailable":True}
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(resolve,client.accounts))
    return {"toolkit":"googlesuper","accounts":results}


def mailbox(account,*,fresh=False):
    client=_fresh_google() if fresh else google()
    if getattr(client,"_reused",False) and isinstance(account,str):
        if "@" not in account and account not in client.accounts:
            client = _fresh_google()
        elif "@" in account:
            try:
                return client,client.select(account)
            except ValueError as error:
                if str(error)!="No unambiguous active Google Super connection for this address":
                    raise
                client = _fresh_google()
    if isinstance(account,str) and "@" not in account:
        if not account or account not in client.accounts:
            raise ValueError("Unknown Google connection. Refresh google_accounts.")
        address=client.address(account)
        if not re.fullmatch(r"[\w.+-]+@[\w.-]+\.\w+",address) or client.select(address)!=account:
            raise ValueError("Google connection no longer matches its address")
        return client,account
    return client,client.select(account)


def _write_mailbox(account):
    """Keep both discovery and identity verification fresh even during screening."""
    token = _screening.set(None)
    try:
        return mailbox(account,fresh=True)
    finally:
        _screening.reset(token)


def preview_address(account):
    """A provider ID is a selector, never the address shown for approval."""
    if not isinstance(account,str) or "@" in account:
        return account
    client,acct=mailbox(account)
    return client.address(acct)


def compact(data,full_message=False):
    # Formatting also serves ID-less previews and runs standalone in the workbench.
    if not isinstance(data, dict):
        raise ValueError("Malformed mail response")
    keys=["labelIds","messageId","messageTimestamp","threadId","sender","subject","to","messageText"]
    rows=data.get("messages",[data])
    if (not isinstance(rows, list) or not rows or data.get("nextPageToken") is not None
            or data.get("partial") or data.get("truncated")):
        raise ValueError("Incomplete thread")
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("Malformed mail message")
    def files(part,attachments):
        # Visit the entire tree so malformed trailing parts still fail.
        if part.get("filename") and part.get("body",{}).get("attachmentId") and len(attachments)<20:
            attachments.append([part["filename"],part.get("mimeType"),part["body"].get("size")])
        for child in part.get("parts") or []:
            files(child,attachments)
        return attachments
    def snippet(m):
        preview=m.get("preview")
        if isinstance(preview,dict):preview=preview.get("body")
        return preview[:700] if isinstance(preview,str) else ""
    limit=24000 if full_message else 1400
    return [dict({k:(m.get(k) or "")[:limit if k=="messageText" else 1400] for k in keys},
                 truncated=len(m.get("messageText") or "")>limit,preview=snippet(m),
                 attachments=files(m.get("payload") or {},[])) for m in rows[-5:]]


def _mail_rows(rows):
    """Only provider reads require message identities, including exported results."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("Incomplete mail read")
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("messageId"), str)
                or not row["messageId"].strip()):
            raise ValueError("Malformed mail message")
    return rows


def read(mail,acct,ident,thread=True):
    import inspect
    slug="GOOGLESUPER_FETCH_MESSAGE_BY_THREAD_ID" if thread else "GOOGLESUPER_FETCH_MESSAGE_BY_MESSAGE_ID"
    args={"thread_id" if thread else "message_id":ident,"user_id":"me"}
    result=mail.multi(slug,[(acct,args)],save=True)
    results = result.get("results") if isinstance(result, dict) else None
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
        raise ValueError("Incomplete mail read")
    item = results[0].get("response")
    if not isinstance(item, dict) or item.get("successful") is not True or item.get("error"):
        raise ValueError("Mail read unavailable")
    if "data" in item:
        return _mail_rows(compact(item["data"],full_message=not thread))
    info = result.get("remote_file_info")
    path = info.get("file_path") if isinstance(info, dict) else None
    if not isinstance(path, str) or not re.fullmatch(r"/mnt/files/mex/[A-Za-z0-9_.-]+\.json",path):
        raise ValueError("Unexpected export path")
    code=("import json\n"+inspect.getsource(compact)+f"\nwith open({path!r}) as f: data=json.load(f)['results'][0]['response']['data']\n"
          +f"print(json.dumps(compact(data,full_message={not thread})))")
    out=mail.call("COMPOSIO_REMOTE_WORKBENCH",dict(code_to_execute=code,session_id=mail.session))
    return _mail_rows(json.loads(out["data"]["stdout"]))


def sensitive_notice(message):
    txt=" ".join(str(message.get(k) or "") for k in ("subject","preview","messageText"))
    return bool(re.search(r"(?i)\b(?:otp|one.time (?:code|pass\w*)|(?:sign.in|login|security|authentication|verification) (?:pass)?code)\b",txt)
                or re.search(r"(?i)\b(?:code|verify)\b.{0,35}\b\d{6}\b",txt))


def thread(account,ident):
    rows=read(*mailbox(account),ident)
    if any(sensitive_notice(m) for m in rows):
        raise ValueError("Verification mail is excluded from task context")
    if any(m["threadId"]!=ident for m in rows):
        raise ValueError("Wrong thread")
    return [{"id":m["messageId"],"labelIds":m["labelIds"],"snippet":m["messageText"],
             "internalDate":int(datetime.fromisoformat(m["messageTimestamp"].replace("Z","+00:00")).timestamp()*1000)}
             for m in rows]


@cache
def attachment_name():
    return runpy.run_path(str(Path(__file__).with_name("cv_facts.py")))["email_name"]


def upload_pdf(mail,filename,content):
    """Use Composio's signed upload, with no public link or credentials in the message."""
    import hashlib
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    opener=urllib.request.build_opener(NoRedirect)
    mime="application/pdf"
    payload=dict(filename=filename,mimetype=mime,toolkit_slug="googlesuper",
                 tool_slug="GOOGLESUPER_SEND_EMAIL",md5=hashlib.md5(content,usedforsecurity=False).hexdigest())
    request=urllib.request.Request("https://backend.composio.dev/api/v3.1/files/upload/request",
        headers={"x-api-key":mail.headers["x-api-key"],"Content-Type":"application/json"},
        data=json.dumps(payload).encode())
    with opener.open(request,timeout=20) as response:
        info=json.loads(response.read(65536))
    url=info.get("new_presigned_url") or info["newPresignedUrl"]
    parsed=urllib.parse.urlsplit(url)
    host=parsed.hostname or ""
    if (parsed.scheme!="https" or parsed.netloc!=host or not parsed.query or parsed.fragment
            or not re.fullmatch(r"[a-z0-9.-]+\.(?:r2\.cloudflarestorage\.com|s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com)",host)
            or not isinstance(info.get("key"),str) or not info["key"]):
        raise ValueError("Could not verify attachment storage")
    put=urllib.request.Request(url,data=content,method="PUT",headers={"Content-Type":mime})
    with opener.open(put,timeout=35) as response:
        if response.status not in (200,201,204):
            raise ValueError("CV upload unconfirmed")
    return dict(name=filename,mimetype=mime,s3key=info["key"])


class MailRetry(Exception):
    """Raised only before the send call or while reading a known provider receipt."""
    def __init__(self,ref=None):
        super().__init__("Mail preparation or verification temporarily unavailable")
        self.ref=ref


def transient(exc):
    from urllib.error import HTTPError
    if isinstance(exc,HTTPError):
        return exc.code in (408,429,500,502,503,504)
    return isinstance(exc,OSError)


def send(a,*,pdf=None):
    import hashlib
    if ("cv_pdf" in a)!=(pdf is not None) or (pdf is not None and
            (not pdf.startswith(b"%PDF-") or hashlib.sha256(pdf).hexdigest()!=a["cv_pdf"]["sha256"])):
        raise ValueError("CV does not match the approved file")
    args=dict(user_id="me",recipient_email=a["to"],subject=a["subject"],
              body=a["body"],is_html=False,include_signature=False)
    try:
        mail,acct=_write_mailbox(a["account"])
        if pdf is not None:
            args["attachment"]=upload_pdf(mail,attachment_name()(a["cv_pdf"]),pdf)
    except OSError as exc:
        if transient(exc):
            raise MailRetry() from exc
        raise
    # Once this call starts, even a timeout can mean that delivery succeeded.
    # Never put the outbound call inside the safe-to-retry block above.
    item=mail.multi("GOOGLESUPER_SEND_EMAIL",[(acct,args)])["results"][0]["response"]
    if not item.get("successful"):
        raise ValueError("Send unconfirmed")
    ref=item["data"].get("messageId") or item["data"]["id"]
    return verify_sent(a,ref,pdf=pdf,connection=(mail,acct))


def verify_sent(a,ref,*,pdf=None,connection=None):
    from email.utils import getaddresses
    if not isinstance(ref,str) or not ref:
        raise ValueError("Missing provider receipt")
    try:
        mail,acct=connection or mailbox(a["account"])
        m=read(mail,acct,ref,False)[0]
    except (OSError,ValueError,KeyError,IndexError) as exc:
        raise MailRetry(ref) from exc
    if pdf is not None and [attachment_name()(a["cv_pdf"]),"application/pdf",len(pdf)] not in m.get("attachments",[]):
        raise ValueError("Sent attachment unconfirmed")
    to=m["to"] if isinstance(m["to"],list) else [m["to"]]
    if (ref and m["messageId"]==ref and "SENT" in m["labelIds"] and
        {address.casefold() for _,address in getaddresses(to)}=={a["to"].casefold()} and
        m["subject"]==a["subject"] and " ".join(m["messageText"].split())==" ".join(a["body"].split())):
        return ref
    raise ValueError("Sent copy did not match")
