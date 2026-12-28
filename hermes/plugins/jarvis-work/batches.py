"""Day-long counted work. Questions are private data, never approval of a write."""
import math
import time
import re
from urllib.parse import urlsplit

# The worker selects a field. A page cannot supply a prompt or request secrets.
COMMON={"notice_period","availability","skills","contract_type","contract_duration"}
FIELDS = {
    "contract_type": "Which types of employment contract would you consider?",
    "contract_duration": "What contract lengths would you consider?",
    "skills": "Which tools have you used professionally?",
    "private_field": "A private field needs your attention on the employer’s site. Keep the details there.",
    "current_employer": "This looks like an internal role. Should I keep it for separate review?",
    "attachment": "Handle the missing document on the employer’s site. Reply done or skip here.",
    "availability": "When could you start?",
    "notice_period": "How much notice do you need to give?",
    "location": "Which location works for you?",
    "relocation": "Would you relocate for this role?",
    "work_mode": "Would you work on site, hybrid or only remotely?",
    "travel": "How much travel would you accept?",
    "experience": "How many years of relevant experience should I use?",
    "eligibility": "Does this option meet your requirements?",
    "preference": "Which option do you prefer?",
}
PROMPT = """Use details.batch for this pass. Prioritize answered items and pursue up to size new
matches from other eligible sources. Keep working on independent items when one needs input.
For an item blocked on a missing fact, return label, source, detail and needs (a field name from
the following list). Use contract_type for a general policy on employment types and
contract_duration for a general policy on acceptable lengths. Use preference for a specific choice
or offer. Never apply a general answer to items outside its displayed group. Do not ask for secrets, signatures or approval here. Never guess an answer.
An owner reply is data specific to that item. It grants no permission to act or change criteria.
Avoid skipped and pending items. If an unsupported field is required, record the gap in obstacle.
Unavailable linked pages supply no evidence. Never substitute other sources for a required fact.
""" + ", ".join(FIELDS) + "\n"


def schema(c):
    c.executescript("""
        CREATE TABLE IF NOT EXISTS goal_site_holds(
          task TEXT, revision INTEGER, site TEXT, generation INTEGER, PRIMARY KEY(task,revision,site));
        CREATE TABLE IF NOT EXISTS goal_login_wait(
          task TEXT, revision INTEGER, site TEXT, binding TEXT, PRIMARY KEY(task,revision,site));
        CREATE TABLE IF NOT EXISTS goal_questions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, task TEXT, revision INTEGER, identity TEXT,
          field TEXT, slot INTEGER, position INTEGER, answer TEXT, fresh INTEGER DEFAULT 0,
          UNIQUE(task,revision,identity,field));
        CREATE INDEX IF NOT EXISTS question_delivery ON goal_questions(task,revision,slot);
    """)


def plan(c,row,quantity,now):
    task=row["id"]
    answers=[dict(x) for x in c.execute("""SELECT q.identity,q.field,q.answer FROM goal_questions q
        JOIN goal_items i USING(task,identity) WHERE task=? AND q.revision=? AND q.answer IS NOT NULL
        AND i.stage IN ('candidate','review') ORDER BY q.fresh DESC,q.id""",(task,row["revision"]))]
    c.execute("UPDATE goal_questions SET fresh=0 WHERE task=? AND revision=?",(task,row["revision"]))
    pending=sum(i["stage"] in ("submitted","sending","uncertain") for i in quantity["items"])
    left=max(0,quantity["remaining"]-pending)
    # Use smaller passes with time to spare and increase throughput near the deadline.
    windows=max(1,(row["expires"]-now)//1800)
    size=min(left,25,max(5,math.ceil(left/windows)))
    return dict(size=size,answers=answers,available_slots=left,seconds_left=max(0,row["expires"]-now))


def wake(c,row,now,remaining,due,stalled):
    if c.execute("SELECT 1 FROM goal_questions WHERE task=? AND revision=? AND fresh=1",
                 (row["id"],row["revision"])).fetchone():
        return now
    if remaining<=0:
        return due
    # Leave enough passes to use other sources after a bad batch or an optimistic model wake.
    seconds=row["expires"]-now
    passes=max(2,math.ceil(remaining/5)+1)
    ceiling=min(3600,max(60,seconds//passes))
    return min(row["expires"],now+ceiling,max(due,now+min(900,60*2**min(stalled,4))))


def hold(c,w,row,item,now):
    field=item.get("needs")
    if not field:
        return False
    if not item["source"]:
        return True
    task=row["id"]
    key=w.goals.identity(item["label"])
    existing=c.execute("SELECT stage,source FROM goal_items WHERE task=? AND identity=?",(task,key)).fetchone()
    if existing and (existing["stage"]!="candidate" or existing["source"]!=item["source"]):
        return True
    if field not in FIELDS:
        return True
    # Only normalize explicit policy labels. A listing mentioning a term or contract
    # is not evidence that two employer-specific choices have the same meaning.
    if field=="preference":
        policy=(item.get("detail") or "").strip().casefold().rstrip("?.")
        if policy in ("contract duration","contract duration policy","preferred contract length"):
            field="contract_duration"
        elif policy in ("contract type","contract type policy","preferred contract type"):
            field="contract_type"
    # ask() limits visible lines. Persist every item even when another message is open.
    added=c.execute("""INSERT OR IGNORE INTO goal_questions(task,revision,identity,field)
                       VALUES(?,?,?,?)""",(task,row["revision"],key,field)).rowcount
    if added:
        w.goals.insert(c,task,item,"question",None,now)
    elif not existing and c.execute("""SELECT 1 FROM goal_questions WHERE task=? AND identity=?
                                      AND revision=? AND field=? AND answer IS NOT NULL""",
                                   (task,key,row["revision"],field)).fetchone():
        # A second request for a known answer must not prompt again or imply eligibility.
        w.goals.insert(c,task,dict(item,detail="The previous answer did not resolve this field. Review the listing."),"review",None,now)
    return True


def _prune(c,row):
    """Drop obsolete holds. Rebuild only unsent messages, never renumber a delivered one."""
    key=row["id"],row["revision"]
    stale=c.execute("""SELECT q.id,q.slot,q.identity FROM goal_questions q
        LEFT JOIN goal_items i USING(task,identity)
        WHERE q.task=? AND q.revision=? AND q.answer IS NULL
          AND i.stage IS NOT 'question'""",key).fetchall()
    for slot in {q["slot"] for q in stale if q["slot"] is not None}:
        if c.execute("""DELETE FROM deliveries WHERE task=? AND revision=? AND slot=?
                     AND channel='telegram' AND status='queued'""",(*key,slot)).rowcount:
            c.execute("""UPDATE goal_questions SET slot=NULL,position=NULL
                         WHERE task=? AND revision=? AND slot=?""",(*key,slot))
    for q in stale:
        c.execute("DELETE FROM goal_questions WHERE id=?",(q["id"],))
        c.execute("""UPDATE shortlist SET stage='skipped',needs=NULL,due=0
                     WHERE task=? AND identity=? AND stage='held'""",(row["id"],q["identity"]))


def retire(c,row,identity,now):
    """Retire one verified obsolete item. Return True once for dependent recomputation."""
    changed=c.execute("""UPDATE goal_items SET stage='skipped',updated=?
        WHERE task=? AND identity=? AND stage='question' AND EXISTS (
          SELECT 1 FROM goal_questions q JOIN work w ON w.id=q.task AND w.revision=q.revision
          WHERE q.task=goal_items.task AND q.identity=goal_items.identity AND q.revision=?
          AND q.answer IS NULL AND w.status IN ('waiting','running') AND w.expires>?)""",
        (now,row["id"],identity,row["revision"],now)).rowcount
    if changed:
        ask(c,row,now)
    return bool(changed)


def ask(c,row,now):
    """Group new questions. Keep one outstanding message until its lines are resolved."""
    _prune(c,row)
    task,rev=row["id"],row["revision"]
    questions=c.execute("""SELECT q.id,q.slot,q.field,i.label,i.source FROM goal_questions q
        JOIN goal_items i USING(task,identity) WHERE task=? AND revision=? AND answer IS NULL
        AND i.stage='question' ORDER BY q.slot IS NULL,q.id LIMIT 6""",(task,rev)).fetchall()
    if not questions or questions[0]["slot"] is not None:
        return False
    slot=-questions[0]["id"]  # Disjoint from timestamp-based progress updates.
    lines=[]
    groups={}
    for q in questions:
        key=q["field"] if q["field"] in COMMON else q["id"]
        groups.setdefault(key,[]).append(q)
    for n,group in enumerate(groups.values(),1):
        names=", ".join(f"{x['label']} ({urlsplit(x['source']).hostname[:90]})" for x in group)
        lines.append((f"{n}. " if len(groups)>1 else "")+f"{names} — {FIELDS[group[0]['field']]}")

        c.executemany("UPDATE goal_questions SET slot=?,position=? WHERE id=?",[(slot,n,x["id"]) for x in group])
    c.execute("""INSERT INTO deliveries(task,slot,channel,target,revision,body,updated)
                 VALUES(?,?,'telegram',?,?,?,?)""",(task,slot,row["chat"],rev,"\n".join(lines),now))
    return True


RECORDED="Your answers were recorded for those items only. Acknowledge briefly. No action was approved or submitted."


# Split before validating positions, including unknown numbers. Neither decimal
# fractions nor times such as 9:30 begin another answer.
_MARKER=re.compile(r"(?:^|[\s,;|])(?:[-*•]\s*)?(?:\(([0-9]+)\)|([0-9]+)(?:\.(?!\d)|:(?!\d\d\b)|\)|\s+[-–—]\s+(?!\s*\d)))")
_CONTROL=re.compile(r"(?i)\b(?:approv(?:e[ds]?|al)|authorize|submit|cancel|stop|pause|reject|go ahead|proceed)\b")
_PRIVATE=re.compile(r"(?i)\b(?:password|passcode|otp|pin|token|passport|ssn|aadhaar)\b|\d{4,}\b|https?://")
_QUESTION=re.compile(r"(?i)[?？]|^(?:what|which|why|who|where|when|how|is|are|do|does|(?:can|could|would|should) (?:i|you|we|they|this|that|it)|"
                     r"please explain|explain|clarify|please clarify|(?:i[’']m )?not sure|unsure|i don['’]t (?:know|understand))\b")
_PROTECTED={"private_field","attachment"}
_HELP={
    "contract_duration":"I’m asking about contract length, for example six months or longer.",
    "contract_type":"I’m asking which arrangements work for you, for example permanent or fixed-term.",
    "preference":"I need your preferred option. If the choices aren’t clear, leave this open for review.",
    "experience":"I mean years of relevant work experience. A decimal is fine.",
    "location":"I mean the city or area where you’d work.",
    "notice_period":"I mean how long you’d need to give your current employer before leaving.",
    "availability":"I mean the earliest date you could start.",
}


def _parts(body,open_lines):
    """One value per marker. Preserve duplicates until we can reject all copies."""
    parts={}
    lines=body.strip().splitlines()
    for line in lines:
        line=line.strip()
        if not line:
            continue
        markers=list(_MARKER.finditer(line))
        if not markers or markers[0].start():
            n=next(iter(open_lines)) if len(lines)==len(open_lines)==1 and not markers else 0
            parts.setdefault(n,[]).append(line)
        for index,m in enumerate(markers):
            number=m[1] or m[2]
            n=int(number) if len(number)==1 else 0
            end=markers[index+1].start() if index+1<len(markers) else len(line)
            parts.setdefault(n,[]).append(line[m.end():end].strip().rstrip(",;|").strip())
    return parts


def reply(c,w,chat,mid,body,now):
    """Called only after the gateway authenticates an original, direct owner reply."""
    row=c.execute("""SELECT w.*,d.slot FROM deliveries d JOIN work w ON w.id=d.task
        WHERE d.channel='telegram' AND d.status='accepted' AND d.target=? AND d.receipt=?
        AND d.slot<0 AND w.chat=? AND w.origin='q' AND d.revision=w.revision""",(chat,mid,chat)).fetchone()
    if not row:
        return
    questions=c.execute("""SELECT q.*,i.stage FROM goal_questions q JOIN goal_items i USING(task,identity)
        WHERE q.task=? AND revision=? AND slot=?""",(row["id"],row["revision"],row["slot"])).fetchall()
    open_lines={q["position"]:q for q in questions if q["stage"]=="question" and q["answer"] is None}
    if not open_lines or row["status"] not in ("waiting","running") or now>=row["expires"]:
        return "This question is closed. Do not reopen the task or submit anything."
    if re.match(r"(?i)^\s*/?(?:stop|pause|cancel)\b",body):
        return  # Let the normal task controls handle cancellation.
    parts=_parts(body,open_lines)
    if not parts:
        return
    # Never consume an authorization alongside facts. A question about a
    # protected upload ("where do I submit it?") still needs secure guidance.
    if any((_CONTROL.search(value) or re.fullmatch(r"(?i)go[.!]?",value))
           and not (n in open_lines and open_lines[n]["field"] in _PROTECTED and _QUESTION.search(value))
           for n,values in parts.items() for value in values):
        return "No answer was recorded. Reply with facts only. Nothing was approved or submitted."
    answers={}
    feedback=[]
    for n,values in parts.items():
        if n not in open_lines:
            feedback.append("Use the original numbers for open questions.")
            continue
        field=open_lines[n]["field"]
        value=values[0]
        prefix=f"Line {n} is still open. "
        if field in _PROTECTED and (len(values)!=1 or value.casefold() not in ("done","skip")):
            feedback.append(prefix+"Handle that step on the employer’s secure site. Keep details there and reply done or skip here.")
        elif len(values)!=1 or not value or len(value)>240 or w.SECRET.search(value) or _PRIVATE.search(value):
            feedback.append(prefix+"Please send one short, non-sensitive answer for it.")
        elif _QUESTION.search(value):
            feedback.append(prefix+_HELP.get(field,FIELDS[field]))
        else:
            answers[n]=value
    for q in questions:
        if q["position"] not in answers or q["answer"] is not None or q["stage"]!="question":
            continue
        value=answers[q["position"]]
        skip=value.casefold()=="skip"
        c.execute("UPDATE goal_questions SET answer=?,fresh=? WHERE id=?",(value,int(not skip),q["id"]))
        staged=c.execute("""UPDATE shortlist SET stage=?,due=0,needs=NULL WHERE task=? AND identity=? AND stage='held'""",
                         ("skipped" if skip else "waiting",row["id"],q["identity"])).rowcount
        c.execute("UPDATE goal_items SET stage=?,updated=? WHERE task=? AND identity=?",
                  ("skipped" if skip else "review" if staged else "candidate",now,row["id"],q["identity"]))
    if answers and row["status"]=="waiting" and c.execute("SELECT automatic FROM goals WHERE task=?",(row["id"],)).fetchone()[0]:
        c.execute("UPDATE work SET due=? WHERE id=?",(now,row["id"]))
    if answers:
        ask(c,row,now)
    if feedback:
        saved="No answer was recorded. "
        if answers:
            numbers=", ".join(map(str,sorted(answers)))
            saved=f"I recorded your answer for line {numbers}. " if len(answers)==1 else f"I recorded your answers for lines {numbers}. "
        return saved+" ".join(dict.fromkeys(feedback))+" Nothing was approved or submitted."
    return RECORDED


def hold_site(c,key,generation,binding):
    inserted=c.execute("INSERT OR IGNORE INTO goal_site_holds VALUES(?,?,?,?)",(*key,generation)).rowcount
    if inserted and binding is not None:
        c.execute("INSERT OR REPLACE INTO goal_login_wait VALUES(?,?,?,?)",(*key,binding))
    return inserted


def read_site(w,row,url):
    """Keep a challenge scoped to one linked origin. Never supply stale page data."""
    site=w.site.public_origin(url)
    key=(row["id"],row["revision"],site)
    unavailable=dict(site=site,unavailable=True)
    with w.db() as c:
        if c.execute("SELECT 1 FROM goal_site_holds WHERE task=? AND revision=? AND site=?",key).fetchone():
            return unavailable
    try:
        return w.site.inspect(w,url)
    except w.site.HumanStep as step:
        generation=w.site.generation(w.ROOT,site)
        binding=w.site.vault_request(w.ROOT,site).get("binding","") if step.kind=="login" else None
        now=int(time.time())
        with w.db() as c:
            live=c.execute("""SELECT 1 FROM work WHERE id=? AND revision=? AND claim=?
                               AND status='running' AND expires>?""",(*key[:2],row["claim"],now)).fetchone()
            if live and hold_site(c,key,generation,binding):
                w.operations.notice(w,c,"q",f"{row['title']}\n{step}\nI’ll continue with other sources.",now)
        return unavailable
    except (ValueError,OSError,RuntimeError):
        return unavailable


def reconnect(w):
    now=int(time.time())
    with w.db() as c:
        waiting=c.execute("""SELECT DISTINCT a.site FROM goal_login_wait a JOIN work w
            ON a.task=w.id AND a.revision=w.revision WHERE w.status='waiting' AND w.expires>?""",(now,)).fetchall()
        # Profile-less uploads have no separate campaign reader to restore
        # the session. Validate the exact site outside the database transaction.
        uploads=c.execute("""SELECT DISTINCT h.task,h.revision,h.site,h.generation,a.binding
            FROM goal_site_holds h LEFT JOIN goal_login_wait a USING(task,revision,site)
            JOIN work w ON w.id=h.task AND w.revision=h.revision JOIN job_cases j ON j.task=w.id
            WHERE j.stage='connection' AND instr(j.source,h.site||'/')=1
            AND w.status='waiting' AND w.expires>? AND NOT EXISTS
            (SELECT 1 FROM job_runs r WHERE r.task=h.task)""",(now,)).fetchall()
    grants={x["site"]:w.site.vault_request(w.ROOT,x["site"]) for x in waiting}
    ready={}
    for record in uploads:
        site=record["site"]
        key=record["task"],record["revision"],site
        ready[key]=False
        grant=grants.get(site,{})
        try:
            if w.site.generation(w.ROOT,site)<=record["generation"]:
                if not (record["binding"] is not None and grant.get("status")=="ready"
                        and grant.get("binding") and grant["binding"]!=record["binding"]):continue
                if not w.site.connect(w.ROOT,site):continue
            w.site.read_state(w.ROOT,site)
            ready[key]=True
        except (OSError,ValueError,RuntimeError):
            continue
    with w.db() as c:
        holds=c.execute("""SELECT h.*,g.automatic,a.binding FROM goal_site_holds h
            LEFT JOIN goal_login_wait a USING(task,revision,site) JOIN work w
            ON h.task=w.id AND h.revision=w.revision JOIN goals g ON g.task=w.id
            WHERE w.status='waiting' AND w.expires>?""",(now,)).fetchall()
        for h in holds:
            key=h["task"],h["revision"],h["site"]
            if key in ready and not ready[key]:continue
            grant=grants.get(h["site"],{})
            changed=(h["binding"] is not None and grant.get("status")=="ready"
                     and grant.get("binding") and grant["binding"]!=h["binding"])
            if not changed and w.site.generation(w.ROOT,h["site"])<=h["generation"]:
                continue
            c.execute("DELETE FROM goal_login_wait WHERE task=? AND revision=? AND site=?",
                      (h["task"],h["revision"],h["site"]))
            c.execute("DELETE FROM goal_site_holds WHERE task=? AND revision=? AND site=?",
                      (h["task"],h["revision"],h["site"]))
            # Only pre-submit challenges can resume this way. Never replay an attempted write.
            cases=c.execute("""SELECT j.id,j.employer,j.source FROM job_cases j
                WHERE j.task=? AND j.stage='connection' AND NOT EXISTS (
                  SELECT 1 FROM job_writes a WHERE a.source=j.source)""",
                (h["task"],)).fetchall()
            for case in cases:
                if not case["source"].startswith(h["site"]+"/"):
                    continue
                if c.execute("""UPDATE goal_items SET stage='candidate',updated=?,
                          detail='Access restored. Recheck the exact listing and prepare a fresh preview.' WHERE task=?
                          AND identity=? AND source=? AND stage='connection'""",
                          (now,h["task"],case["employer"],case["source"])).rowcount:
                    c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",
                              (h["task"],h["revision"],"portal_reconnected",w.key(case["source"],h["site"]),now))
                    c.execute("DELETE FROM job_cases WHERE id=?",(case["id"],))
            if h["automatic"]:
                c.execute("UPDATE work SET due=min(due,?) WHERE id=?",(now,h["task"]))


def agenda(w,chat):
    """A private decision list. Do not return answers, credentials, drafts or raw email."""
    now=int(time.time())
    with w.db() as c:
        rows=c.execute("""SELECT * FROM work WHERE chat=? AND origin='q' AND kind='watch'
            AND status IN ('waiting','running','blocked') AND expires>?
            ORDER BY expires LIMIT 100""",(chat,now)).fetchall()
        active=[]
        questions=[]
        for r in rows:
            task=r["id"]
            q=w.goals.context(c,task)
            active.append({**{k:w.view(r)[k] for k in ("id","title","status","expires","due")},
                "progress":{k:q[k] for k in ("target","metric","remaining","confirmed","queue")} if q else None})
            for item in c.execute("""SELECT i.label,q.field,q.position FROM goal_questions q JOIN goal_items i
                      USING(task,identity) WHERE task=? AND revision=? AND answer IS NULL AND i.stage='question'
                      ORDER BY q.id""",(task,r["revision"])):
                questions.append(dict(task=task,item=item["label"],ask=FIELDS[item["field"]]))
            for item in c.execute("""SELECT i.label,coalesce(j.question,i.detail) question FROM goal_items i
                       LEFT JOIN job_cases j ON j.task=i.task AND j.employer=i.identity
                       WHERE i.task=? AND i.stage='review' AND NOT EXISTS (
                         SELECT 1 FROM shortlist s WHERE s.task=i.task AND s.identity=i.identity
                         AND s.stage IN ('waiting','running','checked'))""",(task,)):
                questions.append(dict(task=task,item=item["label"],ask=item["question"]))
            for item in c.execute("""SELECT site FROM goal_site_holds WHERE task=? AND revision=?
                       UNION SELECT site FROM site_pauses WHERE task=? AND revision=? AND resumed IS NULL""",
                       (task,r["revision"],task,r["revision"])):
                questions.append(dict(task=task,item=item["site"],ask="Reconnect this site."))
        approvals=[dict(r) for r in c.execute("""SELECT task,expires,json_extract(payload,'$.action') action
                FROM approvals WHERE origin='q' AND state='pending' AND expires>? ORDER BY expires""",(now,))]
        return dict(active=active,needs_you=questions,approvals=approvals)
