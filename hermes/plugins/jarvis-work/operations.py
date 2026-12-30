"""Owner approvals for single-use provider actions. An interrupted write never replays."""
import json
from contextlib import nullcontext
import base64
import re
import sqlite3
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date

ACTIONS=["web_form","create_event","peer","coordinate","email","move_event","actions","revoke","peers"]
FIELDS={"web_form":"url post fields verify_url expected","create_event":"account subject start end","peer":"name chat_id expires","coordinate":"chat_id topic date slot intent",
        "email":"account to subject body","move_event":"account event_id start end","send":"chat_id message"}

EMAIL_REPLY=re.compile(r"(?i)\s*(?:(?:please )?(?:send(?: it| this| the email)?|go(?: ahead)?|approve|yes,? send(?: it)?)|cancel|reject)[.!]?\s*")
OPEN_DRAFT=253402214400  # No independent timer. Standalone drafts close on cancellation or use.


def email_reply(w,c,chat,mid,quoted,text,stored=""):
    """Only an authenticated native reply to an exact, delivered email preview can send."""
    if not EMAIL_REPLY.fullmatch(text or "") or not quoted:
        return
    rows=c.execute("""SELECT a.*,d.message AS shown_mid,d.state AS shown_state FROM approvals a
        LEFT JOIN proposal_delivery d ON d.approval=a.id
        WHERE a.origin='q' AND a.preview=? AND json_extract(a.payload,'$.action')='email'""",
        (quoted.strip(),)).fetchall()
    if len(rows)!=1:
        return
    row=rows[0]
    if row["shown_state"] is not None:
        if row["shown_state"]!="shown" or str(row["shown_mid"])!=str(mid):
            return
    elif stored.strip()!=row["preview"]:
        return
    if row["state"] in ("ready","sending","verified","uncertain","accepted"):
        return "I won’t send a second copy."
    if row["state"]!="pending" or row["expires"]<=time.time():
        return "That draft is closed. I haven’t sent it."
    if row["task"]:
        current=c.execute("""SELECT 1 FROM work WHERE id=? AND chat=? AND origin='q'
            AND revision=? AND status IN ('waiting','running','blocked')
            AND (expires IS NULL OR expires>?)""",(row["task"],chat,row["revision"],time.time())).fetchone()
        if not current:
            return "The task changed, so I held the email."
    if not confirm(w,c,"q",row["preview"],mid,text):
        return "I couldn’t match that reply to a current draft."
    if re.search("cancel|reject",text,re.I):
        return "Cancelled. I won’t send it."
    return "I’m sending it now."


def bind(c,task,origin,mid,body):
    return c.execute("""UPDATE approvals SET mid=?,state='used' WHERE task=? AND origin=? AND preview=?
         AND state='share' AND mid IS NULL AND expires>?""",(mid,task,origin,body,time.time())).rowcount==1


def _scope(row,worker):
    # Include the preview, complete payload and single-use approval identity.
    return (row["task"],row["revision"],worker,json.loads(row["payload"])["action"],
            row["id"],json.dumps([row["preview"],row["payload"]]))


def confirm(w,c,origin,body,mid,text):
    now=int(time.time())
    matches=c.execute("""SELECT a.* FROM approvals a
        LEFT JOIN proposal_delivery d ON d.approval=a.id
        WHERE a.origin=? AND a.preview=? AND a.state IN ('pending','share')
          AND a.expires>? AND a.mid IS NULL
          AND (d.approval IS NULL OR (d.state='shown' AND d.message=?))
        LIMIT 2""",(origin,body,now,str(mid))).fetchall()
    if len(matches)!=1:
        return
    row=matches[0]
    if row["task"] and not c.execute("""SELECT 1 FROM work WHERE id=? AND origin=? AND chat=?
        AND revision=? AND status IN ('waiting','running','blocked') AND (expires IS NULL OR expires>?)""",
        (row["task"],origin,w.owner(),row["revision"],now)).fetchone():
        return
    if "whatsapp" in text.lower() and row["state"]!="share" and json.loads(row["payload"])["action"]!="send":
        return "Approval didn't match. Nothing has been dispatched."
    bound=c.execute("SELECT message,state FROM proposal_delivery WHERE approval=?",(row["id"],)).fetchone()
    if bound and (bound["state"]!="shown" or str(bound["message"])!=str(mid)):
        return
    reject=bool(re.search("cancel|reject",text,re.I))
    if row["state"]=="share" and not reject:
        return
    if not reject and origin=="q" and row["task"]:
        worker=c.execute("SELECT worker FROM work WHERE id=?",(row["task"],)).fetchone()[0]
        if not w.execution.bind_exception(c,*_scope(row,worker),expires=row["expires"],now=now):
            return "That proposal changed. Nothing was approved."
        c.execute("CREATE TABLE IF NOT EXISTS scoped_actions(id TEXT PRIMARY KEY)")
        c.execute("INSERT OR IGNORE INTO scoped_actions VALUES(?)",(row["id"],))
    state="cancelled" if reject else "ready"
    c.execute("UPDATE approvals SET state=?,mid=?,changed=? WHERE id=?",(state,mid,now,row["id"]))
    return "This exact proposal was cancelled." if reject else "This exact action was approved. Acknowledge briefly as pending. Do not repeat the action. Wait for the verified receipt."


def require(pattern,value):
    if not isinstance(value,str) or not re.fullmatch(pattern,value):
        raise ValueError("Invalid action details")
    return value


def peer(c,jid):
    if not c.execute("SELECT 1 FROM peers WHERE jid=? AND expires>?",(jid,time.time())).fetchone():
        raise ValueError("No current agreement with this peer")


def packet(a):
    require(r"meeting|meal|ride|workout",a["topic"])
    require(r"propose|accept|decline|cancel",a["intent"])
    require(r"(?:[01]\d|2[0-3]):[0-5]\d",a["slot"])
    if date.fromisoformat(a["date"]).isoformat()!=a["date"]:
        raise ValueError("Use an ISO date")
    return "Jarvis plan / {intent} / {topic} / {date} / {slot} IST".format(**a)


def _manage(w,c,kind,a,now):
    if kind=="peers":
        return [dict(x) for x in c.execute("SELECT jid,label,expires FROM peers WHERE expires>?",(now,))]
    if kind=="actions":
        return [dict(r) for r in c.execute("""SELECT id,origin,task,state,changed,receipt FROM approvals
            ORDER BY changed DESC LIMIT 30 OFFSET ?""",(max(int(a.get("offset",0)),0),))]
    if kind=="revoke":
        if a.get("chat_id"):
            c.execute("DELETE FROM peers WHERE jid=?",(a["chat_id"],))
            c.execute("UPDATE approvals SET state='cancelled' WHERE state IN ('pending','ready') AND json_extract(payload,'$.chat_id')=?",(a["chat_id"],))
            return {"trusted":False}
        count=c.execute("UPDATE approvals SET state='cancelled' WHERE id=? AND state IN ('ready','pending','share')",(a["id"],)).rowcount
        if not count and c.execute("SELECT 1 FROM work WHERE id=? AND origin='q' AND kind='reminder' AND chat=?",(a['id'],w.owner())).fetchone():
            raise ValueError("That is a reminder. Use get then stop with its id and current revision. No action was taken.")
        return {"cancelled":bool(count)}


def _validated_payload(w,c,origin,kind,a,job,now,current):
    site=None
    payload={k:a[k] for k in FIELDS[kind].split()}
    for k,v in payload.items():
        payload[k]=w.clean(v,1150)
        if re.search(r"[\x00-\x09\x0b-\x1f\u202a-\u202e\u2066-\u2069]",v) or ("\n" in v and k not in ("message","body")):
                raise ValueError("Remove hidden formatting")
    if "account" in payload:
        require(r"[\w.+-]+@[\w.-]+\.\w+",payload["account"])
    if kind in ("send","coordinate","peer"):
        if origin!="q":
            raise ValueError("WhatsApp actions are handled by Q")
        jid=payload["chat_id"]
        if jid.endswith("@g.us"):
            if kind!="send":
                raise ValueError("Trusted peers require a direct conversation")
            payload["group_name"]=w.clean(a["group_name"],120)
        else:
            require(r"\d{5,24}@(s\.whatsapp\.net|lid)",jid)
        if kind=="peer":
            if not now<w.timestamp(a["expires"])<=now+90*86400:
                raise ValueError("Trust for up to 90 days")
        elif kind=="coordinate":
            peer(c,jid)
            packet(payload)
    elif kind=="email":
        require(r"[\w.+-]+@[\w.-]+\.\w+",payload["to"])
        if "resume" in a:
            if a["resume"] not in ("uploaded","vault"):
                raise ValueError("Use resume=uploaded for the CV from this chat.")
            payload["cv_pdf"]=w.campaign.approved_cv(w,a["resume"])
    elif kind=="web_form":
        spec=w.site.validate(payload)
        site=w.site.origin(payload["url"])
        if a.get("resume") is not None or a.get("pdf_field") is not None:
            if not job or a.get("resume") not in ("uploaded","vault") or not w.goals.get(c,job["id"]):
                raise ValueError("Choose an application from the current list.")
            field=require(r"[A-Za-z][A-Za-z0-9_.\[\]-]{0,79}",a.get("pdf_field"))
            if not w.campaign.resume_field([{"name":field,"multiple":False}]) or field in spec["values"]:
                raise ValueError("Verify the exact résumé upload field.")
            title=w.clean(a.get("title"),140)
            accounts=[v for k,v in spec["values"].items() if w.campaign.field_name(k) in ("email","emailaddress")]
            if len(accounts)!=1 or not re.fullmatch(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]+",accounts[0]):
                raise ValueError("Use the applicant email field exactly once.")
            if (payload["expected"]!="Application received — "+title or
                    not re.search(r"(?i)/(?:apply|applications?|submit-application)(?:/|$)",payload["post"])):
                raise ValueError("Check the employer application and exact confirmation.")
            ref=w.campaign.approved_cv(w,a["resume"])
            w.campaign.check_requested_document(job["goal"],ref)
            payload.update(cv_pdf=ref,pdf_field=field,title=title,account=accounts[0])
        else:
            try:
                w.site.read_state(w.ROOT,site)
            except w.site.HumanStep:
                if not w.site.connect(w.ROOT,site):
                    raise
    elif kind=="create_event":
        if w.timestamp(payload["start"])>=w.timestamp(payload["end"]):
            raise ValueError("Check event times")
    elif kind=="move_event":
        require("[a-zA-Z0-9_]{4,180}",payload["event_id"])
        payload["version"]=current["updated"]
        payload["event"]=w.clean(current.get("summary") or "Untitled",150)
        if w.timestamp(a["start"])>=w.timestamp(a["end"]):
            raise ValueError("Check event times")
    return payload,site


def _bind_task(w,c,kind,a,job,now,site,payload):
    task=a.get("task")
    revision=None
    if task:
        if not job and w.outcomes.contract(c,task).get("steps"):
            raise ValueError("Use this workflow's staged preview. Do not dispatch a separate copy.")
        row=c.execute("SELECT revision FROM work WHERE id=? AND chat=? AND status!='cancelled'",(task,w.owner())).fetchone()
        if not row:
            raise ValueError("Choose a current task")
        g=w.goals.get(c,task)
        revision=row["revision"]
        if job:
            live=c.execute("""SELECT actions FROM autonomy JOIN work ON id=task
              WHERE task=? AND status='running' AND revision=? AND claim=? AND expires>?""",
              (task,job["revision"],job["claim"],time.time())).fetchone()
            if not live or kind not in json.loads(live["actions"]):
                raise ValueError("Stale or unrequested proposal")
            steps=w.outcomes.contract(c,task).get("steps",[])
            prior=w.outcomes.receipts(c,task,revision)
            index=w.outcomes.progress(steps,prior)
            if steps:
                if index!=len(prior) or index>=len(steps) or not w.execution.accepts(steps[index],kind):
                    raise ValueError("Only the next authorized step can be proposed.")
            elif prior and not g:
                raise ValueError("Review the existing action before another proposal")
            if not g and any(x["state"] in ("pending","ready","sending","uncertain") for x in prior):
                raise ValueError("Check the prior outcome first")
        if g:
            entity=w.goals.identity(w.clean(a.get("employer"),120))
            item=c.execute("SELECT label,stage,source FROM goal_items WHERE task=? AND identity=?",(task,entity)).fetchone()
            if g["metric"]=="research" or not item or item["stage"]!="candidate":
                raise ValueError("Choose an unattempted candidate for this goal.")
            if kind=="web_form" and job and g["metric"]=="applications" and payload.get("cv_pdf"):
                if (w.site.origin(item["source"])!=site or a.get("source",item["source"])!=item["source"]
                        or w.continuity.seen(c,item["source"])
                        or c.execute("SELECT 1 FROM job_runs WHERE task=?",(task,)).fetchone()):
                    raise ValueError("Use one unattempted employer on its original site.")
                payload["source"]=item["source"]
                if c.execute("""SELECT 1 FROM journal WHERE task=? AND revision=?
                        AND event='portal_reconnected' AND marker=?""",
                        (task,revision,w.key(item["source"],site))).fetchone():
                    # Bind the newly reviewed form to a live session for this exact site.
                    try:w.site.read_state(w.ROOT,site)
                    except w.site.HumanStep as exc:
                        raise ValueError("The site needs a fresh private session.") from exc
                    payload["connected"]=True
            elif kind!="email":
                raise ValueError("Choose an email or verified application form.")
            if job:
                pending=c.execute("""SELECT json_extract(payload,'$.employer') FROM approvals
                    WHERE task=? AND state IN ('pending','ready') AND expires>?""",(task,now)).fetchall()
                used=w.goals.committed(c,task)
                if used+len(pending)>=g["target"] or any(w.goals.identity(x[0] or "")==entity for x in pending):
                    raise ValueError("Wait for the existing proposal or choose an available item.")
            payload["employer"]=item["label"]
    return task,revision


def _preview(w,c,kind,payload,ref,task,now):
    values="\n".join(k.replace("_"," ").title()+" · "+str(v) for k,v in payload.items() if k not in ("action","cv_pdf"))
    if "cv_pdf" in payload:
        attachment=("Q Vault · " if payload["cv_pdf"].get("source")=="vault" else "")+w.cv_facts.email_name(payload["cv_pdf"])
        values+="\nAttached CV · "+attachment
    label={"web_form":"Submit the exact fields below to this site and check the receipt page?","create_event":"Add this event to your primary calendar without inviting anyone?","peer":"Allow scheduling proposals only. No automatic replies.",
           "move_event":"Move this calendar event and notify attendees."}.get(kind,"Send this "+kind+"?")
    expires=now+900
    if kind=="email":
        deadline=c.execute("SELECT expires FROM work WHERE id=?",(task,)).fetchone() if task else None
        expires=(deadline[0] if deadline else None) or OPEN_DRAFT
        if expires<=now:
            raise ValueError("The task deadline has passed.")
        value=f"From {payload['account']}\nTo {payload['to']}\nSubject: {payload['subject']}\n\n{payload['body']}"
        if payload.get("track_reply"):
            value+="\nTrack replies for 30 days."
        if payload.get("source"):
            value+="\nSource: "+payload["source"]
        if payload.get("cv_pdf"):
            value+="\n\nAttached: "+attachment
        preview=w.clean(f"{value}\n\nReady to send?",1800)
        if c.execute("SELECT 1 FROM approvals WHERE preview=?",(preview,)).fetchone():
            preview=w.clean(f"{value}\n\nDraft {ref[:8]} · Ready to send?",1800)
    elif kind=="send":
        target=payload.get("group_name") or payload["chat_id"]
        preview=w.clean(f"Send this WhatsApp message to {target}?\n\n{payload['message']}\n\n"
                        f"Reply in your own words to send, edit or cancel. This draft expires in 15 minutes.\n"
                        f"Reference {ref[:12]}",1800)
    else:
        preview=w.clean(f"{label}\n{values}\nReference {ref[:12]}\nReply directly with approve or cancel within 15 minutes.",1800)
    return preview,expires


def stage(w,origin,a,*,job=None,transaction=None):
    kind=a["action"]
    if origin!="q":
        raise ValueError("Only Q can stage owner actions")
    if job and kind not in w.planner.PROPOSALS:
        raise ValueError("Unsupported proposal")
    if kind in ("email","create_event","move_event") and a.get("account"):
        a=dict(a,account=w.connected.preview_address(a["account"]))
    now=int(time.time())
    current=None
    if kind=="move_event":
        current=w.connected.google_calendar(a["account"],a["event_id"])
        if current["id"]!=a["event_id"] or current.get("status")=="cancelled":
            raise ValueError("Calendar event changed")
    with (nullcontext(transaction) if transaction is not None else w.db()) as c:
        if kind in ("peers","actions","revoke"):
            return _manage(w,c,kind,a,now)
        payload,site=_validated_payload(w,c,origin,kind,a,job,now,current)
        task,revision=_bind_task(w,c,kind,a,job,now,site,payload)
        if kind=="email" and a.get("track_reply") is True:
            payload["track_reply"]=True
        if kind in ("email","web_form") and a.get("source"):
            source=w.clean(a["source"],450)
            if not w.continuity.target(source):raise ValueError("Provide the public source URL")
            payload["source"]=source
        payload["action"]=kind
        data=json.dumps(payload,sort_keys=True)
        if task and c.execute("SELECT 1 FROM approvals WHERE task=? AND payload=? AND state IN ('verified','accepted','observed','uncertain','sending')",(task,data)).fetchone():
            raise ValueError("Check the prior action. No automatic replay.")
        duplicate=c.execute("""SELECT id,state FROM approvals WHERE payload=? AND state IN
            ('pending','ready','sending','uncertain','waiting','accepted','verified') AND (expires>? OR state IN ('sending','waiting','uncertain'))""",(data,now)).fetchone()
        if duplicate:
            return dict(duplicate)
        prior=w.continuity.conflict(c,w.continuity.keys(c,task,payload))
        if prior:
            return dict(id=prior[0],state=prior[1],duplicate=True)
        ref=uuid.uuid4().hex
        preview,expires=_preview(w,c,kind,payload,ref,task,now)
        if not task and kind in ("email","create_event","move_event","send","web_form"):
            task=w.continuity.direct_goal(w,c,ref,payload,now,expires)
            revision=1
        c.execute("""INSERT INTO approvals(id,origin,preview,expires,payload,state,changed,task,revision)
                     VALUES(?,?,?,?,?,'pending',?,?,?)""",(ref,origin,preview,expires,data,now,task,revision))
        if not w.continuity.remember(c,ref,task,payload,now):
            raise ValueError("This action is already tracked.")
        if kind=="web_form":
            version=w.site.generation(w.ROOT,w.site.origin(payload["url"]))
            c.execute("INSERT INTO site_checks VALUES(?,?,0,NULL)",(ref,version))
        if job:
            c.execute("INSERT INTO action_kinds VALUES(?,?)",(ref,kind))
            c.execute("INSERT INTO proposal_delivery VALUES(?,?,?,NULL,'queued',?)",(ref,task,revision,now))
        return {"show_exactly":preview,"id":ref,"state":"pending","task":task}


def execute(w,row,*,verify_ref=None):
    a=json.loads(row["payload"])
    kind=a["action"]
    if kind=="job_portal":
        return w.campaign.submit(w,row,a)
    if kind=="job_profile":
        return w.campaign.activate(w,row,a["profile"])
    if kind=="peer":
        with w.db() as c:
            c.execute("INSERT OR REPLACE INTO peers VALUES(?,?,?,?,NULL)",(a["chat_id"],a["name"],int(time.time()),w.timestamp(a["expires"])))
        return "verified",row["id"],"Scheduling requests enabled for "+a["name"]+"."
    if kind in ("coordinate","send"):
        import send_mcp
        if kind=="coordinate":
            with w.db() as c:
                peer(c,a["chat_id"])
            a["message"]=packet(a)
        if a["chat_id"].endswith("@g.us"):
            send_mcp.lookup_group(a["chat_id"],a["group_name"])
        r=send_mcp.call_send(dict(chat_id=a["chat_id"],message=a["message"],operation_id=row["id"]))
        if r.get("sent") and r.get("message_id"):
            return "accepted",r["message_id"],"WhatsApp accepted the message. Recipient delivery is unconfirmed."
        raise ValueError()
    if kind=="web_form":
        fields={k:a[k] for k in FIELDS["web_form"].split()}
        with w.db() as c:
            session=c.execute("SELECT generation FROM site_checks WHERE approval=?",(row["id"],)).fetchone()
        if not session:
            raise ValueError("Session binding unavailable")
        spec=dict(w.site.validate(fields),generation=session["generation"])
        if a.get("cv_pdf"):
            with w.db(readonly=True) as c:
                spec["unsupported_skills"]=w.owner_profile.profile(c,w.owner(),{}).get("unsupported_skills",[])
            def authorized():
                if not w.campaign.cv_still_enabled(w,a["cv_pdf"]):return False
                with w.db(readonly=True) as c:
                    return bool(c.execute("""SELECT 1 FROM approvals a JOIN work w
                        ON w.id=a.task AND w.revision=a.revision JOIN goal_attempts t ON t.approval=a.id
                        WHERE a.id=? AND a.state='sending' AND t.state='sending' AND a.expires>?
                        AND w.expires>? AND w.status IN ('waiting','running')""",
                        (row["id"],time.time(),time.time())).fetchone())
            try:pdf=w.campaign.cv_bytes(w,a["cv_pdf"])
            except (OSError,ValueError):
                return "held",None,"The approved CV changed. I’ve held this application."
            spec.update(public=not a.get("connected"),inline=a["url"]==a["verify_url"],application=a["title"],
                        application_account=a["account"],pdf_field=a["pdf_field"],
                        pdf_sha256=a["cv_pdf"]["sha256"],pdf_bytes=base64.b64encode(pdf).decode())
            try:result=w.site.run(w.ROOT,spec,before_post=authorized)
            except w.site.HumanStep as step:
                if step.kind in ("login","challenge"):raise
                return "held",None,"I couldn’t complete this form. I’ll continue with the other employers."
        else:
            result=w.site.run(w.ROOT,spec)
        if result.get("verified") is True:
            return "verified",w.key(row["id"],a["verify_url"],a["expected"]),"I verified the confirmation on the site's receipt page."
        raise ValueError("Receipt not found")
    if kind=="create_event":
        ident="c"+row["id"]
        created=w.connected.google_calendar(a["account"],ident,a,create=True)
        ident=require("[a-zA-Z0-9_]{4,180}",created.get("id") or created.get("event_id"))
        event=w.connected.google_calendar(a["account"],ident)
        if event["id"]==ident and event["summary"]==a["subject"] and all(
            w.timestamp(event[k]["dateTime"])==w.timestamp(a[k]) for k in ("start","end")):
            return "verified",ident,"I verified the new event and its times in your calendar."
        raise ValueError("Calendar read-back mismatch")
    if kind=="move_event":
        ident=a["event_id"]
        current=w.connected.google_calendar(a["account"],ident)
        if current["updated"]!=a["version"]:
            return "cancelled",None,"The calendar event changed. Review the new version first."
        w.connected.google_calendar(a["account"],ident,a)
        event=w.connected.google_calendar(a["account"],ident)
        if event["id"]==ident and all(w.timestamp(event[k]["dateTime"])==w.timestamp(a[k]) for k in ("start","end")):
            return "verified",ident,"I verified the new event times on your calendar."
    elif kind=="email":
        data=None
        if "cv_pdf" in a:
            try:
                data=w.campaign.cv_bytes(w,a["cv_pdf"])
            except (ValueError,OSError):
                if verify_ref:
                    return "uncertain",verify_ref,"The CV changed before I could verify the sent copy. I won’t send another."
                return "held",None,"The CV changed or is missing. I held the email."
        if verify_ref:
            ref=w.connected.verify_sent(a,verify_ref,pdf=data)
        elif data is not None:
            ref=w.connected.send(a,pdf=data)
        else:
            ref=w.connected.send(a)
        if a.get("campaign"):
            return "verified",ref,""
        return "verified",ref,("I checked Sent. Your CV is attached." if "cv_pdf" in a else "I verified the message in Sent. Recipient delivery remains unknown.")
    raise ValueError()


def notice(w,c,origin,text,now,*,task=None):
    return owner_notice(c,w.owner(),origin,text,now,task=task)


def owner_notice(c,chat,origin,text,now,*,task=None):
    """Enqueue on the same transaction as the state change it reports."""
    uid=uuid.uuid4().hex
    c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,chat,changed)
              VALUES(?,?,?,?,'receipt','receipt','Action status','completed',?,?)""",(uid,origin,uid,origin,chat,now))
    c.execute("INSERT INTO deliveries(task,slot,channel,target,revision,body,updated) VALUES(?,?,'telegram',?,1,?,?)",
              (uid,now,chat,text,now))
    if task:
        c.execute("""INSERT INTO notice_tasks SELECT ?,id,revision FROM work
                     WHERE id=? AND chat=? AND origin=?""",(uid,task,chat,origin))
    return uid

def process(w):
    now=int(time.time())
    with w.db() as c:
        for row in c.execute("""SELECT a.*,coalesce(r.ref,a.receipt) AS known_ref FROM approvals a
                LEFT JOIN mail_retries r ON r.approval=a.id
                WHERE a.state='sending' AND a.changed<?""",(now-300,)).fetchall():
            c.execute("UPDATE approvals SET state='uncertain',receipt=? WHERE id=?",(row["known_ref"],row["id"]))
            c.execute("UPDATE site_checks SET due=? WHERE approval=?",(now+60,row["id"]))
            w.goals.settle(c,w,row,"uncertain",row["known_ref"],now)
            notice(w,c,row["origin"],"A previous action was interrupted. I’m holding retries until it’s verified.",now,task=row["task"])
        # Only a queued preparation retry proves no provider call began. Once
        # claimed, even a retry without a reference may already have sent.
        for row in c.execute("""SELECT a.*,r.ref,r.payload_hash FROM mail_retries r
                JOIN approvals a ON a.id=r.approval LEFT JOIN work t ON t.id=a.task
                WHERE a.state='ready' AND (a.expires<=? OR t.expires<=?)""",(now,now)).fetchall():
            ref=row["ref"] or row["receipt"]
            unsent=(row["ref"] is None and row["receipt"] is None and row["payload"]
                    and w.key(row["payload"])==row["payload_hash"]
                    and json.loads(row["payload"])["action"]=="email")
            state="expired" if unsent else "uncertain"
            # Sent recovery searches around changed, not the expiry sweep.
            c.execute("UPDATE approvals SET state=?,receipt=? WHERE id=?",(state,ref,row["id"]))
            w.goals.settle(c,w,row,"held" if unsent else state,ref,now)
            msg=("The email approval expired before sending." if unsent else
                 "I couldn’t verify the sent copy before the deadline. I won’t send another.")
            notice(w,c,row["origin"],msg,now,task=row["task"])
        c.execute("UPDATE approvals SET state='expired' WHERE state IN ('pending','share','ready') AND expires<=?",(now,))
        c.execute("UPDATE approvals SET payload=NULL,preview=NULL WHERE (payload IS NOT NULL OR preview IS NOT NULL) AND state IN ('expired','cancelled','verified','accepted','ended','used') AND NOT EXISTS (SELECT 1 FROM goals g JOIN work w ON w.id=g.task WHERE g.task=approvals.task AND w.status IN ('waiting','running')) AND changed<?",(now-86400,))
        c.execute("""DELETE FROM mail_retries WHERE NOT EXISTS (SELECT 1 FROM approvals a
            WHERE a.id=mail_retries.approval AND a.state IN ('ready','sending'))""")
        rows=c.execute("""SELECT * FROM approvals WHERE (state='ready' OR (state='waiting' AND changed<?))
                          AND NOT EXISTS(SELECT 1 FROM mail_retries WHERE approval=approvals.id AND due>?)
                          ORDER BY changed LIMIT 3""",(now-60,now)).fetchall()
    # Preserve order for unrelated workflows. Independent campaign actions reserve
    # capacity in SQLite before leaving the process, including across interrupted runs.
    jobs=[]
    for row in rows:
        if json.loads(row["payload"] or "{}").get("campaign"):
            jobs.append(row)
        else:
            dispatch(w,row)
    if jobs:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda row:dispatch(w,row),jobs))
    incoming_peers(w,now)


def dispatch(w,row):
    now=int(time.time())
    with w.db() as c:
        if row["state"]=="ready" and row["expires"]<=now:
            return
        if row["task"] and not c.execute("SELECT 1 FROM work WHERE id=? AND revision=? AND status!='cancelled'",(row["task"],row["revision"])).fetchone():
            c.execute("UPDATE approvals SET state='cancelled' WHERE id=?",(row["id"],))
            return
        if (row["state"]=="ready" and row["task"] and
                c.execute("SELECT 1 FROM sqlite_master WHERE name='scoped_actions'").fetchone() and
                c.execute("SELECT 1 FROM scoped_actions WHERE id=?",(row["id"],)).fetchone()):
            current=c.execute("SELECT * FROM approvals WHERE id=?",(row["id"],)).fetchone()
            worker=c.execute("SELECT worker FROM work WHERE id=?",(row["task"],)).fetchone()[0]
            if (not current or _scope(current,worker)!=_scope(row,worker) or
                    not w.execution.exception_applies(c,*_scope(row,worker),now=now)):
                c.execute("UPDATE approvals SET state='cancelled',changed=? WHERE id=? AND state='ready'",(now,row["id"]))
                return
        retry=c.execute("SELECT * FROM mail_retries WHERE approval=?",(row["id"],)).fetchone()
        if retry:
            if retry["due"]>now or row["state"]!="ready":
                return
            if (retry["payload_hash"]!=w.key(row["payload"]) or json.loads(row["payload"])["action"]!="email"
                or (row["task"] and not c.execute("""SELECT 1 FROM work WHERE id=? AND revision=?
                    AND status IN ('waiting','running') AND (expires IS NULL OR expires>?)""",
                    (row["task"],row["revision"],now)).fetchone())):
                c.execute("UPDATE approvals SET state='cancelled' WHERE id=? AND state='ready'",(row["id"],))
                return
        if not retry and w.continuity.conflict(c,w.continuity.keys(c,row["task"],json.loads(row["payload"])),row["id"]):
            c.execute("UPDATE approvals SET state='cancelled' WHERE id=? AND state='ready'",(row["id"],))
            return
        if not retry and row["task"] and w.goals.get(c,row["task"]):
            if not c.execute("SELECT 1 FROM approvals WHERE id=? AND state='ready' AND expires>?",(row["id"],time.time())).fetchone():
                return
            c.execute("SAVEPOINT claim_action")
            action_time=int(time.time())
            if (not w.goals.reserve(c,row,action_time) or
                (json.loads(row["payload"]).get("campaign") and not w.campaign.reserve(c,w,row,action_time))):
                c.execute("ROLLBACK TO claim_action")
                c.execute("UPDATE approvals SET state='cancelled' WHERE id=?",(row["id"],))
                return
        if not w.continuity.remember(c,row["id"],row["task"],json.loads(row["payload"]),now):
            c.execute("UPDATE approvals SET state='cancelled' WHERE id=? AND state='ready'",(row["id"],))
            return
        if not c.execute("UPDATE approvals SET state='sending',changed=? WHERE id=? AND state=? AND changed=?",
                    (now,row["id"],row["state"],row["changed"])).rowcount:
            return
    try:
        if row["state"]=="waiting" and now>row["expires"]+86400:
            raise ValueError()
        if retry and retry["ref"]:
            state,ref,msg=execute(w,row,verify_ref=retry["ref"])
        else:
            state,ref,msg=execute(w,row)
        if state=="waiting" and row["state"]=="waiting":
            msg=""
    except w.connected.MailRetry as failure:
        delays=(30,120,300)
        attempt=retry["attempt"] if retry else 0
        stamp=int(time.time())
        ref=(retry["ref"] if retry else None) or failure.ref
        if attempt<len(delays) and stamp+delays[attempt]<row["expires"]:
            with w.db() as c:
                if c.execute("""UPDATE approvals SET state='ready',changed=? WHERE id=?
                    AND state='sending' AND changed=?""",(stamp,row["id"],now)).rowcount:
                    c.execute("INSERT OR REPLACE INTO mail_retries VALUES(?,?,?,?,?)",
                              (row["id"],attempt+1,stamp+delays[attempt],ref,w.key(row["payload"])))
            return
        state,msg=(("uncertain","I couldn’t verify the sent copy. I won’t send another.") if ref
                   else ("held","The mail connection didn’t recover. I couldn’t send the email."))
    except w.site.HumanStep as step:
        with w.db() as c:
            if not c.execute("""UPDATE approvals SET state='interrupted',payload=NULL,preview=NULL,changed=?
                            WHERE id=? AND state='sending' AND changed=?""",(now,row["id"],now)).rowcount:return
            payload=json.loads(row["payload"])
            upload=payload["action"]=="web_form" and payload.get("cv_pdf")
            if payload["action"]=="job_portal" or upload:
                stamp=int(time.time())
                if w.campaign.wait_for_connection(w,c,row,step,stamp):return
                if upload:
                    w.goals.settle(c,w,row,"held",None,stamp)
                    return
            if not row["task"] or not w.resume.pause(w,c,row["task"],row["revision"],step,now):
                if row["task"]:
                    c.execute("UPDATE work SET status='blocked',due=NULL,summary=?,claim=NULL WHERE id=? AND revision=? AND status='waiting'",
                              (str(step),row["task"],row["revision"]))
                notice(w,c,"q",str(step),now,task=row["task"])
        return
    except w.site.Uncertain:
        with w.db() as c:
            c.execute("UPDATE site_checks SET due=? WHERE approval=?",(now+60,row["id"]))
        state,ref,msg="uncertain",None,"The site did not confirm the submission. I’ll recheck the receipt without sending another copy."
    except Exception:
        ref=(retry["ref"] if retry else None) or row["receipt"]
        state,msg="uncertain","I couldn’t verify the action. I’ve held retries to avoid duplicates."
    with w.db() as c:
        c.execute("DELETE FROM mail_retries WHERE approval=?",(row["id"],))
        c.execute("UPDATE approvals SET state=?,receipt=?,changed=? WHERE id=?",(state,ref,now,row["id"]))
        if state=="verified" and ref:
            w.continuity.track(c,row,json.loads(row["payload"]),now)
        w.goals.settle(c,w,row,state,ref,int(time.time()))
        if row["task"] and c.execute("SELECT 1 FROM proposal_delivery WHERE approval=?",(row["id"],)).fetchone():
            if state in ("accepted","verified"):
                c.execute("""UPDATE work SET due=? WHERE id=? AND status='waiting' AND revision=?
                    AND (cadence=0 OR id IN (SELECT task FROM goals WHERE automatic=1))""",
                    (int(time.time())+1,row["task"],row["revision"]))
                if json.loads(row["payload"]).get("action")!="email":
                    msg=""
            elif not w.goals.get(c,row["task"]):
                c.execute("UPDATE work SET status='blocked',due=NULL,claim=NULL WHERE id=? AND revision=? AND status='waiting'",
                          (row["task"],row["revision"]))
        if msg:
            notice(w,c,row["origin"],msg,now,task=row["task"])


def incoming_peers(w,now):
    with w.db() as c:
        peers=c.execute("SELECT * FROM peers WHERE expires>?",(now,)).fetchall()
    if not peers:
        return
    db=w.ROOT/"whatsapp/history.sqlite3"
    with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True) as history:
        for p in peers:
            rows=history.execute("""SELECT rowid,text FROM messages WHERE chat_id=? AND from_me=0 AND is_group=0
                  AND ts>? AND rowid>? ORDER BY rowid LIMIT 50""",(p["jid"],p["since"],int(p["cursor"] or 0))).fetchall()
            for idx,text in rows:
                with w.db() as c:
                    if not c.execute("UPDATE peers SET cursor=? WHERE jid=? AND since=? AND coalesce(cast(cursor as integer),0)<?",
                                     (str(idx),p["jid"],p["since"],idx)).rowcount:
                        continue
                    if re.fullmatch(r"Jarvis plan / (propose|accept|decline|cancel) / (meeting|meal|ride|workout) / \d{4}-\d\d-\d\d / (?:[01]\d|2[0-3]):[0-5]\d IST",text or ""):
                        notice(w,c,"q",p["label"]+" sent a scheduling response.\n"+text+"\nNo calendar changes made.",now)


def reconcile(w):
    # Only exact, recent outgoing copies count. Never retry to find out.
    now=int(time.time())
    with w.db() as c:
        staged=c.execute("""SELECT id,payload,origin FROM approvals
            WHERE state='uncertain' AND changed>? AND json_extract(payload,'$.action') IN ('send','coordinate')""",
            (now-86400,)).fetchall()
        posts=c.execute("""SELECT d.task,d.slot,d.target,w.origin FROM deliveries d JOIN work w ON w.id=d.task
            WHERE d.channel='whatsapp' AND d.status='uncertain' AND d.updated>?""",(now-86400,)).fetchall()
    if not (posts or staged):
        return
    import send_mcp
    for row in [*staged,*posts]:
        if "id" in row.keys():
            target=json.loads(row["payload"])["chat_id"]
            ident=row["id"]
        else:
            target=row["target"]
            ident=w.key(row["task"],row["slot"],target)
        result=send_mcp.check_receipt(target,ident)
        if not result.get("outgoing_history_match"):
            continue
        with w.db() as c:
            if "id" in row.keys():
                changed=c.execute("UPDATE approvals SET state='observed',receipt=?,changed=? WHERE id=? AND state='uncertain'",
                                  (result["message_id"],now,ident))
            else:
                changed=c.execute("""UPDATE deliveries SET status='observed',receipt=?,updated=? WHERE task=?
                    AND slot=? AND target=? AND channel='whatsapp' AND status='uncertain'""",
                    (result["message_id"],now,row["task"],row["slot"],target))
            if changed.rowcount:
                notice(w,c,row["origin"],"I found the outgoing WhatsApp copy. I haven’t sent another. Recipient delivery is still unconfirmed.",now)
