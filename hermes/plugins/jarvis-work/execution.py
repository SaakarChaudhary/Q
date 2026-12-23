"""Q's goal policy. The model suggests a path. Local state governs the next transition."""
import json
import re
import time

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
    if any(a["state"] not in ("verified","accepted","observed") or not a["receipt"]
           for a in outcome["actions"]):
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


def apply_recovery(planning):
    recovery=recovery_context(planning["history"])
    planning["recovery"]=recovery
    if not recovery:
        return
    attempted=[]
    for step in planning["history"]:
        marker=step["review"] or ""
        if not marker.startswith("recovery"):break
        method=marker.partition(":")[2]
        if method and method not in attempted:attempted.append(method)
    recovery["already_tried"]=attempted
    for method in attempted:
        planning["routes"].pop(method,None)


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
    if (decision["step"]=="continue" and not row["cadence"] and not result.get("_gap")
            and not result.get("temporary") and not result.get("_prepared")):
        # A continuation represents available work. Real time dependencies use wait.
        # Limit consecutive early wakes so a stalled provider cannot spin indefinitely.
        recent=c.execute("""SELECT step FROM decisions WHERE task=? AND rev=?
            ORDER BY stamp DESC,rowid DESC LIMIT 2""",(row["id"],row["revision"])).fetchall()
        if len(recent)<2 or any(x["step"]!="continue" for x in recent):
            decision.update(wake=now+10,notify=False,review="advance")
        return decision
    if decision["step"]!="ask" or result.get("_gap") or result.get("_prepared"):
        return decision
    plan=result.get("plan") or {}
    why=plan.get("blocker") if isinstance(plan,dict) else None
    if not isinstance(why,str):
        why="route_failed" if isinstance(plan,dict) and plan.get("step")=="propose" else ""
    if why=="owner_decision" and "?" in result.get("summary",""):
        decision["review"]="owner_decision"
    if (why in OWNER or (row["expires"] and row["expires"]<=now+60)
            or c.execute("SELECT 1 FROM goals WHERE task=?",(row["id"],)).fetchone()):
        return decision
    if c.execute("""SELECT 1 FROM approvals WHERE task=? AND state NOT IN ('held','interrupted') LIMIT 1""",
                 (row["id"],)).fetchone():
        return decision
    if why not in RECOVER:
        # Respect a real question even from workers predating typed blockers.
        if "?" in result.get("summary","") or not isinstance(plan,dict) or plan.get("step")!="ask":
            return decision
        why="incomplete"
    # Consecutive failures have a finite exploration budget. A real advance
    # resets it. A repeated failed route cannot turn into an infinite loop.
    recent=c.execute("""SELECT review FROM decisions WHERE task=? AND rev=?
        ORDER BY stamp DESC,rowid DESC LIMIT 4""",(row["id"],row["revision"])).fetchall()
    attempted=[]
    for entry in recent:
        if not (entry[0] or "").startswith("recovery"):break
        attempted.append(entry[0].partition(":")[2])
    if len(attempted)>=4:return decision
    delay=(30,90,300,900)[len(attempted)]
    if row["expires"] and now+delay>=row["expires"]:return decision
    failed=plan.get("failed_route")
    if not failed and isinstance(plan.get("proposal"),dict):
        failed=plan["proposal"].get("action")
    known=isinstance(failed,str) and failed in (*PREVIEWS,*READS)
    if attempted and (not known or (failed in attempted and failed not in READS)):return decision
    strategy=RECOVER[why]
    if failed in READS and failed in attempted:
        unused=[source for source in READS if source not in attempted]
        if not unused:return decision
        strategy+=" Do not repeat "+failed+". Check applicable unused sources within scope: "+", ".join(unused)+"."

    marker="recovery:"+failed if known else "recovery"
    result.update(state="blocked",temporary=True)
    return dict(step="continue",strategy=strategy,reason=why,wake=now+delay,
                review=marker,notify=False)


def recovery_context(history):
    if history and (history[0]["review"] or "").startswith("recovery"):
        return dict(reason=history[0]["reason"],next_route=history[0]["strategy"],
                    failed_route=history[0]["review"].partition(":")[2],
                    instruction="Use a different route now. If exhausted, identify the exact unresolved dependency.")
    return None


RESUMED="I saved the answer for that question and resumed the existing task. Acknowledge briefly. No action approved."


def resume_answer(w,c,chat,reply,body):
    """Only a direct reply to this revision's delivered question can resume a paused goal."""
    body=body.strip()
    if (not body or len(body)>500 or w.SECRET.search(body) or
            re.search(r"(?i)\b(?:cancel|stop|pause|reject|approve|password|otp|token|passcode|pin|forget|ignore)\b|\d{6,}|https?://",body)):
        return
    now=int(time.time())
    matches=c.execute("""SELECT w.id,w.revision,d.slot FROM deliveries d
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
    c.execute("UPDATE plans SET context=?,decision='Owner answered' WHERE task=?",
              (json.dumps({"answer":body,"scope":"Data for this question only. No permission to act."}),row["id"]))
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


def fallback_search(args,result,search,independent=None):
    """On an empty public result, blend fallback sources within a single time budget."""
    if not isinstance(result,str) or not isinstance(args,dict):return
    query=args.get("query","")
    if not isinstance(query,str) or not query.strip() or len(query)>260 or re.search(
            r"[!@\n]|://|(?:\d[ .()-]?){8}|(?i:password|credential|token|passcode|secret|bearer|\botp\b|private key)",query):
        return
    try:
        data=json.loads(result)
        cap=min(10,max(1,int(args.get("limit",5))))
    except (ValueError,TypeError):return
    if not isinstance(data,dict) or not isinstance(data.get("data"),dict) or data["data"].get("web")!=[]:
        return
    if independent is None:
        try:alt=search("!yh "+query,limit=cap)
        except Exception:return
        if isinstance(alt,dict) and alt.get("success") and (alt.get("data") or {}).get("web"):
            return json.dumps(dict(alt,search_fallback=True),ensure_ascii=False)
        return
    from concurrent.futures import ThreadPoolExecutor,wait
    from urllib.parse import urlsplit,parse_qsl
    pool=ThreadPoolExecutor(max_workers=2)
    # Hermes scopes provider configuration to the active profile. A bare pool
    # loses that context. Each concurrent call needs its own copy.
    from contextvars import copy_context
    calls=[pool.submit(copy_context().run,fn,term,limit=cap)
           for fn,term in ((search,"!yh "+query),(independent,query))]
    done,_=wait(calls,timeout=4)
    pool.shutdown(wait=False,cancel_futures=True)
    groups=[]
    for call in calls:
        if call not in done or call.cancelled() or call.exception():continue
        raw=call.result()
        if not isinstance(raw,dict) or raw.get("success") is not True:continue
        records=raw.get("data")
        hits=records.get("web") if isinstance(records,dict) else None
        if isinstance(hits,list) and hits:groups.append(hits[:cap])
    seen=set()
    merged=[]
    for i in range(cap):
        for rows in groups:
            if i>=len(rows) or len(merged)>=cap or not isinstance(rows[i],dict):continue
            item=rows[i]
            url=item.get("url")
            if not isinstance(url,str) or len(url)>1600:continue
            try:
                parts=urlsplit(url)
                if parts.scheme not in ("http","https") or not parts.hostname or parts.username or parts.password:continue
                key=(parts.hostname,parts.port,parts.path.rstrip("/"),tuple((k,v) for k,v in
                        parse_qsl(parts.query) if not k.lower().startswith("utm_")))
            except ValueError:continue
            if key in seen:continue
            seen.add(key)
            merged.append(dict(url=url,title=str(item.get("title") or "")[:250],
                               description=str(item.get("description") or "")[:600],position=len(merged)+1))
    if merged:return json.dumps(dict(success=True,data=dict(web=merged),search_fallback=True),ensure_ascii=False)
