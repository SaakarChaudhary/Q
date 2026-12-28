"""Explicit owner search mandate. Keep each employer independent of other open cases."""
from concurrent.futures import ThreadPoolExecutor
import base64
import html
import hashlib
from types import SimpleNamespace
import json
import os
import socket
from pathlib import Path
import re
import time
import uuid
from datetime import datetime,timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit,urljoin

TICKETS=Path("/var/lib/q-job-requests")
ACTIONS=["job_access","job_profile","job_start","job_answers","job_pause","job_status","job_renew"]



def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS job_responses(ref TEXT PRIMARY KEY,case_id TEXT,kind TEXT,stamp INTEGER);
    CREATE TABLE IF NOT EXISTS job_scans(account TEXT PRIMARY KEY,stamp INTEGER);
    CREATE TABLE IF NOT EXISTS job_scan_pages(
      account TEXT PRIMARY KEY,profile TEXT,start INTEGER,finish INTEGER,token TEXT);
    CREATE TABLE IF NOT EXISTS job_pending_alerts(ref TEXT PRIMARY KEY,profile TEXT);
    CREATE TABLE IF NOT EXISTS displayed_lists(task TEXT PRIMARY KEY,message TEXT,items TEXT);
    CREATE TABLE IF NOT EXISTS job_profiles(id TEXT PRIMARY KEY,settings TEXT,active INTEGER,created INTEGER);
    CREATE TABLE IF NOT EXISTS job_intents(anchor TEXT PRIMARY KEY,amount INTEGER,created INTEGER);
    CREATE TABLE IF NOT EXISTS job_runs(task TEXT PRIMARY KEY,profile TEXT,revision INTEGER,anchor TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS job_cases(id TEXT PRIMARY KEY,task TEXT,employer TEXT,source TEXT,
      stage TEXT,question TEXT,answer TEXT,stamp INTEGER,receipt TEXT,UNIQUE(task,employer));
    CREATE TABLE IF NOT EXISTS job_read_retry(
        task TEXT, revision INTEGER, employer TEXT, source TEXT, attempts INTEGER, due INTEGER,
        PRIMARY KEY(task,revision,employer,source));
    CREATE TABLE IF NOT EXISTS job_registrations(
        id TEXT PRIMARY KEY,task TEXT,employer TEXT,site TEXT,stamp INTEGER,state TEXT,
        UNIQUE(task,employer),UNIQUE(task,site));
    CREATE TABLE IF NOT EXISTS job_writes(id TEXT PRIMARY KEY,task TEXT,employer TEXT,
      source TEXT UNIQUE,stamp INTEGER,kind TEXT);
    """)


def intent(c,anchor,body):
    # Only an authenticated inbound owner message can establish the numeric cap.
    if not isinstance(body,str):
        return
    match=re.fullmatch(r"(?i)\s*(?:please )?(?:find and )?apply (?:to |for )?([1-9]\d{0,2}) (?:new |matching |more )?(?:jobs|employers|roles)(?: for me)?(?: using (?:my )?saved (?:profile|criteria))?[.!]?\s*",body)
    c.execute("DELETE FROM job_intents WHERE created<?",(time.time()-900,))
    if not match:return
    p=scope(c)
    if not p:return
    settings=json.loads(p["settings"])
    if settings.get("selection") or settings.get("start_now") or settings["daily"]:return
    amount=int(match[1])
    if amount>settings["target"]:return
    c.execute("INSERT OR IGNORE INTO job_intents VALUES(?,?,?)",(anchor,amount,int(time.time())))
    return amount


def scope(c):
    return c.execute("SELECT * FROM job_profiles WHERE active=1").fetchone()


def defaults(c):
    """Keep reusable facts across a pause. Never silently reactivate a schedule or delivery."""
    row=c.execute("SELECT settings,active FROM job_profiles ORDER BY active DESC,rowid DESC LIMIT 1").fetchone()
    if not row:
        return {}
    saved=json.loads(row["settings"])
    saved.pop("start_now",None)
    saved.pop("selection",None)
    if not row["active"]:
        for k in ("domains","daily","published","forms","register","verification_senders","discover_employers","signup_email"):
            saved.pop(k,None)
    return saved


def vault_cv_request(w,ref=None):
    """Local, opt-in application PDF service. Never pass PDF content to a chat tool."""
    if not (w.ROOT/"jarvis-work/vault-enabled").is_file():return {"status":"none"}
    request=dict(action="job_cv_status") if ref is None else dict(action="job_cv_read",binding=ref["binding"])
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(6)
            sock.connect("/run/q-signin.sock")
            sock.sendall(json.dumps(request).encode()+b"\n")
            data=json.loads(sock.makefile("rb").readline(6800000 if ref else 2048))
            if isinstance(data,dict):return data
    except (OSError,ValueError):pass
    return {"status":"unavailable"}


def vault_cv_status(w):
    data=vault_cv_request(w)
    if data.get("status")!="ready":return {"status":"unavailable" if data.get("status")=="unavailable" else "none"}
    if (not re.fullmatch(r"[A-Za-z0-9_ ().+-]{1,180}\.pdf",str(data.get("name","")),re.I)
            or not all(re.fullmatch("[a-f0-9]{64}",str(data.get(k,""))) for k in ("binding","sha256"))
            or type(data.get("expires"))!=int or data["expires"]<=time.time()):return {"status":"unavailable"}
    return {k:data[k] for k in ("status","binding","name","sha256","expires")}


def approved_cv(w,source="uploaded"):
    """Bind a preview to a single source. Never substitute a different PDF."""
    if source=="vault":
        doc=vault_cv_status(w)
        if doc.pop("status")!="ready":
            raise ValueError("Open the saved PDF in Q Vault and select Use this CV for 24 hours.")
        return dict(doc,source="vault")
    if source!="uploaded":raise ValueError("Choose the original upload or an enabled Vault PDF.")
    upload=current_cv(w)
    if not upload:raise ValueError("No recent CV found in Q uploads")
    file=Path(upload["file"])
    if (file.parent!=w.home("q")/"cache/documents" or file.is_symlink() or
            not 40<=file.stat().st_size<=5_000_000 or
            not re.fullmatch(r"[\w ().+-]{1,210}\.pdf",file.name,re.I)):
        raise ValueError("Check the CV file name and size")
    document=dict(name=file.name,sha256=hashlib.sha256(file.read_bytes()).hexdigest())
    cv_bytes(w,document)
    return document


_LPA=re.compile(r"(?i)(?:₹|INR|Rs\.?)?\s*(\d+(?:\.\d+)?)\s*(?:–|—|-|to)\s*(\d+(?:\.\d+)?)\s*(?:lakhs?|lacs?|LPA)\b")


def pay_range(a):
    """Annual INR, expressed in lakhs. Never turn an unparsed pay restriction into no filter."""
    fields=(a.get("min_lpa"),a.get("max_lpa"))
    rules=" ".join([a.get("instructions") or "",*a.get("required",[]),*a.get("review_rules",[])])
    matches=_LPA.findall(rules)
    if fields==(None,None) and not matches:
        if re.search(r"(?i)₹|\b(?:lpa|lakhs?|salary|compensation|pay range)\b",rules):
            raise ValueError("Supply the annual INR range as min_lpa and max_lpa.")
        return {}
    if fields==(None,None):
        fields=tuple(map(float,matches[0]))
    lo,hi=fields
    if not all(type(n) in (float,int) and 0<n<=10000 for n in fields) or lo>hi:
        raise ValueError("Check min_lpa and max_lpa. Put the lower amount first.")
    if any((float(x),float(y))!=(lo,hi) for x,y in matches):
        raise ValueError("Conflicting pay ranges. Use a single confirmed annual range.")
    return dict(min_lpa=lo,max_lpa=hi)


def pay_matches(job,profile):
    if "min_lpa" not in profile:
        return True
    salary=job.get("baseSalary")
    if salary is None:
        # Employer JobPosting text only. Never use a board's inferred salary.
        text=html.unescape(re.sub("<[^>]*>"," ",job.get("description") or ""))
        if re.search(r"(?i)\b(estimated?|projected|potential|including bonus|variable pay|up to)\b",text):return False
        bands=list(_LPA.finditer(text))
        if len(bands)!=1:return False
        band=bands[0]
        context=text[max(0,band.start()-60):band.end()+24]
        if not re.search(r"(?i)\b(salary|base pay|annual compensation|ctc|pay range)\b",context):return False
        if not re.search(r"(?i)\b(LPA|annual|annually|per annum|per year)\b",context):return False
        if not re.search(r"(?i)₹|\b(?:INR|Rs|LPA)\b",context):return False
        return profile["min_lpa"]<=float(band[1])<=float(band[2])<=profile["max_lpa"]
    if not isinstance(salary,dict) or salary.get("currency")!="INR":
        return False
    value=salary.get("value")
    if not isinstance(value,dict) or value.get("unitText") not in ("YEAR","MONTH"):
        return False
    low=value.get("minValue",value.get("value"))
    high=value.get("maxValue",value.get("value"))
    if not all(type(x) in (int,float) for x in (low,high)):
        return False
    scale=12 if value["unitText"]=="MONTH" else 1
    return profile["min_lpa"]*100000<=low*scale<=high*scale<=profile["max_lpa"]*100000


def location_matches(job,allowed):
    def norm(value):
        if isinstance(value,dict):value=value.get("name") or ""
        text=" ".join(str(value or "").casefold().split())
        return "india" if text=="in" else text
    if job.get("jobLocationType")=="TELECOMMUTE":
        areas=job.get("applicantLocationRequirements") or []
        if not isinstance(areas,list):areas=[areas]
        countries={norm(x) for x in areas if norm(x)}
        for v in allowed:
            match=re.fullmatch(r"(?:fully )?remote(?:[, ]+(?:in )?([^()]+?))?(?: \(fully remote only\))?",norm(v))
            if match and (not match[1] or norm(match[1]) in countries):return True
        return False
    places=job.get("jobLocation") or []
    if not isinstance(places,list):places=[places]
    for place in places:
        address=place.get("address") if isinstance(place,dict) else None
        if not isinstance(address,dict):continue
        city=norm(address.get("addressLocality"))
        region=norm(address.get("addressRegion"))
        country=norm(address.get("addressCountry"))
        for v in allowed:
            parts=[norm(x) for x in v.split(",")]
            if city and parts[0]==city and not city.startswith("remote"):
                if len(parts)==1:return True
                if len(parts)==2 and parts[1] in (country,region):return True
                if len(parts)==3 and parts[2]==country and (not region or region==parts[1]):return True
    return False


def excluded(terms,company,title,full):
    def key(s):
        return " ".join(re.findall(r"[^\W_]+",s.casefold()))
    employer=key(company)
    role=key(company+" "+title)
    for term in terms:
        if term.casefold() in full:
            return True
        for alias in term.split(" / "):
            clean=key(alias.split(" (")[0].split(" — ")[0])
            if clean and clean in (employer,role):
                return True
    return False


def setup(w,a):
    selected=""
    with w.db() as c:
        prior=w.owner_profile.profile(c,w.owner(),defaults(c))
        a={**prior,**a}
        if prior.get("unsupported_skills"):
            # Never infer permission to reintroduce a corrected claim.
            explicit={x.strip().casefold() for x in re.split("[,;]",str(a.get("skills","")))}
            if explicit.intersection(x.casefold() for x in prior["unsupported_skills"]):
                raise ValueError("A listed skill conflicts with your correction. Check the source before including it.")
        if a.get("task"):
            batch=c.execute("""SELECT l.items FROM displayed_lists l JOIN work w ON w.id=l.task WHERE w.id=?
                AND w.status IN ('waiting','running') AND w.expires>? AND NOT EXISTS
                (SELECT 1 FROM job_runs WHERE task=w.id)""",(a["task"],time.time())).fetchone()
            if not batch or a.get("daily") or a.get("start_now"):
                raise ValueError("Use one open shortlist without a new schedule.")
            selected=", ".join(x["label"] for x in json.loads(batch[0]))
    source=a.get("resume") or "uploaded"
    facts_from_cv={}
    if source in ("uploaded","vault") and any(not a.get(k) for k in ("account","name")):
        facts_from_cv=w.cv_facts.extract(w,source)
        for field in ("account","name","phone","linkedin"):
            if field not in a and facts_from_cv.get(field):a[field]=facts_from_cv[field]
    if not a.get("locations") and a.get("work_mode")=="remote":a["locations"]=["Remote"]
    missing=[key for key in ("account","name","roles","locations","target") if not a.get(key)]
    if missing:raise ValueError("Missing profile fields: "+", ".join(missing)+". Use job_status and the current CV.")
    account=w.clean(a["account"],160).casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.+_-]+@gmail\.com",account):
        raise ValueError("Choose a connected Gmail address for job applications.")
    resume=w.clean(a.get("resume") or "uploaded",360)
    note=a.get("message") or ("Please find my CV attached for your consideration." if resume in ("uploaded","vault")
                              else "Please find my CV below for your consideration.")
    profile={"account":account,"name":w.clean(a["name"],120),"resume":resume,"message":w.clean(note,640)}
    if resume in ("uploaded","vault"):
        profile["cv_pdf"]=approved_cv(w,resume)
        if facts_from_cv and facts_from_cv.get('sha256')!=profile['cv_pdf']['sha256']:
            raise ValueError("CV changed while preparing profile.")
        resume=("Q Vault · " if resume=="vault" else "")+profile["cv_pdf"]["name"]
        if a.get('published') and w.cv_facts.email_name(profile['cv_pdf'])!=profile['cv_pdf']['name']:
            resume+=" (email copy: Resume.pdf)"
    else:
        u=urlsplit(resume)
        if u.scheme!="https" or not u.hostname or u.username or u.password or any(x.isspace() for x in resume):
            raise ValueError("Use the uploaded PDF or an approved HTTPS résumé link")
    if a.get("phone"):
        profile["phone"]=w.clean(a["phone"],24)
        if not re.fullmatch(r"[+0-9 ()-]{7,24}",profile["phone"]):raise ValueError("Check phone")
    if a.get("linkedin"):
        profile["linkedin"]=w.clean(a["linkedin"],150)
        if not re.fullmatch(r"https://(?:www[.])?linkedin[.]com/in/[a-zA-Z0-9_-]+/?",profile["linkedin"]):
            raise ValueError("Check profile link")
    for k in ("roles","locations","required","exclude"):
        data=a.get(k,[])
        if not isinstance(data,list) or len(data)>20 or (not data and k in ("roles","locations")):
            raise ValueError("Provide roles and locations as lists")
        profile[k]=[w.clean(s,240 if k in ("required","exclude") else 100) for s in data]
    profile.update(pay_range(a))
    rules=list(a.get("review_rules",[]))
    if a.get("instructions"):
        if not isinstance(a["instructions"],str) or len(a["instructions"])>3000:
            raise ValueError("Keep profile instructions under 3,000 characters. Put the pay range, skills and locations in their own fields.")
        rules.append(w.clean(a["instructions"],3000))
    for term in profile["required"][:]:
        if len(term)>80 or _LPA.search(term):
            rules.append(term)
            profile["required"].remove(term)
    if rules:profile["review_rules"]=list(dict.fromkeys(rules))
    if type(a["target"]) is not int or not 1<=a["target"]<=100:
        raise ValueError("Choose a maximum of 1–100 employers per request.")
    profile["target"]=a["target"]
    if selected:
        if len(json.loads(batch[0]))>profile["target"]:raise ValueError("Shortlist exceeds the limit.")
        profile["selection"]=a["task"]
    profile["daily"]=a.get("daily") is True
    # The daily scheduler already launches today's first run.
    profile["start_now"]=a.get("start_now") is True and not profile["daily"]
    facts={k:w.clean(a[k],480 if k in ("skills","work_mode") else 140) for k in ("skills","notice_period","availability","travel","relocation","work_mode") if a.get(k)}
    for k,v in facts.items():
        if re.search(r"[\r\n]|(?i:password|otp|https?://|@)|[0-9]{6}",v):
            raise ValueError("Keep private details out of reusable application answers.")
    profile.update(facts)
    domains=a.get("domains",[])
    if not isinstance(domains,list) or any(not isinstance(x,str) or not re.fullmatch(
            r"(?i)[a-z0-9][a-z0-9.-]*\.[a-z]{2,}",x) for x in domains):
        raise ValueError("Choose exact employer domains or leave blank for research only.")
    profile["domains"]=sorted({x.lower() for x in domains})
    profile["published"]=a.get("published") is True
    # Existing PDF profiles approved form uploads only. Never widen them implicitly.
    profile["email_cv"]=bool(profile.get("cv_pdf") and profile["published"])
    profile["discover_employers"]=a.get("discover_employers") is True and a.get("forms") is True
    profile["forms"]=(bool(domains) or profile["discover_employers"]) and a.get("forms") is True
    profile["register"]=profile["forms"] and a.get("register") is True
    profile["signup_email"]=profile["register"] and a.get("signup_email") is True
    senders=a.get("verification_senders",[]) if profile["register"] else []
    if not isinstance(senders,list):
        raise ValueError("Provide the approved sender addresses as a list.")
    verified={}
    for value in senders:
        sender=w.clean(value,160).lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._+-]{0,63}@[a-z0-9][a-z0-9.-]+[.][a-z]{2,24}",sender):
            raise ValueError("Use the exact approved sender address.")
        host=sender.split("@")[1]
        if (host in verified or host=="gmail.com" or ".." in host or
            not any(host==d or host.endswith("."+d) for d in profile["domains"])):
            raise ValueError("Use one verification sender per approved employer host.")
        verified[host]=sender
    profile["verification_senders"]=sorted(verified.values())
    if re.search(r"[\u202a-\u202e\u2066-\u2069]",json.dumps(profile,ensure_ascii=False)):
        raise ValueError("Remove hidden formatting")
    if any(re.search(r"[\r\n\x00-\x1f]",s) for s in [profile['name'],*profile["roles"],*profile["locations"],*profile["required"],*profile["exclude"]]):
        raise ValueError("Check profile text")
    w.connected.mailbox(account)
    join=lambda k:", ".join(profile[k]) or "None"
    facts_preview="".join(f"{k.replace('_',' ').title()} · {v}\n" for k,v in facts.items())
    if "min_lpa" in profile:
        facts_preview+=f"Verified employer pay · ₹{profile['min_lpa']:g}–{profile['max_lpa']:g} LPA. Skip missing or out-of-range pay.\n"
    if rules:
        facts_preview+="Review criteria · "+" ".join(profile["review_rules"])+"\n"
    if profile.get("cv_pdf") and not (profile["forms"] or profile["email_cv"]):
        raise ValueError("Choose forms or published employer email addresses for the uploaded PDF.")
    facts_preview+="".join(f"{k.title()} · {profile[k]}\n" for k in ("phone","linkedin") if profile.get(k))
    body=(f"Use these settings for future job searches until I turn them off?\n"
          f"{profile['name']} · {account}\nRoles · {join('roles')}\nLocations · {join('locations')}\n"
          f"Must include · {join('required')}\nExclude · {join('exclude')}\n"
          f"{facts_preview}Résumé · {resume}\nApplication note · {profile['message']}\n"
          f"Daily limit · {profile['target']} distinct employers. "
          +("Apply only to this shortlist now · "+selected+". " if selected else
            "Start now and repeat each IST day until paused. " if profile["daily"] else
            "Start once on approval, through midnight IST. " if profile["start_now"] else
            "Start only on a new direct request like ‘apply to 30 jobs’. ")+
          ("Email this note, your name and the attached PDF to published application addresses on approved domains and recruiting inboxes listed on matching employer job pages. Subject is Application — role title." if profile["email_cv"] else
           "No application emails. Attach this PDF directly to matching employer forms." if profile.get("cv_pdf") else "Send this note, name and résumé link to published application addresses on these employer domains "
           "without asking again · "+join("domains")+". Subject is Application — role title." if domains else
           ("Send this note, name and résumé link to publicly listed recruiting mailboxes on matching employers’ own job pages. Subject is Application — role title." if profile["published"] else
            "No application emails." if profile["forms"] else "Prepare matches only. No automatic sends."))+
          (" Also cover other employers’ published recruiting mailboxes." if domains and profile["published"] and not profile["email_cv"] else "")+
          (" Submit matching browser forms on approved sites with the details above." if profile["forms"] else " No automatic forms.")+
          (" Include newly discovered career sites linked from matching employers’ own websites, without asking separately for each employer." if profile["discover_employers"] else "")+
          (" Create required employer logins within that daily limit and save them in Q Vault." if profile["register"] else " No new accounts.")+
          (" For a new signup, let Vault verify an authenticated email from that exact site and remember its sender after success." if profile["signup_email"] else "")+
          (" Use site-matched email verification for registration and future sign-in from "+join("verification_senders")+"." if verified else "")+
          "\nOther sites require review. No payments, new legal consents or invented answers. "
          "Track replies from employer domains for 30 days while active. Replaces any previous search. Pause with ‘pause job applications’.")
    ident=uuid.uuid4().hex
    preview=body+f"\nReference {ident[:12]}\nReply to this preview with yes or no."
    if len(preview.encode('utf-16-le'))>7900:
        raise ValueError("Shorten the profile preview by removing repeated details from instructions. Keep all hard filters.")
    preview=w.clean(preview,3950)
    if len(search_instructions(profile))>4000:
        raise ValueError("The search criteria exceed 4,000 characters. Condense the notes before approval.")
    now=int(time.time())
    expires=w.goals.deadline("today",now,now) if profile["start_now"] else w.operations.OPEN_DRAFT
    with w.db() as c:
        if selected:
            expires=c.execute("SELECT expires FROM work WHERE id=?",(profile["selection"],)).fetchone()[0]
        c.execute("UPDATE approvals SET state='cancelled' WHERE state='pending' AND json_extract(payload,'$.action')='job_profile'")
        c.execute("""INSERT INTO approvals(id,origin,preview,expires,payload,state,changed)
            VALUES(?,'q',?,?,?,'pending',?)""",(ident,preview,expires,json.dumps(dict(action="job_profile",profile=profile)),now))
    return dict(show_exactly=preview,id=ident,state="pending")


def deactivate(c,*,replacement=None):
    for (ident,) in c.execute("SELECT id FROM job_registrations WHERE state='pending'"):
        if re.fullmatch(r"[a-f0-9]{32}",ident):
            (TICKETS/ident).unlink(missing_ok=True)
    c.execute("UPDATE job_registrations SET state='revoked' WHERE state='pending'")
    c.execute("DELETE FROM job_intents")
    c.execute("DELETE FROM job_read_retry")
    c.execute("UPDATE approvals SET state='cancelled' WHERE task IN (SELECT task FROM job_runs) AND state IN ('pending','ready')")
    c.execute("DELETE FROM job_scan_pages")
    if replacement:
        ident,account=replacement
        c.execute("""UPDATE job_pending_alerts SET profile=? WHERE profile IN
                  (SELECT id FROM job_profiles WHERE active=1 AND json_extract(settings,'$.account')=?)""",
                  (ident,account))
        c.execute("DELETE FROM job_pending_alerts WHERE profile!=?",(ident,))
    else:
        c.execute("DELETE FROM job_pending_alerts")
    c.execute("UPDATE job_profiles SET active=0 WHERE active=1")
    c.execute("""UPDATE work SET status='cancelled',claim=NULL,revision=revision+1,due=NULL
       WHERE id IN (SELECT task FROM job_runs) AND status IN ('running','waiting','blocked')""")
    c.execute("UPDATE approvals SET state='cancelled' WHERE state IN ('pending','ready') AND json_extract(payload,'$.action')='job_profile'")


def activate(w,row,profile):
    if profile.get("cv_pdf") and approved_cv(w,profile["resume"])!=profile["cv_pdf"]:
        return "held",None,"The CV has changed. I held the search until you review the new version."
    now=int(time.time())
    with w.db() as c:
        origin=c.execute("SELECT * FROM approvals WHERE id=? AND origin='q' AND state='sending' AND mid IS NOT NULL AND expires>?",
                         (row["id"],now)).fetchone()
        if not origin or json.loads(origin["payload"])["profile"]!=profile:
            raise ValueError("Exact owner approval missing")
        selected=profile.get("selection")
        if selected:
            active=c.execute("""SELECT revision FROM work WHERE id=? AND status IN ('waiting','running')
                  AND expires>? AND id IN (SELECT task FROM displayed_lists)""",(selected,now)).fetchone()
            if not active:raise ValueError("Shortlist closed")
        deactivate(c,replacement=(row["id"],profile["account"]))
        if selected:
            c.execute("INSERT INTO job_runs VALUES(?,?,?,?)",(selected,row["id"],active[0],"listed:"+selected))
            c.execute("UPDATE work SET due=? WHERE id=? AND status='waiting'",(now,selected))
        c.execute("INSERT INTO job_profiles VALUES(?,?,1,?)",(row["id"],json.dumps(profile),now))
    message=("I’ll continue with the shortlisted roles." if selected else "Daily search enabled." if profile["daily"] else
             "One search approved for today." if profile.get("start_now") else "Search settings saved.")
    return "verified",row["id"],message+" Say “pause job applications” to stop."


def external_receipts(c):
    """Receipt-backed external work survives profile changes and is never Q's credit."""
    rows=c.execute("""SELECT j.employer,j.source,j.stamp,w.title,w.evidence,
        (SELECT MAX(s.stamp) FROM journal s WHERE s.task=w.id AND s.revision=w.revision
         AND s.event='screening_confirmed' AND s.stamp>=j.stamp
         AND s.marker LIKE 'external:gmail:%') AS screening
        FROM job_writes j JOIN work w ON w.id=j.task
        WHERE j.kind='external_confirmed' AND w.origin='q' AND w.status='completed' AND j.id=w.evidence
        ORDER BY j.stamp DESC LIMIT 100""")
    return [dict(employer=r["employer"],title=r["title"],source=r["source"],application_received_at=r["stamp"],
                 screening_received_at=r["screening"],submitted_by_q=False)
            for r in rows if re.fullmatch(r"external:gmail:[a-f0-9]{64}",r["evidence"] or "")]


def workday_route(url):
    match=re.fullmatch(r"(https://[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com/(?:[\w-]+/){1,2}job/"
                       r"(?:[\w-]+/)*[\w.-]+_([a-zA-Z0-9-]*\d{3,}))(?:/apply(?:/autofillWithResume)?)?",url,re.ASCII)
    if match:return match[1]+"/apply/autofillWithResume",match[2]


def workday_gate(w,url):
    """Read the account screen without loading a session or sending any form."""
    route=workday_route(url)
    if not route:return "no_vacancy"
    if w.site.waiting_challenge(w,url):return "challenge"
    route=route[0]
    try:
        result=w.site.run(w.ROOT,dict(url=route,public=True,account_check=True))
        return result["gate"]
    except w.site.HumanStep as step:
        return step.kind
    except (OSError,ValueError,KeyError,RuntimeError):
        return "unavailable"


def account_guidance(gate,history,status):
    if gate=="challenge":return "Workday needs a human check. Open this employer in Connect Q."
    if history=="incomplete":return "I couldn’t finish checking for an existing account."
    if status in ("ready","recent"):return "Use the existing Q Vault login. Don’t create another account."
    if status=="attention" or history in ("prior_application","prior_account"):
        return "Check the existing account before continuing. Don’t register again."
    if gate=="signup_consent":return "The employer asks for consent at sign-up. Review that choice in Connect Q."
    if gate in ("signup","signup_review"):return "Workday has a sign-up screen. This form needs review in Connect Q."
    if gate=="verification":return "There’s a verification step. Keep codes out of chat."
    return "Account access is unverified. No password reset or application was attempted."


def handle(w,a,anchor):
    action=a["action"]
    if action=="job_access":
        site=w.site.origin(a["url"])
        account=w.clean(a["account"],200)
        signal=workday_account(w,site,account)
        status=w.site.vault_request(w.ROOT,site).get("status")
        gate=workday_gate(w,a["url"])
        return dict(site=site,history=signal,vault=status,read_only=True,account_screen=gate,
                    guidance=account_guidance(gate,signal,status))
    if action=="job_profile":
        return setup(w,a)
    if action=="job_renew":
        with w.db() as c:
            prior=c.execute("""SELECT payload,state FROM approvals WHERE origin='q'
                AND json_extract(payload,'$.action')='job_profile' ORDER BY rowid DESC LIMIT 1""").fetchone()
            if not prior or prior["state"]!="expired":
                raise ValueError("No expired search preview available. Check current settings first.")
            settings=json.loads(prior["payload"])["profile"]
            if settings.get("selection"):raise ValueError("Check the original shortlist before preparing a new preview.")
        return setup(w,settings)
    if action=="job_status":
        source=a.get("resume","uploaded")
        cv=w.cv_facts.extract(w,source) if source in ("vault","uploaded") and (w.ROOT/"venvs/q-office-v1/bin/python").is_file() else {}
        vault={k:v for k,v in vault_cv_status(w).items() if k in ("status","name","expires")}
    with w.db() as c:
        if action=="job_pause":
            deactivate(c)
            return {"active":False}
        p=scope(c)
        if action=="job_status":
            cases=c.execute("""SELECT j.id,j.employer,j.source,j.stage,j.question,j.receipt FROM job_cases j
                 JOIN job_runs r ON r.task=j.task WHERE r.profile=? ORDER BY j.stamp DESC LIMIT 100""",
                 (p["id"] if p else "",)).fetchall()
            registrations=c.execute("""SELECT a.site,a.state,a.stamp FROM job_registrations a
                JOIN job_runs r ON r.task=a.task WHERE r.profile=? ORDER BY a.stamp DESC LIMIT 100""",
                (p["id"] if p else "",)).fetchall()
            signals=c.execute("""SELECT i.label,s.kind,s.stamp FROM job_responses s JOIN job_cases j ON j.id=s.case_id
                      JOIN goal_items i ON i.task=j.task AND i.identity=j.employer
                      ORDER BY s.stamp DESC LIMIT 100""").fetchall()
            preview=c.execute("""SELECT state,expires FROM approvals WHERE origin='q' AND
                json_extract(payload,'$.action')='job_profile' ORDER BY rowid DESC LIMIT 1""").fetchone()
            tracked=[dict(r) for r in c.execute("""SELECT w.title, f.stamp, f.confirmed IS NOT NULL AS acknowledged
                FROM followups f JOIN work w ON w.id=f.task WHERE f.kind='application'
                ORDER BY f.stamp DESC LIMIT 100""")]
            return dict(last_setup=dict(preview) if preview else None,tracked=tracked,
                        external_confirmations=external_receipts(c),
                        vault_cv=vault,uploaded_cv=current_cv(w),profile=json.loads(p["settings"]) if p else None,saved=w.owner_profile.profile(c,w.owner(),defaults(c)),available_cv_fields=[k for k in ("name","account","phone","linkedin") if cv.get(k)],
                        matching_evidence=cv.get("matching_evidence",""),cases=[dict(x) for x in cases],
                        registrations=[dict(x) for x in registrations],reply_signals=[dict(s) for s in signals])
        if not p:
            raise ValueError("Ask once for a mailbox, job criteria and approved application details, then use job_profile.")
        settings=json.loads(p["settings"])
        if action=="job_answers":
            return [dict(x) for x in c.execute("""SELECT i.label,i.source,i.stage,q.field FROM goal_items i
             JOIN job_runs r ON i.task=r.task JOIN work w ON w.id=r.task LEFT JOIN goal_questions q
             ON q.task=i.task AND q.identity=i.identity AND q.answer IS NULL
             WHERE r.profile=? AND w.status IN ('running','waiting') AND i.stage IN ('question','review','connection') LIMIT 40""",(p["id"],))]
        msg=c.execute("SELECT * FROM job_intents WHERE anchor=? AND created>?",(anchor,time.time()-900)).fetchone()
        if settings["daily"] or settings.get("selection") or settings.get("start_now"):
            raise ValueError("This profile is limited to its original run. Check job_status.")
        if not msg or msg["amount"]!=a.get("target") or msg["amount"]>settings["target"]:
            raise ValueError("Use the count requested in the current owner message, within the saved limit.")
        existing=c.execute("SELECT task FROM job_runs WHERE anchor=?",(anchor,)).fetchone()
        if existing:return dict(id=existing["task"],duplicate=True)
    return launch(w,p,anchor,msg["amount"])


PUBLIC_SEARCH = ("For public job searches, use short queries. On SearXNG, if the default engines "
    "return empty results, try one short web_search query prefixed with !yh, then verify the "
    "opening on the employer's site. Never include applicant details, private text or personal identifiers.")


def search_instructions(settings):
    criteria={k:settings[k] for k in ("roles","locations","required","exclude","review_rules","min_lpa","max_lpa","skills","notice_period","availability","travel","relocation","work_mode") if k in settings}
    return ("Find active jobs matching all saved criteria. Prefer employer career pages with JobPosting markup. "
        "Each item needs a direct public HTTPS source URL for one live opening and the official organization name. "
        "Use individual postings rather than aggregators. Other code handles approved applications. Never apply, message, "
        "register, use passwords or request codes in this research step. Continue looking independently. "
        "Do not include the current employer, staffing intermediaries, inactive or stale postings. "
        "Use links from employer homepages and official career indexes. Prefer the actual apply page over a board mirror. "
        +PUBLIC_SEARCH+" "+json.dumps(criteria,ensure_ascii=False))


def launch(w,p,anchor,amount):
    now=int(time.time())
    settings=json.loads(p["settings"])
    expires=w.goals.deadline("today",now,now)
    if expires<=now+1:
        raise ValueError("Day ending")
    task=w.create("q",dict(title="Job search",source_id="jobs:"+anchor,parallel=True,target=amount,unit="employers",
        metric="applications",family="job_search",expires=datetime.fromtimestamp(expires,timezone.utc).isoformat(),
        instructions=search_instructions(settings)),w.owner(),anchor)
    with w.db() as c:
        active=scope(c)
        if not active or active["id"]!=p["id"]:
            c.execute("UPDATE work SET status='cancelled',due=NULL WHERE id=?",(task["id"],))
            raise ValueError("Profile changed")
        c.execute("INSERT OR IGNORE INTO job_runs VALUES(?,?,?,?)",(task["id"],p["id"],task["revision"],anchor))
    return task


class JobPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts=[]
        self.links=[]
        self.script=None
        self.link=None
    def handle_starttag(self,tag,attrs):
        d=dict(attrs)
        if tag=="script" and d.get("type")=="application/ld+json":
            self.script=[]
        if tag=="a" and d.get("href"):
            self.link=[d["href"],""]
    def handle_data(self,data):
        if self.script is not None:self.script.append(data)
        if self.link:self.link[1]+=data
    def handle_endtag(self,tag):
        if tag=="script" and self.script is not None:
            try:
                doc=json.loads("".join(self.script))
                self.scripts.extend(doc if isinstance(doc,list) else doc.get("@graph",[doc]))
            except (ValueError,AttributeError):pass
            self.script=None
        if tag=="a" and self.link:
            self.links.append(self.link)
            self.link=None


def public_page(w,url):
    site=w.site.origin(url)
    res=w.site.request(site,dict(url=url,method="GET",headers={"accept":"text/html"}),b"")
    if res["status"]!=200:raise ValueError("Posting unavailable")
    parsed=JobPage()
    parsed.feed(base64.b64decode(res["body"]).decode("utf8","replace"))
    return parsed


def registrable(domain):
    """Require a registrable apex rather than trusting an arbitrary subdomain as an employer."""
    import ctypes
    try:
        lib=ctypes.CDLL("libpsl.so.5")
        lib.psl_builtin.restype=ctypes.c_void_p
        lib.psl_registrable_domain.argtypes=(ctypes.c_void_p,ctypes.c_char_p)
        lib.psl_registrable_domain.restype=ctypes.c_char_p
        ctx=lib.psl_builtin()
        return bool(ctx) and lib.psl_registrable_domain(ctx,domain.encode("ascii"))==domain.encode("ascii")
    except (AttributeError,OSError,UnicodeError):
        return False


def verified_careers(w,source,label,home,domain):
    """Require a separate link from the employer's site. A listing cannot authorize itself."""
    origin=w.site.origin(source)
    host=urlsplit(source).hostname
    company=w.goals.identity(label)
    if not company or not isinstance(home,str) or not registrable(domain):return False
    base=urlsplit(home)
    if (base.scheme!="https" or base.hostname not in {domain,"www."+domain} or
        base.username or base.password or base.port or base.query or base.fragment):
        return False
    first_party=host==domain or host.endswith("."+domain)
    # Shared ATS hosts must have a dedicated tenant origin. Never share credentials across path tenants.
    tenant=host.split(".")[0]
    if not first_party and not (host.endswith((".myworkdayjobs.com",".successfactors.com",".successfactors.eu"))
            and len(tenant)>=3 and w.goals.identity(tenant)==company):
        return False
    root=f"https://{base.hostname}/"
    if source.rstrip("/")==root.rstrip("/"):return False
    page=public_page(w,root)
    brand=domain.split(".")[0].replace("-","")
    names=[x.get("name") for x in page.scripts if isinstance(x,dict) and x.get("@type") in
           ("Organization","Corporation","LocalBusiness") and isinstance(x.get("name"),str)]
    if names:
        if company not in {w.goals.identity(x) for x in names}:return False
    elif brand!=company or len(brand)<3:
        return False
    def linked(document,base_url):
        for href,text in document.links:
            target=urljoin(base_url,href).split("#")[0]
            try:
                dest=w.site.origin(target)
            except ValueError:
                continue
            if target.rstrip("/")==source.rstrip("/"):
                return True
            path=urlsplit(target).path.rstrip("/")
            if (dest==origin and dest!=root.rstrip("/") and
                re.fullmatch(r"(?i)(?:our |search |view |all |explore )?(careers|jobs|open positions|job openings|vacancies|join us)",text.strip())
                and (not path or urlsplit(source).path.startswith(path+"/"))):
                return True
        return False
    if linked(page,root):return True
    # One internal careers index is enough to corroborate the dedicated portal.
    for href,text in page.links:
        if not re.fullmatch(r"(?i)(?:our |view )?(careers|jobs|join us|open positions)",text.strip()):
            continue
        index=urljoin(root,href).split("#")[0]
        if (index.startswith(root) and index.rstrip("/") not in (source.rstrip("/"),root.rstrip("/"))):
            return linked(public_page(w,index),index)
    return False


def portal_links(w,page,url,origin):
    choices={}
    for href,text in page.links:
        dest=urljoin(url,href)
        try:
            if w.site.origin(dest)!=origin:continue
        except ValueError:
            continue
        title=" ".join(text.split())
        for key,pattern in (
            ("signup",r"register|create (?:an? )?(?:candidate )?account|sign up|new user"),
            ("login",r"sign in|log in|login|candidate login|already registered"),
            ("receipt",r"my applications|application status|view applications|my job applications|candidate home"),
            ("apply",r"apply(?: now| online| for this (?:job|role|position))?|submit application")
        ):
            if re.fullmatch(pattern,title,re.I):
                choices.setdefault(key,set()).add(dest)
    if any(len(v)!=1 for v in choices.values()):
        raise ValueError("Ambiguous portal route")
    return {k:next(iter(v)) for k,v in choices.items()}


def meets_criteria(w,job,profile):
    org=job["hiringOrganization"]
    title=w.clean(job["title"],140)
    if re.search(r"[\r\n\x00-\x1f]",title):raise ValueError("Invalid title")
    description=html.unescape(re.sub("<[^>]*>"," ",job.get("description","")))
    full=" ".join((title,org["name"],description)).casefold()
    if (title.casefold() not in {x.casefold() for x in profile["roles"]} or
        not location_matches(job,profile["locations"]) or
        not pay_matches(job,profile) or
        not all(t.casefold() in full for t in profile["required"]) or
        excluded(profile["exclude"],org["name"],title,full)):
        return None
    return title


def listing(w,source,label,profile,*,restored=False):
    site=w.site.origin(source)
    if profile.get("cv_pdf"):
        rendered=(w.site.inspect(w,source,job_listing=True)["untrusted_page"] if restored
                  else w.site.browser_page(w,source))
        parsed=SimpleNamespace(links=rendered.get("links",[]),scripts=rendered.get("postings",[]))
    else:
        parsed=public_page(w,source)
    records=[x for x in parsed.scripts if isinstance(x,dict) and x.get("@type")=="JobPosting"]
    if len(records)!=1:raise ValueError("Unsupported posting structure")
    job=records[0]
    org=job["hiringOrganization"]
    host=urlsplit(site).hostname
    route=workday_route(source)
    # A hosted employer may omit the closing date and corporate URL or list a
    # subsidiary. That supports a read-only check, never authority to submit.
    if (route and not restored and profile.get("forms") and profile.get("cv_pdf")
            and (host in profile["domains"] or profile.get("discover_employers"))
            and (not job.get("validThrough") or not (org.get("url") or org.get("sameAs"))
                 or w.goals.identity(org["name"])!=w.goals.identity(label))):
        if (route[1]!=str((job.get("identifier") or {}).get("value")) or
                w.goals.identity(label) not in (w.goals.identity(host.split(".")[0]),w.goals.identity(org["name"]))):
            raise ValueError("Employer or vacancy mismatch")
        if job.get("validThrough"):
            closes=datetime.fromisoformat(job["validThrough"].replace("Z","+00:00"))
            if not closes.tzinfo or closes.timestamp()<=time.time():return None
        if not meets_criteria(w,job,profile):return None
        gate=workday_gate(w,source)
        if gate=="challenge":raise w.site.HumanStep(site,"challenge")
        if gate=="unavailable":raise RuntimeError("Account screen temporarily unavailable")
        if gate in ("signup_consent","signup_review","signup","sign_in","verification"):
            reason=w.site.HumanStep(site,"login")
            status=w.site.vault_request(w.ROOT,site).get("status")
            reason.args=(account_guidance(gate,workday_account(w,site,profile["account"]),status),)
            raise reason
        return {}
    if w.goals.identity(org["name"])!=w.goals.identity(label):raise ValueError("Employer mismatch")
    home=org.get("url") or org["sameAs"]
    domain=urlsplit(home).hostname.lower().removeprefix("www.")
    if (not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}",domain) or ".." in domain or
        domain in {"co.in","co.uk","com.au","com.br","github.io","pages.dev","netlify.app","vercel.app","gmail.com"}):
        raise ValueError("Employer site required")
    direct=host==domain or host.endswith("."+domain)
    if "." not in domain or not (direct or profile.get("discover_employers")):
        raise ValueError("No direct employer domain match")
    expires=datetime.fromisoformat(job["validThrough"].replace("Z","+00:00"))
    if not expires.tzinfo or expires.timestamp()<=time.time():
        raise ValueError("Closing time unavailable or passed")
    title=meets_criteria(w,job,profile)
    if not title:return None
    links=portal_links(w,parsed,source,site)
    addresses={href[7:].split("?")[0] for href,text in parsed.links if href.startswith("mailto:") and
               re.fullmatch(r"(?i)apply(?: now| by email)?|submit application",text.strip())}
    if len(addresses)==1:
        addr=next(iter(addresses))
        if direct and re.fullmatch(r"[\w.+-]+@"+re.escape(domain),addr,re.I):links["email"]=addr
    allowed=direct and domain in profile["domains"]
    if profile.get("cv_pdf"):links.setdefault("apply",source)
    if not allowed and profile.get("discover_employers") and links.get("apply"):
        allowed=verified_careers(w,source,label,home,domain)
    if not direct and not allowed:raise ValueError("No verified employer link")
    identifier=job.get("identifier")
    reference=None
    if isinstance(identifier,dict) and w.goals.identity(identifier.get("name") or "")==w.goals.identity(label):
        value=identifier.get("value")
        if isinstance(value,(str,int)) and re.fullmatch(r"[\w./-]{1,100}",str(value)):
            reference=str(value)
    return dict(site=site,domain=domain,title=title,requisition=reference,expires=int(expires.timestamp()),links=links,portal_allowed=allowed)


def day_start(w,now):
    return w.goals.deadline("today",now,now)-86400


def start_scheduled(w):
    now=int(time.time())
    with w.db() as c:
        p=scope(c)
        if not p:return
        settings=json.loads(p["settings"])
        start=day_start(w,now)
        if settings["daily"]:
            anchor=f"daily:{p['id']}:{start}"
        elif settings.get("start_now") and p["created"]>=start:
            anchor=f"once:{p['id']}"
        else:
            return
        if c.execute("SELECT 1 FROM job_runs WHERE anchor=?",(anchor,)).fetchone():return
        used=c.execute("SELECT count(*) FROM job_writes WHERE stamp>=?",(start,)).fetchone()[0]
    if settings["target"]>used:
        launch(w,p,anchor,settings["target"]-used)


def live(c,task,now):
    return c.execute("""SELECT p.settings,w.revision,w.expires FROM job_runs r JOIN work w
        ON w.id=r.task AND w.revision=r.revision JOIN job_profiles p ON p.id=r.profile
        WHERE p.active=1 AND r.task=? AND w.status IN ('waiting','running') AND w.expires>?""",
        (task,now)).fetchone()


def prepare(w,candidate):
    task=candidate["task"]
    key=candidate["identity"]
    url=candidate["source"]
    with w.db() as c:
        run=live(c,task,time.time())
        if not run:return
        settings=json.loads(run["settings"])
        corrected=w.owner_profile.profile(c,w.owner(),settings)
        if corrected.get('unsupported_skills'):settings['skills']=corrected.get('skills','')
    kind="review"
    question="Review the employer portal before applying."
    post=None
    form=None
    try:
        if w.site.careers_view(url):
            # Public portal inspection cannot establish consent or authorize a write.
            view=w.site.browser_page(w,url)
            if view["view"]=="listing" and view["links"]:
                view=w.site.browser_page(w,view["links"][0][0])
            if view["view"]=="application" and view["fields"]:
                mandatory=[x for x in view["fields"] if x["required"]]
                question=("The employer’s form is open. The privacy notice needs your review." if any(
                    x["type"]=="checkbox" and "privacy" in x["label"].casefold() for x in mandatory)
                    else "The application form is open. It needs a separate review before submission.")
            post={}
        else:
            restored=False
            if settings.get("cv_pdf"):
                with w.db() as c:
                    restored=bool(c.execute("""SELECT 1 FROM journal WHERE task=? AND revision=?
                        AND event='portal_reconnected' AND marker=?""",
                        (task,run["revision"],w.key(url,w.site.origin(url)))).fetchone())
            post=listing(w,url,candidate["label"],settings,restored=restored)
        if post and post.get("title"):
            with w.db() as c:
                if w.goals.vacancy_taken(c,*w.goals.vacancy_keys(key,post["title"],post.get("requisition"))):
                    post={}
                    question="This role matches an earlier application. Review before sending again."
        if post is None:
            kind,question="excluded","Outside saved criteria."
        elif not post:
            kind="review"
        elif (not settings.get("cv_pdf") or settings.get("email_cv")) and post["links"].get("email") and (post["domain"] in settings["domains"] or (
                settings["published"] and re.fullmatch(r"(?i)(?:jobs|careers|recruitment|hiring|applications|talent)@[^@]+",
                                                       post["links"]["email"]))):
            kind,question="ready",None
        elif settings["forms"] and post["links"].get("apply") and post.get("portal_allowed"):
            form=portal(w,candidate,post,settings)
            if form:
                kind,question="ready",None
    except w.site.HumanStep as step:
        # An initial listing can challenge before we know its apply link.
        # Reconnect only an approved host or a recognized dedicated Workday tenant.
        host=urlsplit(url).hostname or ""
        known=host in settings["domains"] or (settings.get("discover_employers") and
               re.fullmatch(r"[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com",host))
        if (post is None and known and settings["forms"] and settings.get("cv_pdf")
                and step.site==w.site.origin(url) and not w.site.careers_view(url)):
            post=dict(site=step.site)
        if step.kind in ("challenge","login") and post and step.site==post["site"]:
            kind,question="connection",str(step)
            generation=w.site.generation(w.ROOT,step.site)
            binding=w.site.vault_request(w.ROOT,step.site).get("binding","") if step.kind=="login" else None
    except (OSError,RuntimeError):
        # Retry only pre-registration, read-only failures. A write with an unknown
        # outcome must be reconciled separately and can never enter this queue.
        if post is None:
            delays=(60,300,900)
            now=int(time.time())
            with w.db() as c:
                current=live(c,task,now)
                if not current or current["revision"]!=run["revision"]:return
                lookup=(task,run["revision"],key,url)
                prev=c.execute("""SELECT attempts FROM job_read_retry
                    WHERE task=? AND revision=? AND employer=? AND source=?""",lookup).fetchone()
                count=prev[0] if prev else 0
                if count<len(delays) and now+delays[count]<current["expires"]:
                    c.execute("INSERT OR REPLACE INTO job_read_retry VALUES(?,?,?,?,?,?)",
                              (*lookup,count+1,now+delays[count]))
                    return
            question="I couldn’t verify the listing in time. No application was sent."
    except (KeyError,AttributeError,TypeError,ValueError):
        pass
    now=int(time.time())
    with w.db() as c:
        current=live(c,task,now)
        if not current or current["revision"]!=run["revision"]:return
        if not c.execute("""SELECT 1 FROM goal_items WHERE task=? AND identity=? AND source=? AND stage='candidate'""",
                         (task,key,url)).fetchone():return
        ident=uuid.uuid4().hex
        if not c.execute("INSERT OR IGNORE INTO job_cases VALUES(?,?,?,?,?,?,NULL,?,NULL)",
                         (ident,task,key,url,kind,question,now)).rowcount:return
        c.execute("DELETE FROM job_read_retry WHERE task=? AND revision=? AND employer=? AND source=?",
                  (task,run["revision"],key,url))
        if kind=="connection":
            if w.batches.hold_site(c,(task,run["revision"],post["site"]),generation,binding):
                w.operations.notice(w,c,"q",f"{candidate['label']} needs a site check. {question} I’ll continue with other matches.",now)
        if kind=="ready":
            payload=form or dict(action="email",employer=candidate["label"],account=settings["account"],
                         to=post["links"]["email"],subject="Application — "+post["title"],
                         body=settings["message"]+"\n\n"+settings["name"],campaign=ident)
            if not form:
                payload["source"]=url
                if settings.get("email_cv"):
                    payload["cv_pdf"]=settings["cv_pdf"]
                else:
                    payload["body"]+="\n"+settings["resume"]
            payload["campaign"]=ident
            if post.get("requisition"):payload["requisition"]=post["requisition"]
            if form:
                c.execute("INSERT INTO site_checks VALUES(?,?,0,NULL)",(ident,form["generation"]))
            c.execute("""INSERT INTO approvals(id,origin,expires,payload,state,changed,task,revision)
                         VALUES(?,'q',?,?,'ready',?,?,?)""",
                (ident,min(now+900,run["expires"],post["expires"]),json.dumps(payload),now,task,run["revision"]))
        else:
            c.execute("UPDATE goal_items SET stage=?,detail=? WHERE task=? AND identity=?",(kind,question,task,key))
            c.execute("UPDATE work SET due=min(due,?) WHERE id=? AND status='waiting'",(now+1,task))


def reserve(c,w,row,now):
    """In the same transaction as the goal slot. Unknown delivery keeps its reservation."""
    run=live(c,row["task"],now)
    case=c.execute("SELECT * FROM job_cases WHERE id=? AND task=? AND stage='ready'",
                   (row["id"],row["task"])).fetchone()
    if not run or not case or run["revision"]!=row["revision"]:return False
    payload=json.loads(row["payload"])
    if (payload.get("campaign")!=row["id"] or w.goals.identity(payload.get("employer",""))!=case["employer"]
            or not c.execute("""SELECT 1 FROM goal_items WHERE task=? AND identity=? AND source=? AND stage='sending'""",
                             (row["task"],case["employer"],case["source"])).fetchone()):return False
    settings=json.loads(run["settings"])
    used=c.execute("SELECT count(*) FROM job_writes WHERE stamp>=?",(day_start(w,now),)).fetchone()[0]
    if used>=settings["target"] or w.continuity.seen(c,case["source"]):return False
    if c.execute("SELECT 1 FROM job_writes WHERE employer=? AND stamp>=?",(case["employer"],day_start(w,now))).fetchone():return False
    if not c.execute("INSERT OR IGNORE INTO job_writes VALUES(?,?,?,?,?,?)",
                     (row["id"],row["task"],case["employer"],case["source"],now,json.loads(row["payload"])["action"])).rowcount:return False
    c.execute("UPDATE job_cases SET stage='sending' WHERE id=?",(row["id"],))
    return True


def tick(w):
    start_scheduled(w)
    now=int(time.time())
    with w.db() as c:
        c.execute("""UPDATE job_cases SET stage='review',question='Check the posting again.'
                     WHERE stage='ready' AND id IN (SELECT id FROM approvals WHERE state IN ('cancelled','expired'))""")
        cases=c.execute("""SELECT i.* FROM goal_items i JOIN job_runs r ON r.task=i.task
            JOIN work w ON w.id=r.task AND w.revision=r.revision JOIN job_profiles p ON p.id=r.profile
            LEFT JOIN job_cases j ON j.task=i.task AND j.employer=i.identity
            WHERE w.status IN ('waiting','running') AND w.expires>? AND p.active=1 AND i.stage='candidate'
            AND j.id IS NULL AND NOT EXISTS (SELECT 1 FROM job_read_retry t WHERE
                t.task=i.task AND t.revision=r.revision AND t.employer=i.identity AND t.source=i.source AND t.due>?)
            ORDER BY i.updated,i.rowid LIMIT 3""",(now,now)).fetchall()
    if cases:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures=[pool.submit(prepare,w,candidate) for candidate in cases]
            for f in futures:
                f.result()


def broker(site,action,**data):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(145)
        sock.connect("/run/q-signin.sock")
        sock.sendall(json.dumps(dict(site=site,action=action,**data)).encode()+b"\n")
        return json.loads(sock.makefile("rb").readline(300000))


def workday_account(w,site,account):
    """Find evidence of existing access. Never return mail contents or infer permission."""
    from email.utils import parseaddr
    host=urlsplit(site).hostname
    tenant=re.fullmatch(r"([a-z0-9-]+)\.wd[0-9]+\.myworkdayjobs\.com",host or "")
    if not tenant or site!="https://"+host:raise ValueError("Select an exact Workday employer site.")
    key=tenant[1]
    tenant_name=re.compile(r"(?i)(?<![\w-])"+re.escape(key)+r"(?![\w-])")
    result="no_match"
    try:
        mail,acct=w.connected.mailbox(account)
        data=mail.run(acct,"FETCH_EMAILS",user_id="me",max_results=30,include_payload=False,verbose=False,
                      query='{from:myworkday.com from:myworkdayjobs.com} "'+key+'" -in:spam -in:trash -in:sent -in:drafts')
        if data.get("nextPageToken") or data.get("next_page_token"):result="incomplete"
        for msg in data["messages"]:
            if set(msg.get("labelIds",[])) & {"SPAM","TRASH","SENT","DRAFT"}:continue
            display,sender=parseaddr(msg.get("sender") or "")
            domain=sender.casefold().rpartition("@")[-1]
            if not any(domain==d or domain.endswith("."+d) for d in ("myworkday.com","myworkdayjobs.com")):continue
            if w.connected.sensitive_notice(msg):continue
            text=(msg.get("subject") or "")+" "+preview_text(msg)
            if not tenant_name.search(display+" "+sender+" "+text):continue
            if re.search(r"(?i)\b(?:log (?:in|into)|sign (?:in|into)) (?:to )?your (?:candidate )?account\b|\byour (?:candidate )?account (?:was|is|has been) (?:created|activated|verified)\b",text):
                return "prior_account"
            if response_kind(msg) in ('acknowledgement','interview','screening','rejection'):
                result="prior_application"
    except (ValueError,TypeError,OSError,KeyError,AttributeError,RuntimeError):
        return "incomplete"
    return result


def registration_check(w,site,account):
    signal=workday_account(w,site,account)
    if signal=="no_match":return
    if signal=="incomplete":
        raise RuntimeError("The account check is incomplete. Keep registration on hold.")
    reason=w.site.HumanStep(site,"login")
    detail="an existing candidate account" if signal=="prior_account" else "a prior application"
    reason.args=("I found evidence of "+detail+" for this employer. Use the existing login in Q Vault or Connect Q. I didn’t create a second account.",)
    raise reason


def enroll(w,candidate,post,profile):
    site=post["site"]
    links=post["links"]
    explicit=any(urlsplit(site).hostname==d or urlsplit(site).hostname.endswith("."+d) for d in profile["domains"])
    if (not profile["register"] or w.site.origin(candidate["source"])!=site or
        not (explicit or (profile.get("discover_employers") and post.get("portal_allowed"))) or
        not all(k in links for k in ("login","signup"))):
        return False
    if site.endswith(".myworkdayjobs.com"):
        with w.db(readonly=True) as c:
            current=live(c,candidate["task"],time.time())
            if not current or json.loads(current["settings"])!=profile:return False
        registration_check(w,site,profile["account"])
    status=broker(site,"registration_status")
    if not status.get("paired") or status.get("existing") is not False:return False
    now=int(time.time())
    with w.db() as c:
        run=live(c,candidate["task"],now)
        if not run or json.loads(run["settings"])!=profile:return False
        if not c.execute("""SELECT 1 FROM goal_items WHERE task=? AND identity=? AND source=?
                         AND stage='candidate'""",(candidate["task"],candidate["identity"],candidate["source"])).fetchone():
            return False
        if w.goals.committed(c,candidate["task"])>=w.goals.get(c,candidate["task"])["target"]:return False
        if w.continuity.seen(c,candidate["source"]):return False
        limit=min(profile["target"],w.goals.get(c,candidate["task"])["target"])
        daily=c.execute("SELECT count(*) FROM job_registrations WHERE stamp>=?",(day_start(w,now),)).fetchone()[0]
        issued=c.execute("SELECT count(*) FROM job_registrations WHERE task=?",(candidate["task"],)).fetchone()[0]
        if issued>=limit or daily>=profile["target"]:return False
        ident=uuid.uuid4().hex
        if not c.execute("INSERT OR IGNORE INTO job_registrations VALUES(?,?,?,?,?,'pending')",
                         (ident,candidate["task"],candidate["identity"],site,now)).rowcount:return False
    ticket=dict(id=ident,created=now,expires=min(now+60,post["expires"],run["expires"]),
                source=candidate["source"],signup=links["signup"],login=links["login"],account=profile["account"])
    # The broker handles the challenge privately. No credential or code goes in the ticket.
    host=urlsplit(site).hostname
    sender=next((x for x in profile.get("verification_senders",[]) if x.split("@")[1]==host),None)
    if sender:
        ticket["sender"]=sender
    elif profile.get("signup_email"):
        ticket["signup_email"]=True
    path=TICKETS/ident
    outcome="uncertain"
    try:
        with path.open("x") as out:
            json.dump(ticket,out)
            os.fchmod(out.fileno(),0o640)
        with w.db() as c:
            if not live(c,candidate["task"],time.time()):return False
        result=broker(site,"approved_job",id=ident)
        if result.get("status")!="verified":return False
        outcome="verified"
        with w.db() as c:
            if not live(c,candidate["task"],time.time()):return False
        w.site.write_state(w.ROOT,site,result["state"],now+7*86400,result["binding"])
        return True
    finally:
        path.unlink(missing_ok=True)
        with w.db() as c:
            c.execute("UPDATE job_registrations SET state=? WHERE id=? AND state='pending'",(outcome,ident))


def cv_still_enabled(w,ref):
    if not ref or ref.get("source")!="vault":return True
    current=vault_cv_status(w)
    return current["status"]=="ready" and all(current[k]==ref[k] for k in ("binding","sha256","expires","name"))


def cv_bytes(w,ref):
    """Reopen only the document displayed in the owner's approval."""
    import hashlib
    if ref.get("source")=="vault":
        if ref.get("expires",0)<=time.time():raise ValueError("Vault CV expired")
        result=vault_cv_request(w,ref)
        if result.get("status")!="ready" or any(result.get(k)!=ref[k] for k in ("binding","name","sha256","expires")):
            raise ValueError("Vault CV changed or access ended")
        content=base64.b64decode(result.get("pdf",""),validate=True)
        if not 40<=len(content)<=5000000 or not content.startswith(b"%PDF-") or hashlib.sha256(content).hexdigest()!=ref["sha256"]:
            raise ValueError("Vault CV did not match the preview")
        return content
    folder=w.home("q")/"cache/documents"
    path=folder/ref["name"]
    if (path.parent!=folder or path.is_symlink() or not path.is_file() or path.suffix.lower()!=".pdf"
        or not 40<=path.stat().st_size<=5_000_000):raise ValueError("The approved CV is unavailable")
    content=path.read_bytes()
    if not content.startswith(b"%PDF-") or hashlib.sha256(content).hexdigest()!=ref["sha256"]:
        raise ValueError("The approved CV changed")
    return content


def requested_source(goal):
    """A Vault-only request must never silently attach a recent upload."""
    if re.search(r"(?i)\bresume\s*=\s*uploaded\b",goal):return "uploaded"
    if re.search(r"(?i)\b(?:Q )?Vault\b",goal):return "vault"
    return "uploaded"


def check_requested_document(goal,ref):
    source=requested_source(goal)
    if source!=ref.get("source","uploaded"):raise ValueError("Review the selected CV source.")
    names=re.findall(r"(?i)(?<![\w.-])[\w.-]+\.pdf\b",goal)
    actual=ref["name"].casefold()
    if source=="uploaded":actual=re.sub(r"^doc_[a-f0-9]{3,64}_","",actual)
    if names and {actual}!={name.casefold() for name in names}:
        raise ValueError("The selected PDF does not match the named résumé.")


def application_context(w,source="uploaded",goal=""):
    """Private matching evidence, never authority to attach an upload or open the Vault."""
    import subprocess
    import sys
    with w.db(readonly=True) as c:
        rows=c.execute("""SELECT employer FROM (
              SELECT employer,stamp FROM job_writes
              UNION ALL SELECT label,updated FROM goal_items
               WHERE stage IN ('sending','uncertain','submitted','confirmed'))
            WHERE employer IS NOT NULL AND trim(employer)!=''
            GROUP BY employer COLLATE NOCASE ORDER BY max(stamp) DESC LIMIT 151""").fetchall()
    names=[x[0] for x in rows[:150] if not w.SECRET.search(x[0]) and not re.search(r"@|://|[\r\n]",x[0])]
    result=dict(prior_employers=names,ledger_check="complete" if len(names)==len(rows) else "partial",
                cv_source=source,document_check="unavailable",extraction_check="unavailable")
    parser=w.ROOT/"venvs/q-office-v1/bin/python"
    if not parser.is_file():parser=sys.executable
    try:
        document=approved_cv(w,source)
        if goal:check_requested_document(goal,document)
        data=cv_bytes(w,document)
        result["document_check"]="matched"
        code="""import io,sys,resource
resource.setrlimit(resource.RLIMIT_CPU,(5,5))
from pypdf import PdfReader
reader=PdfReader(io.BytesIO(sys.stdin.buffer.read(5000001)))
for page in list(reader.pages)[:4]:
    print((page.extract_text() or '')[:9000])"""
        parsed=subprocess.run([str(parser),"-I","-B","-c",code],input=data,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,timeout=8,check=True)
        lines=[]
        for line in parsed.stdout.decode("utf-8",errors="replace").splitlines():
            line=" ".join(line.split())
            if len(line)<5 or len(line)>400 or w.SECRET.search(line) or re.search(
                    r"(?i)https?://|@|linkedin|github|(?:\d[ .()-]*){7}|password|birth|address|contact|passport",line):
                continue
            if re.search(r"(?i)\b(engineer\w*|analys\w*|developer|specialist|degree|experience|bachelor|master|"
                         r"certifi\w*|skills|tools|technologies|languages|technician|manager|consultant|design\w*|"
                         r"built|created|implemented|deployed|maintained|developed|led|managed|automated|"
                         r"reduced|delivered|improved|optimized|migrated|trained|20[0-9]{2})\b",line):
                lines.append(line)
        if lines:result.update(extraction_check="available",
                               matching_evidence=" ".join(lines)[:2800])
    except (ValueError,OSError,subprocess.SubprocessError):
        pass
    return result


def field_name(name):
    # Only flatten a single, known applicant namespace.
    match=re.fullmatch(r"(?:applicant|candidate|application|profile)(?:\[([\w-]+)\]|\.([\w-]+))",name,re.I)
    if match:name=match[1] or match[2]
    return re.sub(r"[-_]","",name.lower())


def application_values(fields,profile,complete=True):
    """Resolve exact aliases only. Page text cannot introduce profile facts."""
    aliases={"name":"name","fullname":"name","applicantname":"name","email":"account","emailaddress":"account",
             "resumeurl":"resume","cvurl":"resume","resumelink":"resume","cvlink":"resume","phone":"phone",
             "telephone":"phone","phonenumber":"phone","mobile":"phone","linkedin":"linkedin","linkedinurl":"linkedin",
             "message":"message","covernote":"message","coverletter":"message","noticeperiod":"notice_period",
             "availability":"availability","skills":"skills"}
    aliases.update(firstname="first",givenname="first",lastname="last",familyname="last",surname="last",
                   mobilenumber="phone",contactnumber="phone",contactemail="account")
    facts=dict(profile)
    parts=profile["name"].split()
    if len(parts)==2:
        facts.update(first=parts[0],last=parts[1])
    selected={}
    for field in fields:
        key=aliases.get(field_name(field))
        if not key or key in selected.values() or not facts.get(key):return
        selected[field]=key
    keys=set(selected.values())
    if "name" in keys and keys & {"first","last"}:return
    if complete and ("account" not in keys or not ("name" in keys or {"first","last"}<=keys)):return
    return {k:facts[v] for k,v in selected.items()}


def resume_field(files):
    if len(files)!=1 or files[0]["multiple"]:return
    key=files[0]["name"]
    if re.fullmatch(r"(resume|cv|curriculumvitae)(file|pdf|upload)?",field_name(key)):
        return key


def wizard(form):
    return any(re.fullmatch(r"next(?: step)?|continue|save (?:and|&) continue|review(?: application)?|proceed to review",
                            button["label"],re.I) for button in form.get("buttons",[]))


def portal(w,candidate,post,profile):
    links=post["links"]
    site=post["site"]
    url=links["apply"]
    if w.site.origin(url)!=site:return
    public=False
    page=None
    resumed=False
    if profile.get("cv_pdf") and "task" in candidate.keys():
        with w.db() as c:
            resumed=c.execute("""SELECT 1 FROM journal j JOIN work w ON j.task=w.id AND j.revision=w.revision
                WHERE j.task=? AND j.event='portal_reconnected' AND j.marker=?""",
                (candidate["task"],w.key(candidate["source"],site))).fetchone()
    if profile.get("cv_pdf") and not resumed:
        try:
            page=w.site.browser_page(w,url)
            public=True
            for key,link in portal_links(w,SimpleNamespace(links=page.get("links",[])),url,site).items():
                if key!="apply":links.setdefault(key,link)
            if not page.get("forms") and links.get("login"):
                page=None
        except w.site.HumanStep as step:
            if step.kind!="login":raise
    if page is None:
        public=False
        if not all(k in links for k in ("signup","login","receipt")):
            try:
                extras=portal_links(w,public_page(w,url),url,site)
                for k in ("signup","login","receipt"):
                    if k in extras:
                        if links.get(k,extras[k])!=extras[k]:return
                        links[k]=extras[k]
            except (OSError,ValueError):
                pass
        try:
            page=w.site.inspect(w,url)["untrusted_page"]
        except w.site.HumanStep as e:
            if e.kind!="login" or not enroll(w,candidate,post,profile):raise
            page=w.site.inspect(w,url)["untrusted_page"]
    receipt=links.get("receipt") or page.get("application_status")
    if receipt and (w.site.origin(receipt)!=site or receipt==url):return
    candidates=[f for f in page["forms"] if not f.get("overflow") and f["method"].lower()=="post"
                and f["action"].startswith(site+"/") and (f.get("files") or (wizard(f) and profile.get("cv_pdf") and f.get("enctype")=="multipart/form-data") or
                    any(re.fullmatch("(resume|cv)(url|link)",field_name(k)) for k in f["fields"]))]
    if len(candidates)!=1:return
    form=candidates[0]
    if w.site.origin(form["action"])!=site:return
    if form["action"]!=url and not re.search(r"(?i)/(?:apply|applications?|submit-application)(?:/|$)",urlsplit(form["action"]).path):
        return
    dynamic=bool(wizard(form) and profile.get("cv_pdf") and form.get("enctype")=="multipart/form-data")
    values=application_values(form["fields"],profile,complete=not dynamic)
    if not values:return
    files=form.get("files",[])
    document=None
    if files or dynamic:
        key=resume_field(files)
        if (not profile.get("cv_pdf") or (files and not key) or form.get("enctype")!="multipart/form-data"):
            return
        cv_bytes(w,profile["cv_pdf"])
        document=dict(profile["cv_pdf"],field=key)
    elif not any(field_name(k) in ("resumeurl","cvurl","resumelink","cvlink") for k in values):
        return
    spec=dict(url=url,post=form["action"],verify_url=receipt or url,
              expected="Application received — "+post["title"],
              fields=json.dumps(values))
    w.site.validate(spec)
    return dict(action="job_portal",employer=candidate["label"],account=profile["account"],
                generation=w.site.generation(w.ROOT,site),title=post["title"],spec=spec,public=public,
                document=document,inline=not receipt,dynamic=dynamic)


def wait_for_connection(w,c,row,step,now):
    """Only a proven pre-dispatch pause may release a reservation for a new inspection."""
    task=row["task"]
    if step.kind not in ("login","challenge"):return False
    data=json.loads(row["payload"])
    if data["action"]=="web_form":
        # Counted one-off forms have a dispatch reservation but no job profile.
        # Only a known pre-POST stop may release that exact reservation.
        if not data.get("cv_pdf") or w.site.origin(data["url"])!=step.site:return False
        case=c.execute("""SELECT j.employer,j.source FROM job_writes j JOIN work t ON t.id=j.task
              JOIN goal_attempts a ON a.task=j.task AND a.approval=j.id AND a.identity=j.employer
              JOIN goal_items i ON i.task=j.task AND i.identity=j.employer AND i.source=j.source
              WHERE j.id=? AND j.task=? AND j.source=? AND j.kind='web_form'
              AND t.revision=? AND t.expires>? AND t.status IN ('waiting','running')
              AND a.state='sending' AND i.stage='sending' AND i.receipt IS NULL""",
              (row["id"],task,data["source"],row["revision"],now)).fetchone()
        if not case or not case["source"].startswith(step.site+"/"):return False
        if not c.execute("""INSERT OR IGNORE INTO job_cases VALUES(?,?,?,?,'sending',NULL,NULL,?,NULL)""",
                         (row["id"],task,case["employer"],case["source"],now)).rowcount:return False
    else:
        case=c.execute("SELECT * FROM job_cases WHERE id=? AND task=? AND stage='sending'",
                       (row["id"],task)).fetchone()
        if not case or not case["source"].startswith(step.site+"/"):return False
        current=live(c,task,now)
        if not current or current["revision"]!=row["revision"]:return False
    w.goals.settle(c,w,row,"held",None,now)
    c.execute("DELETE FROM goal_attempts WHERE approval=? AND state='review'",(row["id"],))
    c.execute("UPDATE job_cases SET stage='connection',question=? WHERE id=? AND stage='review'",
              (str(step),row["id"]))
    c.execute("""UPDATE goal_items SET stage='connection',detail=? WHERE task=? AND identity=? AND stage='review'""",
              (str(step),task,case["employer"]))
    generation=w.site.generation(w.ROOT,step.site)
    if data["action"]=="web_form":
        # A connection might have changed between preview and dispatch.
        generation=c.execute("SELECT generation FROM site_checks WHERE approval=?",(row["id"],)).fetchone()[0]
        c.execute("""UPDATE work SET due=min(due,?) WHERE id=? AND status='waiting'
                     AND id IN (SELECT task FROM goals WHERE automatic=1)""",(now+1,task))
    binding=w.site.vault_request(w.ROOT,step.site).get("binding","") if step.kind=="login" else None
    if w.batches.hold_site(c,(task,row["revision"],step.site),generation,binding):
        w.operations.notice(w,c,"q",str(step)+" I’ll keep going with the other applications.",now)
    return True


def submit(w,row,payload):
    def authorized():
        if not cv_still_enabled(w,payload.get("document")):return False
        with w.db() as c:
            now=time.time()
            run=live(c,row["task"],now)
            return bool(run and run["revision"]==row["revision"] and c.execute("""SELECT 1 FROM approvals a
                JOIN job_cases j ON j.task=a.task AND j.id=a.id AND j.stage='sending'
                JOIN job_writes x ON x.id=j.id AND x.task=j.task AND x.source=j.source AND x.employer=j.employer
                WHERE a.id=? AND a.task=? AND a.state='sending' AND a.expires>? AND a.revision=?
                AND a.payload=? AND j.employer=?""",
                (row["id"],row["task"],now,row["revision"],row["payload"],w.goals.identity(payload["employer"]))).fetchone())
    if not authorized():raise ValueError("Inactive request")
    spec=w.site.validate(payload["spec"])
    with w.db(readonly=True) as cc:
        spec["unsupported_skills"]=w.owner_profile.profile(cc,w.owner(),{}).get("unsupported_skills",[])
    spec.update(generation=payload["generation"],application=payload["title"],application_account=payload["account"],
                public=payload.get("public",False),inline=payload.get("inline",False))
    document=payload.get("document")
    if document:
        try:
            content=cv_bytes(w,document)
        except (OSError,ValueError):
            return "held",None,"The approved CV changed or is unavailable. I held this application."
        spec.update(pdf_field=document["field"],pdf_sha256=document["sha256"],pdf_bytes=base64.b64encode(content).decode())
    resolver=None
    if payload.get("dynamic"):
        with w.db() as c:
            profile=json.loads(live(c,row["task"],time.time())["settings"])
            corrected=w.owner_profile.profile(c,w.owner(),profile)
            if corrected.get("unsupported_skills"):profile["skills"]=corrected.get("skills","")
        def resolver(active,meta):
            if meta is None:
                return bool(active.get("pdf_field") and application_values(active["values"],profile)==active["values"])
            names=list(dict.fromkeys([*active["values"],*meta["fields"]]))
            mapped=application_values(names,profile,complete=False)
            if not mapped or any(mapped[k]!=v for k,v in active["values"].items()):return
            try:
                w.site.validate(dict(payload["spec"],fields=json.dumps(mapped)))
            except ValueError:
                return
            update=dict(values=mapped)
            if meta["files"]:
                key=resume_field(meta["files"])
                if not key or active.get("pdf_field") not in (None,key):return
                if not active.get("pdf_field"):
                    update.update(pdf_field=key,pdf_bytes=active["pdf_bytes"])
            return update
    try:
        result=w.site.run(w.ROOT,spec,before_post=authorized,resolve_fields=resolver)
    except w.site.HumanStep as step:
        if step.kind in ("login","challenge"):raise
        return "held",None,"A portal needs a separate check. I’ll continue with the other applications."
    if result.get("verified") is not True:raise ValueError("No confirmation")
    return "verified",w.key(spec["verify_url"],spec["expected"],payload["employer"]),""


_REJECTED=re.compile(
    r"\b(?:not (?:be )?(?:mov(?:e|ing)|go|going|proceed|proceeding) (?:forward|ahead)|not proceeding|"
    r"(?:cannot|can['’]t|won['’]t|unable to|decided not to) (?:be )?(?:mov(?:e|ing)|go|proceed|progress|advance|continue|pursue)|"
    r"regret to (?:inform|let)|not (?:been )?(?:selected|shortlisted|successful)|"
    r"other candidates|position (?:has been |was )?filled|submission (?:was |is )?unsuccessful)\b",re.I)


def acknowledgement(text):
    """A question, failure or rejection cannot serve as a delivery receipt."""
    if _REJECTED.search(text) or re.search(
                 r"\b(?:(?:haven['’]t|hasn['’]t|never|not) (?:yet )?(?:been )?(?:received|submitted|accepted)|"
                 r"could(?:n['’]t| not) be (?:saved|processed|submitted)|incomplete application|"
                 r"failed|unsuccessful|declined|rejected|invalid|nothing was saved|"
                 r"unable to (?:submit|process)|not (?:been |yet )?(?:received|accepted|submitted|saved)|"
                 r"regret to inform|not moving forward|not (?:been )?selected|undeliverable|"
                 r"delivery failed|try again|could not (?:submit|process))\b",text,re.I):
        return False
    return any(re.search(r"\b(?:thank(?:s| you) for applying|received your application|"
                         r"application (?:was |has been )?received)\b",line,re.I)
               and "?" not in line and not re.search(r"\b(?:if|whether|how to)\b",line,re.I)
               for line in re.split(r"[\n.!]+",text))


def addressed_to(message,account):
    """Some list responses omit To. Reject a conflicting envelope when present."""
    from email.utils import getaddresses
    recipients=message.get("to")
    if not recipients:return True
    recipients=recipients if isinstance(recipients,list) else [recipients]
    if not all(isinstance(x,str) for x in recipients):return False
    return account.casefold() in {email.casefold() for _,email in getaddresses(recipients)}


def read_receipt(w,mail,acct,account,mid):
    """Retrieve an inbound message from the selected mailbox. Keep the body out of the ledger."""
    from email.utils import parseaddr
    messages=w.connected.read(mail,acct,mid,False)
    if len(messages)!=1:return
    message=messages[0]
    if (message.get("messageId")!=mid or message.get("truncated") or w.connected.sensitive_notice(message)
            or set(message["labelIds"]) & {"SENT","DRAFT","SPAM","TRASH"}):return
    address=parseaddr(message["sender"])[1].casefold()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",address):return
    if not addressed_to(message,account):return
    stamp=datetime.fromisoformat(message["messageTimestamp"].replace("Z","+00:00"))
    if not stamp.tzinfo or stamp.timestamp()>time.time():return
    text=message.get("messageText") or ""
    if not text.strip():return
    text=re.sub(r"(?is)<(style|script|head|blockquote)\b[^>]*>.*?</\1>"," ",text)
    text=html.unescape(re.sub(r"(?s)<[^>]+>"," ",text))
    text=re.split(r"(?im)^\s*(?:>+|on .{1,180} wrote:|[- ]*original message[- ]*)",text)[0]
    subject=message["subject"]
    body=subject+"\n"+" ".join(text.split())
    if not acknowledgement(body):return
    return address,subject,stamp.timestamp(),body


def preview_text(message):
    preview=message.get("preview")
    if isinstance(preview,dict):preview=preview.get("body")
    return preview if isinstance(preview,str) else ""


def response_kind(message):
    """Classify an inbound lead for review. Never use these hints as application proof."""
    text="\n".join((str(message.get("subject") or ""),preview_text(message),
                    str(message.get("messageText") or "")[:1400])).casefold()
    if _REJECTED.search(text) or re.search(r"\b(?:application (?:was |has been )?(?:rejected|declined)|not a match)\b",text):
        return "rejection"
    if re.search(r"undeliverable|delivery status notification|delivery failed",text):
        return "bounce"
    if re.search(r"invitation to interview|schedule (?:a|an|your) (?:call|interview)|interview invitation|interview availability",text):
        return "interview"
    if re.search(r"complete (?:the |your |this )?(?:screening|assessment|questionnaire)|video screen|assessment invitation|screening (?:invite|invitation|call|request)|take (?:the |our )?assessment",text):
        return "screening"
    text=re.sub(r"\bno (?:further )?action (?:is )?required\b","",text)
    if re.search(r"\b(?:(?:please|could you|can you) (?:send|provide|confirm|share|reply|submit)|action required)\b",text):
        return "request"
    if re.search(r"\b(?:i(?:['’]ve| have)? (?:received|got|reviewed|forwarded)|"
                 r"i(?:['’]ll| will) (?:review|share|forward|get back)|"
                 r"thank(?:s| you) for (?:sending|sharing|reaching out)|noted|got it)\b",text):
        return "human_acknowledgement"
    if acknowledgement(text):
        return "acknowledgement"
    return "unclassified"


def _scan_state(c,key):
    cursor=c.execute("SELECT stamp FROM job_scans WHERE account=?",(key,)).fetchone()
    page=c.execute("SELECT profile,start,finish,token FROM job_scan_pages WHERE account=?",(key,)).fetchone()
    return cursor[0] if cursor else 0,tuple(page) if page else None


RESPONSE_STEPS={
    "interview":"Check the invitation and choose a slot after verifying the time zone.",
    "screening":"Check the assessment deadline and set aside time to complete it.",
    "request":"Review what the employer needs and the reply deadline before sharing anything.",
    "bounce":"Verify the address and delivery status before considering a resend.",
    "rejection":"Check the role in the original thread before closing the application.",
}


def _reply_alert(label,kind):
    return dict(kind="job_reply",response_type=kind,interrupt=True,
                summary=f"{label} · possible {kind}. {RESPONSE_STEPS[kind]}")


def pending_alerts(c):
    # Rebuild only unconsumed notices, never replay legacy response history.
    return {ref:dict(_reply_alert(label,kind),case_id=case) for ref,label,kind,case in c.execute("""
        SELECT a.ref,i.label,s.kind,s.case_id FROM job_pending_alerts a
        JOIN job_profiles p ON p.id=a.profile AND p.active=1
        JOIN job_responses s ON s.ref=a.ref JOIN job_cases j ON j.id=s.case_id
        JOIN goal_items i ON i.task=j.task AND i.identity=j.employer
        ORDER BY s.stamp DESC,a.ref""") if kind in RESPONSE_STEPS}


def responses(w):
    """Collect at most five pages, committing progress and pending alerts together."""
    from email.utils import parseaddr
    now=int(time.time())
    with w.db() as c:
        p=scope(c)
        if not p:return {}, "inactive"
        account=json.loads(p["settings"])["account"]
        key=w.key(account)
        cursor,page=_scan_state(c,key)
        rows=c.execute("""SELECT i.label,i.source,j.id,j.stamp FROM job_cases j
                 JOIN job_runs r ON r.task=j.task JOIN job_profiles p ON p.id=r.profile
                 JOIN goal_items i ON i.task=j.task AND i.identity=j.employer
                 WHERE json_extract(p.settings,'$.account')=? AND j.stage IN ('submitted','confirmed','uncertain')
                   AND j.stamp>?""",(account,now-30*86400)).fetchall()
        if not rows:
            if page:c.execute("DELETE FROM job_scan_pages WHERE account=?",(key,))
            return {}, "no submissions"
    if page and page[0]==p["id"]:
        _,start,finish,token=page
        if finish==0:finish=now
    else:
        start=max(min(r["stamp"] for r in rows),cursor-3600)
        finish,token=now,None
    domains={}
    for r in rows:
        host=urlsplit(r["source"]).hostname
        if host:domains.setdefault(host.lower().removeprefix("www."),[]).append(r)
    mail,acct=w.connected.mailbox(account)
    args=dict(user_id="me",query=f"after:{start-1} before:{finish+1} -in:sent -in:trash -in:spam -in:drafts",
              max_results=50,include_payload=False,verbose=False)
    matches=[]
    seen=set()
    coverage="partial"
    for _ in range(5):
        if token:
            seen.add(token)
            args["page_token"]=token
        try:
            data=mail.run(acct,"FETCH_EMAILS",**args)
            next_token=data.get("nextPageToken") or data.get("next_page_token")
            if (data.get("partial") or data.get("truncated") or not isinstance(data["messages"],list)
                    or (next_token is not None and (not isinstance(next_token,str) or not next_token.strip()))):
                raise ValueError("Incomplete employer inbox page")
        except ValueError:
            # An expired continuation must not strand the window or advance its watermark.
            if page and token and token==page[3]:
                with w.db() as c:
                    if _scan_state(c,key)==(cursor,page):
                        c.execute("UPDATE job_scan_pages SET token=NULL WHERE account=?",(key,))
            raise
        for m in data["messages"]:
            if not isinstance(m,dict) or w.connected.sensitive_notice(m) or not m.get("messageId"):continue
            if set(m.get("labelIds") or ()) & {"SENT","DRAFT","SPAM","TRASH"}:continue
            if not addressed_to(m,account) or not isinstance(m.get("sender"),str):continue
            sender=parseaddr(m["sender"])[1].lower().rpartition("@")[2]
            try:
                stamp=w.timestamp(m["messageTimestamp"])
            except (ValueError,KeyError,TypeError):
                continue
            if not start<=stamp<=finish:continue
            hits=[]
            while sender:
                hits.extend(r for r in domains.get(sender,()) if r["stamp"]<=stamp)
                sender=sender.partition(".")[2]
            if len(hits)==1:
                matches.append((hits[0],response_kind(m),stamp,w.key(account,m["messageId"])))
        token=next_token
        if not token:
            coverage="ok"
            break
        if token in seen:
            # Stop this cycle. Restart from the original boundary, but allow newer
            # messages into the next window. Never advance an incomplete watermark.
            token=None
            finish=0
            break
    events={}
    with w.db() as c:
        active=scope(c)
        if not active or active["id"]!=p["id"]:return {}, "inactive"
        if _scan_state(c,key)!=(cursor,page):return {}, "partial"
        for r,kind,stamp,ref in matches:
            if c.execute("INSERT OR IGNORE INTO job_responses VALUES(?,?,?,?)",(ref,r["id"],kind,stamp)).rowcount:
                if kind in RESPONSE_STEPS:
                    c.execute("INSERT INTO job_pending_alerts VALUES(?,?)",(ref,p["id"]))
                    events[ref]=_reply_alert(r["label"],kind)
        if coverage=="ok":
            c.execute("INSERT OR REPLACE INTO job_scans VALUES(?,?)",(key,max(cursor,finish)))
            c.execute("DELETE FROM job_scan_pages WHERE account=?",(key,))
        else:
            c.execute("INSERT OR REPLACE INTO job_scan_pages VALUES(?,?,?,?,?)",(key,p["id"],start,finish,token))
    return events,coverage


def linked_request(w,chat,mid,text):
    """Admit one explicit vacancy directive. No write authority is implied by saving a task."""
    match=re.fullmatch(r"(?i)\s*(?:(?:please|can you|could you) )?apply(?: here| (?:to|for) (?:this|the)"
                       r"(?: job| role| position| opening)?)?(?: (?:using|with) my (?:cv|resume))?"
                       r"[.?!:]?\s+(https://[^\s?#]{1,212})\s*",text)
    if not match:return
    url=match[1]
    route=workday_route(url)
    if not route or w.SECRET.search(url) or chat!=w.owner():return
    host=urlsplit(url).hostname
    company=host.split(".")[0]
    key=w.continuity.target(url)
    with w.db() as c:
        if w.continuity.seen(c,url):
            return {"_quick":"status","text":"I have a record for this opening. I’ll leave it alone to avoid applying twice."}
        # Reuse tasks made through the agent as well as direct requests. A
        # research task about a role is not an application to it.
        for row in c.execute("""SELECT w.id,p.links FROM work w JOIN plans p ON p.task=w.id
            JOIN contracts a ON a.task=w.id WHERE w.origin='q' AND w.chat=? AND w.kind='watch'
            AND w.status IN ('waiting','running','blocked') AND (w.expires IS NULL OR w.expires>?)
            AND a.steps LIKE '%"web_form"%' AND p.links LIKE ?""",(chat,time.time(),"%"+host+"/%")):
            links=json.loads(row["links"])
            if not any(x["kind"]=="site" and w.continuity.target(x["id"])==key for x in links):continue
            answer=w.conversation.task_status(c,chat,row["id"])
            w.conversation.pointer(c,chat,mid,row["id"])
            return {"_quick":"status","text":answer if answer and not w.SECRET.search(answer) else
                    "I already have this application open. I haven’t started another one."}
        # Concurrent aliases share a source even when both arrive before the
        # first insert. An explicit new request after closure can start again.
        prefix="vacancy:"+key+":"
        generation=c.execute("SELECT count(*) FROM work WHERE origin='q' AND chat=? AND source LIKE ?",
                             (chat,prefix+"%")).fetchone()[0]
    # Track the same goal and proposal contract as a full-agent turn. The
    # scheduler owns the read, the owner reviews any proposed submission.
    saved=w.create("q",dict(title="Apply to "+company+" — "+route[1],
        source_id=prefix+str(generation),instructions=text.strip(),
        links=[dict(kind="site",id=url)],family="job_application",
        steps=["web_form"],allow_proposals=["web_form"],
        criteria=["Check the exact employer, requisition, prior submissions and matching CV.",
                  "Keep missing facts and consent decisions with the owner.",
                  "Only a verified receipt for this vacancy counts as submitted."]),
        chat,mid)
    with w.db() as c:w.conversation.pointer(c,chat,mid,saved["id"])
    return {"_quick":"resume","action":"skip","reason":"Saved one application goal"}


def displayed_roles(w,chat,mid,reply,text,index):
    """Resolve 'apply' only against an actual, recent outgoing job list in this DM."""
    intent=re.fullmatch(r"(?i)\s*(?:please )?apply(?: (?:to |for )?(all(?: of them)?|them all|these|these jobs|[1-9]\d?(?:(?:\s*,\s*| and | & )[1-9]\d?)*))?[.!]?\s*",text)
    if not intent or not mid.isdigit():return
    options=[(int(k.split(":")[-1]),entry) for k,entry in index.items()
             if k.startswith(chat+":") and k.split(":")[-1].isdigit()
             and int(k.split(":")[-1])<int(mid) and (not reply or k==chat+":"+reply)]
    if not options:return
    message,entry=max(options,key=lambda it:it[0])
    if not 0<=time.time()-float(entry.get("ts",0))<=(86400 if reply else 3600):return
    if not reply:
        with w.db() as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='anchors'").fetchone():
                if c.execute("""SELECT 1 FROM anchors WHERE origin='q' AND CAST(mid AS INTEGER)>?
                        AND CAST(mid AS INTEGER)<?""",(message,int(mid))).fetchone():return
    body=entry.get("t","")
    if not isinstance(body,str) or len(body)>=2000:return
    if not re.search(r"(?i)\b(jobs?|roles?|openings?|careers?|hiring|vacancies|shortlist|apply)\b",body):return
    items=[]
    for line in body.splitlines():
        line=re.sub(r"^\s*(?:[-•*]|\d+[.)])\s+","",line.strip()).replace("**","")
        urls=re.findall(r"https://[^\s)\]>]+",line)
        if not urls:continue
        parts=re.split(r"\s+[—–-]\s+",line,maxsplit=1)
        if len(parts)!=2 or len(urls)!=1:return
        label=parts[0].strip()
        if not re.fullmatch(r"[\w &.,'+’()-]{2,90}",label) or not w.goals.identity(label):return
        link=urls[0].rstrip(".,;")
        try:target=urlsplit(link)
        except ValueError:return
        if (not target.hostname or target.username or target.password or len(link)>360 or
             not target.path.strip("/") or w.SECRET.search(line)):return
        items.append(dict(label=label,source=link,detail=parts[1].split("[")[0].strip()[:280] or "Listed opening"))
    if not 1<=len(items)<=100:return
    selection=intent[1] or "all"
    if selection[0].isdigit():
        ids=sorted(set(map(int,re.findall(r"\d+",selection))))
        if ids[-1]>len(items):return
        items=[items[i-1] for i in ids]
    if len({w.goals.identity(i["label"]) for i in items})!=len(items):return
    if len({i["source"] for i in items})!=len(items):return
    return message,items


def from_display(w,chat,mid,reply,text,index):
    resolved=displayed_roles(w,chat,mid,reply,text,index)
    if not resolved:return
    message,items=resolved
    key=w.key(chat,message,items)
    with w.db() as c:
        p=scope(c)
        settings=json.loads(p["settings"]) if p else {}
        entries=[x for x in items if not w.continuity.seen(c,x["source"])]
        if not entries:
            return "All roles in the referenced list are already on the application record. Report that briefly. Never send a duplicate."
    criteria={k:settings[k] for k in ("roles","locations","required","exclude","review_rules","min_lpa","max_lpa","skills","experience","travel","relocation","work_mode") if k in settings}
    task=w.create("q",dict(title="Applications from your shortlist",source_id="listed:"+key,
        metric="applications",family="job_search",target=len(entries),unit="employers",parallel=True,
        instructions="Review only the selected openings from the last Telegram shortlist. Check the official application route. "
        "Never substitute other roles, invent qualifications or contact anyone in the read-only step. "
        "Distinguish preferred experience from a strict minimum. Report individual blockers. List "+key[:10]+" "+json.dumps(criteria)),
        chat,mid,selection=(message,entries,p["id"] if p else None))
    with w.db() as c:
        w.conversation.pointer(c,chat,mid,task["id"],reply=reply or None)
        authorized=c.execute("SELECT 1 FROM job_runs WHERE task=?",(task["id"],)).fetchone()
    return ("The owner instructed Q to apply to the entire selected set. Task "+task["id"]+
            " covers "+str(len(entries))+" unique unsent employers. Current status "+task["status"]+
            ". The worker owns this exact list. Do not ask which one, create a second task, or claim a submission before evidence. "
            +("Use the saved scope. Continue other roles while resolving individual gaps." if authorized else
            "Review is queued. Read job_status and the latest uploaded CV now. Prepare the application details yourself. "
            "If a saved scope is needed, use job_profile with task set to this exact ID, daily false and start_now false. "
            "Only request any genuinely missing decision once. Do not claim applications have been sent."))


def current_cv(w):
    """Find owner-uploaded CVs in private Q documents. Never publish a file to create a URL."""
    import sqlite3
    home=w.home("q")
    folder=home/"cache/documents"
    if not folder.is_dir() or not (home/"state.db").is_file():return None
    docs=[p for p in folder.glob("*.pdf") if not p.is_symlink()
          and re.search(r"(?i)(?:resume|résumé|\bcv\b|_cv\b)",p.stem)]
    try:
        with sqlite3.connect((home/"state.db").as_uri()+"?mode=ro",uri=True,timeout=2) as c:
            for p in sorted(docs,key=lambda x:x.stat().st_mtime,reverse=True)[:20]:
                hit=c.execute("""SELECT 1 FROM messages m JOIN sessions s ON s.id=m.session_id
                    WHERE s.source='telegram' AND m.role='user' AND instr(m.content,?)>0 LIMIT 1""",
                    (p.name,)).fetchone()
                if hit:
                    return dict(file=str(p),origin="Recent owner upload in Q. Read privately and verify relevance. Never publish this file as a link.")
    except (sqlite3.Error,OSError):
        return None
    return None
