"""Owner-scoped work history. Message contents are not used as durable identifiers."""
from datetime import date,datetime,timedelta
from itertools import islice
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit, parse_qsl, urlencode
import hashlib
import json
import re
import time

FINAL = {"verified","accepted","observed","completed"}
OPEN = {"pending","ready","sending","waiting","uncertain"}
ZONE = ZoneInfo("Asia/Kolkata")


def digest(*parts):
    return hashlib.sha256(json.dumps(parts,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def target(url):
    """Collapse tracking aliases, retaining the tenant and distinct requisitions."""
    if not isinstance(url,str) or not url.startswith("https://"):
        return ""
    try:
        u=urlsplit(url)
        host=(u.hostname or "").lower().removeprefix("www.")
        if not host or u.username or u.password or u.port not in (None,443):
            return ""
    except ValueError:
        return ""
    path=u.path.rstrip("/")
    ref=re.search(r"/job/([a-z])-(\d{4,})(?:/|$)",path,re.I)
    if not ref and path.endswith("/apply"):
        ref=re.search(r"([a-z])(\d{4,})(?:[A-Za-z]+)?$",dict(parse_qsl(u.query)).get("jobSeqNo",""),re.I)
    if ref:return digest("vacancy",host,ref[1].upper(),ref[2])
    if host.endswith(".myworkdayjobs.com"):
        ref=re.search(r"_(R[\w-]*\d{3,}|[A-Z0-9][A-Z0-9-]*\d{3,})(?:/apply(?:/(?:autofillWithResume|applyManually|useMyLastApplication))?)?$",path,re.I)
        if ref:
            return digest("workday",host,ref[1].upper())
    if host=="linkedin.com" or host.endswith(".linkedin.com"):
        ref=re.search(r"/jobs/view/(?:[\w-]*-)?(\d+)$",path)
        if ref:return digest("linkedin",ref[1])
    params=sorted((k,v) for k,v in parse_qsl(u.query,keep_blank_values=True)
                  if not k.lower().startswith("utm_") and k.lower() not in ("gclid","fbclid","trk","referrer"))
    if not path and not params:return ""
    return digest("target",host,path,urlencode(params))


def schema(c):
    """Called under BEGIN IMMEDIATE. Existing installs keep all legacy receipts."""
    c.execute("""CREATE TABLE IF NOT EXISTS agenda_cache(
        slot INTEGER PRIMARY KEY CHECK(slot=1), owner TEXT, stamp INTEGER, summary TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS action_identity(
        fingerprint TEXT PRIMARY KEY, approval TEXT NOT NULL, stamp INTEGER NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS identity_by_action ON action_identity(approval)")
    c.execute("""CREATE TABLE IF NOT EXISTS followups(
        approval TEXT PRIMARY KEY,task TEXT,revision INTEGER,account TEXT,recipient TEXT,
        subject TEXT,stamp INTEGER,expires INTEGER,kind TEXT,confirmed TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS followup_events(
        ref TEXT PRIMARY KEY,approval TEXT,kind TEXT,stamp INTEGER)""")
    c.execute("CREATE TABLE IF NOT EXISTS followup_pending_alerts(ref TEXT PRIMARY KEY)")
    c.execute("""CREATE TABLE IF NOT EXISTS continuity_version(version INTEGER PRIMARY KEY)""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS reminder_delivery AFTER UPDATE OF status ON deliveries
        WHEN NEW.channel='telegram' AND NEW.status IN ('accepted','uncertain','failed','blocked')
        BEGIN
          UPDATE work SET status=CASE WHEN NEW.status='accepted' AND NEW.receipt IS NOT NULL
              THEN 'completed' ELSE 'blocked' END,changed=NEW.updated,evidence=NEW.receipt
            WHERE id=NEW.task AND kind='reminder' AND revision=NEW.revision AND status='running';
        END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS direct_goal_update AFTER UPDATE OF state ON approvals
        WHEN NEW.task IS NOT NULL AND OLD.state!=NEW.state
        BEGIN
          UPDATE work SET status=CASE
                WHEN NEW.state IN ('verified','accepted','observed') AND NEW.receipt IS NOT NULL THEN 'completed'
                WHEN NEW.state='cancelled' THEN 'cancelled'
                WHEN NEW.state IN ('pending','ready','waiting') THEN 'waiting'
                WHEN NEW.state='sending' THEN 'running' ELSE 'blocked' END,
            summary=CASE WHEN NEW.state='verified' THEN 'Verified in the destination service.'
                WHEN NEW.state='uncertain' THEN 'Checking for a receipt. No automatic resend.'
                WHEN NEW.state='pending' THEN 'Awaiting approval.' ELSE NEW.state END,
            changed=NEW.changed, evidence=NEW.receipt
          WHERE id=NEW.task AND revision=NEW.revision AND kind='action' AND status!='cancelled';
          INSERT OR IGNORE INTO journal SELECT NEW.task, NEW.revision, 'action.'||NEW.state, NEW.id, NEW.changed
            WHERE EXISTS (SELECT 1 FROM work WHERE id=NEW.task AND kind='action');
        END""")
    if c.execute("SELECT 1 FROM continuity_version WHERE version=2").fetchone():
        return
    if c.execute("SELECT 1 FROM continuity_version WHERE version=1").fetchone():
        # Keep previous fingerprints. Add the requisition key for old application routes.
        for row in c.execute("SELECT id,source,stamp FROM job_writes WHERE source LIKE '%.myworkdayjobs.com/%'"):
            fp=target(row["source"])
            if fp and not conflict(c,{fp}):
                c.execute("INSERT OR REPLACE INTO action_identity VALUES(?,?,?)",(fp,row["id"],row["stamp"]))
        for row in c.execute("""SELECT id,task,payload,changed FROM approvals
                WHERE payload LIKE '%.myworkdayjobs.com/%' AND state IN
                ('verified','accepted','observed','uncertain','sending','ready','pending','waiting')
                ORDER BY changed"""):
            remember(c,row["id"],row["task"],json.loads(row["payload"]),row["changed"])
        c.execute("INSERT INTO continuity_version VALUES(2)")
        return
    # A unique employer is a per-run cap, not a lifetime ban on other roles.
    sql=c.execute("SELECT sql FROM sqlite_master WHERE name='job_writes'").fetchone()[0]
    if re.search(r'employer\s+TEXT\s+UNIQUE',sql,re.I):
        c.execute("ALTER TABLE job_writes RENAME TO job_writes_v0")
        c.execute("""CREATE TABLE job_writes(id TEXT PRIMARY KEY,task TEXT,employer TEXT,
            source TEXT UNIQUE,stamp INTEGER,kind TEXT)""")
        c.execute("INSERT INTO job_writes SELECT * FROM job_writes_v0")
        c.execute("DROP TABLE job_writes_v0")
    c.execute("CREATE INDEX IF NOT EXISTS employer_day ON job_writes(employer,stamp)")
    for row in c.execute("SELECT id,source,stamp FROM job_writes"):
        fp=target(row["source"])
        if fp:c.execute("INSERT OR IGNORE INTO action_identity VALUES(?,?,?)",(fp,row["id"],row["stamp"]))
    for r in c.execute("""SELECT * FROM approvals WHERE payload IS NOT NULL AND
            state IN ('verified','accepted','observed','uncertain','sending','ready','pending','waiting')
            ORDER BY changed"""):
        a=json.loads(r["payload"])
        remember(c,r["id"],r["task"],a,r["changed"])
        if r["state"]=="verified" and r["receipt"]:
            track(c,r,a,r["changed"])
    c.execute("INSERT INTO continuity_version VALUES(1),(2)")


def keys(c,task,a):
    action=a.get("action")
    if action not in ("email","job_portal","web_form","create_event","move_event"):
        return set()
    stable={k:v for k,v in a.items() if k not in ("campaign","employer","generation","track_reply","source")}
    if isinstance(stable.get("cv_pdf"),dict):
        stable["cv_pdf"]=stable["cv_pdf"].get("sha256")
    if action=="email":
        for field in ("account","to"):
            stable[field]=stable.get(field,"").strip().casefold()
    ids={digest("operation",stable,target(a.get("source")))}
    if action=="email" and a.get("cv_pdf") and not target(a.get("source")):
        ids.add(digest("application-email",stable["to"]," ".join(a["subject"].casefold().split())))
    if action in ("email","web_form","job_portal"):
        if a.get("source"):ids.add(target(a["source"]))
        if task:
            case=c.execute("SELECT source FROM job_cases WHERE id=?",(a.get("campaign"),)).fetchone()
            if case:
                ids.add(target(case[0]))
            elif not c.execute("SELECT 1 FROM goals WHERE task=?",(task,)).fetchone():
                row=c.execute("SELECT links FROM plans WHERE task=?",(task,)).fetchone()
                links=[x["id"] for x in json.loads(row[0]) if x["kind"]=="site"] if row else []
                if len(links)==1 and (a.get("cv_pdf") or action=="web_form"):
                    ids.add(target(links[0]))
        if action=="web_form" and re.search(r"/(?:apply|jobs?|careers?|application)(?:/|$)",a.get("url",""),re.I):
            ids.add(target(a.get("url")))
        if action=="job_portal":ids.add(target(a.get("spec",{}).get("url")))
    return ids-{""}


def direct_goal(w,c,ref,payload,now,expires):
    """Direct, single-step actions use their own goal without launching another model."""
    kind=payload["action"]
    task=digest("direct",ref)
    title={"email":"Email","create_event":"Schedule","move_event":"Reschedule",
           "send":"Message","web_form":"Submit form"}[kind]
    label=payload.get("subject") or payload.get("event") or payload.get("group_name") or ""
    if label:title+=" · "+label[:110]
    c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,chat,expires,changed)
        VALUES(?,'q',?,'q','action',?,?,'waiting',?,?,?)""",
        (task,"action:"+ref,title,title,w.owner(),expires if expires<253402214400 else None,now))
    check={"email":"Verify the recipient, content and any attachment in Sent.",
           "create_event":"Read the event back from the selected calendar.",
           "move_event":"Verify the new times on the same event.",
           "send":"Record the provider's delivery status.",
           "web_form":"Verify the approved receipt page."}[kind]
    c.execute("INSERT INTO contracts VALUES(?,?,?,NULL,NULL,0)",(task,json.dumps([check]),json.dumps([kind])))
    c.execute("INSERT INTO action_kinds VALUES(?,?)",(ref,kind))
    c.execute("INSERT INTO journal VALUES(?,?,?,?,?)",(task,1,"prepared",ref,now))
    return task


def _blocks(row):
    if row["state"] in ("held","cancelled","expired","interrupted"):
        return False
    return not (row["state"]=="pending" and row["expires"]<=time.time())


def conflict(c,ids,own=None):
    for fp in sorted(ids):
        r=c.execute("""SELECT i.approval,i.stamp,a.state,a.expires FROM action_identity i
            LEFT JOIN approvals a ON a.id=i.approval WHERE i.fingerprint=?""",(fp,)).fetchone()
        if not r or r["approval"]==own or not _blocks(r):continue
        return r["approval"],r["state"] or "recorded"
    return None


def seen(c,source):
    fp=target(source)
    return bool((fp and conflict(c,{fp})) or c.execute(
        "SELECT 1 FROM job_writes WHERE source=?",(source,)).fetchone())


def seen_many(c,sources):
    """Yield seen flags in input order, including duplicates and tracking aliases."""
    sources=iter(sources)
    while batch:=list(islice(sources,160)):
        fingerprints={url:target(url) for url in dict.fromkeys(batch)}
        ids=tuple(set(fingerprints.values())-{""})
        identities={}
        if ids:
            slots=",".join("?"*len(ids))
            identities={r["fingerprint"]:r for r in c.execute(f"""
                SELECT i.fingerprint,a.state,a.expires FROM action_identity i
                LEFT JOIN approvals a ON a.id=i.approval
                WHERE i.fingerprint IN ({slots})""",ids)}
        # Legacy writes match only the literal URL, even for inactive identities.
        slots=",".join("?"*len(fingerprints))
        written={r[0] for r in c.execute(
            f"SELECT source FROM job_writes WHERE source IN ({slots})",tuple(fingerprints))}
        for url in batch:
            row=identities.get(fingerprints[url])
            yield (row is not None and _blocks(row)) or url in written


def remember(c,ident,task,a,now):
    ids=keys(c,task,a)
    if conflict(c,ids,ident):return False
    c.executemany("INSERT OR REPLACE INTO action_identity VALUES(?,?,?)",
                  [(fp,ident,now) for fp in ids])
    return True


def track(c,row,a,stamp):
    if a.get("action")!="email" or a.get("campaign") or not row["task"]:return
    application=bool(a.get("cv_pdf") and re.search(r"(?i)\b(apply|application|applying)\b",a.get("subject","")))
    if not application and not a.get("track_reply"):return
    old=c.execute("SELECT marker FROM journal WHERE task=? AND revision=? AND event='employer_receipt'",
                  (row["task"],row["revision"])).fetchone()
    c.execute("""INSERT OR IGNORE INTO followups VALUES(?,?,?,?,?,?,?,?,?,?)""",
              (row["id"],row["task"],row["revision"],a["account"],a["to"].casefold(),a["subject"],
               stamp,stamp+30*86400,"application" if application else "reply",old[0] if old else None))
    if application and not old:
        c.execute("""UPDATE work SET status='waiting',summary='Sent with CV. Waiting for employer receipt.',
            expires=? WHERE id=? AND revision=? AND kind='action' AND status='completed'""",
            (stamp+30*86400,row["task"],row["revision"]))


def instant(stamp):
    return datetime.fromtimestamp(stamp,ZONE).isoformat(timespec="minutes") if stamp else None


def timeline(c,chat,ident):
    if not c.execute("SELECT 1 FROM work WHERE id=? AND chat=? AND origin='q'",(ident,chat)).fetchone():
        raise ValueError("Unknown private task")
    rows=c.execute("""SELECT event,stamp,revision FROM journal WHERE task=?
        UNION ALL SELECT 'action.'||state,changed,revision FROM approvals WHERE task=?
        UNION ALL SELECT 'delivery.'||status,updated,revision FROM deliveries WHERE task=?
        UNION ALL SELECT 'reply.'||e.kind,e.stamp,f.revision FROM followup_events e JOIN followups f
        ON f.approval=e.approval WHERE f.task=? ORDER BY 2 DESC LIMIT 24""",(ident,)*4)
    return [dict(event=e,at=instant(t),revision=v) for e,t,v in rows]


def overview(c,chat,*,active_at=None):
    result=[]
    for row in c.execute("""SELECT w.id,w.title,w.status,w.due,w.expires,w.changed,
              g.metric,g.target,g.unit,a.state,a.receipt,a.expires AS deadline,f.confirmed,
              CASE WHEN g.target IS NOT NULL THEN (SELECT count(*) FROM goal_items
                  WHERE task=w.id AND stage='confirmed') END AS completed
              FROM work w LEFT JOIN goals g ON w.id=g.task
              LEFT JOIN approvals a ON a.rowid=(SELECT rowid FROM approvals
                  WHERE task=w.id AND revision=w.revision ORDER BY changed DESC,rowid DESC LIMIT 1)
              LEFT JOIN followups f ON f.approval=a.id
              WHERE w.origin='q' AND w.worker='q' AND w.kind IN ('watch','reminder','action') AND w.chat=? AND w.status!='cancelled'
              AND (? IS NULL OR (w.status IN ('running','waiting','blocked') AND (w.expires IS NULL OR w.expires>?)))
              ORDER BY w.status IN ('running','waiting','blocked') DESC,w.changed DESC LIMIT 30""",(chat,active_at,active_at)):
        item=dict(id=row["id"],title=row["title"],status=row["status"],next_check=instant(row["due"]),
                  deadline=instant(row["expires"]),updated=instant(row["changed"]))
        if row["state"]:
            item["action"]="confirmed by recipient" if row["confirmed"] else row["state"]
            if row["state"]=="pending":
                item["action"]="waiting for your approval" if row["deadline"]>time.time() else "approval expired"
            item["receipt"]=bool(row["receipt"])
        if row["target"]:
            item["progress"]=dict(confirmed=row["completed"],target=row["target"],unit=row["unit"],metric=row["metric"])
        result.append(item)
    return result


def recover_mail(w,now=None):
    """A missing response from a send is never grounds to resend. Inspect Sent only."""
    now=int(time.time()) if now is None else now
    with w.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS sent_checks(
            approval TEXT PRIMARY KEY, checked INTEGER NOT NULL)""")
        rows=c.execute("""SELECT a.* FROM approvals a LEFT JOIN sent_checks s ON a.id=s.approval
            WHERE a.origin='q' AND a.state='uncertain' AND a.changed>=?
            AND json_extract(a.payload,'$.action')='email' AND coalesce(s.checked,0)<?
            ORDER BY coalesce(s.checked,0) LIMIT 2""",(now-86400,now-180)).fetchall()
        c.executemany("INSERT OR REPLACE INTO sent_checks VALUES(?,?)",[(r["id"],now) for r in rows])
    for row in rows:
        a=json.loads(row["payload"])
        try:
            mail,acct=w.connected.mailbox(a["account"])
            # Search only the original account, address and dispatch window.
            data=mail.run(acct,"FETCH_EMAILS",user_id="me",max_results=25,include_payload=False,
                          verbose=False,query=f'in:sent to:{a["to"]} after:{row["changed"]-5} before:{row["changed"]+360}')
            if data.get("nextPageToken") or data.get("next_page_token"):continue
            ids={m["messageId"] for m in data["messages"] if m.get("subject")==a["subject"]
                and m.get("messageId") and row["changed"]-5<=w.timestamp(m["messageTimestamp"])<=row["changed"]+360}
            if len(ids)!=1:continue
            ref=ids.pop()
            if row["receipt"] and row["receipt"]!=ref:continue
            pdf=w.campaign.cv_bytes(w,a["cv_pdf"]) if a.get("cv_pdf") else None
            w.connected.verify_sent(a,ref,pdf=pdf,connection=(mail,acct))
        except (OSError,KeyError,IndexError,ValueError,TypeError,RuntimeError,w.connected.MailRetry):
            continue
        with w.db() as c:
            if c.execute("SELECT 1 FROM approvals WHERE receipt=? AND id!=?",(ref,row["id"])).fetchone():continue
            if not c.execute("""UPDATE approvals SET state='verified',receipt=?,changed=?
                    WHERE id=? AND state='uncertain' AND changed=? AND payload=?""",
                    (ref,now,row["id"],row["changed"],row["payload"])).rowcount:continue
            track(c,row,a,row["changed"])
            w.goals.settle(c,w,row,'verified',ref,now)
            if row["task"]:
                c.execute("""UPDATE work SET status='waiting',due=?,failures=0 WHERE id=? AND revision=? AND kind='watch'
                    AND status IN ('blocked','waiting') AND (expires IS NULL OR expires>?)""",
                    (now,row["task"],row["revision"],now))
            w.operations.notice(w,c,"q","I found the email in Sent. Only one copy went out.",now,task=row["task"])


def followup_history(c,task):
    return [dict(r) for r in c.execute("""SELECT e.kind,e.stamp,f.recipient,e.ref
        FROM followups f JOIN followup_events e ON e.approval=f.approval
        WHERE f.task=? ORDER BY e.stamp DESC LIMIT 8""",(task,))]


def subject_key(subject):
    return " ".join(re.sub(r"^(?:(?:re|fw|fwd):\s*)+","",subject.casefold()).split())


def match_submission(rows,account,address,subject,stamp):
    """Match one sent application by mailbox, recipient, exact normalized subject and time."""
    topic=subject_key(subject)
    if not topic or not address or not account:return None
    hits=[row for row in rows if row["account"]==account and row["kind"]=="application"
          and row["recipient"].casefold()==address.casefold() and row["stamp"]<=stamp<row["expires"]
          and subject_key(row["subject"])==topic]
    return hits[0] if len(hits)==1 else None


def employer_response(w,message):
    """Review hints only. A receipt still needs the independent provider read."""
    kind=w.campaign.response_kind(message)
    if kind=="acknowledgement":kind="receipt"
    material=kind in w.campaign.RESPONSE_STEPS
    return dict(response_type=kind,interrupt=material,
                reason="material_change" if material else "unclassified" if kind=="unclassified" else "routine")


def _tracked_alert(w,title,kind,approval,application):
    step=w.campaign.RESPONSE_STEPS.get(kind,"Check the original thread for a reply deadline.")
    alert=dict(kind="reply",matched=True,summary=f"{_label(w,title)} · {kind}. {step}")
    if application:
        alert.update(response_type=kind,interrupt=True,submission_ref=digest("submission",approval))
    return alert


def pending_alerts(w,c,now):
    """Replay only active, owner-bound follow-ups until the brief consumes them."""
    return {ref:_tracked_alert(w,title,kind,approval,tracking=="application")
            for ref,title,kind,approval,tracking in c.execute("""
        SELECT e.ref,w.title,e.kind,f.approval,f.kind FROM followup_pending_alerts p
        JOIN followup_events e ON e.ref=p.ref JOIN followups f ON f.approval=e.approval
        JOIN work w ON w.id=f.task AND w.revision=f.revision
        WHERE w.origin='q' AND w.chat=? AND w.status!='cancelled' AND f.expires>?
        ORDER BY e.stamp DESC,e.ref""",(w.owner(),now))}


def replies(w,*,anticipation=False,shadow=None):
    """Read explicit follow-ups even without a campaign. No mail body is saved."""
    from email.utils import parseaddr
    now=int(time.time())
    with w.db() as c:
        c.execute("""DELETE FROM followup_pending_alerts WHERE ref NOT IN (
            SELECT e.ref FROM followup_events e JOIN followups f ON e.approval=f.approval
            WHERE f.expires>?)""",(now,))
        c.execute("""UPDATE work SET status='blocked',summary='No matching receipt arrived within the follow-up window.'
            WHERE kind='action' AND status='waiting' AND expires<=? AND id IN
            (SELECT task FROM followups WHERE confirmed IS NULL AND kind='application')""",(now,))
        c.execute("DELETE FROM followups WHERE expires<?",(now-86400*30,))
        rows=c.execute("""SELECT f.*,w.title FROM followups f JOIN work w ON w.id=f.task
            WHERE f.expires>? AND w.status!='cancelled' AND w.revision=f.revision
            AND w.origin='q' AND w.chat=?""",(now,w.owner())).fetchall()
    if not rows:return {},"inactive"
    events={}
    coverage="ok"
    for account in {x["account"] for x in rows}:
        tracked=[x for x in rows if x["account"]==account]
        try:
            mail,acct=w.connected.mailbox(account)
            domains=sorted({x["recipient"].rsplit("@",1)[1] for x in tracked})
            args=dict(user_id="me",max_results=50,include_payload=False,verbose=False,
                      query="after:"+str(min(x["stamp"] for x in tracked)-1)+" -in:sent -in:spam -in:trash -in:drafts {"+
                          " ".join("from:"+d for d in domains)+"}")
            for page in range(5):
                data=mail.run(acct,"FETCH_EMAILS",**args)
                if data.get("partial") or data.get("truncated"):coverage="partial"
                for m in data["messages"]:
                    if not isinstance(m,dict) or not m.get("messageId") or w.connected.sensitive_notice(m):continue
                    if set(m.get("labelIds") or ()) & {"SENT","DRAFT","SPAM","TRASH"}:continue
                    if not w.campaign.addressed_to(m,account) or not isinstance(m.get("sender"),str):continue
                    if not isinstance(m.get("subject") or "",str):continue
                    address=parseaddr(m["sender"])[1].casefold()
                    if "@" not in address:continue
                    try:stamp=w.timestamp(m["messageTimestamp"])
                    except (ValueError,TypeError,KeyError):continue
                    topic=subject_key(m.get("subject") or "")
                    options=[x for x in tracked if x["stamp"]<=stamp<=now and address==x["recipient"].casefold()]
                    direct=[x for x in options if subject_key(x["subject"])==topic or
                            (len(subject_key(x["subject"]))>=10 and topic.endswith("re: "+subject_key(x["subject"])))]
                    match=match_submission(options,account,address,m.get("subject") or "",stamp)
                    if any(x["kind"]=="application" for x in options):
                        if match is None and not (len(direct)==1 and direct[0]["kind"]!="application"):continue
                        if match is not None:direct=[match]
                    if len(direct)==1:options=direct
                    if len(options)!=1:continue
                    x=options[0]
                    proposal=employer_response(w,m) if x["kind"]=="application" else None
                    kind=proposal["response_type"] if proposal else w.campaign.response_kind(m)
                    if kind=="receipt":kind="acknowledgement"
                    if kind=="unclassified":
                        if not direct:continue
                        kind="reply"
                    ref=digest(account,m["messageId"])
                    if kind=="acknowledgement":
                        if not direct or address!=x["recipient"].casefold() or x["confirmed"]:continue
                        # Require delivery to the chosen inbox; never count an unrelated acknowledgement.
                        if not re.search(r"(?i)received your application|application (?:has been |was )?received",
                                         w.campaign.preview_text(m)+" "+str(m.get("messageText") or "")[:1400]+" "+topic):continue
                        try:
                            record=w.campaign.read_receipt(w,mail,acct,account,m["messageId"])
                        except (ValueError,TypeError,IndexError,KeyError,RuntimeError,OSError):
                            coverage="partial"
                            continue
                        if not record:continue
                        sender,subject,received,_=record
                        if sender!=address or subject_key(subject)!=topic or int(received)!=stamp:continue
                    with w.db() as c:
                        if not c.execute("""SELECT 1 FROM work WHERE id=? AND revision=? AND status!='cancelled'""",
                                         (x["task"],x["revision"])).fetchone():continue
                        if not c.execute("INSERT OR IGNORE INTO followup_events VALUES(?,?,?,?)",
                                         (ref,x["approval"],kind,stamp)).rowcount:continue
                        if kind=="acknowledgement":
                            if not c.execute("UPDATE followups SET confirmed=? WHERE approval=? AND confirmed IS NULL",
                                             (ref,x["approval"])).rowcount:continue
                            c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",
                                      (x["task"],x["revision"],"employer_receipt",ref,stamp))
                            c.execute("""UPDATE work SET status='completed',due=NULL,changed=?,summary='Employer acknowledged the application.',
                                  evidence=? WHERE id=? AND revision=? AND kind='action' AND status='waiting'""",
                                  (now,ref,x["task"],x["revision"]))
                        quiet=proposal and not proposal["interrupt"]
                        if not quiet:
                            c.execute("INSERT INTO followup_pending_alerts VALUES(?)",(ref,))
                            c.execute("""UPDATE work SET status='waiting',due=?,failures=0 WHERE id=? AND revision=? AND kind='watch'
                                AND status IN ('waiting','blocked') AND (expires IS NULL OR expires>?)""",
                                (now,x["task"],x["revision"],now))
                    if proposal and shadow is not None:
                        shadow[ref]=dict(proposal,matched=True,submission_ref=digest("submission",x["approval"]))
                    if quiet:
                        # Direct ledger readers historically received the confirmation event.
                        if not anticipation and shadow is None and kind=="acknowledgement":
                            events[ref]=dict(kind="reply",summary="Application received.",**proposal)
                        continue
                    events[ref]=_tracked_alert(w,x["title"],kind,x["approval"],bool(proposal))
                token=data.get("nextPageToken") or data.get("next_page_token")
                if not token:break
                args["page_token"]=token
            else:coverage="partial"
        except (ValueError,KeyError,IndexError,TypeError,RuntimeError,OSError):
            coverage="partial"
    return events,coverage


SMALL_NUMBERS="zero one two three four five six seven eight nine ten eleven twelve".split()
_SALUTE=r"(?:(?:hey|hi|yo)[, ]+)?(?:q[, ]+)?(?:please )?(?:(?:can|could|would) you )?"
_REMINDER_PREFIX=_SALUTE+r"(?:(?:also|and)[, ]+)?(?:please )?(?:remind me|set (?:me )?a reminder) "
_DELAY=r"(?:in|after) (\d{1,4}|[a-z]+|half an|a couple of) *(mins?|minutes?|hrs?|hours?|days?)"
REMIND=re.compile(_REMINDER_PREFIX+r"(?:"+_DELAY+r"(?: (?:to|about) (.{1,280}))?|"
                  r"(?:to|about) (.{1,280}?) "+_DELAY+r")[.!?]?",re.I)
STATUS=re.compile(r"(?i)(?:what(?:'s| is) (?:still )?(?:running|pending)|what are you (?:working on|tracking)|(?:show |list )?(?:my |all )?(?:active |open |pending )?(?:tasks|goals)|task status)[?.! ]*")


AGENDA=re.compile(
    r"(?:(?:hey |yo )?(?:q )?(?:please )?)"
    r"(?:what(?:'?s| is) (?:still )?(?:on my (?:plate|agenda|schedule|list)|pending|left for me|due)|"
    r"what (?:do i have|have i got) (?:on my plate|on today|today|left today|pending)|"
    r"(?:show (?:me )?|give me )?(?:my |today'?s )?(?:agenda|to[- ]?do list|pending tasks)|"
    r"what (?:needs my attention|do i need to do)(?: today)?)"
    r"(?: (?:today|right now|now|for today|please))?[?.! ]*")


def _label(w,value):
    s=" ".join(value.split()) if isinstance(value,str) else ""
    if not s or w.SECRET.search(s) or re.search(r"(?i)https?://|@|\d{6,}|\b(?:otp|passcode|password|verification code)\b",s):
        return "Private item"
    return re.sub(r"[\[\]*_~<>|"+chr(96)+r"]","",s)[:90].strip() or "Private item"


_ITEMS=r"(?:routines|reminders|watches|monitors)"
_FILTER=r"(?:(?:active|open|pending|scheduled|upcoming|current|one[- ]off|recurring) )?"
_SHOW=r"(?:(?:show(?: me)?|list|tell me|give me) )?(?:all )?(?:my |the )?"
ACTIVITY=re.compile(
    _SALUTE+r"(?:"
    r"(?P<current>(?:what(?: all)? (?:are you|are we|am i) (?:currently |still )?"
    r"(?:working on|doing|tracking|watching|monitoring|keeping (?:an eye|tabs) on)(?: for me)?|"
    r"what(?:['’]?s| is) (?:still |currently )?(?:open|running|in progress|being (?:tracked|watched|monitored))|"
    r"(?:show(?: me)?|list) (?:my )?(?:active|open|ongoing) (?:goals|work|tasks)))|"
    r"(?:what(?:['’]?s| are) |do (?:i|we|you) have (?:any )?|are there (?:any )?|any |"+_SHOW+r")"
    r"(?:my )?"+_FILTER+r"(?P<show>"+_ITEMS+r")(?: (?:left|scheduled|pending|set|active|running|coming up|for me))?|"
    r"(?:what(?: all)?|which) "+_FILTER+r"(?P<active>"+_ITEMS+r") (?:are (?:still )?(?:active|scheduled|running|pending|set)|"
    r"do (?:i|we|you) have(?: (?:left|scheduled|pending|set|active|for me|coming up|set up))?|have (?:i|you) (?:set|scheduled)(?: for me)?)|"
    r"how many "+_FILTER+r"(?P<count>"+_ITEMS+r") do i have|"
    r"(?:(?P<tracking>are you (?:still |currently )?(?:tracking|monitoring|watching)) |is |"
    r"(?:what(?:['’]?s| is) (?:the )?)?status of )(?:my |the )?"
    r"(?P<name>[\w+-]+(?:[. ][\w+-]+){0,6}?)(?(tracking)(?: watch| monitor)?| (?:watch|monitor)(?: still)?(?: active| running| scheduled)?)"
    r")(?: right now| now| currently| at the moment| please)?[?.! ]*",re.I)


def _local_time(stamp):
    if not stamp:return ""
    try:
        if isinstance(stamp,str):stamp=_instant(stamp).timestamp()
        local=datetime.fromtimestamp(stamp,ZONE)
        return local.strftime("%d %b at ")+local.strftime("%I:%M %p IST").lstrip("0")
    except (ValueError,TypeError,OverflowError,OSError):
        return ""


def work_reply(w,chat,text):
    """Answer bounded owner questions from the two schedulers without invoking a model."""
    request=re.sub(r"(?i)^and\s+","",(text or "").strip())
    if re.fullmatch(r"(?i)what (?:am i (?:still )?being reminded about|are you (?:still )?reminding me (?:of|about))[?!. ]*",request):
        request="show my reminders"
    query=ACTIVITY.fullmatch(request)
    if not query or not chat or chat!=w.owner():return
    if query["name"] and re.search(r"(?i)\b(?:and|or|then|also|cancel|stop|send|pause|delete|change)\b",query["name"]):return
    routines=[]
    reminders=[]
    watches=[]
    scheduled=[]
    running=[]
    tracked=[]
    attention=[]
    other=[]
    now=int(time.time())
    with w.db(readonly=True) as c:
        # The coordinator assigns timed retries even when a goal is one-off.
        # Only a declared interval or a separate scheduler makes it recurring.
        for row in c.execute("""SELECT w.id,w.title,w.kind,w.status,w.due,w.cadence,g.automatic,
                    p.reason,EXISTS(SELECT 1 FROM approvals a WHERE a.task=w.id AND a.revision=w.revision
                        AND a.state='pending' AND a.expires>?) AS approval
                FROM work w LEFT JOIN goals g ON g.task=w.id
                LEFT JOIN site_pauses p ON p.rowid=(SELECT s.rowid FROM site_pauses s
                    WHERE s.task=w.id AND s.revision=w.revision AND s.resumed IS NULL LIMIT 1)
                WHERE w.origin='q' AND w.worker='q' AND w.chat=? AND w.kind IN ('watch','action','reminder')
                AND w.status IN ('running','waiting','blocked')
                AND (w.expires IS NULL OR w.expires>?) ORDER BY w.changed DESC,w.rowid DESC""",(now,chat,now)):
            label=_label(w,row["title"])
            when=_local_time(row["due"])
            recurring=row["cadence"] and not row["automatic"]
            if row["status"]=="blocked":
                what={"login":"please sign in through Connect Q","challenge":"please finish verification in Connect Q"}.get(row["reason"],"needs review")
                state="Blocked · "+what
            elif row["approval"]:state="waiting for your approval"
            elif row["status"]=="running":state="Checking now" if row["kind"]=="watch" else "Running"
            elif when:state=("Scheduled · next check " if row["kind"]=="watch" else "Scheduled · ")+when
            else:state="Waiting"
            entry=f"{label} · {state}"
            if row["kind"]=="watch" and not row["automatic"]:
                if not query["name"] or re.search(r"(?<!\w)"+re.escape(query["name"])+r"(?!\w)",label,re.I):
                    watches.append(entry)
            if row["status"]!="blocked":
                if row["kind"]=="reminder":reminders.append(entry)
                elif recurring:routines.append(entry)
            if not query["current"]:continue
            if row["status"]=="blocked":attention.append(entry)
            elif row["automatic"] is not None:
                if len(tracked)<3:
                    progress=w.conversation.task_status(c,chat,row["id"])
                    entry+=f" · {progress}"
                tracked.append(entry)
            elif row["approval"]:attention.append(entry)
            elif row["status"]=="running":running.append(entry)
            elif recurring or row["kind"]=="watch":scheduled.append(entry)
            elif row["kind"]!="reminder":other.append(label)
        if query["name"] and not watches:return
        if c.execute("SELECT 1 FROM job_profiles WHERE active=1 AND json_extract(settings,'$.daily')=1").fetchone():
            routines.append("Daily job search")
    unavailable=False
    try:
        jobs=json.loads((w.home("q")/"cron/jobs.json").read_text())["jobs"]
        if not isinstance(jobs,list):raise ValueError()
        for job in jobs:
            if job.get("enabled") is not True or job.get("state") not in ("scheduled","running"):continue
            origin=job.get("origin") or {}
            own=origin.get("platform")=="telegram" and str(origin.get("chat_id"))==chat
            if origin and not own:continue
            delivery=job.get("deliver")
            if delivery not in ("local","telegram:"+chat) and not (own and delivery=="origin"):continue
            label=_label(w,job.get("name"))
            if job.get("state")=="running":running.append(label)
            if job.get("last_delivery_error") or job.get("last_delivery_unverified"):
                label+=" (delivery issue)"
            elif job.get("last_status") in ("failed","error"):label+=" (last run failed)"
            bucket=reminders if job["schedule"]["kind"]=="once" else routines
            when=_local_time(job.get("next_run_at"))
            bucket.append(label+(" · "+when if when else ""))
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        unavailable=True
    what=(query["count"] or query["show"] or query["active"] or "routines").lower()
    if query["name"] or what in ("watches","monitors"):
        items=watches
        what="watches"
        unavailable=False
    else:items=reminders if what=="reminders" else routines
    noun=("watch" if what=="watches" else what[:-1]) if len(items)==1 else what
    count=f"{len(items)} {noun}"
    if unavailable:count="I couldn’t check all schedules. I can see "+count
    if query["current"]:
        lines=[]
        if running:lines.append("I’m working on "+", ".join(running[:3])+".")
        # Show at least one entry from each queue before filling remaining space.
        queues=(tracked,attention,scheduled,other)
        shown=0
        for i in range(len(queues)):
            for group in queues:
                if i>=len(group) or shown>=len(queues):continue
                lines.append("Still open · "+group[i]+"." if group is other else group[i])
                shown+=1
        remaining=sum(map(len,queues))-shown+max(0,len(running)-3)
        if remaining:lines.append(f"Plus {remaining} more.")
        if not lines:lines.append("I don’t see anything running right now.")
        lines.append((count if unavailable else "You have "+count+" scheduled")+".")
        return "\n".join(lines)
    if query["count"] or not items:return count+"."
    return "\n".join([count,*("• "+name for name in items[:10])]+([f"Plus {len(items)-10} more."] if len(items)>10 else []))


AGENDA_TTL=90*60
_COMMON=set("""
    about after agenda before call catch check client daily deadline decision demo discussion draft
    bring confirm discuss email every final finish focus follow friday from have important interview
    kickoff latest meeting meetings monday month monthly need next notes open pending plan planning
    prepare presentation priority project proposal reminder report review saturday schedule scheduled
    send status sunday sync task team that this thursday time today tomorrow tuesday update updates
    urgent weekly wednesday week with work your
""".split())
_SUBJECTS=set("budget contract hiring launch pricing quotes renewal supplier terms vendor".split())


def topics(label):
    """Only use whole, distinctive words from safe titles as evidence of relevance."""
    if label=="Private item":return set()
    return {s for s in re.findall(r"[^\W_]{4,}",label.casefold()) if not s.isdecimal()}-_COMMON


def relevance(words,other):
    common=words & other
    if not common:return 0
    # A shared category alone shouldn't connect two differently named projects.
    if common<=_SUBJECTS and words-_SUBJECTS and other-_SUBJECTS:return 0
    return len(common)


def priorities(c,now):
    return dict(c.execute("""SELECT body,max(expires) FROM insights WHERE kind='priority'
            AND stamp<=? AND expires>? GROUP BY body ORDER BY max(stamp) DESC,body LIMIT 8""",(now,now)))


def priority_match(label,priorities):
    words=topics(label)
    matches=[(relevance(words,topics(p)),p) for p in priorities]
    score,best=max(matches,key=lambda pair:pair[0],default=(0,None))
    return best if score else None


def _instant(value):
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None:raise ValueError
    return dt


def _event_time(bound,day):
    if day:
        return datetime.combine(date.fromisoformat(bound["date"]),datetime.min.time(),ZONE)
    return _instant(bound["dateTime"])


def _calendar_versions(calendar):
    """Resolve repeated pages by provider id within one account, including cancellation tombstones."""
    latest={}
    for event in calendar:
        key=event.get("id") if isinstance(event,dict) else None
        if not isinstance(key,str) or not key:
            yield event
            continue
        cancelled=event.get("status") in ("cancelled","canceled")
        try:
            updated=_instant(event.get("updated")).timestamp()
        except (ValueError,TypeError,AttributeError,OverflowError):
            updated=float("inf") if cancelled else 0
        version=(updated,cancelled)
        if key not in latest or version>=latest[key][0]:
            latest[key]=version,event
    for _,event in latest.values():yield event


def latest_safe_start(deadline,duration_minutes,travel_minutes=0,*,duration_label="duration"):
    """Epoch seconds or None. Missing estimates never imply zero minutes."""
    unknown=[]
    if type(deadline) is not int or not 0<deadline<253402214400:unknown.append("deadline_time")
    for name,value in ((duration_label,duration_minutes),("travel",travel_minutes)):
        if type(value) is not int or not 0<=value<=525600:unknown.append(name)
    start=None if unknown else deadline-60*(duration_minutes+travel_minutes)
    return dict(latest_safe_start=start,unknown=unknown)


def agenda_events(w,now,calendars,until=None,*,timing=None):
    """Normalize copies across primary calendars before matching or finding overlaps."""
    events={}
    malformed=False
    for calendar in calendars:
        for event in _calendar_versions(calendar):
            try:
                if event.get("status") in ("cancelled","canceled","declined"):continue
                if any(a.get("self") and a.get("responseStatus")=="declined" for a in event.get("attendees") or []):
                    continue
                day="date" in event["start"]
                start=_event_time(event["start"],day)
                if timing is not None and not day and (not event.get("end") or event.get("endTimeUnspecified")):
                    malformed=True
                    if start<=now or (until and start>=until):continue
                    end=None
                else:end=_event_time(event["end"],day)
                if end is not None and end<=start:raise ValueError
                if (end is not None and end<=now) or (until and start>=until):continue
                title=_label(w,event.get("summary"))
                busy=not day and event.get("transparency")!="transparent" and event.get("eventType")!="workingLocation"
                a,b=int(start.timestamp()),int(end.timestamp()) if end else None
                key=(a,b,day,title.casefold())
                entry=(a,b,day,title,busy)
                if timing is not None and busy:
                    estimate=latest_safe_start(a,event.get("prep_minutes"),event.get("travel_minutes"),
                                               duration_label="preparation")
                    if b is None:estimate["unknown"].append("meeting_duration")
                    timing[entry]=estimate
                if key not in events or busy>events[key][-1]:
                    events[key]=entry
            except (KeyError,ValueError,TypeError,AttributeError,OverflowError):
                malformed=True
    return sorted(events.values(),key=lambda e:(e[0],e[1] or 0,e[3].casefold())),malformed


def agenda_tasks(w,now,items,*,timing=None):
    due={}
    closed=set()
    malformed=False
    for item in items:
        if not isinstance(item,dict):
            malformed=True
            continue
        title=_label(w,item.get("title"))
        identity=str(item.get("id") or title.casefold())
        if item.get("completed") or item.get("status") in ("completed","done","cancelled","canceled"):
            if item.get("id"):closed.add(identity)
            continue
        day=item.get("dueDate") or item.get("due")
        if not day:
            match=re.search(r"📅\s*(\d{4}-\d\d-\d\d)\b",str(item.get("raw") or ""))
            if not match:continue
            day=match[1]
        try:
            deadline=None
            if isinstance(day,str) and "T" in day:
                instant_due=_instant(day).astimezone(ZONE)
                day=instant_due.date().isoformat()
                deadline=int(instant_due.timestamp())
            if date.fromisoformat(day).isoformat()!=day:raise ValueError
        except (TypeError,ValueError,OverflowError):
            malformed=True
            continue
        due[day,identity]=(day,title,identity)
        if timing is not None:
            timing[day,identity]=dict(latest_safe_start(deadline,item.get("duration_minutes"),
                                      item.get("travel_minutes",0)),deadline=deadline)
    # Keep near deadlines ahead of remote dates and old backlog when the cache fills.
    today=now.astimezone(ZONE).date().toordinal()
    def order(entry):
        offset=date.fromisoformat(entry[0]).toordinal()-today
        return offset<0,abs(offset),entry[1].casefold(),entry[2]
    return sorted((r for r in due.values() if r[2] not in closed),key=order),malformed


def overlaps(events,left,right):
    """Yield pairs of busy events that overlap inside this half-open window."""
    busy=[e for e in events if e[4] and e[1]>left and e[0]<right]
    for i,event in enumerate(busy):
        for other in busy[i+1:]:
            if other[0]>=event[1]:break
            yield event,other


def save_agenda(w,now,status,calendars,items,*,until=None):
    """Keep a single owner-bound snapshot. No mail bodies, event links or participants."""
    events,malformed=agenda_events(w,now,calendars,until)
    due,bad_tasks=agenda_tasks(w,now,items)
    status=status.copy()
    if malformed:status["calendar"]="partial"
    if bad_tasks and status.get("tasks")=="ok":status["tasks"]="partial"
    calendar_checks=[v for k,v in status.items() if k.startswith("calendar")]
    data=dict(events=[e[:4] for e in events[:100]],busy=[e[4] for e in events[:100]],
              due=[row[:2] for row in due[:100]],
              calendar=bool(calendar_checks) and not malformed and len(events)<=100 and all(x=="ok" for x in calendar_checks),
              tasks=status.get("tasks")=="ok" and not bad_tasks and len(due)<=100,
              until=int(until.timestamp()) if until else 0)
    with w.db() as c:
        c.execute("""INSERT INTO agenda_cache VALUES(1,?,?,?) ON CONFLICT(slot) DO UPDATE SET
          owner=excluded.owner,stamp=excluded.stamp,summary=excluded.summary
          WHERE excluded.stamp>=agenda_cache.stamp""",
          (w.key(w.owner()),int(now.timestamp()),json.dumps(data,ensure_ascii=False)))
    return status


def _snapshot(cache,now):
    if not cache or not isinstance(cache["stamp"],int) or not 0<=now-cache["stamp"]<=AGENDA_TTL:return
    try:
        data=json.loads(cache["summary"])
        if not all(isinstance(data[k],bool) for k in ("calendar","tasks")):return
        if not isinstance(data.get("until",0),int):return
        if not isinstance(data["events"],list) or not isinstance(data["due"],list):return
        if "busy" in data and (not isinstance(data["busy"],list) or len(data["events"])!=len(data["busy"])
                               or not all(isinstance(v,bool) for v in data["busy"])):return
        for start,end,day,title in data["events"]:
            if not (isinstance(start,int) and isinstance(end,int) and start<end and
                    isinstance(day,bool) and isinstance(title,str)):return
            datetime.fromtimestamp(start,ZONE)
            datetime.fromtimestamp(end,ZONE)
        for day,title in data["due"]:
            if date.fromisoformat(day).isoformat()!=day or not isinstance(title,str):return
        return data
    except (KeyError,ValueError,TypeError,OverflowError,OSError):
        return


def _calendar_lines(data,left,right,focus,ongoing):
    # Snapshots from older installations lack availability. Don't infer a conflict from them.
    events=[(*event,busy) for event,busy in zip(data["events"],data.get("busy",[False]*len(data["events"])))]
    conflicts=set()
    for first,second in overlaps(events,left,right):
        conflicts.update((first,second))
    for event in events:
        a,b,day,title,_=event
        if b<=left or a>=right:continue
        when='All day' if day else ongoing if a<left else datetime.fromtimestamp(a,ZONE).strftime('%I:%M %p').lstrip('0')
        line=when+' · '+title
        if event in conflicts:line+=' · overlaps another event'
        if priority_match(title,focus):line+=' · priority'
        yield max(a,left),line


# Resolve a bounded calendar query only when the whole time range was checked.
_WINDOW=r"(?:today|tomorrow|day after tomorrow|this week|this weekend|(?:the )?next [2-7] days|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
_RANGE=re.compile(
    r"(?:(?:hey |yo )?(?:q )?(?:please )?)"
    r"(?P<topic>anything(?: (?:coming up|planned|scheduled|on|due))?|"
    r"(?:what(?:'s| is) (?:coming up|happening|on|planned|scheduled|due)|what (?:do i have|have i got)(?: on)?)(?: (?:on )?my (?:plate|agenda|schedule|calendar|list))?|"
    r"(?:show(?: me)? |give me |any |do i have (?:any )?)?(?:my )?(?:meetings|appointments|calendar|agenda|schedule|events|tasks|deadlines|reminders))"
    r" (?:on |for |in |over )?(?P<period>"+_WINDOW+r")(?: (?P<part>morning|afternoon|evening))?[?.! ]*")


def agenda_window(query,now):
    query=re.sub(r"^what does ("+_WINDOW+r") look like[?.! ]*$",r"my agenda for \1",query)
    query=re.sub(r"^("+_WINDOW+r")'?s (agenda|schedule|calendar|meetings|events|tasks)[?.! ]*$",r"\2 for \1",query)
    match=_RANGE.fullmatch(query)
    if not match:return
    topic,period,part=match.groups()
    start=datetime.fromtimestamp(now,ZONE).replace(hour=0,minute=0,second=0,microsecond=0)
    span=1
    if period.startswith(('next ','the next ')):span=int(re.search(r'[2-7]',period)[0])
    elif period.startswith('this '):
        span=7-start.weekday()
        if period=='this weekend':
            start+=timedelta(days=max(0,span-2))
            span=min(2,span)
    else:
        offset={'today':0,'tomorrow':1,'day after tomorrow':2}.get(period)
        if offset is None:
            days='monday tuesday wednesday thursday friday saturday sunday'.split()
            offset=(days.index(period)-start.weekday())%7
        start+=timedelta(days=offset)
    if part and span!=1:return
    low,high={'morning':(5,12),'afternoon':(12,17),'evening':(17,24)}.get(part,(0,24*span))
    end=start+timedelta(hours=high)
    start+=timedelta(hours=low)
    if now>=end.timestamp():return
    scope='all'
    if re.search(r'\b(?:calendar|meetings|appointments|events)\b',topic):scope='calendar'
    if re.search(r'\b(?:tasks|deadlines|due)\b',topic):scope='tasks'
    if 'reminders' in topic:scope='reminders'
    return start,end,scope,part


def range_reply(w,chat,query,now,related=None):
    window=agenda_window(query,now)
    if not window or chat!=w.owner():return
    start,end,scope,part=window
    left=max(now,int(start.timestamp()))
    right=int(end.timestamp())
    first=start.date()
    last=(end-timedelta(seconds=1)).date()
    lines=[]
    with w.db(readonly=True) as c:
        cache=c.execute("SELECT stamp,summary FROM agenda_cache WHERE slot=1 AND owner=?",(w.key(chat),)).fetchone()
        focus=priorities(c,now) if scope in ('all','calendar') else []
        if scope in ('all','reminders'):
            for due,title in c.execute("""SELECT due,title FROM work WHERE origin='q' AND chat=? AND kind='reminder'
                    AND status='waiting' AND due>=? AND due<? ORDER BY due LIMIT 32""",(chat,left,right)):
                lines.append((due,'Reminder · '+datetime.fromtimestamp(due,ZONE).strftime('%I:%M %p IST').lstrip('0')+' · '+_label(w,title)))
    if scope!='reminders':
        data=_snapshot(cache,now)
        if not data:return
        if scope in ('all','calendar'):
            if not data['calendar'] or data.get('until',0)<right:return
            lines.extend(_calendar_lines(data,left,right,focus,"Ongoing"))
        if scope in ('all','tasks'):
            if not data['tasks']:return
            if not part:
                for day,title in data['due']:
                    if first.isoformat()<=day<=last.isoformat():
                        lines.append((int(datetime.fromisoformat(day).replace(tzinfo=ZONE).timestamp()),'Due · '+title))
    label=first.strftime('%a %d %b')
    if first!=last:label+=' – '+last.strftime('%a %d %b')
    if part:label+=' '+part
    result=[]
    for stamp,entry in sorted(lines)[:8]:
        prefix=datetime.fromtimestamp(stamp,ZONE).strftime('%a %d · ') if first!=last else ''
        result.append(prefix+entry)
    if len(lines)>8:result.append(f'Plus {len(lines)-8} more.')
    if not result:
        what={'calendar':'calendar entries','tasks':'dated tasks','reminders':'reminders in Q','all':'scheduled items'}[scope]
        result.append('No '+what+' showing.')
    if related and not part and scope in ('all','tasks'):
        result.extend(related(first,last))
    stamp='' if scope=='reminders' else ' · checked '+datetime.fromtimestamp(cache['stamp'],ZONE).strftime('%I:%M %p IST').lstrip('0')
    return label+stamp+'\n'+'\n'.join(result)


def agenda_reply(w,chat,text,*,related=None):
    """Answer small owner reads from the current ledger plus the latest scheduled scan."""
    if not isinstance(text,str) or len(text)>120:return
    query=" ".join(text.lower().replace("’","'").replace(","," ").split())
    now=int(time.time())
    if not AGENDA.fullmatch(query):return range_reply(w,chat,query,now,related)
    if chat!=w.owner():return "This agenda is private."
    local=datetime.fromtimestamp(now,ZONE)
    today=local.date().isoformat()
    midnight=int((local+timedelta(days=1)).replace(hour=0,minute=0,second=0).timestamp())
    with w.db(readonly=True) as c:
        cache=c.execute("SELECT stamp,summary FROM agenda_cache WHERE slot=1 AND owner=?",
                        (w.key(chat),)).fetchone()
        open_tasks=overview(c,chat,active_at=now)
        focus=priorities(c,now)
        approvals=c.execute("""SELECT count(*) FROM approvals a
            WHERE a.origin='q' AND a.state='pending' AND a.expires>? AND
            (a.task IS NULL OR EXISTS(SELECT 1 FROM work w WHERE w.id=a.task AND w.chat=?
              AND w.revision=a.revision AND w.status IN ('waiting','running','blocked')
              AND (w.expires IS NULL OR w.expires>?)))""",(now,chat,now)).fetchone()[0]
        questions=c.execute("""SELECT count(*) FROM goal_questions g JOIN work w
            ON w.id=g.task AND w.revision=g.revision JOIN goal_items i ON i.task=w.id AND i.identity=g.identity
            WHERE w.chat=? AND w.origin='q' AND w.status IN ('running','waiting')
              AND g.answer IS NULL AND i.stage='question' AND w.expires>?""",(chat,now)).fetchone()[0]
    lines=[]
    if approvals:lines.append(f"{approvals} approval{'s' if approvals!=1 else ''} waiting for you.")
    if questions:lines.append(f"{questions} open question{'s' if questions!=1 else ''} for you.")
    data=_snapshot(cache,now)
    if data:
        if data.get("until") and data["until"]<midnight:data["calendar"]=False
        cutoff=min(midnight,data.get("until") or midnight)
        events=[line for _,line in _calendar_lines(data,now,cutoff,focus,"Now")] if cutoff>now else []
        lines.extend(events[:3])
        if len(events)>3:lines.append(f"Plus {len(events)-3} more calendar items.")
        due=[name for day,name in data["due"] if day==today]
        due.sort(key=lambda name:not priority_match(name,focus))
        past=[name for day,name in data["due"] if day<today]
        if due:lines.append("Due today · "+", ".join(due[:3])+(f" and {len(due)-3} more" if len(due)>3 else ""))
        if past:
            if not lines and not open_tasks and data["calendar"] and data["tasks"]:
                lines.append("No upcoming meetings or new deadlines showing for today.")
            lines.append(f"{len(past)} older task{'s' if len(past)!=1 else ''} still marked overdue.")
    for item in open_tasks[:3]:
        progress=item.get("progress")
        state=item.get("action") or item["status"]
        if progress:state+=f" · {progress['confirmed']} of {progress['target']} {progress['unit']}"
        lines.append(_label(w,item["title"])+" · "+state)
    if len(open_tasks)>3:lines.append(f"Plus {len(open_tasks)-3} more open in Q.")
    if not data:
        if not lines:lines.append("I have no open tasks or approvals in Q.")
        lines.append("I don’t have a recent calendar or task-list check.")
    else:
        if not lines:
            lines.append("Nothing due or upcoming in the records I checked." if data["calendar"] and data["tasks"]
                         else "I have no open tasks or approvals in Q.")
        missing=[name for name in ("calendar","tasks") if not data[name]]
        stamp=datetime.fromtimestamp(cache["stamp"],ZONE).strftime("%I:%M %p IST").lstrip("0")
        lines.append("Calendar and tasks checked at "+stamp+(". Incomplete check for "+" and ".join(missing)+"." if missing else "."))
    return "\n".join(lines)


def clock_reply(text):
    """Only unambiguous local clock reads. Leave other places and mixed requests alone."""
    if not isinstance(text,str):return
    query=" ".join(text.casefold().split()).rstrip("?.! ")
    query=re.sub("^"+_SALUTE,"",query)
    query=re.sub(r" (?:please|in india|in mumbai|in ist|ist)$","",query)
    query=re.sub(r"\s*['’‘ʼ`´]\s*s\b","s",query)
    if re.fullmatch(r"(?:what time is it|what(?:s| is) the time|tell me the time|current time|time now)(?: now)?",query):
        return datetime.fromtimestamp(time.time(),ZONE).strftime("It’s %I:%M %p IST.").replace("It’s 0","It’s ")
    days={"day before yesterday":-2,"yesterday":-1,"today":0,"tomorrow":1,"day after tomorrow":2}
    day=r"(?P<day>"+"|".join(days)+r")"
    topic=r"(?:day(?: of the week)?|date|day and date|date and day)"
    for pattern in (
        r"(?:what(?:s| is| will be| was)|tell me) (?:the )?"+day+r"s? "+topic,
        r"(?:what(?:s| is| will be| was)|tell me) (?:the )?"+topic+r" (?:for |on )?(?:the )?"+day,
        r"(?:what(?:s| is)|tell me) (?:the )?"+topic,
        r"(?:what|which) "+topic+r" (?:is|was|will) (?:it be |it |be )?(?:the )?"+day+r"(?: be)?",
        r"(?:the )?"+day+r"s? "+topic,
        r"what "+topic+r" is it",
    ):
        match=re.fullmatch(pattern,query)
        if match:
            relative=match.groupdict().get("day") or "today"
            local=datetime.fromtimestamp(time.time(),ZONE)+timedelta(days=days[relative])
            lead={"today":"It’s","yesterday":"Yesterday was","day before yesterday":"The day before yesterday was",
                  "tomorrow":"Tomorrow is","day after tomorrow":"The day after tomorrow is"}[relative]
            return lead+local.strftime(" %A, %d %B %Y in India.")


def dated_reminder(w,text,received,now):
    """Only explicit local clock times, leaving ambiguous or compound requests to Q."""
    clock=r"(today|tomorrow|(?:on )?\d{1,2} [a-z]{3,9} \d{4}) at (0?[1-9]|1[0-2])(?::([0-5]\d))?\s*([ap]m)(?: ist)?"
    prefix=_REMINDER_PREFIX
    when=re.fullmatch(prefix+clock+r" (?:to|about) (.{1,280})",text.strip(),re.I)
    if when:
        day,hour,minute,period,body=when.groups()
    else:
        when=re.fullmatch(prefix+r"(?:to|about) (.{1,280}?) "+clock+r"[.!]?",text.strip(),re.I)
        if not when:return
        body,day,hour,minute,period=when.groups()
    if not reminder_spec(w,"Remind me in 1 minute to "+body,received,now):return
    if re.search(r"(?i)\b(?:today|tomorrow|timezone|PST|EST|GMT|UTC|IST)\b|\d:\d",body):return
    base=received.astimezone(ZONE) if isinstance(received,datetime) and received.tzinfo else datetime.fromtimestamp(now,ZONE)
    if day.lower() in ("today","tomorrow"):
        base+=timedelta(days=int(day.lower()=="tomorrow"))
    else:
        try:
            base=datetime.strptime(day.lower().removeprefix("on "),"%d %B %Y").replace(tzinfo=ZONE)
        except ValueError:
            return
    hour=int(hour)%12+(12 if period.lower()=="pm" else 0)
    due=int(base.replace(hour=hour,minute=int(minute or 0),second=0,microsecond=0).timestamp())
    if due>now:return due,body


def reminder_spec(w,text,received,now):
    match=REMIND.fullmatch(text)
    if not match:return
    count,unit,body,first,n2,u2=match.groups()
    if first:
        if re.search(r"(?i)\b(?:today|tomorrow|at \d)",first):return
        count,unit,body=n2,u2,first
    if body is None:body="Reminder"
    if not body.strip() or re.search(r"(?i)\b(?:in|after) \d+ *(?:mins?|minutes?|hrs?|hours?|days?)\b",body):return
    if w.SECRET.search(body) or re.search(r"(?i)\b(every|daily|weekly|monthly|recurring|password|otp|pin)\b|https?://",body):return None
    n=int(count) if count.isdecimal() else SMALL_NUMBERS.index(count.lower()) if count.lower() in SMALL_NUMBERS else 0
    unit=unit.lower()
    if count.lower() in ('a','an') and not unit.endswith('s'):n=1
    if count.lower()=='a couple of' and unit.endswith('s'):n=2
    if count.lower()=='half an' and unit=='hour':n,unit=30,'minutes'
    if not n:return None
    delay=n*(60 if unit.startswith("m") else 86400 if unit.startswith("d") else 3600)
    if delay>31*86400:return None
    start=int(received.timestamp()) if isinstance(received,datetime) and received.tzinfo else now
    due=min(start,now)+delay
    if re.search(r"(?i)(?:[?;]|\b(?:and then|also|remind me|then|afterwards)\b|\band (?:send|tell|create|email|call|message|check|schedule|ask|book)\b)",body):return
    return due,body


def clauses(text):
    if not isinstance(text,str) or len(text)>500:return []
    parts=re.split(r"(?i)(?:[?.!]\s+|[,;]\s*|\s+(?:and(?: then)?|then|also)\s+|\n+)(?:also |and |then )?",text.strip())
    return [p.strip() for p in parts] if 2<=len(parts)<=4 and all(p.strip() for p in parts) else []


def insert_reminders(w,c,chat,mid,plans,*,focus=True):
    """Keep creation, receipt binding and duplicate protection in one transaction."""
    now=int(time.time())
    c.execute("CREATE TABLE IF NOT EXISTS quick_requests(chat TEXT,mid TEXT,stamp INTEGER,PRIMARY KEY(chat,mid))")
    if not c.execute("INSERT OR IGNORE INTO quick_requests VALUES(?,?,?)",(chat,str(mid),now)).rowcount:
        return False
    created=[]
    for index,(due,body) in enumerate(plans):
        source=f"reminder:{mid}:{index}"
        task=digest("reminder",chat,source)
        c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,due,status,chat,anchor,changed)
            VALUES(?,'q',?,'q','reminder',?,?,?,'waiting',?,?,?)""",
            (task,source,body,body,due,chat,mid,now))
        if hasattr(w,"journey"):
            w.journey.record(c,('turn',str(chat),str(mid)),('work',task,due),1,'reminder','opened','deliver','explicit',now=now)
        created.append(task)
    if focus:
        w.conversation.pointer(c,chat,mid,created[0] if len(created)==1 else None)
    return True


def reminder_receipt(w,chat,mid,plans):
    """Bind each request to readable records. Never reinterpret replay as permission to edit."""
    with w.db() as c:
        def receipt(r):
            return dict(id=r["id"],revision=r["revision"],status=r["status"],title=r["title"],
                        at=instant(r["due"]) if r["due"] else None)
        existing=c.execute("""SELECT * FROM work WHERE origin='q' AND chat=? AND kind='reminder'
                              AND anchor=? ORDER BY source""",(chat,str(mid))).fetchall()
        if existing:
            return dict(duplicate=True,created=0,records=[receipt(r) for r in existing],
                        reason="Use edit_reminder with the existing id and revision for a correction.")
        new,records=[],[]
        for due,body in plans:
            found=c.execute("""SELECT * FROM work WHERE origin='q' AND chat=? AND kind='reminder'
                AND status='waiting' AND due=? AND title=?""",(chat,due,body)).fetchone()
            if found:records.append(receipt(found))
            else:new.append((due,body))
        if not insert_reminders(w,c,chat,mid,new,focus=bool(new)):
            return dict(duplicate=True,created=0,records=records,reason="Check the earlier request before retrying.")
        for i,(due,body) in enumerate(new):
            saved=c.execute("""SELECT * FROM work WHERE source=? AND origin='q' AND chat=?
                AND kind='reminder' AND status='waiting' AND due=? AND title=?""",
                (f"reminder:{mid}:{i}",chat,due,body)).fetchone()
            if not saved:raise ValueError("Could not verify the reminder. No change saved.")
            records.append(receipt(saved))
        return dict(created=len(new),duplicate=not new,records=records,times=[instant(t) for t,_ in plans])


def save_reminders(w,chat,mid,plans):
    """Commit the whole set only after every clause has been resolved."""
    with w.db() as c:
        return insert_reminders(w,c,chat,mid,plans)


def direct(w,chat,mid,text,received=None):
    """No model call for unambiguous owner reads or one-off personal reminders."""
    if not isinstance(text,str) or not text.strip() or not str(mid).isdigit():return False
    text=text.strip().replace("’","'")
    now=int(time.time())
    match=REMIND.fullmatch(text)
    status=STATUS.fullmatch(text)
    cancel=re.fullmatch(r"(?i)(?:stop|cancel|remove) (?:my |the )?(?:last |latest )?reminder[.!]?",text)
    if not (match or status or cancel):return False
    if match:
        parsed=reminder_spec(w,text,received,now)
        if not parsed:return False
        due,body=parsed
    with w.db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS quick_requests(chat TEXT,mid TEXT,stamp INTEGER,PRIMARY KEY(chat,mid))")
        if not c.execute("INSERT OR IGNORE INTO quick_requests VALUES(?,?,?)",(chat,str(mid),now)).rowcount:return True
        if match:
            task=digest("reminder",chat,str(mid))
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,due,status,chat,anchor,changed)
                VALUES(?,'q',?,'q','reminder',?,?,?,'waiting',?,?,?)""",
                (task,"reminder:"+str(mid),body,body,due,chat,mid,now))
            when=datetime.fromtimestamp(due,ZONE).strftime("%d %b at %H:%M")
            answer=f"I’ll remind you on {when}."
        elif cancel:
            items=c.execute("""SELECT id,title FROM work WHERE origin='q' AND chat=? AND kind='reminder'
                          AND status='waiting' ORDER BY changed DESC,rowid DESC""",(chat,)).fetchall()
            if not items or (len(items)>1 and not re.search(r"(?i)last|latest",text)):
                c.execute("DELETE FROM quick_requests WHERE chat=? AND mid=?",(chat,mid))
                return False
            c.execute("UPDATE work SET status='cancelled',due=NULL,changed=? WHERE id=?",(now,items[0]["id"]))
            answer="I cancelled that reminder."
        else:
            lines=[]
            for r in overview(c,chat):
                if r["status"]=="completed":continue
                action=r.get("action")
                label=action if action in ("waiting for your approval","uncertain","sending","approval expired") else r["status"]
                progress=r.get("progress")
                if progress:label+=f" · {progress['confirmed']} of {progress['target']} {progress['unit']}"
                lines.append(f"{r['title'][:100]} · {label}")
            profile=c.execute("SELECT 1 FROM job_profiles WHERE active=1 AND json_extract(settings,'$.daily')=1").fetchone()
            if profile:lines.append("Daily job search is on.")
            for row in c.execute("""SELECT a.payload,a.state FROM approvals a WHERE a.task IS NULL AND a.origin='q'
                AND a.state IN ('pending','uncertain','sending','ready') AND a.expires>?""",(now,)):
                data=json.loads(row["payload"] or "{}")
                kind=data.get("action","action").replace("_"," ")
                lines.append(kind.capitalize()+" · "+("waiting for your approval" if row["state"]=="pending" else row["state"]))
            if not lines:
                # Other tools may own calendar commitments, reminders and scheduled jobs.
                c.execute("DELETE FROM quick_requests WHERE chat=? AND mid=?",(chat,mid))
                return False
            answer="\n".join(lines[:8])
            if len(lines)>8:answer+=f"\nPlus {len(lines)-8} other open items."
        w.operations.notice(w,c,"q",answer,now,task=task if match else None)
    return True


def reminders(w):
    now=int(time.time())
    with w.db() as c:
        for row in c.execute("""SELECT id,title,chat,due,revision FROM work WHERE kind='reminder'
            AND origin='q' AND status='waiting' AND due<=? AND chat=?""",(now,w.owner())).fetchall():
            c.execute("""INSERT OR IGNORE INTO deliveries(task,slot,channel,target,revision,body,updated)
                VALUES(?,?,'telegram',?,?,?,?)""",(row["id"],row["due"],row["chat"],row["revision"],row["title"],now))
            c.execute("UPDATE work SET status='running',due=NULL,changed=? WHERE id=?",(now,row["id"]))
    # Retry a missed projection on the existing events tick, even without a new message.
    if hasattr(w,'refresh_reminders'):
        w.refresh_reminders(w._connection(False))


def goal(c,row):
    """Represent any outcome and its next action, even without a numeric target."""
    task=row["id"]
    contract=c.execute("SELECT criteria,steps,format FROM contracts WHERE task=?",(task,)).fetchone()
    checks,steps,fmt=(json.loads(contract[0]),json.loads(contract[1]),contract[2]) if contract else ([],[],None)
    counted=c.execute("SELECT target,metric,unit FROM goals WHERE task=?",(task,)).fetchone()
    actions=[dict(a) for a in c.execute("""SELECT coalesce(k.kind,json_extract(a.payload,'$.action')) AS kind,
        a.state,a.receipt IS NOT NULL AS has_receipt,a.changed FROM approvals a
        LEFT JOIN action_kinds k ON a.id=k.approval WHERE a.task=? AND a.revision=? ORDER BY a.rowid""",
        (task,row["revision"]))]
    verified=sum(1 for a in actions if a["state"] in FINAL and a["has_receipt"])
    pending=next((a for a in reversed(actions) if a["state"] in OPEN),None)
    review=c.execute("SELECT ok,report FROM validations WHERE task=? AND rev=? ORDER BY slot DESC LIMIT 1",
                     (task,row["revision"])).fetchone()
    record=dict(objective=row["title"],id=task,revision=row["revision"],status=row["status"],
                completion_checks=checks,stop_when=row["stop"],deadline=instant(row["expires"]),
                next_check=instant(row["due"]),steps=steps,verified_actions=verified,
                file_type=fmt,review_passed=bool(review[0]) if review else None)
    if counted:
        counts=dict(c.execute("SELECT stage,count(*) FROM goal_items WHERE task=? GROUP BY stage",(task,)))
        record.update(target=counted[0],metric=counted[1],unit=counted[2],counts=counts,
                      remaining=max(0,counted[0]-counts.get("confirmed",0)))
    if row["status"] in ("completed","cancelled"):
        next_step=None
    elif pending:
        next_step={"pending":"owner approval","uncertain":"check receipt without repeating the action",
                   "sending":"verify dispatch","ready":"approved and queued","waiting":"check provider"}[pending["state"]]
    elif row["status"]=="blocked":
        next_step="resolve the recorded blocker"
    elif review and not review[0]:
        next_step="correct the failed checks"
    elif verified<len(steps):
        next_step=steps[verified]
    elif row["kind"]=="reminder":
        next_step="deliver reminder"
    elif row["kind"]=="action" and verified:
        next_step="check for the recipient’s acknowledgement"
    else:
        next_step="verify the outcome" if verified else "continue the next scheduled check"
    record["next_step"]=next_step
    return record
