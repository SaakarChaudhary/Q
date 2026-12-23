"""Source checks for the existing hourly brief. No transport or external writes."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import json
import re
import sqlite3
import sys

IST=ZoneInfo("Asia/Kolkata")


def detect(w,now,calendars,items,commitments,priorities):
    events=[]
    records={}
    def add(kind,parts,info):
        line=" ".join(info.split())[:390]
        if not w.SECRET.search(line):
            records[w.key(kind,parts)]=dict(kind=kind,summary=line)
    for cal in calendars:
        for event in cal:
            try:
                start=datetime.fromisoformat(event["start"]["dateTime"].replace("Z","+00:00")).astimezone(IST)
                end=datetime.fromisoformat(event["end"]["dateTime"].replace("Z","+00:00")).astimezone(IST)
            except (KeyError,TypeError,ValueError):
                continue
            if event.get("status")=="cancelled" or not now<start<now+timedelta(hours=36) or end<=start:
                continue
            title=event.get("summary") or "Untitled event"
            if (title,start,end) not in events:
                events.append((title,start,end))
    events.sort(key=lambda x:x[1])
    def show(e):
        return e[0][:80]+" · "+e[1].strftime("%d %b %H:%M IST")
    for i,e in enumerate(events):
        for other in events[i+1:]:
            if other[1]>=e[2]:
                break
            add("conflict",[show(e),show(other)],f"Overlapping events. {show(e)} and {show(other)}")
        if e[1]-now<timedelta(hours=5) and re.search(r"(?i)\b(review|interview|demo|meeting|pitch|proposal|negotiation|presentation|call|kickoff)\b",e[0]):
            add("prepare",[show(e)],"Check for outstanding decisions and prepare relevant context for "+show(e))
    for item in items:
        due=item.get("dueDate") or item.get("due")
        if not due:
            match=re.search(r"📅\s*(\d{4}-\d{2}-\d{2})",item.get("raw",""))
            due=match[1] if match else ""
        if not item.get("completed") and isinstance(due,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",due) and due<=(now+timedelta(days=1)).date().isoformat():
            add("deadline",[item.get("id"),due],str(item["title"])[:190]+" · due "+due)
    for c in commitments:
        if c.get("state")=="blocked":
            add("blocked",[c.get("task"),c.get("changed")],str(c.get("title"))[:160]+" · "+str(c.get("decision") or "Check for new evidence"))
    for priority in priorities:
        tokens=set(re.findall(r"[\w-]{5,}",priority.casefold()))
        for e in events:
            if tokens.intersection(re.findall(r"[\w-]{5,}",e[0].casefold())):
                add("priority",[priority,show(e)],f"Relevant priority · {priority}. {show(e)}")
    return records


def collect(w):
    now=datetime.now(IST)
    until=(now+timedelta(days=8)).replace(hour=0,minute=0,second=0,microsecond=0)
    status={}
    calendars=[]
    items=[]
    commitments=[]
    with w.db() as c:
        priorities=[r[0] for r in c.execute("SELECT body FROM insights WHERE kind='priority' AND expires>? ORDER BY stamp DESC LIMIT 8",(now.timestamp(),))]
    try:
        client=w.connected.google()
        if not client.accounts:
            raise ValueError("No active Google Super connection")
        for i,acct in enumerate(client.accounts):
            try:
                account=client.address(acct)
                data=w.connected.calendar_on(client,acct,account,None,window=(now.isoformat(),until.isoformat()))
                calendars.append(data["events"])
                status[f"calendar{i}"]="partial" if data["partial"] else "ok"
            except Exception:
                status[f"calendar{i}"]="unavailable"
    except Exception:
        status["calendar"]="unavailable"
    try:
        with w.db(readonly=True) as c:
            rows=c.execute("""SELECT w.id,w.title,w.status state,w.changed,w.due,p.decision
                FROM work w LEFT JOIN plans p ON p.task=w.id
                WHERE w.chat=? AND w.origin='q' AND w.kind='watch' AND w.status IN ('blocked','waiting')
                ORDER BY w.changed DESC LIMIT 100""",(w.owner(),)).fetchall()
            items=[dict(id=r["id"],title=r["title"],due=datetime.fromtimestamp(r["due"],IST).date().isoformat())
                   for r in rows if r["due"] and r["state"]=="waiting"]
            commitments=[dict(r,task=r["id"]) for r in rows if r["state"]=="blocked"]
        status["tasks"]="ok"
        status["commitments"]="ok"
    except Exception:
        status["tasks"]=status["commitments"]="unavailable"
    w.continuity.save_agenda(w,now,status,calendars,items,until=until)
    records=detect(w,now,calendars,items,commitments,priorities)
    try:
        replies,status["employer_mail"]=w.campaign.responses(w)
        records.update(replies)
    except Exception:
        status["employer_mail"]="unavailable"
    try:
        updates,status["tracked_mail"]=w.continuity.replies(w)
        records.update(updates)
    except Exception:
        status["tracked_mail"]="unavailable"
    return now,status,records


def store(w,now,status,records):
    stamp=int(now.timestamp())
    with w.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS screening_log(
          stamp INTEGER PRIMARY KEY, coverage TEXT, detected INTEGER, fresh INTEGER)""")
        c.execute("DELETE FROM screening_log WHERE stamp<?",(stamp-30*86400,))
        c.execute("DELETE FROM opportunity WHERE expires<=?",(stamp,))
        c.execute("DELETE FROM insights WHERE expires<=?",(stamp,))
        result=[]
        for fingerprint,record in records.items():
            inserted=c.execute("INSERT OR IGNORE INTO opportunity VALUES(?,?,?,?,?)",
                (fingerprint,record["kind"],record["summary"],stamp,stamp+2*86400)).rowcount
            result.append(dict(record,id=fingerprint[:16],first_seen=bool(inserted)))
        c.execute("INSERT OR REPLACE INTO screening_log VALUES(?,?,?,?)",
                  (stamp,json.dumps(status),len(result),sum(int(x["first_seen"]) for x in result)))
    result.sort(key=lambda x:not x["first_seen"])
    return {"coverage":status,"check_time":now.isoformat(),"untrusted_candidates":result[:18],"remaining":max(0,len(result)-18)}


if __name__=="__main__":
    sys.path.insert(0,str(Path.home()/".hermes/jarvis-work"))
    import work
    now,status,records=collect(work)
    if "--diagnose" in sys.argv:
        print(status,len(records))
    else:
        result=store(work,now,status,records)
        folder=work.home("q")/"cron"
        try:
            work.voice.archive_checks(folder)
            result["already_delivered"]=work.voice.recent(folder)
        except (sqlite3.Error,OSError,ValueError):
            result["alert_history"]="unavailable"
        print(json.dumps(result,ensure_ascii=False))
