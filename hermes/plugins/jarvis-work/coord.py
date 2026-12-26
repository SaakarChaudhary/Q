"""One owner, private dependencies, versioned artifacts and source-triggered replanning."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time


def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS plans(
      task TEXT PRIMARY KEY,parent TEXT,links TEXT,artifact TEXT,updated INTEGER,
      cursor TEXT,context TEXT,checked INTEGER DEFAULT 0,decision TEXT);
    CREATE TABLE IF NOT EXISTS journal(
      task TEXT,revision INTEGER,event TEXT,marker TEXT,stamp INTEGER,
      PRIMARY KEY(task,revision,event,marker));
    CREATE TABLE IF NOT EXISTS approvals(
      id TEXT PRIMARY KEY,origin TEXT,preview TEXT,expires INTEGER,payload TEXT,
      state TEXT,receipt TEXT,changed INTEGER,mid TEXT,task TEXT,revision INTEGER);
    CREATE INDEX IF NOT EXISTS approval_by_turn ON approvals(task,revision,changed);
    CREATE INDEX IF NOT EXISTS approval_dispatch ON approvals(state,changed);
    CREATE TABLE IF NOT EXISTS mail_retries(
      approval TEXT PRIMARY KEY, attempt INTEGER NOT NULL, due INTEGER NOT NULL,
      ref TEXT, payload_hash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS preferences(
      name TEXT PRIMARY KEY,value TEXT,origin TEXT,updated INTEGER);
    CREATE TABLE IF NOT EXISTS peers(
      jid TEXT PRIMARY KEY,label TEXT,since INTEGER,expires INTEGER,cursor TEXT);
    CREATE TABLE IF NOT EXISTS artifacts(
      task TEXT,revision INTEGER,digest TEXT,body TEXT,created INTEGER,
      PRIMARY KEY(task,revision,digest));
    """)


def normal(text):
    return " ".join(re.findall(r"\w+",(text or "").casefold()))


def same_request(c,row,args,goal,title,cadence,expires,mode,stop):
    if row["cadence"]!=cadence or row["mode"]!=mode or normal(row["stop"])!=normal(stop):
        return False
    if not row["automatic_deadline"] and row["expires"]!=expires:return False
    # Preserve punctuation, identifiers and case in constraints and destinations.
    return row["goal"]==goal and row["title"]==title


def attach(c,task,a,now,chat):
    links=a.get("links",[])
    if not isinstance(links,list) or len(links)>6:
        raise ValueError("Select up to six exact sources")
    for x in links:
        if not isinstance(x,dict) or x.get("kind") not in ("gmail","calendar","whatsapp","notion","obsidian","site"):
            raise ValueError("Choose an exact source type")
        public_application=x["kind"]=="site" and re.fullmatch(
            r"https://careers\.godrejindustries\.com/in/en/apply\?jobSeqNo=[A-Za-z0-9_-]{3,90}",x.get("id",""))
        if set(x)-{"kind","id","account","baseline"} or not (public_application or re.fullmatch(r"[\w.@/: +()-]{1,220}",x.get("id",""))):
            raise ValueError("Invalid source identifier")
        if x["kind"] in ("gmail","calendar") and (not re.fullmatch(r"[\w.+-]+@[\w.-]+",x.get("account",""))
                or not re.fullmatch("[a-zA-Z0-9_]{4,180}",x["id"])):
            raise ValueError("Use a connected account and exact thread or event ID")
        if x["kind"]=="calendar" and not x.get("baseline"):
            raise ValueError("Include the event's current updated timestamp")
    c.execute("INSERT INTO plans(task,links,updated) VALUES (?,?,?)",(task,json.dumps(links),now))


def detail(c,task):
    plan=c.execute("SELECT * FROM plans WHERE task=?",(task,)).fetchone()
    if not plan:
        return {}
    return dict(links=json.loads(plan["links"]),latest_event=plan["context"],
                artifact=plan["artifact"],decision=plan["decision"])


def revise(c,task,action):
    c.execute("DELETE FROM shortlist WHERE task=?",(task,))
    c.execute("DELETE FROM goal_site_holds WHERE task=?",(task,))
    c.execute("DELETE FROM goal_login_wait WHERE task=?",(task,))
    c.execute("DELETE FROM goal_questions WHERE task=?",(task,))
    c.execute("DELETE FROM goal_items WHERE task=? AND stage IN ('question','review')",(task,))
    c.execute("UPDATE approvals SET state='cancelled' WHERE task=? AND state IN ('pending','ready')",(task,))
    c.execute("UPDATE plans SET artifact=NULL WHERE task=?",(task,))


def checkpoint(c,row,result,status,now):
    task=row["id"]
    digest=hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(task,row["revision"],status,digest,now))
    if result.get("draft") and status!="blocked":
        c.execute("INSERT OR IGNORE INTO journal VALUES(?,?,?,?,?)",(task,row["revision"],"draft",str(row["due"]),now))
    plan=c.execute("SELECT parent FROM plans WHERE task=?",(task,)).fetchone()
    if plan and plan[0] and status in ("completed","blocked"):
        c.execute("UPDATE work SET consumed=1 WHERE id=?",(task,))
    if status=="blocked":
        c.execute("UPDATE plans SET decision='Needs a source or owner decision' WHERE task=?",(task,))
    elif status=="completed" or (status=="waiting" and result["state"]=="watch"):
        body=result.get("draft") or result["summary"]
        body=body+"\n\nEvidence\n"+result["evidence"]
        digest=hashlib.sha256(body.encode()).hexdigest()
        c.execute("INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?,?)",(task,row["revision"],digest,body,now))
        c.execute("UPDATE plans SET artifact=?,decision=? WHERE task=?",
                  (digest,"Review draft" if result.get("draft") else "Checked",task))


def validate(result,row):
    if result["state"]=="blocked":
        return result
    evidence=normal(result.get("evidence"))
    if (not evidence or re.search(r"\b(no (confirmed|verified|evidence|result|source)|unverified|unconfirmed|unsure|cannot verify|not verified|not confirmed|unable to verify|unknown|none|n a)\b",evidence)
            or re.search(r"(?i)\bI(?: ve|'ve| have)? (?:sent|paid|booked|purchased|rescheduled|cancelled|emailed)\b",result["summary"])):
        return dict(state="blocked",temporary=False,summary="I couldn't verify the result. I’ve held the next step.",
                    evidence="No confirmed result.",signal="blocked")
    return result


def render_public(facts,row):
    if not isinstance(facts,dict) or set(facts)-{"status","departure","arrival"}:
        return None
    status=facts.get("status")
    if status not in ("Scheduled","On time","Delayed","Boarding","Departed","Landed","Cancelled"):
        return None
    match=re.search(r"\b([A-Z0-9]{2})[ -]?(\d{1,4})\b",row["scope"] or "")
    if not match or not re.search(r"[A-Z]",match[1]):
        return None
    lines=["✈️ "+" ".join(match.groups())+" · "+status]
    for k in ("departure","arrival"):
        if k in facts:
            if not isinstance(facts[k],str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",facts[k]):
                return None
            lines.append(k.title()+" "+facts[k]+" IST")
    return "\n".join(lines)


def observe(w,link,since):
    kind=link["kind"]
    ident=link["id"]
    if kind=="whatsapp":
        db=w.ROOT/"whatsapp/history.sqlite3"
        with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True) as c:
            row=c.execute("""SELECT message_id,ts FROM messages WHERE chat_id=? AND from_me=0 AND ts>?
                     ORDER BY ts DESC,rowid DESC LIMIT 1""",(ident,since)).fetchone()
        return {"kind":kind,"id":row[0],"at":row[1]} if row else None
    if kind=="gmail":
        data=w.connected.thread(link["account"],ident)
        rows=data.get("thread",data).get("messages",[]) if isinstance(data,dict) else data
        if not rows:
            raise ValueError("Thread unavailable")
        for m in sorted(rows,key=lambda v:int(v["internalDate"]),reverse=True):
            if not set(m.get("labelIds",[])).intersection({"SENT","DRAFT","TRASH","SPAM"}) and int(m["internalDate"])>since*1000:
                return {"kind":kind,"id":m["id"],"at":int(m["internalDate"])//1000}
    if kind=="calendar":
        data=w.connected.google_calendar(link["account"],ident)
        event=data.get("event",data)
        if event["updated"]!=link["baseline"]:
            return {"kind":kind,"id":ident,"at":event["updated"],"status":event.get("status")}
    return None


def trigger(w,task,events):
    now=int(time.time())
    marker=w.key(events)
    with w.db() as c:
        row=c.execute("""SELECT w.*,p.cursor FROM work w JOIN plans p ON w.id=p.task
            WHERE w.id=? AND w.status IN ('waiting','running','blocked')""",(task,)).fetchone()
        if row and c.execute("SELECT 1 FROM site_pauses WHERE task=? AND revision=? AND resumed IS NULL",(task,row["revision"])).fetchone():
            return False
        if not row or row["cursor"]==marker or (row["expires"] and now>=row["expires"]):
            return False
        if c.execute("SELECT 1 FROM journal WHERE task=? AND event='source' AND marker=?",(task,marker)).fetchone():
            return False
        c.execute("INSERT INTO journal VALUES(?,?,?,?,?)",(task,row["revision"],"source",marker,now))
        c.execute("""UPDATE work SET revision=revision+1,claim=NULL,status='waiting',due=?,changed=?,failures=0,
                     approved=0,prior=NULL WHERE id=?""",(now,now,task))
        c.execute("UPDATE plans SET cursor=?,context=?,decision='Recheck changed source' WHERE task=?",
                  (marker,json.dumps(events),task))
        c.execute("UPDATE deliveries SET status='cancelled' WHERE task=? AND status='queued'",(task,))
        revise(c,task,"correct")
        return True


def poll(w):
    now=int(time.time())
    with w.db() as c:
        rows=c.execute("""SELECT p.task,p.links,p.updated,w.changed FROM plans p JOIN work w ON w.id=p.task
            WHERE w.kind='watch' AND w.status IN ('waiting','running','blocked') AND p.links!='[]'
            AND p.checked<? AND (w.expires IS NULL OR w.expires>?) ORDER BY p.checked LIMIT 8""",(now-50,now)).fetchall()
        c.executemany("UPDATE plans SET checked=? WHERE task=?",[(now,r["task"]) for r in rows])
    for r in rows:
        try:
            events=[e for x in json.loads(r["links"]) if (e:=observe(w,x,r["updated"]))]
            if events:
                trigger(w,r["task"],events)
        except Exception:
            with w.db() as c:
                c.execute("UPDATE plans SET decision='Source check incomplete' WHERE task=?",(r["task"],))

ACTIONS=["recall","remember","forget","document","history","commitments"]


def tools(w,origin,chat,a):
    action=a["action"]
    offset=max(0,int(a.get("offset",0)))
    if action=="commitments":
        return pg(f"""SELECT coalesce(json_agg(x),'[]') FROM (SELECT * FROM jarvis_owner_work
          ORDER BY changed DESC,task LIMIT 30 OFFSET {offset}) x""")
    with w.db() as c:
        if action=="recall":
            return [dict(x) for x in c.execute("SELECT * FROM preferences ORDER BY updated DESC LIMIT 30 OFFSET ?",(offset,))]
        if action in ("remember","forget"):
            name=normal(w.clean(a["name"],100))
            if not name:
                raise ValueError("Use a preference name")
            if action=="forget":
                return {"removed":bool(c.execute("DELETE FROM preferences WHERE name=?",(name,)).rowcount)}
            c.execute("INSERT OR REPLACE INTO preferences VALUES(?,?,?,?)",(name,w.outcomes.safe(w,a["value"],350),origin,int(time.time())))
            return {"saved":name}
        key=a["task"]
        task=c.execute("SELECT * FROM work WHERE id=? AND chat=?",(key,chat)).fetchone()
        if not task:
            raise ValueError("Unknown owner task")
        if action=="history":
            return [dict(r) for r in c.execute("SELECT revision,event,stamp FROM journal WHERE task=? ORDER BY stamp DESC,rowid DESC LIMIT 30 OFFSET ?",(key,offset))]
        plan=detail(c,key)
        digest=plan.get("artifact")
        if "body" in a:
            if w.goals.get(c,key):
                raise ValueError("Counted reports are derived from records. Edit the goal, not its totals.")
            if a.get("digest")!=digest or task["status"] in ("cancelled","running"):
                raise ValueError("Reload the current version before editing.")
            content=w.clean(a["body"],32000)
            digest=hashlib.sha256(content.encode()).hexdigest()
            c.execute("INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?,?)",(key,task["revision"],digest,content,int(time.time())))
            c.execute("UPDATE plans SET artifact=?,decision='Review draft' WHERE task=?",(digest,key))
            c.execute("UPDATE approvals SET state='cancelled' WHERE task=? AND state IN ('pending','ready')",(key,))
        r=c.execute("SELECT body FROM artifacts WHERE task=? AND digest=?",(key,digest)).fetchone()
        if not r or hashlib.sha256(r[0].encode()).hexdigest()!=digest:
            raise ValueError("No current verified draft")
        folder=w.home(origin)/"exports"
        folder.mkdir(mode=0o700,exist_ok=True)
        path=folder/(key+"-"+digest[:12]+".md")
        if not path.exists():
            with path.open("xb") as f:
                os.fchmod(f.fileno(),0o600)
                f.write(r[0].encode())
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError("Artifact failed read-back")
        return {"attachment":"MEDIA:"+str(path),"digest":digest,"body":r[0]}


def pg(sql):
    if os.environ.get("Q_STANDALONE")=="1" or Path(__file__).with_name("portable").exists():
        return []
    r=subprocess.run(["docker","exec","-i","jarvis-reliability-postgres","sh","-c",
        'exec psql -qAtX -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'],
        input="SET statement_timeout='5s';\n"+sql,text=True,capture_output=True,timeout=12)
    if r.returncode:
        raise ValueError("Commitment index unavailable")
    return json.loads(r.stdout.strip() or "null")


def publish(w):
    # Both projections share one Postgres transaction and one process launch.
    if os.environ.get("Q_STANDALONE")=="1" or Path(__file__).with_name("portable").exists():
        return
    legacy_sql=""
    with w.db(readonly=True) as c:
        rows=[dict(x) for x in c.execute("""SELECT w.id task,w.origin owner,w.title,w.status state,
            w.revision,w.changed,w.due,p.decision FROM work w JOIN plans p ON p.task=w.id
            WHERE w.kind='watch'""")]
    legacy=w.ROOT/"shared-context/context.sqlite3"
    if legacy.exists():
        with sqlite3.connect(legacy.as_uri()+"?mode=ro",uri=True) as source:
            pending=source.execute("""SELECT id,agent,title,created_at FROM entries e
                WHERE e.category='open_loop' AND e.state='open' AND NOT EXISTS
                (SELECT 1 FROM entries r WHERE r.category='status' AND r.state='closed' AND r.related_id=e.id)
                AND created_at<'2026-12-21T00:00:00+00:00'""").fetchall()
        records=[]
        for uid,agent,title,created in pending:
            ops=agent=='main' and title.lower().startswith("vps incident")
            records.append(dict(task=uid,owner=w.profile(agent),title="Historical VPS incident" if ops else "Earlier commitment for review",
                            changed=w.timestamp(created),category="incident" if ops else "other"))
        snapshots=json.dumps(records).encode().hex()
        legacy_sql="""CREATE TEMP TABLE pending ON COMMIT DROP AS SELECT * FROM jsonb_populate_recordset(
              NULL::jarvis_legacy_review,convert_from(decode('"""+snapshots+"""','hex'),'UTF8')::jsonb);
          INSERT INTO jarvis_legacy_review SELECT * FROM pending ON CONFLICT(task) DO NOTHING;
          DELETE FROM jarvis_legacy_review l WHERE NOT EXISTS(SELECT 1 FROM pending p WHERE p.task=l.task);
          """
    data=json.dumps(rows).encode().hex()
    pg("BEGIN;\n"+legacy_sql+"""INSERT INTO jarvis_hermes_index SELECT * FROM jsonb_populate_recordset(
        NULL::jarvis_hermes_index,convert_from(decode('"""+data+"""','hex'),'UTF8')::jsonb)
        ON CONFLICT(task) DO UPDATE SET (title,state,revision,changed,due,decision)=
        (excluded.title,excluded.state,excluded.revision,excluded.changed,excluded.due,excluded.decision)
        WHERE jarvis_hermes_index.revision<=excluded.revision AND jarvis_hermes_index.changed<=excluded.changed
        AND (jarvis_hermes_index.title,jarvis_hermes_index.state,jarvis_hermes_index.revision,
             jarvis_hermes_index.changed,jarvis_hermes_index.due,jarvis_hermes_index.decision)
        IS DISTINCT FROM (excluded.title,excluded.state,excluded.revision,excluded.changed,excluded.due,excluded.decision);
        COMMIT;""")



def linked_context(w,row):
    """Read exact selected records only. Never expose this to the public renderer."""
    output=[]
    barriers=[]
    for x in row.get("details",{}).get("links",[]):
        try:
            output.extend(_read_link(w,row,x))
        except w.site.HumanStep as step:
            barriers.append(step)
            output.append(dict(kind=x["kind"],unavailable=True,reason=step.kind))
        except (ValueError,KeyError,TypeError,RuntimeError,OSError,sqlite3.Error):
            output.append(dict(kind=x["kind"],unavailable=True,reason="incomplete"))
    if barriers and not any(not item.get("unavailable") for item in output):
        raise barriers[0]
    if any(item.get("unavailable") for item in output):
        row["partial_sources"]=True
    return output


def _read_link(w,row,x):
    output=[]
    ident=x["id"]
    if x["kind"]=="site":
        if w.site.careers_view(ident):
            output.append(w.site.job_source(w,row,ident))
        elif row["details"].get("quantity"):
            output.append(w.batches.read_site(w,row,ident))
        elif re.search(r"(?i)\b(?:application|apply|job|careers?)\b",row["title"]) and re.search(r"(?i)\b(?:job|jobs|career|careers|apply)\b",ident):
            public=w.site.job_source(w,row,ident)
            output.append(public if not w.SECRET.search(json.dumps(public)) else {"unavailable":True})
        else:
            output.append(w.site.inspect(w,ident))
    elif x["kind"]=="gmail":
        messages=w.connected.thread(x["account"],ident)
        if not messages:
            raise ValueError("No verified thread")
        output.append({"thread":ident,"last_messages":messages[-5:]})
    elif x["kind"]=="calendar":
        event=w.connected.google_calendar(x["account"],ident)
        if event["id"]!=ident:
            raise ValueError("Calendar mismatch")
        output.append({k:event.get(k) for k in ("id","summary","start","end","status","updated")})
    elif x["kind"]=="whatsapp":
        with sqlite3.connect((w.ROOT/"whatsapp/history.sqlite3").as_uri()+"?mode=ro",uri=True) as h:
            rows=h.execute("""SELECT message_id,ts,from_me,substr(text,1,1200) FROM messages
                            WHERE chat_id=? ORDER BY ts DESC LIMIT 6""",(ident,)).fetchall()
        if not rows:
            raise ValueError("No verified message history")
        output.append({"chat":ident,"recent":rows})
    return output
