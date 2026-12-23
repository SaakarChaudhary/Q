"""Owner-scoped work history. Message contents are not used as durable identifiers."""
from datetime import datetime,timedelta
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


def conflict(c,ids,own=None):
    for fp in sorted(ids):
        r=c.execute("""SELECT i.approval,i.stamp,a.state,a.expires FROM action_identity i
            LEFT JOIN approvals a ON a.id=i.approval WHERE i.fingerprint=?""",(fp,)).fetchone()
        if not r or r["approval"]==own:continue
        if r["state"] in ("held","cancelled","expired","interrupted"):
            continue
        if r["state"]=="pending" and r["expires"]<=time.time():continue
        return r["approval"],r["state"] or "recorded"
    return None


def seen(c,source):
    fp=target(source)
    return bool((fp and conflict(c,{fp})) or c.execute(
        "SELECT 1 FROM job_writes WHERE source=?",(source,)).fetchone())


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


def overview(c,chat):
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
              ORDER BY w.status IN ('running','waiting','blocked') DESC,w.changed DESC LIMIT 30""",(chat,)):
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


def replies(w):
    """Read explicit follow-ups even without a campaign. No mail body is saved."""
    from email.utils import parseaddr
    now=int(time.time())
    with w.db() as c:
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
                for m in data["messages"]:
                    if not m.get("messageId") or w.connected.sensitive_notice(m):continue
                    if set(m.get("labelIds",[])) & {"SENT","DRAFT","SPAM","TRASH"}:continue
                    address=parseaddr(m.get("sender",""))[1].casefold()
                    if "@" not in address:continue
                    try:stamp=w.timestamp(m["messageTimestamp"])
                    except (ValueError,TypeError,KeyError):continue
                    topic=subject_key(m.get("subject") or "")
                    options=[x for x in tracked if x["stamp"]<=stamp<=now and
                             (address==x["recipient"] or (x["kind"]=="application" and
                              address.rsplit("@",1)[1]==x["recipient"].rsplit("@",1)[1] and
                              address.rsplit("@",1)[1] not in {"gmail.com","outlook.com","yahoo.com","hotmail.com"}))]
                    direct=[x for x in options if subject_key(x["subject"])==topic or
                            (len(subject_key(x["subject"]))>=10 and topic.endswith("re: "+subject_key(x["subject"])))]
                    if len(direct)==1:options=direct
                    if len(options)!=1:continue
                    x=options[0]
                    kind=w.campaign.response_kind(m)
                    if kind=="unclassified":
                        if not direct:continue
                        kind="reply"
                    ref=digest(account,m["messageId"])
                    if kind=="acknowledgement":
                        if not direct or address!=x["recipient"] or x["confirmed"]:continue
                        # Require delivery to the chosen inbox; never count an unrelated acknowledgement.
                        if not re.search(r"(?i)received your application|application (?:has been |was )?received",
                                         w.campaign.preview_text(m)+" "+topic):continue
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
                        c.execute("""UPDATE work SET status='waiting',due=?,failures=0 WHERE id=? AND revision=? AND kind='watch'
                            AND status IN ('waiting','blocked') AND (expires IS NULL OR expires>?)""",
                            (now,x["task"],x["revision"],now))
                    events[ref]=dict(kind="reply",summary=f'{x["title"]} · {kind}. Verify the message and any deadline in the original inbox.')
                token=data.get("nextPageToken") or data.get("next_page_token")
                if not token:break
                args["page_token"]=token
            else:coverage="partial"
        except (ValueError,KeyError,IndexError,TypeError,RuntimeError,OSError):
            coverage="partial"
    return events,coverage


SMALL_NUMBERS="zero one two three four five six seven eight nine ten eleven twelve".split()
REMIND=re.compile(r"(?i)(?:please )?remind me in (\d{1,4}|[a-z]+|half an|a couple of) (mins?|minutes?|hrs?|hours?|days?) (?:to |about )(.{1,280})")
STATUS=re.compile(r"(?i)(?:what(?:'s| is) (?:still )?(?:running|pending)|what are you (?:working on|tracking)|(?:show |list )?(?:my |all )?(?:active |open |pending )?(?:tasks|goals)|task status)[?.! ]*")


AGENDA=re.compile(
    r"(?:(?:hey |yo )?(?:q )?(?:please )?)"
    r"(?:what(?:'?s| is) (?:still )?(?:on my (?:plate|agenda|schedule|list)|pending|left for me|due)|"
    r"what (?:do i have|have i got) (?:on my plate|on today|today|left today|pending)|"
    r"(?:show (?:me )?|give me )?(?:my |today'?s )?(?:agenda|to[- ]?do list|pending tasks)|"
    r"what (?:needs my attention|do i need to do)(?: today)?)"
    r"(?: (?:today|right now|now|for today|please))?[?.! ]*")


def _label(w,value):
    s=" ".join(str(value or "").split())
    if not s or w.SECRET.search(s) or re.search(r"(?i)https?://|@|\d{6,}|\b(?:otp|passcode|password|verification code)\b",s):
        return "Private item"
    return re.sub(r"[\[\]*_~<>|"+chr(96)+r"]","",s)[:90]


ACTIVITY=re.compile(
    r"(?:(?P<current>(?:what are you (?:working on|doing|tracking)|what(?:['’]?s| is) (?:still )?(?:open|running|in progress)|"
    r"(?:show(?: me)?|list) (?:my )?(?:active|open|ongoing) (?:goals|work))(?: right now| now)?)|"
    r"(?:(?:show(?: me)?|list) (?:my )?(?:active |scheduled )?(?P<show>routines|reminders)|"
    r"what (?P<active>routines|reminders) are active|"
    r"how many (?:active |scheduled )?(?P<count>routines|reminders) do i have))[?.! ]*",re.I)


def work_reply(w,chat,text):
    """Answer bounded owner questions from the two schedulers without invoking a model."""
    query=ACTIVITY.fullmatch((text or "").strip())
    if not query or not chat or chat!=w.owner():return
    routines=[]
    reminders=[]
    running=[]
    tracked=[]
    attention=[]
    other=[]
    now=int(time.time())
    with w.db(readonly=True) as c:
        # The coordinator assigns timed retries even when a goal is one-off.
        # Only a declared interval or a separate scheduler makes it recurring.
        for row in c.execute("""SELECT w.id,w.title,w.kind,w.status,w.cadence,g.automatic,
                    p.reason,EXISTS(SELECT 1 FROM approvals a WHERE a.task=w.id AND a.revision=w.revision
                        AND a.state='pending' AND a.expires>?) AS approval
                FROM work w LEFT JOIN goals g ON g.task=w.id
                LEFT JOIN site_pauses p ON p.rowid=(SELECT s.rowid FROM site_pauses s
                    WHERE s.task=w.id AND s.revision=w.revision AND s.resumed IS NULL LIMIT 1)
                WHERE w.origin='q' AND w.worker='q' AND w.chat=? AND w.kind IN ('watch','action','reminder')
                AND w.status IN ('running','waiting','blocked')
                AND (w.expires IS NULL OR w.expires>?) ORDER BY w.changed DESC,w.rowid DESC""",(now,chat,now)):
            label=_label(w,row["title"])
            if row["status"]!="blocked":
                if row["kind"]=="reminder":reminders.append(label)
                elif row["cadence"] and not row["automatic"]:routines.append(label)
            if not query["current"]:continue
            if row["status"]=="blocked":
                what={"login":"please sign in through Connect Q","challenge":"please finish verification in Connect Q"}.get(row["reason"],"needs review")
                attention.append(f"{label} — {what}.")
            elif row["automatic"] is not None:
                if len(tracked)<3:
                    progress=w.conversation.task_status(c,chat,row["id"])
                    tracked.append(f"{label} — {progress}")
                else:tracked.append(label)
            elif row["approval"]:
                attention.append(f"{label} is waiting for your approval.")
            elif row["status"]=="running":running.append(label)
            elif row["kind"]!="reminder" and not row["cadence"]:other.append(label)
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
            bucket.append(label)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        unavailable=True
    what=(query["count"] or query["show"] or query["active"] or "routines").lower()
    items=reminders if what=="reminders" else routines
    noun=what[:-1] if len(items)==1 else what
    count=f"{len(items)} {noun}"
    if unavailable:count="I couldn’t check all schedules. I can see "+count
    if query["current"]:
        lines=[]
        if running:lines.append("I’m working on "+", ".join(running[:3])+".")
        # Show at least one entry from each queue before filling remaining space.
        queues=(tracked,attention,other)
        shown=0
        for i in range(3):
            for group in queues:
                if i>=len(group) or shown>=3:continue
                lines.append("Still open — "+group[i]+"." if group is other else group[i])
                shown+=1
        remaining=sum(map(len,queues))-shown+max(0,len(running)-3)
        if remaining:lines.append(f"Plus {remaining} more.")
        if not lines:lines.append("I don’t see anything running right now.")
        lines.append((count if unavailable else "You have "+count+" scheduled")+".")
        return "\n".join(lines)
    if query["count"] or not items:return count+"."
    return "\n".join([count,*("• "+name for name in items[:10])]+([f"Plus {len(items)-10} more."] if len(items)>10 else []))


def save_agenda(w,now,status,calendars,items,*,until=None):
    """Keep a single owner-bound snapshot. No mail bodies, event links or participants."""
    events=set()
    malformed=False
    due=[]
    for calendar in calendars:
        for event in calendar:
            if event.get("status")=="cancelled":continue
            try:
                def when(bound):
                    if bound.get("dateTime"):
                        dt=datetime.fromisoformat(bound["dateTime"].replace("Z","+00:00"))
                        if dt.tzinfo is None:raise ValueError
                        return dt
                    return datetime.fromisoformat(bound["date"]).replace(tzinfo=ZONE)
                start,end=when(event["start"]),when(event["end"])
                if end<=now or end<=start:continue
                events.add((int(start.timestamp()),int(end.timestamp()),"date" in event["start"],
                            _label(w,event.get("summary"))))
            except (KeyError,ValueError,TypeError,AttributeError):
                malformed=True
                continue
    for item in items:
        if item.get("completed"):continue
        date=item.get("dueDate") or item.get("due")
        if not date:
            match=re.search(r"📅\s*(\d{4}-\d\d-\d\d)",item.get("raw",""))
            date=match[1] if match else ""
        if isinstance(date,str) and re.fullmatch(r"\d{4}-\d\d-\d\d",date):
            due.append((date,_label(w,item.get("title"))))
    calendar_checks=[v for k,v in status.items() if k.startswith("calendar")]
    data=dict(events=sorted(events)[:100],due=sorted(due,reverse=True)[:100],
              calendar=bool(calendar_checks) and not malformed and len(events)<=100 and all(x=="ok" for x in calendar_checks),
              tasks=status.get("tasks")=="ok" and len(due)<=100,
              until=int(until.timestamp()) if until else 0)
    with w.db() as c:
        c.execute("""INSERT INTO agenda_cache VALUES(1,?,?,?) ON CONFLICT(slot) DO UPDATE SET
          owner=excluded.owner,stamp=excluded.stamp,summary=excluded.summary
          WHERE excluded.stamp>=agenda_cache.stamp""",
          (w.key(w.owner()),int(now.timestamp()),json.dumps(data,ensure_ascii=False)))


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
        if scope in ('all','reminders'):
            for due,title in c.execute("""SELECT due,title FROM work WHERE origin='q' AND chat=? AND kind='reminder'
                    AND status='waiting' AND due>=? AND due<? ORDER BY due LIMIT 32""",(chat,left,right)):
                lines.append((due,'Reminder · '+_label(w,title)))
    if scope!='reminders':
        if not cache or not 0<=now-cache['stamp']<=5400:return
        data=json.loads(cache['summary'])
        if scope in ('all','calendar'):
            if not data['calendar'] or data.get('until',0)<right:return
            for a,b,day,title in data['events']:
                if b<=left or a>=right:continue
                when='All day' if day else 'Ongoing' if a<left else datetime.fromtimestamp(a,ZONE).strftime('%I:%M %p').lstrip('0')
                lines.append((max(a,left),when+' · '+title))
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
    today=datetime.fromtimestamp(now,ZONE).date().isoformat()
    with w.db(readonly=True) as c:
        cache=c.execute("SELECT stamp,summary FROM agenda_cache WHERE slot=1 AND owner=?",
                        (w.key(chat),)).fetchone()
        open_tasks=[x for x in overview(c,chat) if x["status"]!="completed"]
        approvals=c.execute("""SELECT count(*) FROM approvals
            WHERE origin='q' AND state='pending' AND expires>?""",(now,)).fetchone()[0]
        questions=c.execute("""SELECT count(*) FROM goal_questions g JOIN work w
            ON w.id=g.task AND w.revision=g.revision JOIN goal_items i ON i.task=w.id AND i.identity=g.identity
            WHERE w.chat=? AND w.origin='q' AND w.status IN ('running','waiting')
              AND g.answer IS NULL AND i.stage='question' AND w.expires>?""",(chat,now)).fetchone()[0]
    lines=[]
    if approvals:lines.append(f"{approvals} approval{'s' if approvals!=1 else ''} waiting for you.")
    if questions:lines.append(f"{questions} open question{'s' if questions!=1 else ''} for you.")
    recent=cache and 0<=now-cache["stamp"]<=5400
    if recent:
        data=json.loads(cache["summary"])
        events=[]
        for start,end,all_day,title in data["events"]:
            dt=datetime.fromtimestamp(start,ZONE)
            if end<=now or dt.date().isoformat()>today:continue
            when="All day" if all_day else "Now" if start<=now else dt.strftime("%I:%M %p").lstrip("0")
            events.append(when+" · "+title)
        lines.extend(events[:3])
        if len(events)>3:lines.append(f"Plus {len(events)-3} more calendar items.")
        due=[name for day,name in data["due"] if day==today]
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
    if not recent:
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
    query=" ".join(text.casefold().replace("’","'").split()).rstrip("?.! ")
    if re.fullmatch(r"(?:what time is it|what(?:'s| is) the time|tell me the time|current time|time now)(?: (?:now|in india|in mumbai|in ist|ist))?",query):
        return datetime.fromtimestamp(time.time(),ZONE).strftime("It’s %I:%M %p IST.").replace("It’s 0","It’s ")
    if re.fullmatch(r"what(?:'s| is) (?:the date(?: today)?|today's date)|what (?:day|date) is (?:it|today)",query):
        return datetime.fromtimestamp(time.time(),ZONE).strftime("It’s %A, %d %B %Y in India.")


def reminder_spec(w,text,received,now):
    match=REMIND.fullmatch(text)
    if not match:return
    count,unit,body=match.groups()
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


def save_reminders(w,chat,mid,plans):
    """Commit the whole set only after every clause has been resolved."""
    now=int(time.time())
    with w.db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS quick_requests(chat TEXT,mid TEXT,stamp INTEGER,PRIMARY KEY(chat,mid))")
        if not c.execute("INSERT OR IGNORE INTO quick_requests VALUES(?,?,?)",(chat,str(mid),now)).rowcount:return False
        for index,(due,body) in enumerate(plans):
            source="reminder:"+str(mid)+":"+str(index)
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,due,status,chat,anchor,changed)
                VALUES(?,'q',?,'q','reminder',?,?,?,'waiting',?,?,?)""",
                (digest("reminder",chat,source),source,body,body,due,chat,mid,now))
    return True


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
                lines.append(f"{r['title'][:100]} — {label}")
            profile=c.execute("SELECT 1 FROM job_profiles WHERE active=1 AND json_extract(settings,'$.daily')=1").fetchone()
            if profile:lines.append("Daily job search is on.")
            for row in c.execute("""SELECT a.payload,a.state FROM approvals a WHERE a.task IS NULL AND a.origin='q'
                AND a.state IN ('pending','uncertain','sending','ready') AND a.expires>?""",(now,)):
                data=json.loads(row["payload"] or "{}")
                kind=data.get("action","action").replace("_"," ")
                lines.append(kind.capitalize()+" — "+("waiting for your approval" if row["state"]=="pending" else row["state"]))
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
