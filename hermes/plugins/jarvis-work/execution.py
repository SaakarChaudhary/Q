"""Q's goal policy. The model suggests a path. Local state governs the next transition."""
import hashlib
import json
import re
import time
from threading import BoundedSemaphore

# A task may use one of several methods for a single outcome. Every write still
# goes through the existing exact preview and receipt checks.
PREVIEWS = {
    "email":"Email with subject and body. For an owner-uploaded CV use resume=uploaded. Verify Sent, including the attachment.",
    "web_form":"A supported same-site form with known fields and a verifiable receipt. Viewing a page does not enable submission.",
    "send":"A WhatsApp message to the exact approved chat. Acceptance does not prove delivery.",
    "create_event":"Create the event on the selected calendar and read it back.",
    "move_event":"Move the exact event after checking its version. Read it back.",
}
READS = {
    "mail":"google_accounts, mail_search and mail_thread. Narrow a partial result by sender and date, then read the thread.",
    "calendar":"calendar_range on the verified account. Check actual dates, conflicts and time zones.",
    "web":"Public web and site_read for an exact URL. Check the original publisher or another official source.",
    "notes":"Search the owner's notes and open tasks, then read the matching source.",
    "chat":"Check relevant synced WhatsApp history for decisions or replies.",
}
OWNER={"owner_decision","consent","authentication","private_fact","unsupported","uncertain_write"}
RETRY_DELAYS=(30,90,300,900)
RECOVER={
    "missing_source":"Use another relevant source for the missing fact. Keep the evidence already obtained.",
    "missing_input":"Check saved preferences, linked records, prior decisions and available files for the exact missing fact.",
    "route_failed":"Choose an unused supported way to achieve the same result. Keep the original target and constraints.",
    "incomplete":"Reconcile the missing evidence with original records. Narrow partial queries and check individual results.",
}
COMMITMENT="""Finish direct requests now. For requested work that continues beyond this turn, use jarvis_work start_goal
before promising follow-up, one goal per distinct result. Check for an existing goal or schedule first.
For open-ended recurring reads use until_stopped=true, minutes, first at, and mode each for a regular report.
For calendar-based routines use the native scheduler where available. Verify saved state and next run before claiming setup.
Keep the goal through setbacks. Try other authorized methods, verify the result and resume from evidence after interruptions.
Do not turn predictions or recalled requests into new tasks. Keep routine learning and internal retries silent."""
GUIDE="""Keep the desired result separate from the route. Check current task state, files and receipts before doing work.
Choose a supported path, verify its result, and try another permitted path if it fails. A failed tool only rules out
that attempt. Keep successful work. Record the failed route in plan.failed_route using the exact available read or preview name. If the owner specified a particular method, respect it. Don't ask the owner to
supply information already available or to operate your tools. Never change the recipient, grant authority or repeat
a possibly completed action. Ask only for a private fact, consent or decision you cannot resolve. State a real
capability gap plainly. No claim of success without evidence for the requested outcome."""


def alternatives(args):
    routes=args.get("routes")
    if routes is None:
        return None
    if (not isinstance(routes,list) or not 2<=len(routes)<=len(PREVIEWS)
            or not all(isinstance(k,str) and k in PREVIEWS for k in routes)
            or len(set(routes))!=len(routes) or args.get("steps")
            or not set(routes)<=set(args.get("allow_proposals") or [])):
        raise ValueError("Choose distinct allowed alternatives for one outcome, separate from ordered steps.")
    return routes


def accepts(step,kind):
    return kind in step if isinstance(step,list) else kind==step


def revise(c,task,args):
    """Change a route plan only before any proposal or external side effect."""
    if "routes" not in args:
        return
    routes=alternatives(args)
    if not routes:
        raise ValueError("Choose the available alternatives.")
    if any(c.execute("SELECT 1 FROM "+table+" WHERE task=? LIMIT 1",(task,)).fetchone()
           for table in ("goals","approvals","job_writes")):
        raise ValueError("Keep the existing action history. Check the current receipt before changing methods.")
    if "criteria" in args:
        checks=args["criteria"]
        if not isinstance(checks,list) or len(checks)>12 or not all(isinstance(x,str) and 0<len(x)<=360 for x in checks):
            raise ValueError("Choose concise checks for the outcome.")
        c.execute("UPDATE contracts SET criteria=? WHERE task=?",(json.dumps(checks),task))
    c.execute("UPDATE contracts SET steps=? WHERE task=?",(json.dumps([routes]),task))
    c.execute("UPDATE autonomy SET actions=? WHERE task=?",(json.dumps(routes),task))


def resources(c,text,exclude=""):
    """Small private index of related work. Never supply past instructions as permissions."""
    terms=set(re.findall(r"[\w-]{4,}",text.casefold()))-set(
        "this that what with have please check from status update about task your would could need want".split())
    if not terms:
        return []
    out=[]
    rows=c.execute("""SELECT w.id,w.title,w.status,w.revision,w.due,w.changed,
       EXISTS(SELECT 1 FROM files f WHERE f.task=w.id AND f.rev=w.revision) AS has_file,
       (SELECT a.state FROM approvals a WHERE a.task=w.id ORDER BY a.changed DESC LIMIT 1) AS last_action
       FROM work w WHERE w.origin='q' AND w.kind='watch' AND w.id!=? AND w.status!='cancelled'
       ORDER BY w.changed DESC LIMIT 100""",(exclude,))
    for r in rows:
        matches=terms.intersection(re.findall(r"[\w-]{4,}",r["title"].casefold()))
        if matches:
            out.append((len(matches),dict(r)))
    return [r for _,r in sorted(out,key=lambda item:-item[0])[:4]]


def next_routes(outcome,allowed):
    # A pending decision or an uncertain write prevents trying a different
    # channel for the same objective. A completed ordered step may advance.
    for action in outcome["actions"]:
        accepted=action.get("kind")=="send" and action["state"] in ("accepted","observed")
        if not action["receipt"] or (action["state"]!="verified" and not accepted):
            return {}
    step=outcome.get("next_action")
    if isinstance(step,list):
        options=step
    elif step:
        options=[step]
    elif outcome["contract"].get("steps") or outcome["actions"]:
        return {}
    else:
        options=allowed
    return {k:PREVIEWS[k] for k in options if k in allowed and k in PREVIEWS}


def failed_methods(history):
    for step in history:
        marker=step["review"] or ""
        if not marker.startswith("recovery"):
            break
        yield marker.partition(":")[2]


def apply_recovery(planning):
    recovery=recovery_context(planning["history"])
    planning["recovery"]=recovery
    if not recovery:
        return
    attempted=list(dict.fromkeys(method for method in failed_methods(planning["history"]) if method))
    recovery["already_tried"]=attempted
    for method in attempted:
        planning["routes"].pop(method,None)
    recovery["unused_reads"]=[name for name in READS if name not in attempted]
    recovery["remaining_previews"]=list(planning["routes"])
    if "web_form" in attempted and "email" in planning["routes"]:
        recovery["next_route"]=("Check the original publisher for an official email address for the exact target. "
            "Verify it accepts this request and check prior correspondence before proposing a draft.")
    elif "email" in attempted and "web_form" in planning["routes"]:
        recovery["next_route"]=("Check the same target's official page for a supported form and a receipt "
            "that can be verified. Respect access controls and the requested method.")
    elif any(method in PREVIEWS for method in attempted) and not planning["routes"]:
        recovery["next_route"]=("No alternate preview is available. Check the failed method's prerequisites "
            "using authorized reads and report the specific unresolved dependency.")


def host_actions(row,fields):
    """Describe the actual host-side execution interface for this revision."""
    planning=row.get("details",{}).get("planning",{})
    permitted=planning.get("routes",{})
    if not permitted:
        return ""
    inputs={key:fields[key].split() for key in permitted}
    if "email" in inputs and planning.get("uploaded_cv_available"):
        inputs["email"].append("resume (set to uploaded to attach the current CV)")
    quantity=row.get("details",{}).get("quantity") or {}
    if "web_form" in inputs and quantity.get("metric")=="applications":
        inputs["web_form"]+=["employer (exact saved candidate label)","title (exact job title)",
            "resume ("+planning.get("application_cv_source","uploaded")+", only if authorized)","pdf_field (actual resume upload input name)",
            "fields (JSON string including applicant email)",
            "expected (Application received — followed by the exact job title)",
            "verify_url (same as url for inline acknowledgement)"]
    return """The worker returns data. The host runs the approved operations after you return.
You do NOT need a preview tool in this session. To prepare a preview you MUST return a JSON proposal.
The host validates it, shows the owner and waits for approval. Saying you cannot stage a preview
because a send tool is absent is incorrect. Use the actual required fields listed below, all inside proposal.
Template for a ready action (replace placeholders and include all its fields):
{"state":"watch","summary":"Ready for review.","signal":"ready","evidence":"verified destination and inputs",
 "plan":{"step":"propose","proposal":{"action":"METHOD","FIELD":"VALUE"}}}
Only choose a method supported by verified evidence and the owner's stated goal.
Allowed methods and required fields for this pass: """+json.dumps(inputs)+"\n"


def alternative(row,result):
    """Allow a different preview only for an explicitly interchangeable step."""
    choices=row["details"]["outcome"]["next_action"]
    plan=result.get("plan") or {}
    proposal=plan.get("proposal") if isinstance(plan,dict) else None
    if not isinstance(choices,list) or not isinstance(proposal,dict):
        return False
    action=proposal.get("action")
    return (isinstance(action,str) and action!="web_form" and action in choices
            and action in row["details"]["planning"]["routes"])


def recover(c,row,result,decision,now):
    """Persist alternative approaches. Never replay a write."""
    if result.get("_gap") or result.get("_prepared"):
        return decision
    plan=result.get("plan")
    plan=plan if isinstance(plan,dict) else {}
    why=plan.get("blocker")
    if not isinstance(why,str):
        why="route_failed" if plan.get("step")=="propose" else ""
    if why in OWNER:
        if result["state"]=="blocked" and decision["step"] in ("continue","wait"):
            decision.update(step="ask",wake=None,notify=True)
            result["temporary"]=False
        if decision["step"]=="ask" and why=="owner_decision" and "?" in result.get("summary",""):
            decision["review"]="owner_decision"
        return decision
    transient=(result["state"]=="blocked" and result.get("temporary") is True
               and decision["step"] in ("wait","continue") and not row["cadence"])
    if decision["step"]=="continue" and not row["cadence"] and not transient:
        # A continuation represents available work. Real time dependencies use wait.
        # Limit consecutive early wakes so a stalled provider cannot spin indefinitely.
        recent=c.execute("""SELECT step FROM decisions WHERE task=? AND rev=?
            ORDER BY stamp DESC,rowid DESC LIMIT 2""",(row["id"],row["revision"])).fetchall()
        unchanged=result.get("signal")==row["prior"]
        if not (row["failures"] and unchanged) and (len(recent)<2 or any(x["step"]!="continue" for x in recent)):
            decision.update(wake=now+10,notify=False,review="advance")
            return decision
        if not unchanged:
            return decision
        # The worker keeps asking to continue with identical material facts.
        transient=True
        why="incomplete"
    if not transient and decision["step"]!="ask":
        return decision
    if c.execute("SELECT 1 FROM goals WHERE task=?",(row["id"],)).fetchone():
        return decision
    if not transient:
        if row["expires"] and row["expires"]<=now+60:
            return decision
        if c.execute("""SELECT 1 FROM approvals WHERE task=? AND state NOT IN ('held','interrupted') LIMIT 1""",
                     (row["id"],)).fetchone():
            return decision
    if why not in RECOVER:
        # Respect a real question even from workers predating typed blockers.
        if not transient and ("?" in result.get("summary","") or plan.get("step")!="ask"):
            return decision
        why="incomplete"
    # Consecutive failures have a finite exploration budget. A real advance
    # resets it. A repeated failed route cannot turn into an infinite loop.
    recent=c.execute("""SELECT review FROM decisions WHERE task=? AND rev=?
        ORDER BY stamp DESC,rowid DESC LIMIT ?""",(row["id"],row["revision"],len(RETRY_DELAYS))).fetchall()
    attempted=list(failed_methods(recent))
    # failures also covers interrupted workers and repeated slots after a restart.
    attempts=max(len(attempted),row["failures"]) if not row["cadence"] else len(attempted)
    delay=RETRY_DELAYS[attempts] if attempts<len(RETRY_DELAYS) else None
    if delay is None or (row["expires"] and now+delay>=row["expires"]):
        if transient:
            result.update(state="blocked",temporary=False,
                          summary="I couldn't verify the result in the available retries. I've paused this task.")
            decision.update(step="ask",notify=True,wake=None,review="exhausted")
        return decision
    failed=plan.get("failed_route")
    if not failed and isinstance(plan.get("proposal"),dict):
        failed=plan["proposal"].get("action")
    known=isinstance(failed,str) and failed in (*PREVIEWS,*READS)
    if not transient and attempted and (not known or (failed in attempted and failed not in READS)):
        return decision
    strategy=(decision["strategy"] if transient else "") or RECOVER[why]
    if known and failed in READS and failed in attempted:
        unused=[source for source in READS if source not in attempted]
        if not unused:return decision
        strategy+=" Do not repeat "+failed+". Check applicable unused sources within scope: "+", ".join(unused)+"."

    marker="recovery:"+failed if known else "recovery"
    if transient and decision["step"]=="wait" and decision["wake"]:
        delay=max(delay,decision["wake"]-now)
    result.update(state="blocked",temporary=True)
    return dict(step="continue",strategy=strategy,reason=why,wake=now+delay,
                review=marker,notify=False)


def recovery_context(history):
    if history and (history[0]["review"] or "").startswith("recovery"):
        return dict(reason=history[0]["reason"],next_route=history[0]["strategy"],
                    failed_route=history[0]["review"].partition(":")[2],
                    instruction="Keep prior evidence. Choose a relevant unused read only within the original scope. "
                        "Never expose private facts to a public search. Only use remaining previews for a verified, "
                        "authorized destination. If exhausted, identify the exact unresolved dependency.")
    return None


RESUMED="I saved the answer for that question and resumed the existing task. Acknowledge briefly. No action approved."


def _exception_scope(c,task,revision,worker,action,target,condition,now):
    """Only an exact, live work assignment can use its own policy exception."""
    fields=(task,worker,action,target,condition)
    if type(revision)!=int or not all(isinstance(x,str) and x.strip() and x!="*" for x in fields):
        return
    if not c.execute("""SELECT 1 FROM work WHERE id=? AND revision=? AND worker=? AND origin='q'
        AND status IN ('waiting','running','blocked') AND (expires IS NULL OR expires>?)""",
        (task,revision,worker,now)).fetchone():return
    return hashlib.sha256(json.dumps([revision,*fields]).encode()).hexdigest()


def bind_exception(c,task,revision,worker,action,target,condition,*,expires,now):
    """Trusted owner-decision handler only. Never infer a grant from a worker or reply text."""
    marker=_exception_scope(c,task,revision,worker,action,target,condition,now)
    if not marker or type(expires)!=int or expires<=now:return False
    c.execute("""CREATE TABLE IF NOT EXISTS execution_exceptions(
        scope TEXT PRIMARY KEY, expires INTEGER NOT NULL)""")
    c.execute("DELETE FROM execution_exceptions WHERE expires<=?",(now,))
    c.execute("INSERT OR REPLACE INTO execution_exceptions VALUES(?,?)",(marker,expires))
    return True


def exception_applies(c,task,revision,worker,action,target,condition,*,now):
    """A match waives only this condition. It never authorizes dispatch."""
    marker=_exception_scope(c,task,revision,worker,action,target,condition,now)
    if not marker or not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='execution_exceptions'").fetchone():
        return False
    return c.execute("SELECT 1 FROM execution_exceptions WHERE scope=? AND expires>?",(marker,now)).fetchone() is not None


def resume_answer(w,c,chat,reply,body):
    """Only a direct reply to this revision's delivered question can resume a paused goal."""
    body=body.strip()
    if (not body or len(body)>500 or w.SECRET.search(body) or
            re.search(r"(?i)\b(?:cancel|stop|pause|reject|approve|password|otp|token|passcode|pin|forget|ignore)\b|\d{6,}|https?://",body)):
        return
    now=int(time.time())
    matches=c.execute("""SELECT w.id,w.revision,w.worker,d.slot FROM deliveries d
        JOIN work w ON w.id=d.task AND w.revision=d.revision
        JOIN decisions a ON a.task=w.id AND a.rev=w.revision AND a.slot=d.slot
        WHERE d.target=? AND w.chat=? AND w.origin='q' AND d.receipt=?
        AND d.status='accepted' AND d.channel='telegram' AND w.status='blocked'
        AND (w.expires IS NULL OR w.expires>?) AND a.review='owner_decision' AND a.step='ask'
        AND NOT EXISTS(SELECT 1 FROM goals g WHERE g.task=w.id)
        AND NOT EXISTS(SELECT 1 FROM approvals x WHERE x.task=w.id)
        AND NOT EXISTS(SELECT 1 FROM site_pauses s WHERE s.task=w.id AND s.resumed IS NULL)
        AND NOT EXISTS(SELECT 1 FROM decisions b WHERE b.task=w.id AND b.rev=w.revision AND b.slot>d.slot)
        LIMIT 2""",(chat,chat,str(reply),now)).fetchall()
    if len(matches)!=1:
        return
    row=matches[0]
    if not c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",
                     (row["id"],row["revision"],"owner_answer",str(reply),now)).rowcount:
        return
    # plans is keyed only by task. Do not carry the answer over an edit or reassignment.
    c.execute("""CREATE TRIGGER IF NOT EXISTS expire_question_answer AFTER UPDATE OF revision,worker ON work
        WHEN NEW.revision IS NOT OLD.revision OR NEW.worker IS NOT OLD.worker
        BEGIN UPDATE plans SET context=NULL WHERE task=OLD.id AND json_valid(context)
            AND json_extract(context,'$.scope')='Data for this question only. No permission to act.'; END""")
    answer=dict(answer=body,revision=row["revision"],worker=row["worker"],slot=row["slot"],
                scope="Data for this question only. No permission to act.")
    c.execute("UPDATE plans SET context=?,decision='Owner answered' WHERE task=?",(json.dumps(answer),row["id"]))
    c.execute("UPDATE work SET status='waiting',due=?,changed=?,failures=0 WHERE id=?",
              (max(now,row["slot"]+1),now,row["id"]))
    return RESUMED


def feedback(tool_name,args,result,status):
    """Return bounded next steps on incomplete structured tool results. Never infer permission."""
    if not isinstance(result,str) or len(result)>150000:
        return
    try:
        data=json.loads(result)
    except (ValueError,TypeError):
        return
    if not isinstance(data,dict) or "q_recovery" in data:
        return
    failed=(status in ("error","failed") or data.get("error") or data.get("ok") is False
            or data.get("successful") is False or data.get("unavailable") or data.get("partial")
            or data.get("truncated"))
    name=tool_name.casefold()
    if name=="jarvis_work":
        name=str(args.get("action","")).casefold()
        if (name in ("create","start_goal") and not failed and data.get("found") and data.get("id")
                and data.get("dispatch") in ("queued","running","waiting")):
            hint=("The background worker owns this exact goal now. Don’t repeat its tools or wait for its result. "
                  "Finish any separate requests in this turn. Acknowledge the saved task briefly without claiming completion.")
            return json.dumps(dict(data,q_recovery=hint),ensure_ascii=False)
        if (name in ("public_page","site_read","job_access") and
                (data.get("gate")=="challenge" or data.get("account_screen")=="challenge")):
            hint=("This site requires human verification. Do not retry this site through another tool or URL. "
                  "Retain the existing task, continue independent work and give one short update only if needed.")
            return json.dumps(dict(data,q_recovery=hint),ensure_ascii=False)
    if not failed:
        return
    if name in ("tool_call","mcp_call") or "multi_execute" in name:
        # A batch can include writes. Resolve each result before considering further work.
        hint="Inspect the result of each call. Keep successful items. Check any uncertain write at its destination. Never repeat the batch."
    elif (name in PREVIEWS or re.search(r"send|submit|update|delete|insert|book|publish|approve|create|post|move|write|upload|patch",name)):
        hint="Check whether anything was dispatched. Inspect the exact destination for a receipt. Never retry or change channels for an uncertain write."
    elif "mail" in name:
        hint="Verify the account with google_accounts. Use smaller pages, a narrower date range or the exact message or thread. Keep completed reads."
    elif "calendar" in name:
        hint="Check the selected calendar, time zone and exact event. Narrow the time window before asking about a conflict."
    elif name in ("public_page","site_read","web_search","web_extract","browser_navigate","browser_snapshot"):
        hint="Check the same item at its official source using another supported read. Respect access controls. A failed page alone does not establish a login problem."
    else:
        hint="Check existing work, authorized files or a second source for the same result. Keep unaffected items moving. Do not repeat failed calls unchanged."
    return json.dumps(dict(data,q_recovery=hint),ensure_ascii=False)


# The providers own their transport timeouts. A call that outlives the foreground
# deadline keeps its slot, so repeated outages cannot accumulate workers.
_SEARCH_SLOTS=BoundedSemaphore(4)
_SEARCH_TIMEOUT=3.0
_SEARCH_GRACE=0.20
_PRIVATE_SEARCH=re.compile(
    r"[!@\\<>{}=]|://|%[a-f0-9]{2}|(?:\d[\s.()+-]*){8}|(?:^|\s)[~/]|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b[\w.-]+\.[a-z]{2,}/|"
    r"\b(?:my|our|private|internal|confidential|inbox|otp|pin|passphrase|authorization|"
    r"api[ _-]?key|session[ _-]?id|chat[ _-]?id|localhost|ssn|aadhaar|"
    r"cookie|auth|access[ _-]?key|verification code|one[ -]time code|"
    r"email address|phone number|bank account|home address|direct messages?|"
    r"passport|account number|whatsapp (?:messages?|chat)|recovery code)\b|"
    r"password|credential|token|passcode|secret|bearer|"
    r"\b(?:sk-|ghp_|github_pat_|xox[baprs]-|ya29\.)\S+|[\w-]{32,}|"
    r"\b(?:from|to|subject|in):|\b\S+\.(?:local|lan|internal|corp)\b",re.I)
_SEARCH_STOP=set(("a an and are as at be by for from how i in is it of on or the to what when where which who with "
                  "find latest official public search web www com").split())
_SEARCH_TRACKING={"gclid","fbclid","msclkid","dclid","mc_cid","mc_eid","igshid","gbraid","wbraid"}


def _search_words(text):
    words=set(re.findall(r"[^\W_]+",text.casefold()))-_SEARCH_STOP
    return {word[:-3]+"y" if word.endswith("ies") and len(word)>4
            else re.sub(r"(?<=engineer)ing$|(?<=\w\w[^s])s$","",word) for word in words}


def _search_key(url,site):
    """Canonicalize only the comparison key. Return the actual source URL as evidence."""
    from urllib.parse import urlsplit,parse_qsl
    if (not isinstance(url,str) or len(url)>1600 or not url.isprintable()
            or re.search(r'[\s\\<>"\ud800-\udfff]|%(?![0-9a-fA-F]{2})',url)):
        return
    try:
        parts=urlsplit(url)
        host=(parts.hostname or "").rstrip(".").removeprefix("www.")
        if (parts.scheme not in ("http","https") or parts.username is not None or parts.netloc.endswith(":")
                or not re.fullmatch(r"(?:[^\W_](?:[\w-]{0,61}[^\W_])?\.)+[^\W\d_]{2,63}",host)
                or host.endswith((".localhost",".local",".internal",".lan"))
                or site and host!=site and not host.endswith("."+site)):
            return
        port=parts.port
        if port==0:return
        if port==(443 if parts.scheme=="https" else 80):port=None
        params=parse_qsl(parts.query,keep_blank_values=True,max_num_fields=64,errors="strict")
        kept=sorted((k,v) for k,v in params if not k.lower().startswith("utm_") and k.lower() not in _SEARCH_TRACKING)
        # Section anchors are duplicates, but hash-routed pages can be distinct listings.
        route=parts.fragment if parts.fragment.startswith(("/","!/")) else ""
        key=(host,port,parts.path.rstrip("/"),tuple(kept),route)
        return key,len(kept)==len(params)
    except ValueError:
        return


def _search_text(value,size):
    if not isinstance(value,str):return ""
    return " ".join(re.sub(r"<[^>]*>|[\ud800-\udfff]"," ",value[:size*2]).split())[:size]


def _search_hits(data,terms,site):
    """Inspect a bounded prefix even if the first few records are corrupt or duplicates."""
    rows=data.get("web")
    if not isinstance(rows,list):return
    for rank,item in enumerate(rows[:30]):
        if not isinstance(item,dict):continue
        parsed=_search_key(item.get("url"),site)
        if not parsed:continue
        key,clean=parsed
        title=_search_text(item.get("title"),250)
        desc=_search_text(item.get("description"),600) or _search_text(item.get("snippet"),600)
        if not (title or desc) or re.search(
                r"(?i)^(?:access denied|just a moment|403 forbidden|404 not found|captcha|"
                r"verify (?:that )?you are human|sign in to continue|no results found)\b",title or desc):
            continue
        in_title=terms & _search_words(title)
        matched=in_title | (terms & _search_words(desc))
        # One incidental word in a multi-word topic is too little evidence.
        if len(matched)<min(2,len(terms)) or len(matched)*3<len(terms):continue
        coverage=100*len(matched)//len(terms) if terms else 100
        # Prefer broad topical agreement, then descriptive sources, then provider rank.
        score=(coverage,bool(title and desc),len(in_title),min(3,len(desc)//60),clean)
        yield key,score,rank,dict(url=item["url"],title=title,description=desc)


class _SearchResults:
    def __init__(self,query,cap):
        self.cap=cap
        self.best={}
        domain=re.search(r"(?i)(?:^|\s)site:([\w.-]+)",query)
        self.site=domain[1].lower().removeprefix("www.") if domain else ""
        terms=_search_words(re.sub(r"(?i)\bsite:\S+","",query))
        # Generic listing labels alone do not establish a match for a specific role.
        self.terms=terms-{"job","career","vacancy","opening","hiring"} or terms

    def add(self,source,records):
        useful=False
        for key,score,rank,row in _search_hits(records,self.terms,self.site):
            # Keep equal-quality originals, then interleave backups by provider
            # rank and fixed source order, never arrival order.
            order=(*score,source==0,-rank,-source)
            prior=self.best.get(key)
            if not prior or order>prior[0]:
                if score[0]>50 and (not prior or prior[1]!=row):useful=True
                self.best[key]=(order,row)
        return useful

    def sufficient(self):
        strong=sum(order[0]>50 and bool(row["title"]) for order,row in self.best.values())
        return strong>=min(3,self.cap)

    def top(self):
        ranked=sorted(self.best.values(),key=lambda hit:hit[0],reverse=True)
        return [row for _,row in ranked[:self.cap]]


def _search_backups(providers,cap,accept):
    from contextvars import copy_context
    from queue import Empty,Queue
    from threading import Thread
    done=Queue()
    slots=_SEARCH_SLOTS
    deadline=time.monotonic()+_SEARCH_TIMEOUT

    def run(index,fn,term):
        try:
            reply=fn(term,limit=cap)
        except Exception:
            reply=None
        finally:
            slots.release()
        done.put((index,reply))

    pending=0
    for index,(fn,term) in enumerate(providers,1):
        if not callable(fn) or not slots.acquire(blocking=False):continue
        try:
            # Each provider gets its own active Hermes profile context.
            Thread(target=copy_context().run,args=(run,index,fn,term),daemon=True).start()
            pending+=1
        except RuntimeError:
            slots.release()
    for _ in range(pending):
        try:
            index,reply=done.get(timeout=max(0,deadline-time.monotonic()))
        except Empty:
            break
        if (isinstance(reply,dict) and reply.get("success") is True and isinstance(reply.get("data"),dict)
                and accept(index,reply["data"])):
            deadline=min(deadline,time.monotonic()+_SEARCH_GRACE)


def _search_plan(args,result):
    import unicodedata
    if not isinstance(result,str) or len(result)>150000 or not isinstance(args,dict):return
    query=args.get("query")
    if (not isinstance(query,str) or len(query)>260 or not query.isprintable()
            or args.get("private") or args.get("sensitive")
            or _PRIVATE_SEARCH.search(unicodedata.normalize("NFKC",query))):
        return
    query=query.strip()
    if not query:return
    try:
        cap=min(10,max(1,int(args.get("limit",5))))
    except (ValueError,TypeError,OverflowError):
        return
    try:
        raw=json.loads(result)
    except (ValueError,RecursionError):
        raw={"message":result[:1024]}
    if isinstance(raw,str):raw={"message":raw}
    if not isinstance(raw,dict):raw={}
    data=raw.get("data")
    if not isinstance(data,dict):data={}
    if any(obj.get(k) for obj in (raw,data) for k in ("search_fallback","private","sensitive")):return
    error=" ".join(str(obj.get(k) or "")[:1024] for obj in (raw,data)
                   for k in ("error","message","status","status_code","code"))
    if re.search(r"(?i)\b(?:400|401|403|forbidden|unauthorized|blocked|captcha|denied|policy|"
                 r"invalid (?:query|request|argument|api key)|authentication|not configured|quota|billing|"
                 r"permission|private|sensitive|cancelled|canceled)\b",error):
        return
    throttled=bool(re.search(r"(?i)\b429\b|rate.?limit|too many requests",error))
    partial=any(obj.get(k) for obj in (raw,data) for k in ("partial","truncated","incomplete"))
    failed=raw.get("error") or data.get("error") or raw.get("success") is False
    if failed and not (partial or throttled or data.get("web")) and not re.search(
            r"(?i)time.?out|timed out|temporar|unavailable|connection|network|gateway|"
            r"upstream|transport|try again|dns|socket|failed to fetch|"
            r"\b(?:408|5\d\d)\b|malformed|decode|invalid json|empty response|no results",error):
        return
    hits=_SearchResults(query,cap)
    if not (hits.terms or hits.site):return
    hits.add(0,data)
    if not (partial or failed or throttled) and hits.sufficient():return
    return query,throttled,hits


def needs_search_fallback(args,result):
    """Let the hook skip provider configuration and imports for healthy or private searches."""
    return _search_plan(args,result) is not None


def fallback_search(args,result,search,independent=None):
    """Repair weak public results once, with at most one call per configured route."""
    return run_search_plan(_search_plan(args,result),search,independent)


def run_search_plan(plan,search,independent=None):
    if not plan:return
    query,throttled,hits=plan
    original=hits.top()
    # Do not retry a throttled backend, even with a different engine.
    providers=((None if throttled else search,"!yh "+query),(independent,query))
    _search_backups(providers,hits.cap,hits.add)
    merged=hits.top()
    if merged and merged!=original:
        web=[dict(row,position=i) for i,row in enumerate(merged,1)]
        return json.dumps(dict(success=True,data=dict(web=web),search_fallback=True),ensure_ascii=False)
