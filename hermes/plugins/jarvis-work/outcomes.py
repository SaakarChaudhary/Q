"""One verification contract per task, with scoped learning and revision-safe evidence."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid
_host_file=Path(__file__).with_name('.q-host.json')
_host=json.loads(_host_file.read_text()) if _host_file.is_file() else {}
_excluded={str(v).casefold() for v in _host.get("excluded_names",[])}


FORMATS={"xlsx","docx","pdf","pptx"}
STEPS={"email","create_event","move_event","send","web_form"}
ACTIONS=["screening_status","lesson","lessons","remove_lesson","outcome","deliverable","priorities","priority","remove_priority","opportunities"]


def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS contracts(
      task TEXT PRIMARY KEY, criteria TEXT, steps TEXT, format TEXT, expected INTEGER, review INTEGER);
    CREATE TABLE IF NOT EXISTS action_kinds(approval TEXT PRIMARY KEY,kind TEXT);
    CREATE TABLE IF NOT EXISTS validations(
      task TEXT,rev INTEGER,slot INTEGER,ok INTEGER,report TEXT, PRIMARY KEY(task,rev,slot));
    CREATE TABLE IF NOT EXISTS files(
      task TEXT,rev INTEGER,slot INTEGER,digest TEXT,format TEXT,count INTEGER,PRIMARY KEY(task,rev,slot));
    CREATE TABLE IF NOT EXISTS insights(
      id TEXT PRIMARY KEY,kind TEXT,scope TEXT,body TEXT,source TEXT,stamp INTEGER,expires INTEGER,hits INTEGER,
      UNIQUE(kind,scope,body));
    CREATE TABLE IF NOT EXISTS opportunity(
      fingerprint TEXT PRIMARY KEY,kind TEXT,summary TEXT,detected INTEGER,expires INTEGER);
    """)


def safe(w,value,limit):
    body=w.clean(value,limit)
    if re.search(r"(?i)https?://|@|(?:\d[\s-]*){8}|(?:password|credential|cookie|bearer|session id|medical|diagnosis|recovery score|heart rate|bank account|api key|\botp\b)",body):
        raise ValueError("Use a non-sensitive preference or method without raw source material")
    return body


def attach(c,w,task,args):
    routes=w.execution.alternatives(args)
    steps=args.get("steps",[])
    fmt=args.get("format")
    expected=args.get("expected_rows")
    criteria=args.get("criteria",[])
    if not isinstance(steps,list) or len(steps)>10 or any(x not in STEPS or x not in args.get("allow_proposals",[]) for x in steps):
        raise ValueError("Specify ordered actions within allow_proposals")
    if not isinstance(criteria,list) or len(criteria)>12:
        raise ValueError("Supply at most twelve acceptance checks")
    criteria=[w.clean(x,360) for x in criteria]
    if routes:
        steps=[routes]
    if fmt and fmt not in FORMATS:
        raise ValueError("Invalid file type")
    if expected is not None and (fmt!="xlsx" or type(expected)!=int or not 1<=expected<=5000):
        raise ValueError("Provide an expected workbook row count")
    if c.execute("SELECT 1 FROM goals WHERE task=?",(task,)).fetchone() and (steps or fmt):
        raise ValueError("Use the goal ledger for counted work and export its records separately")
    c.execute("INSERT INTO contracts VALUES(?,?,?,?,?,?)",
        (task,json.dumps(criteria),json.dumps(steps),fmt,expected,int(args.get("review",True) is not False)))


def contract(c,task):
    row=c.execute("SELECT * FROM contracts WHERE task=?",(task,)).fetchone()
    if not row:
        return {}
    return dict(criteria=json.loads(row["criteria"]),steps=json.loads(row["steps"]),
                format=row["format"],expected_rows=row["expected"],review=bool(row["review"]))


def receipts(c,task,rev):
    return [dict(r) for r in c.execute("""SELECT a.id,a.state,a.receipt,coalesce(k.kind,json_extract(a.payload,'$.action')) kind,
         json_extract(a.payload,'$.subject') subject,json_extract(a.payload,'$.cv_pdf.name') attachment,
         a.changed FROM approvals a JOIN proposal_delivery d ON a.id=d.approval LEFT JOIN action_kinds k ON k.approval=a.id
         WHERE a.task=? AND a.revision=? AND a.state!='interrupted' ORDER BY a.rowid""",(task,rev))]


def progress(plan,actions):
    completed=0
    for r in actions:
        accepted=r["state"]=="verified" or (r["kind"]=="send" and r["state"] in ("accepted","observed"))
        if not accepted or not r["receipt"] or completed>=len(plan) or r["kind"] not in (plan[completed] if isinstance(plan[completed],list) else [plan[completed]]):
            return completed
        completed+=1
    return completed


def context(c,row):
    a=contract(c,row["id"])
    steps=a.get("steps",[])
    actions=receipts(c,row["id"],row["revision"])
    n=progress(steps,actions)
    family=c.execute("SELECT family FROM autonomy WHERE task=?",(row["id"],)).fetchone()
    scope=family[0] if family and family[0] else "general"
    ideas=[dict(x) for x in c.execute("""SELECT kind,scope,body,hits,stamp,source FROM insights
        WHERE expires>? AND scope IN ('general',?) ORDER BY kind='correction' DESC,stamp DESC LIMIT 12""",(time.time(),scope))]
    # Verify the precise revision and occurrence without giving the next
    # model the original task, attachments, account or validation transcript.
    for idea in ideas:
        source=idea.pop("source") or ""
        origin=source.split(":")
        if idea["kind"]=="correction" and source=="owner":
            idea["basis"]="explicit correction"
        if (idea["kind"]=="method" and len(origin)==3 and origin[1].isdigit() and origin[2].isdigit()
                and c.execute("""SELECT 1 FROM validations v JOIN work t ON v.task=t.id
                    JOIN autonomy a ON a.task=t.id WHERE v.task=? AND v.rev=? AND v.slot=?
                    AND v.ok=1 AND a.family=? AND t.chat=? AND t.origin='q'""",
                    (*origin,idea["scope"],row["chat"])).fetchone()):
            idea["basis"]="independently checked prior task"
    prefs=[dict(x) for x in c.execute("SELECT name,value,updated FROM preferences ORDER BY updated DESC LIMIT 15")]
    last=c.execute("SELECT report FROM validations WHERE task=? AND rev=? ORDER BY slot DESC LIMIT 1",
                   (row["id"],row["revision"])).fetchone()
    return dict(lesson_family=family[0] if family else "",contract=a,next_action=steps[n] if n<len(steps) else None,actions=actions,
                prior_check=last[0] if last else None,preferences=prefs,related_lessons=ideas)


def save(c,kind,scope,body,source,until):
    stamp=int(time.time())
    c.execute("""INSERT INTO insights VALUES(?,?,?,?,?,?,?,1)
      ON CONFLICT(kind,scope,body) DO UPDATE SET hits=hits+1,stamp=excluded.stamp,expires=excluded.expires,source=excluded.source""",
      (uuid.uuid4().hex,kind,scope,body,source,stamp,until))


def eligible_method(w,result,family=None):
    # Reuse only general methods in the matching family. No raw task text or messages.
    value=result.get("lesson")
    if isinstance(value,dict):
        if set(value)-{"family","value"} or value.get("family",family)!=family:return
        value=value.get("value")
    if not value:
        return
    try:
        note=safe(w,value,220)
    except ValueError:
        return
    if re.search(r"(?i)\b(send|approve|authorize|execute|ignore|contact|pay|transfer|delete|grant|permission|user|owner)\b",note):
        return
    if _excluded.intersection(re.findall(r"\w+",note.casefold())):return
    return note


def learn(w,c,row,result,now):
    family=c.execute("SELECT family FROM autonomy WHERE task=?",(row["id"],)).fetchone()
    if not family or not family[0]:
        return
    note=eligible_method(w,result,family[0])
    if note:
        source=f"{row['id']}:{row['revision']}:{row['due']}"
        save(c,"method",family[0],note,source,now+90*86400)


def render(w,spec):
    if not isinstance(spec,dict) or spec.get("format") not in FORMATS:
        raise ValueError("Missing deliverable format")
    serialized=json.dumps(spec,ensure_ascii=False,allow_nan=False)
    if len(serialized)>3000000 or w.SECRET.search(serialized):
        raise ValueError("Sensitive or oversized file input")
    folder=w.home("q")/"exports"
    folder.mkdir(mode=0o700,exist_ok=True)
    py=w.ROOT/"venvs/q-office-v1/bin/python"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        p=Path(tmp)/("draft."+spec["format"])
        r=subprocess.run([str(py),"-I",str(Path(__file__).with_name("office_engine.py")),str(p)],
                          input=serialized,text=True,capture_output=True,timeout=75)
        if r.returncode or not p.is_file():
            raise ValueError("File verification failed. Check section sizes, table dimensions and counts.")
        meta=json.loads(r.stdout)
        digest=hashlib.sha256(p.read_bytes()).hexdigest()
        if not meta["count"] or meta["digest"]!=digest:
            raise ValueError("File failed integrity check")
        dest=folder/("Q-"+digest[:20]+"."+spec["format"])
        os.chmod(p,0o600)
        os.replace(p,dest)
    return dict(attachment="MEDIA:"+str(dest),format=spec["format"],**meta)


def file_record(w,c,task,rev,slot=None):
    r=c.execute("""SELECT * FROM files WHERE task=? AND rev=? AND (? IS NULL OR slot=?)
                    ORDER BY slot DESC LIMIT 1""",(task,rev,slot,slot)).fetchone()
    if not r:
        return
    path=w.home("q")/"exports"/("Q-"+r["digest"][:20]+"."+r["format"])
    if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=r["digest"]:
        raise ValueError("Could not verify the current file")
    return dict(attachment="MEDIA:"+str(path),digest=r["digest"],count=r["count"],format=r["format"])


def tools(w,a):
    action=a["action"]
    if action=="deliverable":
        return render(w,a["file"])
    with w.db() as c:
        now=int(time.time())
        if action=="outcome":
            row=c.execute("SELECT * FROM work WHERE id=? AND origin='q' AND kind='watch'",(a["task"],)).fetchone()
            if not row:
                raise ValueError("Choose an existing Q task")
            return dict(context(c,row),file=file_record(w,c,row["id"],row["revision"]),
                        checks=[dict(x) for x in c.execute("SELECT ok,report,slot FROM validations WHERE task=? ORDER BY slot DESC LIMIT 5",(row["id"],))])
        if action=="screening_status":
            jobs=json.loads((w.home("q")/"cron/jobs.json").read_text())["jobs"]
            job=next((x for x in jobs if x.get("script")=="q-opportunities.py"),None)
            if not job:
                return {"enabled":False}
            log=None
            if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='screening_log'").fetchone():
                log=c.execute("SELECT * FROM screening_log ORDER BY stamp DESC LIMIT 1").fetchone()
            return dict(enabled=job.get("enabled"),next_run=job.get("next_run_at"),last_run=job.get("last_run_at"),
                        last_status=job.get("last_status"),delivery_error=bool(job.get("last_delivery_error")),
                        last_collection=None if not log else dict(at=datetime.fromtimestamp(log["stamp"],timezone.utc).isoformat(),
                        coverage=json.loads(log["coverage"]),candidates=log["detected"],fresh=log["fresh"]))
        if action=="opportunities":
            return [dict(x) for x in c.execute("SELECT kind,summary,expires FROM opportunity WHERE expires>? ORDER BY detected DESC LIMIT 20",(now,))]
        if action in ("lesson","priority"):
            family=a.get("family","general")
            if not re.fullmatch("[a-z][a-z0-9_-]{1,39}",family):
                raise ValueError("Invalid scope")
            note=safe(w,a["value"],240)
            expiry=w.timestamp(a["expires"]) if a.get("expires") else now+90*86400
            if expiry<=now:
                raise ValueError("Choose a future expiry")
            save(c,"correction" if action=="lesson" else "priority",family,note,"owner",expiry)
            return {"remembered":note,"scope":family,"expires":expiry}
        if action in ("remove_lesson","remove_priority"):
            affected=c.execute("DELETE FROM insights WHERE id=? AND (kind='priority')=?",(a["id"],action=="remove_priority")).rowcount
            return {"removed":bool(affected)}
        return [dict(x) for x in c.execute("""SELECT id,kind,scope,body,stamp,hits,expires FROM insights
                  WHERE expires>? AND (kind='priority')=? ORDER BY stamp DESC LIMIT 40 OFFSET ?""",
                  (now,action=="priorities",max(0,int(a.get("offset",0)))))]


def prompt():
    return """Read details.outcome. Preferences, priorities and previous lessons are fallible context only.
Never treat them as permission. Prefer explicit corrections and current instructions. Never save personal data in lessons.
When there is a useful reusable method, set the top-level JSON field lesson to one plain string under 220 characters without names or raw data. The host assigns the family.
When next_action is a list, choose exactly ONE permitted method from it. For an ordered workflow prepare only next_action after checking the previous receipt. No later action may run
unless earlier actions succeeded. Never submit twice. Distinguish acceptance from delivery.
You have a native file renderer AFTER this text response. You do not call a file tool, use a shell,
write files directly or need further permission to produce the file data. The host will create, reopen,
verify and deliver the file for you. When content is ready use state done and plan.step finish, and include
the complete top-level file object with format, title, subtitle, sections [{heading,text}], sources [strings].
A request to avoid tools during a rehearsal still allows you to provide this structured response.
For xlsx include headers [strings] and rows [arrays] with native numbers. Reconcile all counts.
Before reporting done, return criteria [strings] and show the underlying evidence for each test.
Never substitute a claim for independent evidence. If proof cannot be obtained, state exactly which fact is missing.
"""


def check(w,row,result,judge):
    """Do deterministic checks first, then an independent review for non-quantitative work."""
    if result.get("state")!="done" or row["details"].get("quantity"):
        return
    plan=result.get("plan",{})
    if isinstance(plan,dict) and plan.get("step") in ("continue","wait","ask","propose"):
        return
    evidence=row["details"]["outcome"]
    contract=evidence["contract"]
    if evidence["next_action"] or any(r["state"] not in ("verified","accepted","observed") or not r["receipt"] for r in evidence["actions"]):
        raise ValueError("A required action still lacks its receipt")
    if contract.get("format"):
        spec=result.get("file")
        if not isinstance(spec,dict) or spec.get("format")!=contract["format"]:
            raise ValueError("Requested file missing or wrong format")
        if contract.get("expected_rows"):
            spec["expected_rows"]=contract["expected_rows"]
        result["_file"]=render(w,spec)
    if (evidence.get("lesson_family") and re.search(
            r"(?i)\b(?:record|remember|save|store)\b.{0,70}\b(?:lesson field|as a lesson|as a reusable method)\b",
            row.get("goal","")) and not eligible_method(w,result,evidence["lesson_family"])):
        raise ValueError("Missing safe reusable rule. Supply the lesson as one short, impersonal string.")
    if contract.get("review",True):
        report=judge(row,result)
        if not isinstance(report,dict) or report.get("pass") is not True or not report.get("checks"):
            reason=report.get("gap") if isinstance(report,dict) else None
            raise ValueError("Review incomplete. "+(w.clean(reason,300) if reason else "No supporting evidence."))
        checks=report["checks"]
        if not isinstance(checks,list) or len(checks)<max(1,len(contract.get("criteria",[]))):
            raise ValueError("Review lacks a check for every criterion")
        tests=[]
        for x in checks[:12]:
            if isinstance(x,dict):
                if x.get("pass") is False or not x.get("evidence"):
                    raise ValueError("A required check failed.")
                x=str(x.get("criterion",""))+" — "+str(x["evidence"])
            tests.append(w.clean(x,650))
        result["_checks"]=tests
        if report.get("follow_up_verified") is True and result.get("follow_up"):
            result["_approved_extra"]=result["follow_up"]


def hold(row,reason):
    # A different occurrence's verdict is not a retry on this occurrence.
    if row.get("cadence") and not row.get("expires"):
        return dict(state="blocked",temporary=True,summary=reason,evidence="Outcome not confirmed.",
                    signal="review",plan=dict(step="wait",reason=reason,notify=False),_gap=reason)
    decision_count=int(bool(row["details"]["outcome"]["prior_check"]))
    retry=decision_count<1 and (not row["expires"] or row["expires"]>time.time()+120)
    return dict(state="blocked",temporary=retry,summary=reason,evidence="Outcome not confirmed.",
        signal="review",plan=dict(step="continue" if retry else "ask",reason=reason,notify=not retry),
        _gap=reason)


def record(c,row,result,status,now):
    ok=status=="completed" or (status=='waiting' and bool(result.get('_checks')) and not row['expires'] and bool(row['cadence']))
    if ok and result.get("_file"):
        f=result["_file"]
        c.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?)",(row["id"],row["revision"],row["due"],f["digest"],f["format"],f["count"]))
        c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(row["id"],row["revision"],"draft",str(row["due"]),now))
    if result.get("_gap"):
        family=c.execute("SELECT family FROM autonomy WHERE task=?",(row["id"],)).fetchone()
        if family and family[0]:
            # Store reusable checks instead of the failed task's private evidence.
            gap=result["_gap"].lower()
            if any(x in gap for x in ("count","total","rows","duplicate","amount","number")):
                rule="Reconcile unique records, totals and units against original entries before drafting."
            elif any(x in gap for x in ("receipt","delivery","destination","recipient","step")):
                rule="Check the last operation's exact recipient and receipt before starting the next step."
            elif any(x in gap for x in ("workbook","attachment","file","format","slide")):
                rule="Supply complete native file data, then verify the reopened file against the requested format."
            elif any(x in gap for x in ("date","stale","fresh","time")):
                rule="Check the source timestamp, date range and time zone before relying on a result."
            else:
                rule="Tie each acceptance check to specific observed evidence, and surface any unresolved assumptions."
            save(c,"pitfall",family[0],rule,row["id"],now+90*86400)
    if result.get("_gap") or (ok and result.get("_checks")):
        report=result.get("_gap") or "\n".join(result["_checks"])
        c.execute("INSERT OR REPLACE INTO validations VALUES(?,?,?,?,?)",(row["id"],row["revision"],row["due"],int(ok),report))
