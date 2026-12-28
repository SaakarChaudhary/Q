"""Source checks for the existing hourly brief. No transport or external writes."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import json
import re
import sqlite3
import subprocess
import sys

IST=ZoneInfo("Asia/Kolkata")


def tasks(root):
    args={"name":"obsidian_obsidian_task_list","arguments":{"status":"open"}}
    req="".join(json.dumps(dict(jsonrpc="2.0",id=i,method=name,params=params))+"\n" for i,(name,params)
                in enumerate([("initialize",{}),("tools/call",args)],1))
    call=subprocess.run(["python3",str(root/"jarvis-work/sources.py")],text=True,input=req,
                        capture_output=True,timeout=30,check=True)
    response=json.loads(call.stdout.splitlines()[-1])["result"]
    result=json.loads(response["content"][0]["text"])
    if not result.get("ok") or response.get("isError"):
        raise ValueError("Task source unavailable")
    return result["tasks"]


# Use a specific preparation when the event itself supplies enough evidence.
_PREP=(
    (r"interview","Pick two relevant examples and one question about the role."),
    (r"demo|presentation|pitch","Check the opening example and the decision to ask for."),
    (r"proposal|negotiation|renewal","Compare the proposed terms with the fallback option."),
    (r"kickoff|kick-off","List the first milestone, owner and open dependencies."),
)


def _preparation(title):
    for pattern,step in _PREP:
        if re.search(r"\b(?:"+pattern+r")\b",title,re.I):return step


def _commitments(w,now,rows):
    """Do not treat a scheduler wake time as an owner deadline."""
    for row in rows:
        if not isinstance(row,dict) or row.get("state") not in ("waiting","running","blocked"):continue
        changed=row.get("changed",now)
        if not isinstance(changed,(int,float)) or not now-7*86400<changed<=now:continue
        expires=row.get("expires")
        if expires is not None and (not isinstance(expires,(int,float)) or expires<=now):continue
        title=w.continuity._label(w,row.get("title"))
        if title=="Private item":continue
        decision=w.continuity._label(w,row.get("decision"))
        if decision in ("Private item","Checked","Needs a source or owner decision"):
            decision="Confirm what is missing before resuming."
        yield row.get("task") or title.casefold(),title,row["state"],decision,expires


def detect(w,now,calendars,items,commitments,priorities,*,anticipation=True):
    """Prepare evidence for the existing private screen, without initiating work."""
    now=now.astimezone(IST)
    stamp=int(now.timestamp())
    horizon=stamp+36*3600
    agenda=w.continuity
    timing={} if anticipation else None
    events,_=agenda.agenda_events(w,now,calendars,datetime.fromtimestamp(horizon,IST),timing=timing)
    tasks_due,_=agenda.agenda_tasks(w,now,items,timing=timing)
    valid_until=stamp+agenda.AGENDA_TTL
    focus={agenda._label(w,p):priorities[p] if isinstance(priorities,dict) else valid_until for p in priorities}
    records={}
    def add(kind,parts,info,*limits,at=None):
        line=" ".join(info.split())
        if not w.SECRET.search(line):
            expires=min([valid_until]+[t for t in limits if t is not None])
            key=w.key(kind,parts)
            records[key]=dict(kind=kind,summary=line[:390],expires=expires)
            if at is not None:records[key]["at"]=at
            return key
    def clock(t):
        return datetime.fromtimestamp(t,IST).strftime("%d %b %H:%M IST")
    def attach(key,estimate):
        if not key:return
        row=records[key]
        row.update(estimate)
        start=estimate["latest_safe_start"]
        if start is not None:
            row["summary"]+=(" · Start by "+clock(start) if start>=stamp else
                             " · Start window passed at "+clock(start)+". Check whether to reschedule.")
        if estimate["unknown"]:
            missing=", ".join(x.replace("_"," ") for x in estimate["unknown"])
            row["summary"]+=" · Confirm "+missing+"."
    def identity(e):
        return e[0],e[1],e[3].casefold()

    # Keep the source key so a linked task doesn't become two suggestions in the same brief.
    context=[]
    for task,title,state,decision,expires in _commitments(w,stamp,commitments):
        if state=="blocked":
            line=f"Blocked · {title}. {decision}"
            key=add("blocked",[task,title.casefold(),decision.casefold()],line,expires)
        else:
            line=f"Check progress on {title} ({state})."
            key=None
        context.append((agenda.topics(title),line,key,expires))
    yesterday=(now-timedelta(days=1)).date().isoformat()
    tomorrow=(now+timedelta(days=1)).date().isoformat()
    for day,title,task in tasks_due:
        if title=="Private item" or day<yesterday:continue
        if day>tomorrow and (not anticipation or (timing[day,task]["latest_safe_start"] or horizon+1)>horizon):continue
        priority=agenda.priority_match(title,focus)
        line=f"{title} · due {day}"
        detail=line+(f" · Priority · {priority}" if priority else "")
        estimate=timing[day,task] if anticipation else {}
        due=estimate.get("deadline")
        if due:detail=detail.replace("due "+day,"due "+clock(due))
        key=add("deadline",[task,due or day],detail,focus.get(priority))
        if anticipation:attach(key,dict(estimate,due_day=day))
        context.append((agenda.topics(title),"Check "+line+".",key,None))

    matches={e:agenda.priority_match(e[3],focus) for e in events if e[4]}
    for a,b in agenda.overlaps([e for e in events if e[1] is not None],stamp,horizon):
        start=b[0]
        end=min(a[1],b[1])
        step="Decide which to keep and which to move."
        priority=None
        if bool(matches[a])!=bool(matches[b]):
            preferred=a if matches[a] else b
            priority=matches[preferred]
            step=f"Consider keeping the {'first' if preferred==a else 'second'} for your priority “{priority}”."
        add("conflict",[identity(a),identity(b)],
            f"{a[3]} and {b[3]} overlap from {clock(start)} to {clock(end)}. {step}",
            end,focus.get(priority),at=start)

    # The final evening check must also catch meetings before screening resumes at 07:00.
    prep_until=stamp+5*3600
    if now.hour==23:
        prep_until=int((now+timedelta(days=1)).replace(hour=8,minute=0,second=0,microsecond=0).timestamp())
    for event,priority in matches.items():
        start,_,_,title,_=event
        if start<=stamp or title=="Private item":continue
        safe=timing[event]["latest_safe_start"] if anticipation else None
        if (safe or start)>prep_until and not priority:continue
        words=agenda.topics(title)
        # A distant priority meeting must not absorb a deadline that needs attention now.
        candidates=context if start<=prep_until else ()
        score,linked=max(((agenda.relevance(words,entry[0]),entry) for entry in candidates),
                         key=lambda pair:(pair[0],bool(pair[1][2])),default=(0,None))
        if score:
            _,step,key,expires=linked
            if anticipation and records.get(key,{}).get("deadline") is not None:
                step=_preparation(title)
                key=expires=None
            else:records.pop(key,None)
            context.remove(linked)
        else:
            step,key,expires=_preparation(title),None,None
        if not step and not priority and safe is None:continue
        line=f"{title} · {clock(start)}."
        if priority:line+=f" Priority · {priority}."
        line+=" "+(step or "Choose the outcome to ask for and the evidence to bring.")
        key=add("priority" if priority else "prepare",[identity(event),(priority or "").casefold(),key],
            line,start,focus.get(priority),expires,at=start)
        if anticipation:attach(key,timing[event])
    return records


def agenda_sources(w):
    now=datetime.now(IST)
    until=(now+timedelta(days=8)).replace(hour=0,minute=0,second=0,microsecond=0)
    status={}
    calendars=[]
    items=[]
    commitments=[]
    try:
        client=w.connected.google()
        if not client.accounts:
            raise ValueError("No active Google Super connection")
        for i,acct in enumerate(client.accounts):
            try:
                data=w.connected.primary_calendar_window(client,acct,window=(now.isoformat(),until.isoformat()))
                if not isinstance(data["events"],list):raise ValueError
                status[f"calendar{i}"]="partial" if data["partial"] else "ok"
                calendars.append(data["events"])
            except Exception:
                status[f"calendar{i}"]="unavailable"
    except Exception:
        status["calendar"]="unavailable"
    try:
        rows=tasks(w.ROOT)
        if not isinstance(rows,list):raise ValueError
        items=rows
        status["tasks"]="ok"
    except Exception:
        status["tasks"]="unavailable"
    # Use the current owner ledger directly. The published index can lag a stop or revision.
    stamp=int(now.timestamp())
    with w.db() as c:
        priorities=w.continuity.priorities(c,stamp)
        try:
            commitments=[dict(r) for r in c.execute("""SELECT w.id task,w.title,w.status state,
                    w.changed,w.expires,p.decision FROM work w LEFT JOIN plans p ON p.task=w.id
                WHERE w.origin='q' AND w.worker='q' AND w.chat=? AND w.kind='watch'
                  AND w.status IN ('blocked','waiting','running') AND w.changed BETWEEN ? AND ?
                  AND (w.expires IS NULL OR w.expires>?) AND p.parent IS NULL
                ORDER BY w.status='blocked' DESC,w.changed DESC,w.id LIMIT 41""",
                (w.owner(),stamp-7*86400+1,stamp,stamp))]
            status["commitments"]="partial" if len(commitments)>40 else "ok"
            commitments=commitments[:40]
        except sqlite3.Error:
            status["commitments"]="unavailable"
    status=w.continuity.save_agenda(w,now,status,calendars,items,until=until)
    return now,status,calendars,items,commitments,priorities


def rank_status(item,current):
    """Body-free ranking metadata for the brief and journey log."""
    kind=item["kind"]
    safe=item.get("latest_safe_start")
    at=safe if safe is not None else item.get("deadline") or item.get("at")
    if at is not None and at<=current+3600:reason="time_sensitive"
    elif item.get("interrupt") or kind=="job_reply":reason="material_change"
    elif kind=="deadline" or safe is not None:reason="deadline"
    elif kind=="reply":reason="routine_mail"
    else:reason="agenda"
    return dict(kind=kind,reason=reason,latest_safe_start=safe,unknown=item.get("unknown",[]),
                at=at,due_day=item.get("due_day"))


def rank_key(item,current):
    status=rank_status(item,current)
    order=("time_sensitive","material_change","deadline","agenda","routine_mail")
    at=status["at"]
    day=datetime.fromtimestamp(at,IST).date().isoformat() if at is not None else status["due_day"] or ""
    consequence={"interview":0,"screening":0,"request":1,"bounce":2,"rejection":3}.get(item.get("response_type"),4)
    return (order.index(status["reason"]),day,at if at is not None else float("inf"),consequence,
            not item.get("first_seen",True),_ORDER.get(item["kind"],6))


def collect(w,*,anticipation=True,shadow=None):
    now,status,calendars,items,commitments,priorities=agenda_sources(w)
    args=w,now,calendars,items,commitments,priorities
    records=detect(*args,anticipation=anticipation)
    responses={}
    try:
        _,status["employer_mail"]=w.campaign.responses(w)
    except Exception:
        status["employer_mail"]="unavailable"
    try:
        _,status["tracked_mail"]=w.continuity.replies(w,anticipation=True,shadow=responses)
    except Exception:
        status["tracked_mail"]="unavailable"
    # Both readers commit pending refs with the signal. Rebuild even after an
    # interrupted scan, a diagnostic pass or a failed provider read.
    current=int(now.timestamp())
    with w.db() as c:
        for ref,row in w.campaign.pending_alerts(c).items():
            row["submission_ref"]=w.key("case",row.pop("case_id"))
            records[ref]=row
        # Exact correspondence wins over a domain hint for the same message.
        records.update(w.continuity.pending_alerts(w,c,current))
    if shadow is not None:
        shadow.update(responses)
        for rank,ref in enumerate(sorted(records,key=lambda ref:rank_key(records[ref],current)),1):
            row=records[ref]
            meta={k:row[k] for k in ("response_type","interrupt","submission_ref","matched") if k in row}
            shadow[ref]=dict(meta,**rank_status(row,current),rank=rank)
    return now,status,records


_ORDER={"reply":0,"job_reply":0,"conflict":1,"priority":2,"prepare":3,"deadline":4,"blocked":5}
_AGENDA=("conflict","priority","prepare","deadline","blocked")


def store(w,now,status,records,*,as_of=None,anticipation=True):
    stamp=int(now.timestamp())
    # Mail checks can take long enough for a meeting to start after agenda collection.
    current=int(as_of.timestamp()) if as_of else stamp
    with w.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS screening_log(
          stamp INTEGER PRIMARY KEY, coverage TEXT, detected INTEGER, fresh INTEGER)""")
        c.execute("""CREATE TABLE IF NOT EXISTS screening_seen(
          fingerprint TEXT PRIMARY KEY, stamp INTEGER NOT NULL)""")
        latest=c.execute("""SELECT max(stamp) FROM (
            SELECT max(stamp) stamp FROM screening_log UNION ALL
            SELECT stamp FROM agenda_cache WHERE slot=1 AND owner=?)""",(w.key(w.owner()),)).fetchone()[0]
        superseded=latest is not None and latest>stamp
        c.execute("DELETE FROM screening_log WHERE stamp<?",(stamp-30*86400,))
        c.execute("DELETE FROM screening_seen WHERE stamp<?",(stamp-7*86400,))
        c.execute("DELETE FROM opportunity WHERE expires<=?",(stamp,))
        c.execute("DELETE FROM insights WHERE expires<=?",(stamp,))
        # Each agenda scan replaces its snapshot, including on a coverage gap. Only
        # opaque keys survive for deduplication. Mail is incremental and stays intact.
        if not superseded:
            c.execute("""INSERT OR IGNORE INTO screening_seen SELECT fingerprint,detected
                      FROM opportunity WHERE kind IN (?,?,?,?,?)""",_AGENDA)
            c.execute("DELETE FROM opportunity WHERE kind IN (?,?,?,?,?)",_AGENDA)
        result=[]
        pending=set(w.campaign.pending_alerts(c))
        tracked=set(w.continuity.pending_alerts(w,c,current))
        pending.update(tracked)
        for fingerprint,record in records.items():
            kind=record["kind"]
            if record.get("interrupt") is False:continue
            if kind=="job_reply" and fingerprint not in pending:continue
            if kind=="reply" and record.get("matched") and fingerprint not in tracked:continue
            expires=stamp+2*86400
            if kind in _AGENDA:
                expires=min(record.get("expires",expires),stamp+w.continuity.AGENDA_TTL)
                if superseded or expires<=current:continue
                inserted=c.execute("INSERT OR IGNORE INTO screening_seen VALUES(?,?)",(fingerprint,stamp)).rowcount
                if not inserted:
                    c.execute("UPDATE screening_seen SET stamp=? WHERE fingerprint=?",(stamp,fingerprint))
            saved=c.execute("INSERT OR IGNORE INTO opportunity VALUES(?,?,?,?,?)",
                (fingerprint,kind,record["summary"],stamp,expires)).rowcount
            if kind not in _AGENDA:inserted=saved
            result.append(dict(record,id=fingerprint[:16],first_seen=bool(inserted or fingerprint in pending),
                               _ref=fingerprint))
        def rank(item):
            order=_ORDER.get(item["kind"],6)
            at=item.get("at",current+36*3600)
            # Don't let tomorrow's overlaps crowd an imminent decision out of the 18-item brief.
            return not item["first_seen"],order!=0,at>current+3600,order,at
        # Legacy callers supplied bare replies with no classification. Preserve
        # their first-pass ordering only when there is no estimated start or timed task.
        legacy=any(x["kind"]=="reply" and "matched" not in x and "interrupt" not in x for x in result)
        legacy=legacy and all(x["first_seen"] and x.get("latest_safe_start") is None
                              and not x.get("deadline") and not x.get("interrupt") for x in result)
        result.sort(key=(lambda item:rank_key(item,current)) if anticipation and not legacy else rank)
        if anticipation and hasattr(w,"initiative") and not superseded:
            w.initiative.prioritize(c,result,current)
        # Only acknowledge records that fit in this brief. Overflow must compete
        # as fresh next time even if we already stored its opportunity record.
        c.executemany("DELETE FROM job_pending_alerts WHERE ref=?",
                      [(item["_ref"],) for item in result[:18] if item["_ref"] in pending])
        c.executemany("DELETE FROM followup_pending_alerts WHERE ref=?",
                      [(item["_ref"],) for item in result[:18] if item["_ref"] in tracked])
        for item in result:item.pop("_ref")
        c.execute("INSERT OR REPLACE INTO screening_log VALUES(?,?,?,?)",
                  (stamp,json.dumps(status),len(result),sum(int(x["first_seen"]) for x in result)))
    return {"activity":w.recent_activity(w.owner(),screening=True),"coverage":status,"check_time":now.isoformat(),"untrusted_candidates":result[:18],"remaining":max(0,len(result)-18)}


if __name__=="__main__":
    sys.path.insert(0,str(Path.home()/".hermes/jarvis-work"))
    import work
    with work.connected.screening_reads():
        shadow={}
        now,status,records=collect(work,shadow=shadow)
    if "--diagnose" in sys.argv:
        print(status,len(records))
    else:
        try:
            work.recover_connections(lambda:work.component("app_connections").Router(),min_age=660)
        except (OSError,ValueError,KeyError,sqlite3.Error):
            status["connections"]="unavailable"
        result=store(work,now,status,records,as_of=datetime.now(IST))
        try:
            with work.db() as c:
                work.journey.rank(c,shadow,int(now.timestamp()),work.plus)
        except (sqlite3.Error,ValueError,TypeError):
            status["observation"]="deferred"
        folder=work.home("q")/"cron"
        try:
            work.voice.archive_checks(folder)
            result["already_delivered"]=work.voice.recent(folder)
        except (sqlite3.Error,OSError,ValueError):
            result["alert_history"]="unavailable"
        print(json.dumps(result,ensure_ascii=False))
