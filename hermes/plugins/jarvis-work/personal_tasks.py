"""Private task list and reminders. The existing Telegram scheduler owns delivery."""
import datetime as dt
from contextlib import nullcontext
import re
import time
import uuid
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"enum": ["list", "add", "remind", "edit", "complete", "reopen", "cancel"]},
        "title": {"type": "string"},
        "due": {"type": ["string", "null"], "description": "Task deadline YYYY-MM-DD or ISO timestamp"},
        "at": {"type": ["string", "null"], "description": "Reminder time, ISO with timezone offset"},
        "repeat": {"enum": ["daily", "weekly", "none"]},
        "id": {"type": "string"},
        "revision": {"type": "integer"},
        "history": {"type": "boolean"}
    },
    "required": ["action"],
    "additionalProperties": False
}
DESCRIPTION = ("Shared private tasks and reminders. List before edits and use the returned id and revision. "
               "Add a task with an optional due date and optional reminder at. Use remind for a standalone alert. "
               "Use edit with at=null to remove an alert. Completing a task cancels its outstanding alert. "
               "Use daily or weekly repeat only when requested. Never schedule a second copy elsewhere.")


def init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS personal_tasks(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, due TEXT,
        status TEXT NOT NULL, revision INTEGER NOT NULL, changed INTEGER NOT NULL,
        source TEXT NOT NULL, reminder TEXT, UNIQUE(owner,source))""")
    c.execute("""CREATE INDEX IF NOT EXISTS personal_open ON personal_tasks(owner,due IS NULL,due,changed DESC)
                 WHERE status='open'""")
    c.execute("""CREATE INDEX IF NOT EXISTS active_reminder ON work(chat,due)
                 WHERE origin='q' AND worker='q' AND kind='reminder' AND status IN ('waiting','running','blocked')""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS personal_repeat AFTER UPDATE OF status ON work
        WHEN NEW.kind='reminder' AND NEW.status='completed' AND NEW.mode='personal_repeat'
        AND NEW.cadence IN (1440,10080) AND NEW.evidence IS NOT NULL
        BEGIN
          UPDATE work SET status='waiting',revision=revision+1,
            due=(SELECT slot+NEW.cadence*60*(1+max(0,NEW.changed-slot)/(NEW.cadence*60))
                 FROM deliveries WHERE task=NEW.id AND revision=NEW.revision AND status='accepted' LIMIT 1)
          WHERE id=NEW.id AND revision=NEW.revision;
        END""")


def deadline(value):
    if value is None:
        return None
    if len(value)==10:
        return dt.date.fromisoformat(value).isoformat()
    stamp = dt.datetime.fromisoformat(value)
    if not stamp.tzinfo:
        raise ValueError("Include a timezone offset")
    return stamp.astimezone(IST).isoformat()


def alert_time(value):
    stamp = dt.datetime.fromisoformat(value)
    if not stamp.tzinfo or stamp.timestamp() <= time.time():
        raise ValueError("Choose a future time with timezone")
    return int(stamp.timestamp())


_TASKS="t.owner=?"
_REMINDERS="chat=? AND origin='q' AND worker='q' AND kind='reminder'"
_OPEN_TASKS=_TASKS+" AND t.status='open'"
_ACTIVE_ALERTS=_REMINDERS+" AND status IN ('waiting','running','blocked')"


def list_rows(c,owner,history=False,*,ident=None,limit=-1):
    where=_TASKS if history else _OPEN_TASKS
    params=(owner,)
    if ident is not None:
        where+=" AND t.id=?"
        params+=(ident,)
    result=[]
    for row in c.execute(f"""SELECT t.*,r.due AS alert,r.status AS alert_state
            FROM personal_tasks t LEFT JOIN work r ON r.id=t.reminder AND r.chat=t.owner
            WHERE {where} ORDER BY t.due IS NULL,t.due,t.changed DESC LIMIT ?""",(*params,limit)):
        item = {k: row[k] for k in ("id","title","due","revision","status","changed")}
        item["source"] = row["source"].split(":")[0]
        if row["alert_state"] in ("waiting","running","blocked"):
            item["reminder_id"] = row["reminder"]
            item["alert_status"] = row["alert_state"]
            item["at"] = dt.datetime.fromtimestamp(row["alert"],IST).isoformat() if row["alert"] else None
        result.append(item)
    return result


def reminders(c,owner,history=False,*,limit=-1):
    result=[]
    where=_REMINDERS if history else _ACTIVE_ALERTS
    for row in c.execute(f"""SELECT id,title,revision,status,due,cadence,anchor FROM work
            WHERE {where} ORDER BY due LIMIT ?""",(owner,limit)):
        item = dict(row)
        item["at"] = dt.datetime.fromtimestamp(item.pop("due"),IST).isoformat() if row["due"] else None
        item["repeat"] = {1440:"daily",10080:"weekly"}.get(item.pop("cadence"),"none")
        item["source"] = "Codex" if (item.pop("anchor",None) or "").startswith("Codex:") else "Q"
        result.append(item)
    return result


def listing(c,owner,history=False):
    return dict(tasks=list_rows(c,owner,history),reminders=reminders(c,owner,history))


def page(c,owner,resource,count_only):
    # Count and page are served by the same snapshot and the same predicates.
    table,read=("work WHERE "+_ACTIVE_ALERTS,reminders) if resource=="reminders" else ("personal_tasks t WHERE "+_OPEN_TASKS,list_rows)
    count=c.execute("SELECT count(*) FROM "+table,(owner,)).fetchone()[0]
    return count,read(c,owner,limit=10) if count and not count_only else []


def create_alert(w,c,owner,title,at,repeat,origin):
    due = alert_time(at)
    existing = c.execute("""SELECT id FROM work WHERE chat=? AND kind='reminder' AND status='waiting'
                         AND due=? AND title=?""",(owner,due,title)).fetchone()
    if existing:
        raise ValueError("Reminder already scheduled")
    anchor = origin+":"+uuid.uuid4().hex
    w.continuity.insert_reminders(w,c,owner,anchor,[(due,title)],focus=False)
    ident = c.execute("SELECT id FROM work WHERE chat=? AND anchor=? AND kind='reminder'",(owner,anchor)).fetchone()[0]
    if repeat != "none":
        c.execute("UPDATE work SET mode='personal_repeat',cadence=? WHERE id=?",
                  ({"daily":1440,"weekly":10080}[repeat],ident))
    return ident


def execute(w,args,origin="Q",request=None,*,transaction=None):
    if set(args)-SCHEMA["properties"].keys():
        raise ValueError("Unexpected task fields")
    action = args["action"]
    owner = w.owner()
    now = int(time.time())
    if any(not isinstance(value, str) for key,value in args.items() if key in ("title","id","due","at","repeat") and value is not None):
        raise ValueError("Invalid field")
    if "revision" in args and type(args["revision"]) is not int:
        raise ValueError("Invalid revision")
    if args.get("repeat","none") not in ("none","daily","weekly"):
        raise ValueError("Invalid repeat")
    if action=="list":
        with w.db(readonly=True) as c:
            return listing(c,owner,args.get("history",False))
    if action not in SCHEMA["properties"]["action"]["enum"]:
        raise ValueError("Invalid action")
    if action in ("complete","cancel","reopen") and set(args)-{"id","revision","action"}:
        raise ValueError("Use only the id and revision")
    if action in ("add","remind") and set(args)&{"id","revision"}:
        raise ValueError("New records have no id")
    with (nullcontext(transaction) if transaction is not None else w.db()) as c:
        ident = args.get("id")
        task = c.execute("SELECT * FROM personal_tasks WHERE id=? AND owner=?",(ident,owner)).fetchone() if ident is not None else None
        if action in ("add","remind"):
            title = w.clean(args["title"],200)
            if not title.isprintable():
                raise ValueError("Use a single line")
            source = origin+":"+str(request or uuid.uuid4().hex)
            due = deadline(args.get("due"))
            if action=="add":
                existing = c.execute("""SELECT id FROM personal_tasks WHERE owner=? AND
                    (source=? OR (status='open' AND lower(title)=lower(?) AND due IS ?))""",
                    (owner,source,title,due)).fetchone()
                if existing:
                    return {"existing":True,"id":existing[0]}
                ident = uuid.uuid4().hex
            elif due or not args.get("at"):
                raise ValueError("Specify the reminder time using at")
            if args.get("repeat","none")!="none" and not args.get("at"):
                raise ValueError("Specify a reminder time")
            alert = create_alert(w,c,owner,title,args["at"],args.get("repeat","none"),origin) if args.get("at") else None
            if action=="remind":
                return {"id":alert,"revision":1,"status":"waiting","at":args["at"],"title":title}
            c.execute("INSERT INTO personal_tasks VALUES(?,?,?,?, 'open',1,?,?,?)",
                      (ident,owner,title,due,now,source,alert))
        elif task:
            if args.get("revision") != task["revision"]:
                raise ValueError("Refresh the task list")
            title = w.clean(args.get("title",task["title"]),200)
            if not title.isprintable():
                raise ValueError("Use a single line")
            due = deadline(args.get("due",task["due"]))
            status = {"complete":"completed","cancel":"cancelled","reopen":"open","edit":"open"}[action]
            if (task["status"]=="open") == (action=="reopen"):
                raise ValueError("Check the task status")
            alert = task["reminder"]
            if alert and (action!="edit" or "at" in args or title!=task["title"]):
                row = c.execute("SELECT * FROM work WHERE chat=? AND id=?",(owner,alert)).fetchone()
                if row and row["status"]=="running":
                    raise ValueError("Delivery in progress. Refresh before changing the task")
                if row and row["status"]=="waiting":
                    if action=="edit" and "at" not in args:
                        c.execute("UPDATE work SET title=?,goal=?,revision=revision+1,changed=? WHERE id=?",
                                  (title,title,now,alert))
                    else:
                        c.execute("UPDATE work SET status='cancelled',due=NULL,revision=revision+1,changed=? WHERE id=?",
                                  (now,alert))
                        alert = None
            if args.get("at"):
                alert = create_alert(w,c,owner,title,args["at"],args.get("repeat","none"),origin)
            elif "repeat" in args:
                raise ValueError("Specify a reminder time")
            c.execute("""UPDATE personal_tasks SET title=?,due=?,status=?,changed=?,revision=revision+1,
                         reminder=? WHERE id=? AND owner=?""",(title,due,status,now,alert,ident,owner))
        else:
            if action not in ("edit","cancel") or set(args)-{"id","revision","action","at","title"}:
                raise ValueError("Choose an active reminder")
            fields = {}
            if "title" in args:
                fields["title"] = args["title"]
            if "at" in args:
                fields["due"] = alert_time(args["at"])
            return update_reminder(w,c,owner,ident,args["revision"],action,fields)
        return list_rows(c,owner,True,ident=ident)[0]


def update_reminder(w,c,owner,ident,revision,action,fields):
    row = c.execute("""SELECT * FROM work WHERE chat=? AND id=? AND kind='reminder' AND origin='q'
        AND worker='q' AND revision=? AND status='waiting'""",(owner,ident,revision)).fetchone()
    if not row or row["approved"] or row["audience"] or not w.component("upcoming").eligible(c,ident,int(time.time())):
        raise ValueError("Refresh the reminders list")
    title = w.clean(fields.get("title",row["title"]),200)
    if not title.isprintable():
        raise ValueError("Use a single line")
    due = fields.get("due",row["due"]) if action=="edit" else None
    status = "waiting" if due else "cancelled"
    c.execute("""UPDATE work SET title=?,goal=?,due=?,status=?,revision=revision+1,changed=? WHERE id=?""",
              (title,title,due,status,int(time.time()),ident))
    c.execute("UPDATE personal_tasks SET revision=revision+1,changed=? WHERE owner=? AND reminder=?",
              (int(time.time()),owner,ident))
    return {"id":ident,"revision":revision+1,"status":status,"title":title,"due":due}


def cancel_named(w,mid,text):
    match=re.fullmatch(r"(?i)(?:please )?(?:cancel|remove|delete|stop) (?:my |the )?reminder (?:to |for |about |called )?(.{1,180}?)[.!]?",text.strip())
    if not match:return
    name=match[1].casefold().strip()
    if re.search(r"(?i)\b(?:also|then|and|but|instead)\b|[;\n]",name):return
    owner=w.owner()
    with w.db() as c:
        rows=[r for r in reminders(c,owner) if r["title"].casefold().strip().rstrip(".")==name]
        if len(rows)>1:return "I found more than one reminder with that title. Which time should I cancel?"
        if not rows:return
        row=rows[0]
        if row["status"]!="waiting":return "That reminder is already processing. Check its status before retrying."
        result=execute(w,dict(action="cancel",id=row["id"],revision=row["revision"]),request=mid,transaction=c)
        if result["status"]!="cancelled":raise ValueError("Cancellation unverified")
        w.conversation.pointer(c,owner,mid,row["id"])
        return f"Cancelled the “{row['title']}” reminder."


def telegram(w,mid,text):
    if (answer:=cancel_named(w,mid,text)):return answer
    match = re.fullmatch(r"(?i)(?:please )?(?:add|create|put) (?:a task (?:to|for) |(?:the )?task[: ]+)?(.+?) (?:as a task|to my (?:tasks|task inbox))(?: for (today|tomorrow))?[.!]?",text.strip())
    if not match:
        match = re.fullmatch(r"(?i)(?:please )?(?:add|create) (?:a )?task(?: to| for|:)? (.+?)(?: for (today|tomorrow))?[.!]?",text.strip())
    if not match:
        return None
    title, day = match.groups()
    if re.search(r"(?i)\b(remind|every|at \d|and add|and also)\b",title):
        return None
    due = (dt.datetime.now(IST).date()+dt.timedelta(days=day=="tomorrow")).isoformat() if day else None
    with w.db() as c:
        result = execute(w,dict(action="add",title=title,due=due),request=mid,transaction=c)
        w.conversation.pointer(c,w.owner(),mid,None)
    return ("Already on your list" if result.get("existing") else "Added to Tasks")+" — "+title+(" · "+due if due else "")
