"""Counted commitments. Only the ledger can decide completion or authorize capacity."""
from datetime import datetime, timedelta
import hashlib
import json
import re
import time
import unicodedata
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MAX_REVIEW_ATTEMPTS=5
DETECT = re.compile(
    r"\b(apply(?:\s+to)?|submit|find|source|identify|research|shortlist|collect|verify|reach out to|email|contact)"
    r"\s+(?:at least\s+|another\s+|exactly\s+)?([1-9]\d{0,3})\s+"
    r"(?:(?:distinct|eligible|unique|different|qualified|suitable|relevant|verified|new|more|job|remote|local)\s+){0,6}"
    r"(employers?|jobs?|places?|openings?|applications?|roles?|positions?|companies|businesses|buyers?|leads?|prospects?|suppliers?|vendors?|contacts?|opportunities|listings?)\b",re.I)
def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS goals(
      task TEXT PRIMARY KEY, target INTEGER NOT NULL, metric TEXT NOT NULL,
      unit TEXT NOT NULL, started INTEGER, automatic INTEGER, passes INTEGER DEFAULT 0,
      stagnant INTEGER DEFAULT 0, sources TEXT DEFAULT '[]', obstacle TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS goal_items(
      task TEXT NOT NULL, identity TEXT NOT NULL, label TEXT NOT NULL, source TEXT,
      stage TEXT NOT NULL, receipt TEXT, detail TEXT, updated INTEGER,
      PRIMARY KEY(task,identity), UNIQUE(task,receipt));
    CREATE INDEX IF NOT EXISTS items_by_state ON goal_items(task,stage);
    CREATE INDEX IF NOT EXISTS items_by_receipt ON goal_items(receipt) WHERE receipt IS NOT NULL;
    CREATE TABLE IF NOT EXISTS goal_attempts(
      task TEXT, identity TEXT, approval TEXT UNIQUE, state TEXT, stamp INTEGER,
      PRIMARY KEY(task,identity));
    CREATE TABLE IF NOT EXISTS vacancy_claims(
      approval TEXT PRIMARY KEY, role TEXT NOT NULL, requisition TEXT);
    CREATE INDEX IF NOT EXISTS vacancy_role ON vacancy_claims(role);
    CREATE UNIQUE INDEX IF NOT EXISTS vacancy_ref ON vacancy_claims(requisition);
    CREATE TABLE IF NOT EXISTS mobile_goals(session TEXT PRIMARY KEY,task TEXT UNIQUE);
    """)


def parse(args,now,due):
    target=args.get("target")
    match=DETECT.search(args["instructions"]) or DETECT.search(args.get("title",""))
    if target is None and not match:
        return None
    if target is None:
        target=int(match[2])
    if type(target) is not int or not 1<=target<=1000:
        raise ValueError("Choose a goal between 1 and 1000")
    verb=match[1].lower() if match else ""
    application=verb.startswith(("apply","submit")) or bool(re.search(
        r"\b(?:confirmed applications?|confirmed submissions?|apply to|apply for)\b",args["instructions"],re.I))
    metric="applications" if application else args.get("metric") or (
        "sent" if verb in ("email","contact","reach out to") else "research")
    if metric not in ("applications","research","sent"):
        raise ValueError("Specify applications, sent or research")
    unit=args.get("unit") or ("employers" if application else match[3].lower() if match else "items")
    if not re.fullmatch(r"[\w -]{1,50}",unit):
        raise ValueError("Invalid count unit")
    return target,metric,unit,now,int(not args.get("minutes"))


def deadline(goal,now,due):
    start=max(now,due)
    if re.search(r"\b(today|tonight|end of day|eod)\b",goal,re.I):
        return int((datetime.fromtimestamp(start,IST)+timedelta(days=1)).replace(
            hour=0,minute=0,second=0,microsecond=0).timestamp())
    return start+86400


def get(c,task):
    return c.execute("SELECT * FROM goals WHERE task=?",(task,)).fetchone()


def identity(name):
    s=unicodedata.normalize("NFKC",name).casefold()
    words=re.findall(r"[^\W_]+",s)
    while len(words)>1 and words[-1] in {"limited","ltd","private","pvt","inc","llc","plc","corp","corporation","gmbh"}:
        words.pop()
    return "".join(words)


def ledger(c,task):
    return [dict(x) for x in c.execute("""SELECT identity,label,stage,source,receipt,detail
        FROM goal_items WHERE task=? ORDER BY stage='confirmed' DESC,identity""",(task,))]


def context(c,task):
    g=get(c,task)
    if not g:
        return None
    items=ledger(c,task)
    count=sum(x["stage"]=="confirmed" for x in items)
    queue=dict(c.execute("SELECT stage,count(*) FROM shortlist WHERE task=? GROUP BY stage",(task,)))
    return dict(queue=queue,started=g["started"],target=g["target"],unit=g["unit"],metric=g["metric"],confirmed=count,
        remaining=max(0,g["target"]-count),items=items,passes=g["passes"],
        prior_sources=json.loads(g["sources"]),passes_without_confirmation=g["stagnant"],
        obstacle=g["obstacle"])


def prompt():
    return """This is one pass of a persistent counted goal. Read details.quantity and its existing items.
Never count a draft, pending item or employer twice. Try another permitted source immediately if short.
Decide what to try from prior outcomes, obstacles and remaining time. Pursue outstanding items independently of blocked ones. Preserve eligibility.
If passes_without_confirmation is rising, identify the missing evidence. Vary the query or use another
permitted source for that fact. For submitted or uncertain items only check receipts, never resubmit.
Return additional JSON keys items, sources (list of searched sources), and obstacle (short reason if stuck).
items is an array of objects with label (canonical employer or unique item), source (direct https URL),
detail (specific supporting fact or next action), and optionally account and message_id of a genuine
incoming application receipt. For employer goals use the same company name across roles and boards.
For research, include only eligible items supported by a distinct source. All actions are read-only.
Never invent a receipt. The system calculates counts, stops, updates the report and schedules the next pass.
"""


def text(s,limit):
    return " ".join(s.split())[:limit] if isinstance(s,str) else ""


def candidates(w,result):
    return list(candidate_rows(w,result,150))


def candidate_rows(w,result,limit=None):
    rows=result.get("items")
    if not isinstance(rows,list):
        return
    for index,x in enumerate(rows):
        if limit is not None and index>=limit:break
        if not isinstance(x,dict):
            continue
        label=text(x.get("label"),120)
        source=text(x.get("source"),360)
        detail=text(x.get("detail"),300)
        if not identity(label) or w.SECRET.search(" ".join((label,source,detail))):
            continue
        try:
            u=urlsplit(source)
            if u.scheme!="https" or not u.hostname or u.username or any(ch.isspace() for ch in source):
                source=""
        except ValueError:
            source=""
        yield dict(label=label,source=source,detail=detail,account=text(x.get("account"),180),
                   message_id=text(x.get("message_id"),150),needs=text(x.get("needs"),60))


def insert(c,task,item,stage,receipt,now):
    key=identity(item["label"])
    if not key or stage=="confirmed" and not receipt:
        return False
    if receipt and c.execute("SELECT 1 FROM goal_items WHERE task=? AND receipt=?",(task,receipt)).fetchone():
        return False
    prior=c.execute("SELECT stage FROM goal_items WHERE task=? AND identity=?",(task,key)).fetchone()
    if prior and (prior["stage"]=="confirmed" or stage!="confirmed" and prior["stage"]!="candidate"):
        return False
    c.execute("""INSERT INTO goal_items VALUES (?,?,?,?,?,?,?,?)
        ON CONFLICT(task,identity) DO UPDATE SET
        source=coalesce(nullif(excluded.source,''),goal_items.source),
        detail=coalesce(nullif(excluded.detail,''),goal_items.detail),
        updated=excluded.updated, receipt=excluded.receipt,
        stage=CASE WHEN excluded.stage='candidate' AND goal_items.stage!='candidate'
                   THEN goal_items.stage ELSE excluded.stage END""",
        (task,key,item["label"],item.get("source",""),stage,receipt,item.get("detail",""),now))
    return True


def receipt_domain(row):
    # Career subdomains often send receipts from the parent address. Use only
    # the actual employer mailbox saved for that specific approved dispatch.
    site=(urlsplit(row["source"]).hostname or "").lower().removeprefix("www.")
    destination=(row["recipient"] or "").rpartition("@")[2].lower()
    if "." in destination and (site==destination or site.endswith("."+destination)):
        return destination
    return site


def tracks_dispatch(c,task):
    """A submission goal must not acquire credit from an unrelated monitored receipt."""
    return c.execute("""SELECT 1 FROM job_runs WHERE task=?
        UNION ALL SELECT 1 FROM goal_attempts WHERE task=?
        UNION ALL SELECT 1 FROM autonomy a,json_each(a.actions) x
            WHERE a.task=? AND x.value IN ('email','web_form')
        LIMIT 1""",(task,task,task)).fetchone() is not None


def matches_role(body,title):
    """A title must fill the role phrase. 'Analyst' is not 'Senior Analyst' or 'Analyst II'."""
    if not title:return False
    phrase=r"\s+".join(map(re.escape,title.split()))
    return bool(phrase and re.search(
        r"(?:^|[:|–—-]\s*|\b(?:for|to|role of|position of|as)\s+(?:the\s+|an?\s+)?)"
        r"[\"'“‘]?"+phrase+r"[\"'”’]?(?=\s*(?:$|[.,;:!?|()]|\b(?:role|position|at|with|job|opening)\b))",
        body,re.I|re.M))


def proof(w,job,result):
    """Re-read the actual provider record. Never accept a model's receipt list as proof."""
    g=job["details"]["quantity"]
    if g["metric"]!="applications":
        return []
    with w.db() as c:
        scoped=tracks_dispatch(c,job["id"])
        attempts={r["identity"]:r for r in c.execute("""SELECT i.identity,i.label,i.source,t.stamp,
            json_extract(a.payload,'$.title') role,json_extract(a.payload,'$.action') action,
            json_extract(a.payload,'$.account') account,json_extract(a.payload,'$.to') recipient FROM goal_attempts t
            JOIN approvals a ON a.id=t.approval JOIN goal_items i ON i.task=t.task AND i.identity=t.identity
            JOIN work current ON current.id=t.task AND current.revision=a.revision
            WHERE t.task=? AND a.task=t.task AND t.state=i.stage AND i.stage IN ('submitted','uncertain')
            AND current.status IN ('running','waiting')""",(job["id"],))}
    records=[]
    boxes={}
    receipts={}
    timeout=time.monotonic()+200
    for item in candidate_rows(w,result):
        if time.monotonic()>timeout:break
        if not item["message_id"] or not item["account"]:
            continue
        try:
            account=item["account"]
            attempted=attempts.get(identity(item["label"]))
            if scoped and (not attempted or attempted["source"]!=item["source"] or attempted["account"]!=account):
                continue
            if attempted:item=dict(item,label=attempted["label"])
            mid=item["message_id"]
            key=(account,mid)
            # Budget distinct messages, not employer matches. Cache failures only
            # for this pass and recheck each employer against the original evidence.
            if key not in receipts:
                if len(receipts)>=150:continue
                receipts[key]=None
                if account not in boxes:
                    boxes[account]=w.connected.mailbox(account)
                receipts[key]=w.campaign.read_receipt(w,*boxes[account],account,mid)
            receipt=receipts[key]
            if not receipt:continue
            address,_,when,body=receipt
            sender=address.rpartition("@")[2]
            domain=receipt_domain(attempted) if attempted else (urlsplit(item["source"]).hostname or "").lower().removeprefix("www.")
            if ((attempted and when<attempted["stamp"]) or not g["started"]<=when<=job["expires"]
                or not domain or "." not in domain or not (sender==domain or sender.endswith("."+domain))
                or not re.search(r"(?<!\w)"+re.escape(item["label"])+r"(?!\w)",body,re.I)):
                continue
            if attempted and attempted["action"] in ("job_portal","web_form") and not matches_role(body,attempted["role"]):
                continue
            records.append((item,"gmail:"+mid))
        except (IndexError,KeyError,TypeError,AttributeError,ValueError,OSError,RuntimeError):
            continue
    return records


def release_reviews(c,row,now):
    """A reviewer may exit before recording its results. Keep its siblings' checkpoints."""
    # Match the backoff in shortlist.review. Unassigned items have already been
    # released by shortlist.run and must not consume an attempt.
    lost=c.execute("""UPDATE shortlist SET stage='waiting',claim=NULL,
        due=?+min(3600,120*(1<<min(attempts,5))),attempts=attempts+1
        WHERE task=? AND stage='running' AND claim=?""",(now,row["id"],row["claim"])).rowcount
    # An inaccessible listing is neither a rejection nor evidence of eligibility.
    exhausted=c.execute("""UPDATE shortlist SET stage='unavailable' WHERE task=? AND stage='waiting'
                           AND attempts>=?""",(row["id"],MAX_REVIEW_ATTEMPTS)).rowcount
    return lost,exhausted


def progress(c,w,row,result,proofs,now,decision=None):
    decision=decision or {}
    task=row["id"]
    g=get(c,task)
    interrupted,exhausted=release_reviews(c,row,now)
    before=context(c,task)
    expired=now>=row["expires"]
    count=before["confirmed"]
    if not expired:
        scoped=tracks_dispatch(c,task) if proofs else False
        for item,receipt in proofs:
            if scoped and c.execute("SELECT 1 FROM goal_items WHERE task!=? AND receipt=?",(task,receipt)).fetchone():
                continue
            if count>=g["target"]:
                break
            if insert(c,task,item,"confirmed",receipt,now):
                c.execute("UPDATE job_cases SET stage='confirmed',receipt=? WHERE task=? AND employer=?",
                          (receipt,task,identity(item["label"])))
                # Independent mail proof closes only the corresponding uncertain
                # portal attempt. A late receipt poll must not replace its evidence.
                if receipt.startswith("gmail:"):
                    resolved=c.execute("""UPDATE approvals SET state='verified',receipt=?,changed=?
                        WHERE task=? AND revision=? AND state='uncertain'
                        AND json_extract(payload,'$.action') IN ('job_portal','web_form')
                        AND id IN (SELECT approval FROM goal_attempts WHERE task=? AND identity=? AND state='uncertain')
                        RETURNING id""",(receipt,now,task,row["revision"],task,identity(item["label"]))).fetchone()
                    c.execute("""UPDATE goal_attempts SET state='confirmed'
                        WHERE task=? AND identity=? AND state IN ('submitted','uncertain')""",
                        (task,identity(item["label"])))
                    if resolved:
                        c.execute("UPDATE site_checks SET due=NULL WHERE approval=?",(resolved[0],))
                count+=1
        for item in w.shortlist.harvest(c,w,row,result,candidates(w,result)):
            if count>=g["target"]:
                break
            if w.batches.hold(c,w,row,item,now):
                continue
            previous=c.execute("SELECT stage,source FROM goal_items WHERE task=? AND identity=?",
                               (task,identity(item["label"]))).fetchone()
            if previous and (previous["stage"]!="candidate" or previous["source"]!=item["source"]):
                continue
            if g["metric"]=="research" and item["source"] and item["detail"]:
                url=item["source"].split("#")[0].rstrip("/")
                if insert(c,task,item,"confirmed","source:"+url,now):
                    count+=1
            elif g["metric"]!="research" and (before["queue"] or len(before["items"])<max(100,g["target"]*4)):
                insert(c,task,item,"candidate",None,now)
    sources=list(before["prior_sources"])
    for val in result.get("sources",[]) if isinstance(result.get("sources"),list) else []:
        s=text(val,180)
        if s and not w.SECRET.search(s) and s not in sources:
            sources.append(s)
    stalled=g["stagnant"]+1 if before["confirmed"]==count else 0
    issue=text(result.get("obstacle"),240)
    if interrupted and not issue:
        issue="Some listing checks were interrupted. I kept the completed reviews."
    if result.get("state")=="blocked" and not expired:
        issue=issue or "Source check incomplete"
    if w.SECRET.search(issue):
        issue="Source check incomplete"
    c.execute("UPDATE goals SET passes=passes+1,stagnant=?,sources=?,obstacle=? WHERE task=?",
              (stalled,json.dumps(sources[-25:]),issue,task))
    items=ledger(c,task)
    pending=sum(x["stage"] in ("uncertain","submitted","sending") for x in items)
    found=sum(x["stage"]=="candidate" for x in items)
    held=sum(x["stage"]=="question" for x in items)
    skipped=sum(x["stage"]=="skipped" for x in items)
    if not issue and found and g["metric"] in ("applications","sent") and not c.execute("SELECT 1 FROM job_runs WHERE task=?",(task,)).fetchone():
        issue="Review candidates before sending. Each email requires approval." if g["metric"]=="sent" else "Applications need approval or a portal step. I only count confirmed receipts."
    remaining=g["target"]-count
    done=remaining==0
    status="completed" if done else "blocked" if expired else "waiting"
    due=None
    if status=="waiting":
        due=w.planner.wake(row,decision,now,stalled,not g["automatic"])
        if g["automatic"]:
            due=w.batches.wake(c,row,now,remaining-pending,due,stalled)
            if remaining>pending:
                # A fixed, owner-selected list cannot be replenished. Wait for
                # its next retry instead of repeatedly running an empty pass.
                replace=(interrupted or exhausted or result.get("_review_pass")) and not c.execute(
                    "SELECT 1 FROM displayed_lists WHERE task=?",(task,)).fetchone()
                due=w.shortlist.next_due(c,task,now,due,replace)
                if replace and exhausted:
                    due=min(due,now+1)
    else:
        c.execute("UPDATE approvals SET state='cancelled' WHERE task=? AND state IN ('pending','ready')",(task,))
    label={"applications":"confirmed","sent":"verified in Sent","research":"source-backed"}[g["metric"]]
    headline=f"{count} of {g['target']} {g['unit']} {label}"
    headline+=f" · {remaining} short at the deadline" if expired and not done else " · complete" if done else f" · {remaining} remaining"
    lines=[row["title"],headline]
    review=sum(x["stage"] in ("review","connection") for x in items)
    if review:
        lines.append(f"{review} need a separate review" if due else f"{review} left for separate review")
    queue=w.shortlist.counts(c,task)
    if queue:
        lines.append(f"{queue.get('waiting',0)} awaiting review · {queue.get('rejected',0)} ruled out")
        if queue.get("unavailable"):
            lines.append(f"{queue['unavailable']} unavailable after repeated checks")
    if pending or found:
        lines.append(f"{pending} awaiting confirmation · {found} candidates")
    if held or skipped:
        lines.append(f"{held} awaiting your input · {skipped} skipped" if due else
                     f"{held} unresolved · {skipped} skipped · no reply needed")
    if due:
        if issue:
            lines.append(issue)
        lines.append("Next check "+datetime.fromtimestamp(due,IST).strftime("%d %b, %H:%M IST"))
    summary="\n".join(lines)
    evidence=f"{count} distinct {label} entries · {len(sources)} sources logged"
    report=["# "+row["title"],"",*lines[1:],"","## Items"]
    for i in items:
        report.append("\n- "+" · ".join(v for v in (i["label"],i["stage"],i["receipt"],i["detail"],i["source"]) if v))
    report.extend(["","## Sources",*sources])
    draft="\n".join(report)
    digest=hashlib.sha256(draft.encode()).hexdigest()
    signal=w.key(count,pending,found,held,skipped,status)
    c.execute("""UPDATE work SET status=?,claim=NULL,lease=NULL,due=?,summary=?,evidence=?,prior=?,
                  failures=0,changed=? WHERE id=?""",(status,due,summary,evidence,signal,now,task))
    c.execute("INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?,?)",(task,row["revision"],digest,draft,now))
    c.execute("UPDATE plans SET artifact=?,decision=? WHERE task=?",(digest,headline,task))
    slot=row["due"]
    c.execute("INSERT OR REPLACE INTO results VALUES(?,?,?,?,?,?)",(task,slot,row["revision"],summary,evidence,now))
    c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(task,row["revision"],status,str(slot),now))
    notify=not due or row["mode"]=="each" or (row["prior"]!=signal and decision.get("notify",True))
    if not due:
        # Rebuild unsent shared prompts for surviving tasks. Accepted prompts
        # stay bound to their original receipt and numbered lines.
        c.execute("""DELETE FROM deliveries WHERE task=? AND revision=? AND status='queued'
            AND channel='telegram' AND slot IN (SELECT slot FROM goal_questions WHERE task=? AND revision=?)""",
            (task,row["revision"],task,row["revision"]))
        c.execute("DELETE FROM goal_questions WHERE task=?",(task,))
        c.execute("DELETE FROM question_recompute WHERE task=?",(task,))
        w.batches.reconcile(c,now)
        c.execute("DELETE FROM goal_site_holds WHERE task=?",(task,))
        c.execute("DELETE FROM goal_login_wait WHERE task=?",(task,))
    if due and queue:
        # One coordinator reports meaningful milestones. Worker completions never deliver separately.
        threshold=max(1,(g["target"]+3)//4)
        notify=(count//threshold>before["confirmed"]//threshold or
                (review>0 and not c.execute("SELECT 1 FROM journal WHERE task=? AND event='needs_review'",(task,)).fetchone()) or
                (found>0 and not queue.get("waiting") and not c.execute("SELECT 1 FROM journal WHERE task=? AND event='list_ready'",(task,)).fetchone()))
    if due and (w.batches.ask(c,row,now) or decision.get("step")=="approval"):
        notify=False
    w.planner.record(c,row,decision,now,due,notify,count>before["confirmed"])
    if notify:
        if review:
            c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(task,row["revision"],"needs_review","review",now))
        if queue and found and not queue.get("waiting"):
            c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(task,row["revision"],"list_ready","list",now))
        if not due or (found and not before["items"]):
            c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(task,row["revision"],"draft",str(slot),now))
        if not due:
            c.execute("UPDATE deliveries SET status='cancelled' WHERE task=? AND status='queued'",(task,))
        # The full breakdown stays in the report. Telegram gets the outcome and any decision.
        action={"research":"checked","applications":"confirmed","sent":"verified"}[g["metric"]]
        message=f"I’ve {action} {count} of {g['target']} {g['unit']}."
        if expired and not done:
            message+=f" We were {remaining} short at the deadline."
        if pending:
            message+=f" I’m still waiting for confirmation on {pending}."
        if due and issue:
            message+=" "+issue
        elif review:
            message+=f" I’ve set {review} aside for review."
        elif due and held:
            message+=f" {held} still need an answer." if held!=1 else " One still needs an answer."
        if due and not count and found and not issue:
            message+=f" I found {found} possible matches."
        c.execute("""INSERT OR IGNORE INTO deliveries(task,slot,channel,target,revision,body,updated)
                     VALUES(?,?,'telegram',?,?,?,?)""",(task,slot,row["chat"],row["revision"],message,now))


def sync_mobile(w):
    """Idempotent import. Mobile observes this ledger, it never runs a second worker."""
    sessions=w.coord.pg("""SELECT coalesce(json_agg(s),'[]') FROM (
        SELECT session_id::text sid,status,checkpoint->'goalRequest' request
        FROM jarvis_work_sessions WHERE checkpoint ? 'goalRequest'
        AND (status NOT IN ('failed','blocked','completed','cancelled') OR
          (status='cancelled' AND EXISTS (SELECT 1 FROM jarvis_goal_progress g
             WHERE g.session=jarvis_work_sessions.session_id::text AND g.state IN ('waiting','running'))))
        ) s""")
    if not sessions:return
    updates=[]
    owner=w.owner()
    for session in sessions:
        sid=session["sid"]
        with w.db(readonly=True) as c:
            match=c.execute("SELECT task FROM mobile_goals WHERE session=?",(sid,)).fetchone()
        if not match:
            if session["status"]=="cancelled":
                continue
            req=session["request"]
            try:
                if w.timestamp(req["expires"])<=time.time():
                    continue
                args={k:req[k] for k in ("target","metric","unit","expires","minutes")}
                args.update(title="Goal · "+req["unit"],instructions=req["objective"],source_id="mobile:"+sid)
                item=w.create("q",args,owner,"mobile:"+sid)
            except (KeyError,TypeError,ValueError):
                continue
            with w.db() as c:
                c.execute("INSERT OR IGNORE INTO mobile_goals VALUES(?,?)",(sid,item["id"]))
            task=item["id"]
        else:
            task=match["task"]
        # Mobile only needs counts, not the full ledger, documents and history.
        with w.db(readonly=True) as c:
            state=c.execute("""SELECT w.status,w.summary,w.revision,g.target,
                (SELECT count(*) FROM goal_items WHERE task=w.id AND stage='confirmed') AS confirmed
                FROM work w JOIN goals g ON g.task=w.id
                WHERE w.id=? AND w.chat=? AND w.origin='q'""",(task,owner)).fetchone()
        if not state:continue
        target,confirmed=state["target"],state["confirmed"]
        if session["status"]=="cancelled" and state["status"] in ("waiting","running"):
            state=w.manage("q",owner,"mobile",dict(action="stop",id=task,revision=state["revision"]))
        updates.append(dict(session=sid,task=task,target=target,confirmed=confirmed,
                            state=state["status"],summary=state["summary"]))
    if updates:
        encoded=json.dumps(updates).encode().hex()
        w.coord.pg("""INSERT INTO jarvis_goal_progress SELECT * FROM jsonb_populate_recordset(
            NULL::jarvis_goal_progress,convert_from(decode('"""+encoded+"""','hex'),'UTF8')::jsonb)
            ON CONFLICT(session) DO UPDATE SET (target,confirmed,state,summary)=
            (excluded.target,excluded.confirmed,excluded.state,excluded.summary);""")



def committed(c,task):
    return c.execute("""SELECT count(*) FROM goal_items WHERE task=?
                        AND stage IN ('sending','submitted','uncertain','confirmed')""",(task,)).fetchone()[0]


def vacancy_keys(employer,title,reference=None):
    """Board URLs and tracking parameters are not employer requisition IDs."""
    def key(kind,value):
        normalized=" ".join(unicodedata.normalize("NFKC",value).casefold().split())
        return hashlib.sha256(json.dumps([kind,employer,normalized]).encode()).hexdigest()
    return key("role",title),key("ref",reference) if reference else None


def vacancy_taken(c,role,reference):
    # Two distinct employer requisitions may share a title. Without both
    # identifiers the title collision needs review, even on a different board.
    return c.execute("""SELECT 1 FROM vacancy_claims WHERE requisition=?
        OR (role=? AND (requisition IS NULL OR ? IS NULL)) LIMIT 1""",
        (reference,role,reference)).fetchone() is not None


def reserve(c,row,now):
    """Claim one remaining slot in the same transaction as the approved send."""
    g=get(c,row["task"])
    if not g:
        return True
    payload=json.loads(row["payload"])
    task=g["task"]
    employer=identity(payload.get("employer",""))
    upload=payload["action"]=="web_form" and payload.get("cv_pdf") and g["metric"]=="applications"
    if (not upload and payload["action"]!="email" and not (payload["action"]=="job_portal" and payload.get("campaign")==row["id"])) or g["metric"]=="research":
        return False
    item=c.execute("SELECT * FROM goal_items WHERE task=? AND identity=?",(task,employer)).fetchone()
    active=c.execute("""SELECT 1 FROM work WHERE id=? AND status IN ('waiting','running')
                     AND revision=? AND expires>?""",(task,row["revision"],now)).fetchone()
    used=committed(c,task)
    if not active or used>=g["target"] or not item or item["stage"]!="candidate":
        return False
    vacancy=None
    if g["metric"]=="applications":
        title=payload.get("title")
        if not title and payload["action"]=="email":
            match=re.fullmatch(r"Application [—–-] (.+)",payload.get("subject",""),re.I)
            if match:title=match[1]
        if title:
            vacancy=vacancy_keys(employer,title,payload.get("requisition") if payload.get("campaign") else None)
            if vacancy_taken(c,*vacancy):return False
    if upload and (payload.get("source")!=item["source"] or not row["mid"] or not c.execute(
            "INSERT OR IGNORE INTO job_writes VALUES(?,?,?,?,?,?)",
            (row["id"],task,employer,item["source"],now,"web_form")).rowcount):
        return False
    if not c.execute("INSERT OR IGNORE INTO goal_attempts VALUES(?,?,?,'sending',?)",
                     (task,employer,row["id"],now)).rowcount:
        return False
    if vacancy:
        c.execute("INSERT INTO vacancy_claims VALUES(?,?,?)",(row["id"],*vacancy))
    c.execute("UPDATE goal_items SET stage='sending',updated=? WHERE task=? AND identity=?",(now,task,employer))
    return True


def settle(c,w,row,state,ref,now):
    attempt=c.execute("SELECT * FROM goal_attempts WHERE approval=?",(row["id"],)).fetchone()
    if not attempt or attempt["state"]=="confirmed":
        return
    task=attempt["task"]
    g=get(c,task)
    step="uncertain"
    action=json.loads(row["payload"])["action"]
    portal=action in ("job_portal","web_form")
    if state=="held" and (portal or (action=="email" and not ref and attempt["state"]=="sending")):
        step="review"
    if state=="verified" and ref:
        step="submitted" if g["metric"]=="applications" and not portal else "confirmed"
    receipt=("site:" if portal else "sent:")+ref if step=="confirmed" else None
    if receipt and c.execute("""SELECT 1 FROM goal_items WHERE receipt=? AND (task=? OR ?)""",
                             (receipt,task,g["metric"]=="applications")).fetchone():
        step,receipt,ref="uncertain",None,None
    c.execute("UPDATE goal_attempts SET state=? WHERE approval=?",(step,row["id"]))
    c.execute("UPDATE job_cases SET stage=?,receipt=? WHERE id=? AND stage IN ('sending','uncertain')",(step,ref,row["id"]))
    if step=="review":
        question="Review the employer portal." if portal else "Email not sent. Review before sending."
        c.execute("UPDATE job_cases SET question=? WHERE id=?",(question,row["id"]))
        c.execute("DELETE FROM vacancy_claims WHERE approval=?",(row["id"],))
        c.execute("DELETE FROM job_writes WHERE id=?",(row["id"],))
    c.execute("UPDATE goal_items SET stage=?,receipt=?,updated=? WHERE task=? AND identity=? AND stage IN ('sending','uncertain')",
              (step,receipt,now,task,attempt["identity"]))
    current=c.execute("SELECT * FROM work WHERE id=?",(task,)).fetchone()
    if current["status"] in ("waiting","running") and context(c,task)["remaining"]==0:
        progress(c,w,current,{},[],now)


def find_confirmations(w,job,report=None):
    """Check new threads as well as replies, restricted to approved submissions."""
    with w.db() as c:
        rows=c.execute("""SELECT i.label,i.source,json_extract(a.payload,'$.account') account,json_extract(a.payload,'$.to') recipient,t.stamp
          FROM goal_attempts t JOIN goal_items i ON i.task=t.task AND i.identity=t.identity
          JOIN approvals a ON a.id=t.approval
          WHERE t.task=? AND i.stage IN ('submitted','uncertain') AND a.payload IS NOT NULL""",
          (job["id"],)).fetchall()
    from email.utils import parseaddr
    matches=[]
    seen=set()
    deadline=time.monotonic()+60
    for account in {r["account"] for r in rows}:
        assigned=[r for r in rows if r["account"]==account]
        since=min(r["stamp"] for r in assigned)
        args=dict(user_id="me",query=f'after:{since-1} -in:sent {{"application received" "thank you for applying" "received your application" "thanks for applying"}}',
                  max_results=50,include_payload=False,verbose=False)
        tokens=set()
        try:
            mail,acct=w.connected.mailbox(account)
            while True:
                if time.monotonic()>=deadline:
                    raise TimeoutError()
                response=mail.multi("GOOGLESUPER_FETCH_EMAILS",[(acct,dict(args))])["results"][0]["response"]
                if not response.get("successful"):raise ValueError("Incomplete mail scan")
                data=response["data"]
                for message in data["messages"]:
                    mid=message.get("messageId")
                    if not mid or (account,mid) in seen or w.connected.sensitive_notice(message):
                        continue
                    seen.add((account,mid))
                    sender=parseaddr(message.get("sender",""))[1].rpartition("@")[2].lower()
                    for row in assigned:
                        domain=receipt_domain(row)
                        if domain and (sender==domain or sender.endswith("."+domain)):
                            matches.append(dict(label=row["label"],source=row["source"],account=account,
                                                message_id=mid))
                token=data.get("nextPageToken") or data.get("next_page_token")
                if not token:break
                if token in tokens:raise ValueError("Repeated mail cursor")
                tokens.add(token)
                args["page_token"]=token
        except (IndexError,KeyError,TypeError,AttributeError,ValueError,OSError,RuntimeError):
            if report is not None:
                report["obstacle"]="I could only check part of the receipt list. I’ll retry."
    return matches
