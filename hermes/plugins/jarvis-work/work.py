"""Shared work state. Local SQLite transactions never span provider calls."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
import uuid
import importlib.util
from functools import lru_cache

# Each plugin generation has its own service instances. A name outside these
# layers always gets a fresh module, including plugins with per-call state.
_LAYERS = {
    "dialogue": "adaptive conversation rapid quick_reads quick_math quotes voice followups",
    "memory": "owner_profile judgment initiative journey reporting continuity cron_guard",
    "access": "access connected source_checks draft_consent operations coord",
    "spaces": "personal_tasks space_entries space_links space_design widgets spaces upcoming",
    "workflow": "authoring planner execution goals batches outcomes plus_one next_step verified_outcomes",
    "research": "campaign shortlist role_fit cv_facts discovery resume site",
    "execution": "computer handoff watch_events flight_follow",
}
_SHARED=frozenset(" ".join(_LAYERS.values()).split())
_modules={}
_load_lock=threading.RLock()


def component(name):
    if name not in _SHARED:return _load_component(name)
    with _load_lock:
        if name not in _modules:_modules[name]=_load_component(name)
        return _modules[name]


def __getattr__(name):
    source="plus_one" if name=="plus" else name
    if source not in _SHARED:raise AttributeError(name)
    value=component(source)
    globals()[name]=value
    return value


class _Services:
    """The same lazy binding for calls inside this file and external plugin users."""
    __slots__=()
    def __getattr__(self,name):
        if name in globals():return globals()[name]
        return __getattr__(name)


services=_Services()


def _load_component(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+".py"))
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def file_version(path):
    return _version(path.stat())


def _version(st):
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns


@lru_cache(maxsize=1)
def _sent_snapshot(path,version):
    # Revalidate the opened file to avoid caching a concurrent replacement.
    with os.fdopen(os.open(path,os.O_RDONLY | os.O_NOFOLLOW),"rb") as stream:
        data=json.load(stream)
        if _version(os.fstat(stream.fileno()))!=version or file_version(path)!=version:
            raise ValueError("Receipt file changed during read")
    if not isinstance(data,dict):raise ValueError("Invalid delivery index")
    return data


def sent_index(path):
    """Cache one parsed receipt index, never a second copy of its raw bytes."""
    try:
        st=path.lstat()
        if not stat.S_ISREG(st.st_mode):return {}
        return _sent_snapshot(path,_version(st))
    except (ValueError,OSError):
        return {}


ROOT = Path.home()/".hermes"
STATE = ROOT/"shared-context"/"work.sqlite3"
VISIBLE = ("q",)
ALIASES = {"default":"jarvis","main":"jarvis"}
_host_file=Path(__file__).with_name('.q-host.json')
_host=json.loads(_host_file.read_text()) if _host_file.is_file() else {}
ALIASES.update(_host.get("aliases",{}))

SECRET = re.compile(r"(?i)(?:\b(?:password|token|secret|api[_ -]?key)\s*[:=]\s*\S+|bearer\s+\S+|-----BEGIN .*PRIVATE KEY|[0-9]{8,12}:[\w-]{25,}|\b(?:sk-|ghp_|xoxb-|ya29\.)[\w-]{15,})")


def profile(name):
    name = str(name or "").strip().lower()
    return ALIASES.get(name, name)


def home(name):
    if name not in VISIBLE:
        raise ValueError("Unknown worker")
    return ROOT/"profiles"/name


def owner():
    match = re.search(r"""(?m)^TELEGRAM_HOME_CHANNEL=["']?([1-9]\d+)["']?\s*$""", (ROOT/".env").read_text())
    if not match:
        raise ValueError("Private Telegram owner unavailable")
    return match[1]


def clean(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value)>limit or SECRET.search(value):
        raise ValueError("Missing, oversize or sensitive work field")
    return value.strip()


def key(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False).encode()).hexdigest()


# Each worker thread owns its connection and prepared statements. Never cache
# query results, approvals or owner identities. Reopen on a database replacement.
_local=threading.local()


def _connection(readonly):
    slot="reader" if readonly else "writer"
    try:
        stat=STATE.stat()
    except FileNotFoundError:
        if readonly:
            with db():pass
            return _connection(True)
        STATE.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        os.close(os.open(STATE,os.O_CREAT | os.O_RDWR,0o600))
        stat=STATE.stat()
    if not readonly and (stat.st_mode & 0o777)!=0o600:
        os.chmod(STATE,0o600)
    key=(os.getpid(),STATE,stat.st_dev,stat.st_ino)
    cached=getattr(_local,slot,None)
    if cached and cached[0]==key:
        return cached[1]
    if cached:
        cached[1].close()
        delattr(_local,slot)
    con=(sqlite3.connect(STATE.as_uri()+"?mode=ro",uri=True,timeout=0.2) if readonly
         else sqlite3.connect(STATE,timeout=10))
    con.row_factory=sqlite3.Row
    if readonly and not con.execute("SELECT 1 FROM sqlite_master WHERE name='turns_expiry'").fetchone():
        con.close()
        with db():pass
        return _connection(True)
    if not readonly:
        # Local per-owner SQLite file. Keep durable commits while readers and
        # background workers share the ledger.
        if con.execute("PRAGMA journal_mode").fetchone()[0]!="wal":
            try:
                con.execute("PRAGMA journal_mode=WAL").fetchone()
            except sqlite3.OperationalError as err:
                if err.sqlite_errorcode!=sqlite3.SQLITE_BUSY:
                    con.close()
                    raise
        con.execute("PRAGMA synchronous=FULL")
    setattr(_local,slot,(key,con))
    if not readonly:_local.schema=None
    return con


def close_db():
    for slot in ("reader","writer"):
        cached=getattr(_local,slot,None)
        if cached:
            cached[1].close()
            delattr(_local,slot)


def _track_reminders(con):
    """Observe only this writer's changes, including updates made by SQLite triggers."""
    def dirty():
        _local.reminder_dirty=True
        return 1
    if _local.schema is None:con.create_function("q_reminder_changed",0,dirty)
    # TEMP triggers disappear with the connection. Older workers can use the same DB.
    for action,watch in (("INSERT","NEW.kind='reminder'"),("DELETE","OLD.kind='reminder'"),
                         ("UPDATE","OLD.kind='reminder' OR NEW.kind='reminder'")):
        con.execute(f"""CREATE TEMP TRIGGER IF NOT EXISTS q_work_{action}
            AFTER {action} ON main.work WHEN {watch}
            BEGIN SELECT q_reminder_changed(); END""")
    for action in ("INSERT","UPDATE","DELETE"):
        con.execute(f"""CREATE TEMP TRIGGER IF NOT EXISTS q_personal_{action}
            AFTER {action} ON main.personal_tasks BEGIN SELECT q_reminder_changed(); END""")
    for action,row in (("INSERT","NEW"),("DELETE","OLD"),("UPDATE OF task,channel,target,slot,revision,updated,status,receipt","NEW")):
        match=f"id={row}.task" if row=="OLD" or action=="INSERT" else "id IN (OLD.task,NEW.task)"
        con.execute(f"""CREATE TEMP TRIGGER IF NOT EXISTS q_delivery_{action.split()[0]}
            AFTER {action} ON main.deliveries
            WHEN EXISTS(SELECT 1 FROM work WHERE {match} AND kind='reminder')
            BEGIN SELECT q_reminder_changed(); END""")


_SCHEMA=("journey","initiative","owner_profile","judgment","plus_one","coord",
         "conversation","goals","batches","shortlist","campaign","discovery")
_MIGRATIONS=("continuity","personal_tasks","rapid","quotes","followups")


@lru_cache(maxsize=1)
def _schema_build():
    # Bind the fast reopen path to this installed generation and all schema providers.
    names=("work",*_SCHEMA,"authoring","planner","outcomes","resume",*_MIGRATIONS)
    return key(*(file_version(Path(__file__).with_name(n+".py")) for n in names))


def _ensure_schema(con,version):
    build=_schema_build()
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='q_schema'").fetchone():
        if con.execute("SELECT 1 FROM q_schema WHERE build=? AND version=?",(build,version)).fetchone():
            return
    _init_schema(con)
    con.execute("BEGIN IMMEDIATE")
    for name in _MIGRATIONS:
        mod=component(name)
        (mod.init if name=="personal_tasks" else mod.schema)(con)
    con.execute("CREATE TABLE IF NOT EXISTS q_schema(id INTEGER PRIMARY KEY, build TEXT, version INTEGER)")
    con.execute("INSERT OR REPLACE INTO q_schema VALUES(1,?,?)",
                (build,con.execute("PRAGMA schema_version").fetchone()[0]))


@contextmanager
def db(*,readonly=False):
    con=_connection(readonly)
    if con.in_transaction:
        raise RuntimeError("Nested work transaction")
    try:
        if readonly:
            con.execute("BEGIN")
        else:
            _local.reminder_dirty=False
            con.execute("BEGIN IMMEDIATE")
            version=con.execute("PRAGMA schema_version").fetchone()[0]
            if _local.schema!=version:
                _ensure_schema(con,version)
                _track_reminders(con)
                version=con.execute("PRAGMA schema_version").fetchone()[0]
                con.commit()
                _local.schema=version
                con.execute("BEGIN IMMEDIATE")
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    if not readonly and (_local.reminder_dirty or getattr(_local,'reminder_pending',False)):
        # The scheduler commit is authoritative. A failed projection cannot undo it.
        refresh_reminders(con)


def refresh_reminders(con):
    try:
        services.space_links.sync(_worker,con)
        _local.reminder_pending=False
    except Exception as exc:
        _local.reminder_pending=True
        import logging
        logging.getLogger(__name__).warning("Q reminder view deferred (%s)",type(exc).__name__)


def record_activity(chat, app, anchor, kind, account, *, started=None, resource=None):
    """Only trusted handler callbacks can record activity. Never store an OAuth URL."""
    if str(chat)!=owner() or not re.fullmatch(r"[a-z0-9_-]{1,90}",app):
        return
    if kind=="closed":
        with db() as c:
            c.execute("DELETE FROM app_activity WHERE chat=? AND app=? AND anchor=? AND kind='requested'",
                      (str(chat),app,str(anchor)))
        return
    if kind not in ("requested","connected","observed","repository") or not account or not str(anchor).isdigit():
        return
    now=int(time.time())
    if kind=="connected" and (not started or not 0<=now-started<=660):
        return
    if resource and not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+",resource):
        return
    with db() as c:
        c.execute("DELETE FROM app_activity WHERE confirmed<?",(now-86400,))
        if kind=="connected":
            c.execute("DELETE FROM app_activity WHERE chat=? AND app=? AND anchor=? AND kind IN ('requested','recovered') AND binding=?",
                      (str(chat),app,str(anchor),key(chat,app,account)))
        c.execute("""INSERT OR IGNORE INTO app_activity
            (chat,app,anchor,kind,binding,started,confirmed,resource) VALUES(?,?,?,?,?,?,?,?)""",
            (str(chat),app,str(anchor),kind,key(chat,app,account),started or now,now,resource))


def recent_activity(chat, *, screening=False):
    """Read owner-scoped evidence for interactive and hourly work, never authority."""
    if str(chat)!=owner():
        return []
    now=int(time.time())
    with db(readonly=True) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='app_activity'").fetchone():
            return []
        rows=c.execute("""SELECT app,kind,started,confirmed,resource,binding FROM app_activity
            WHERE chat=? AND confirmed BETWEEN ? AND ? AND kind!='requested'
            AND (?=0 OR kind IN ('connected','recovered')) ORDER BY confirmed DESC,rowid DESC LIMIT 100""",
            (str(chat),now-86400,now,int(screening))).fetchall()
        events=[]
        seen=set()
        bindings={}
        switched=set()
        for row in rows:
            if row["kind"] in ("observed","connected","recovered"):
                current=bindings.setdefault(row["app"],row["binding"])
                if not screening and current!=row["binding"]:
                    switched.add(row["app"])
                    continue
            if not screening and (row["app"] in switched or (
                    row["kind"]=="repository" and row["app"] in bindings)):
                # Only use a repository observed after the most recent account check.
                # A repository owner is not a connector account ID.
                continue
            if not screening and (row["app"],row["kind"]) in seen:
                continue
            seen.add((row["app"],row["kind"]))
            item=dict(app=row["app"],kind=row["kind"],at=row["confirmed"])
            if not screening and row["kind"] in ("observed","connected","recovered"):
                item["binding_hash"]=row["binding"]
            if row["kind"] in ("connected","recovered"):
                item.update(provider="Composio",requested_at=row["started"])
                if row["kind"]=="recovered":
                    item["verified_at"]=item.pop("at")
                    item["at"]=row["started"]
            if row["resource"]:
                item["resource"]=row["resource"]
            events.append(item)
        if screening:
            # Existing receipts are already transactional. Read their state directly.
            actions=c.execute("""SELECT a.changed,json_extract(a.payload,'$.action') AS action
                FROM approvals a JOIN work w ON w.id=a.task
                WHERE a.origin='q' AND w.origin='q' AND w.chat=? AND a.state='verified'
                AND a.receipt IS NOT NULL AND a.changed BETWEEN ? AND ? AND json_valid(a.payload)
                ORDER BY a.changed DESC LIMIT 8""",(str(chat),now-86400,now))
            for row in actions:
                if row["action"] in ("email","create_event","move_event","web_form","job_portal"):
                    events.append(dict(kind="verified_action",action=row["action"],at=row["changed"]))
        return events


def recover_connections(router,*,min_age=0):
    """Reconcile delivered sign-in links if the gateway restarted during consent."""
    chat=owner()
    now=int(time.time())
    with db() as c:
        c.execute("DELETE FROM app_activity WHERE confirmed<?",(now-86400,))
        pending=c.execute("""SELECT app,anchor,started,binding FROM app_activity
            WHERE chat=? AND kind='requested' AND started BETWEEN ? AND ?
            ORDER BY started DESC LIMIT 8""",(chat,now-86400,now-min_age)).fetchall()
    if not pending:
        return
    from datetime import datetime
    client=router()
    checked={}
    for row in pending:
        try:
            if row["app"] not in checked:
                checked[row["app"]]=client.info(row["app"]).get("connected_account") or {}
            account=checked[row["app"]]
            if (account.get("status")!="ACTIVE" or not account.get("id")
                    or key(chat,row["app"],account["id"])!=row["binding"]):
                continue
            created=datetime.fromisoformat(account["created_at"].replace("Z","+00:00"))
            if not created.tzinfo or not row["started"]-120<=created.timestamp()<=row["started"]+660:
                continue
            with db() as c:
                updated=c.execute("""UPDATE OR IGNORE app_activity SET kind='recovered',confirmed=?
                    WHERE chat=? AND app=? AND anchor=? AND binding=? AND kind='requested'""",
                    (now,chat,row["app"],row["anchor"],row["binding"])).rowcount
                if updated:
                    # The original Telegram event is gone after a process restart.
                    # Acknowledge recovery once, never manufacture a new owner turn.
                    label=row["app"].replace("_"," ")
                    services.operations.owner_notice(c,chat,"q",
                        f"I verified the {label} connection after restarting. If you were waiting on a lookup, send it again.",now)
        except (KeyError,ValueError,TypeError,OSError,StopIteration):
            continue


def _init_schema(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS work(
      id TEXT PRIMARY KEY, origin TEXT NOT NULL, source TEXT NOT NULL, worker TEXT NOT NULL,
      kind TEXT NOT NULL, goal TEXT NOT NULL, title TEXT NOT NULL, revision INTEGER DEFAULT 1,
      status TEXT DEFAULT 'waiting', due INTEGER, cadence INTEGER, mode TEXT, stop TEXT,
      expires INTEGER, chat TEXT, anchor TEXT, prior TEXT, summary TEXT, evidence TEXT,
      claim TEXT, lease INTEGER, failures INTEGER DEFAULT 0, changed INTEGER,
      audience TEXT, scope TEXT, approved INTEGER DEFAULT 0, consumed INTEGER DEFAULT 0,
      UNIQUE(origin,source,worker,kind));
    CREATE INDEX IF NOT EXISTS due_work ON work(status,due);
    CREATE TABLE IF NOT EXISTS coach_events(
      fingerprint TEXT PRIMARY KEY, task TEXT UNIQUE, created INTEGER, expires INTEGER, disposition TEXT);
    CREATE TABLE IF NOT EXISTS watch_health(
      task TEXT PRIMARY KEY, rev INTEGER NOT NULL, started INTEGER NOT NULL,
      attempts INTEGER NOT NULL, notice INTEGER);
    CREATE TABLE IF NOT EXISTS request_policy(
      task TEXT PRIMARY KEY, automatic_deadline INTEGER NOT NULL, scheduled_at INTEGER, scope TEXT);
    CREATE TABLE IF NOT EXISTS results(
      task TEXT, slot INTEGER, revision INTEGER, body TEXT, evidence TEXT,
      created INTEGER, PRIMARY KEY(task,slot,revision));
    CREATE TABLE IF NOT EXISTS deliveries(
      task TEXT,slot INTEGER,channel TEXT,target TEXT,revision INTEGER,body TEXT,
      status TEXT DEFAULT 'queued',receipt TEXT,updated INTEGER,
      PRIMARY KEY(task,slot,channel,target));
    CREATE INDEX IF NOT EXISTS pending_delivery ON deliveries(status,task,slot);
    CREATE INDEX IF NOT EXISTS pending_redaction ON deliveries(updated) WHERE body!='';
    CREATE INDEX IF NOT EXISTS open_work ON work(chat,origin,status,changed DESC);
    CREATE TABLE IF NOT EXISTS app_activity(
      chat TEXT NOT NULL, app TEXT NOT NULL, anchor TEXT NOT NULL,
      kind TEXT NOT NULL, binding TEXT NOT NULL, started INTEGER NOT NULL,
      confirmed INTEGER NOT NULL, resource TEXT,
      PRIMARY KEY(chat,app,anchor,kind));
    CREATE INDEX IF NOT EXISTS recent_app_activity ON app_activity(chat,confirmed DESC);
    CREATE TABLE IF NOT EXISTS anchors(origin TEXT,mid TEXT,reply TEXT,stamp INTEGER,PRIMARY KEY(origin,mid));
    CREATE INDEX IF NOT EXISTS anchors_stamp ON anchors(stamp);
    CREATE TABLE IF NOT EXISTS previews(
      origin TEXT,anchor TEXT,task TEXT,revision INTEGER,expires INTEGER,
      PRIMARY KEY(origin,anchor));
    CREATE INDEX IF NOT EXISTS expiry_previews ON previews(expires);
    """)
    for name in _SCHEMA:
        component(name).schema(con)
    con.executescript(services.authoring.SCHEMA)
    for name in ("planner","outcomes","resume"):
        component(name).schema(con)


def timestamp(value):
    d=datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if d.tzinfo is None:
        raise ValueError("Specify a date and timezone offset")
    return int(d.timestamp())


def view(row):
    record={k:row[k] for k in ("id","origin","source","worker","title","status","revision",
        "summary","evidence","cadence","mode","stop","scope","approved","due","expires")}
    for k in ("due","expires"):
        if record[k]:
            record[k]=datetime.fromtimestamp(record[k],timezone.utc).isoformat()
    return record


def create(origin, args, chat=None, anchor=None, *, selection=None):
    if origin!="q" or not chat or args.get("consult") or args.get("recipient","q")!="q":
        raise ValueError("Only Q can own and execute work. No specialist assignments.")
    worker=origin
    kind="watch"
    if not (home(worker)/"config.yaml").is_file():
        raise ValueError("Q unavailable")
    source=clean(args.get("source_id"),200)
    title=clean(args.get("title"),200)
    goal=clean(args.get("instructions"),4000)
    now=int(time.time())
    cadence=int(args.get("minutes") or 0)
    due=timestamp(args["at"]) if args.get("at") else now
    if not cadence and re.search(r"(?i)\b(hourly|every hour)\b",goal) and (args.get("target") or services.goals.DETECT.search(goal)):
        args=dict(args,minutes=60)
        cadence=60
    for item in args.get("links",[]):
        if isinstance(item,dict) and item.get("kind")=="site":
            identifier=clean(item["id"],220)
            if not services.site.careers_view(identifier):
                services.site.origin(identifier)
    quantity=services.goals.parse(args,now,due)
    if quantity:
        args=dict(args,stop=args.get("stop") or f"{quantity[0]} {quantity[2]} verified")
        cadence=cadence or 15
    ongoing=args.get("until_stopped") is True
    if ongoing:
        if (cadence<1 or quantity or args.get("expires") or args.get("stop") or
                any(args.get(k) for k in ("steps","routes","allow_proposals","format","parallel"))):
            raise ValueError("Choose a positive interval for an ongoing read-only routine without a separate end condition.")
        args=dict(args,stop="Until the owner stops this routine")
    stop=clean(args.get("stop"),500) if cadence else None
    expires=timestamp(args["expires"]) if args.get("expires") else None
    if not expires and (quantity or not cadence):
        expires=services.goals.deadline(goal,now,due)
    mode=args.get("mode","change")
    if (expires and expires<=max(due,now)) or cadence<0 or (cadence and not ongoing and (not expires or expires<=max(now,due))) or mode not in ("change","each"):
        raise ValueError("Use a positive interval, stop condition and expiry beyond the first check")
    plan=services.authoring.compile_plan(_worker,args,title,goal,cadence,now)
    if plan['windows']:
        due=services.authoring.slot(plan,due-1)
        if expires and due>=expires:raise ValueError("No permitted check before expiry.")
    with db() as c:
        previous=c.execute("SELECT * FROM work WHERE origin=? AND source=? AND worker=? AND kind=?",
                           (origin,source,worker,kind)).fetchone()
        # Store declared timing separately from the current wake or retry time.
        scheduled=due if args.get("at") else None
        automatic=not args.get("expires") and expires is not None
        scope=key({k:args[k] for k in (*services.authoring.FIELDS,"allow_proposals","steps","routes","criteria","format","expected_rows",
                  "review","parallel","family","links","target","unit","metric") if args.get(k) is not None})
        if not previous and not source.startswith("mobile:") and not selection:
            for candidate in c.execute("""SELECT w.*,p.automatic_deadline,p.scheduled_at,p.scope AS request_scope
                    FROM work w JOIN request_policy p ON p.task=w.id
                    WHERE w.chat=? AND w.origin=? AND w.worker=? AND w.kind='watch'
                    AND w.status IN ('waiting','running','blocked') AND (w.expires IS NULL OR w.expires>?)""",
                    (chat,origin,worker,now)):
                if candidate["request_scope"]!=scope or candidate["scheduled_at"]!=scheduled:continue
                if bool(candidate["automatic_deadline"])!=automatic:continue
                if services.coord.same_request(c,candidate,args,goal,title,cadence,expires,mode,stop):
                    previous=candidate
                    break
        if previous:
            return dict(view(previous),duplicate=True,dispatch=previous["status"],found=True,
                        plan=services.authoring.describe(c,previous['id']))
        task=uuid.uuid4().hex
        c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,due,cadence,mode,stop,expires,chat,anchor,changed)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (task,origin,source,worker,kind,goal,title,due,cadence,mode,stop,expires,chat,anchor,now))
        c.execute("INSERT INTO request_policy VALUES(?,?,?,?)",(task,int(automatic),scheduled,None if selection else scope))
        services.journey.record(c,services.journey.root(chat,anchor,task),('work',task,due),1,
                       'batch' if quantity else 'watch' if cadence else 'task','opened','review',now=now)
        if anchor:
            skip,trip,calendar=services.plus.scope(chat,anchor)
            c.execute("INSERT OR IGNORE INTO plus_policy VALUES(?,?,?,?)",(task,int(skip),int(trip),int(calendar)))
        services.coord.attach(c,task,args,now,chat)
        services.planner.start(c,task,args,now)
        if quantity:
            c.execute("INSERT INTO goals(task,target,metric,unit,started,automatic) VALUES(?,?,?,?,?,?)",(task,*quantity))
        if args.get("parallel") is True:
            if not quantity or args.get("minutes"):
                raise ValueError("Use parallel for a counted goal without a fixed interval.")
            c.execute("INSERT INTO parallel_goals VALUES(?)",(task,))
        services.outcomes.attach(c,_worker,task,args)
        if selection:
            message,items,profile_id=selection
            if not quantity or quantity[1]!="applications" or len(items)!=quantity[0] or chat!=owner():
                raise ValueError("Invalid selection")
            c.execute("INSERT INTO displayed_lists VALUES(?,?,?)",(task,str(message),json.dumps(items)))
            if profile_id and c.execute("SELECT 1 FROM job_profiles WHERE id=? AND active=1",(profile_id,)).fetchone():
                c.execute("INSERT INTO job_runs VALUES(?,?,1,?)",(task,profile_id,"listed:"+task))
            services.shortlist.enqueue(c,_worker,{"id":task},services.goals.candidates(_worker,{"items":items}))
        current=c.execute("SELECT * FROM work WHERE id=?",(task,)).fetchone()
        report=services.authoring.attach(c,current,plan,now)
        actual=c.execute("SELECT * FROM work WHERE id=?",(task,)).fetchone()
        return dict(view(actual),found=True,dispatch="queued" if actual['status']=='waiting' else 'approval',
                    duplicate=False,plan=report,**({'show_exactly':report['show_exactly']} if 'show_exactly' in report else {}))


def manage(origin,chat,anchor,a):
    action=a["action"]
    if action=="create":
        return create(origin,a,chat,anchor)
    if action=='edit' and a.get('id'):
        with db() as c:
            if c.execute("SELECT 1 FROM work WHERE chat=? AND origin='q' AND id=? AND kind='reminder'",(chat,a['id'])).fetchone():
                if set(a)-{'action','id','revision','title','at'}:
                    raise ValueError('Only title and at can be changed on a reminder.')
                action='edit_reminder'
    if action in ('pause','resume_watch','edit_reminder'):
        if origin!='q' or chat!=owner():raise ValueError('Owner only')
        op={'pause':'pause','resume_watch':'resume','edit_reminder':'edit'}[action]
        fields={}
        if op=='edit':
            with db() as c:
                if not c.execute("SELECT 1 FROM work WHERE id=? AND kind='reminder' AND chat=?",(a['id'],chat)).fetchone():
                    raise ValueError('Choose an existing reminder.')
            if 'at' in a:fields['due']=timestamp(a['at'])
            if 'title' in a:fields['title']=a['title']
        return services.authoring.control(_worker,a['id'],a['revision'],op,**fields)
    now=int(time.time())
    with db(readonly=action in ("overview","timeline","list","goal_status","get")) as c:
        if action=="overview":
            return services.continuity.overview(c,chat)
        if action=="timeline":
            return services.continuity.timeline(c,chat,a["id"])
        if action=="list":
            return [view(x) for x in c.execute("""SELECT * FROM work WHERE chat=? AND kind IN ('watch','reminder','action')
                ORDER BY status IN ('waiting','running','blocked') DESC, changed DESC,id LIMIT 30 OFFSET ?""",(chat,max(0,int(a.get("offset",0)))))]
        task=a.get("id")
        row=c.execute("SELECT * FROM work WHERE id=? AND chat=? AND kind IN ('watch','reminder','action')",(task,chat)).fetchone()
        if not row:
            raise ValueError("Select an existing task from the private list")
        if action=="goal_status":
            return services.continuity.goal(c,row)
        if action=="get":
            receipts=[dict(r) for r in c.execute("SELECT slot,channel,status,receipt FROM deliveries WHERE task=? ORDER BY slot DESC LIMIT 8",(task,))]
            return dict(view(row),plan=services.authoring.describe(c,task),goal_state=services.continuity.goal(c,row),timeline=services.continuity.timeline(c,chat,task),replies=services.continuity.followup_history(c,task),goal=row["goal"],deliveries=receipts,context=services.coord.detail(c,task),outcome=services.outcomes.context(c,row),planning=services.planner.details(c,row),quantity=services.goals.context(c,task))
        if a.get("revision")!=row["revision"]:
            raise ValueError("Task changed. Read it again before editing.")
        if row["kind"]!="watch":
            if action!="stop" or row["status"]!="waiting" or c.execute(
                "SELECT 1 FROM approvals WHERE task=? AND state NOT IN ('pending','ready')",(task,)).fetchone():
                raise ValueError("Check the current action. An in-flight or finished operation cannot be revoked.")
            c.execute("UPDATE approvals SET state='cancelled',changed=? WHERE task=? AND state IN ('pending','ready')",(now,task))
            c.execute("UPDATE work SET status='cancelled',due=NULL,changed=? WHERE id=?",(now,task))
            return view(c.execute("SELECT * FROM work WHERE id=?",(task,)).fetchone())
        if row["source"].startswith("plus:") and action=="edit":
            raise ValueError("Stop this automatic watch before changing its scope.")
        if action=="edit" and c.execute("SELECT 1 FROM job_runs WHERE task=? UNION SELECT 1 FROM displayed_lists WHERE task=?",(task,task)).fetchone():
            raise ValueError("Change saved job settings through job_profile so the new scope is reviewed.")
        if action=="stop":
            c.execute("UPDATE work SET status='cancelled',due=NULL,claim=NULL,approved=0,revision=revision+1,changed=? WHERE id=?",(now,task))
        elif action=="edit":
            if row["status"] in ("cancelled","completed"):
                raise ValueError("Closed task. Create a new request.")
            if "steps" in a or ("routes" not in a and "allow_proposals" in a):
                raise ValueError("That edit would not change the workflow. Keep the current preview and inspect its state.")
            if c.execute("""SELECT 1 FROM approvals WHERE task=? AND revision=? AND
                    state IN ('pending','ready','sending','uncertain','waiting')""",(task,row["revision"])).fetchone():
                raise ValueError("An action is still open. Keep this task intact and check the existing action before editing.")
            counted=services.goals.get(c,task)
            if any(k in a and (not counted or a[k]!=counted[k]) for k in ("metric","unit")):
                raise ValueError("Keep the original unit and success measure for this goal.")
            if "criteria" in a and "routes" not in a:
                criteria=a["criteria"]
                if not isinstance(criteria,list) or not 1<=len(criteria)<=12:
                    raise ValueError("Choose one to twelve specific outcome checks.")
                if c.execute("SELECT 1 FROM approvals WHERE task=? UNION SELECT 1 FROM job_writes WHERE task=?",
                             (task,task)).fetchone() or (counted and services.goals.committed(c,task)):
                    raise ValueError("Keep the existing action and its receipt criteria.")
                checks=[clean(x,360) for x in criteria]
                if not c.execute("UPDATE contracts SET criteria=? WHERE task=?",(json.dumps(checks),task)).rowcount:
                    raise ValueError("Missing verification contract")
            if not set(a).intersection({*services.authoring.FIELDS,"minutes","expires","at","mode","instructions","stop","target","routes","criteria"}):
                return dict(view(row),unchanged=True)
            cadence=int(a.get("minutes",row["cadence"]))
            expires=timestamp(a["expires"]) if a.get("expires") else row["expires"]
            due=timestamp(a["at"]) if a.get("at") else (now+cadence*60 if "minutes" in a else row["due"] or now)
            mode=a.get("mode",row["mode"])
            goal=clean(a.get("instructions",row["goal"]),4000)
            stop=clean(a.get("stop",row["stop"]),500) if cadence else None
            policy=c.execute("SELECT * FROM request_policy WHERE task=?",(task,)).fetchone()
            # Legacy deadlines have unknown provenance. Never silently move one.
            if policy and policy["automatic_deadline"] and not a.get("expires") and a.get("at") and not (counted and expires and due<expires):
                expires=services.goals.deadline(goal,now,due)
            if policy:
                c.execute("""UPDATE request_policy SET automatic_deadline=?, scheduled_at=?,
                    scope=CASE WHEN ? THEN NULL ELSE scope END WHERE task=?""",
                    (0 if a.get("expires") else policy["automatic_deadline"],
                     due if a.get("at") else policy["scheduled_at"],
                     int(bool(set(a)&{"target","routes","criteria","allow_proposals"})),task))
            ongoing=bool(row["cadence"] and row["expires"] is None)
            if ongoing and (not cadence or "routes" in a or ("stop" in a and not expires)):
                raise ValueError("Keep an interval and read-only scope or stop this routine.")
            if cadence<0 or mode not in ("each","change") or (cadence and not expires and not ongoing) or (expires and expires<=max(due,now)):
                raise ValueError("Check interval, mode, stop and expiry")
            g=services.goals.get(c,task)
            if g:
                if cadence<1:
                    raise ValueError("Use stop to cancel a counted goal")
                target=a.get("target",g["target"])
                if type(target) is not int or not 1<=target<=1000:
                    raise ValueError("Invalid target")
                committed=services.goals.committed(c,task)
                if target<committed:
                    raise ValueError("The verified and pending count already exceeds that target")
                c.execute("UPDATE goals SET target=?,automatic=? WHERE task=?",
                          (target,0 if "minutes" in a else g["automatic"],task))
                if target!=g["target"]:
                    due=now
            if "routes" in a and any(SECRET.search(str(x)) for x in a.get("criteria",[])):
                raise ValueError("Keep secrets out of task checks.")
            prior=services.authoring.load(c,task,row['revision'])
            if prior and goal!=row['goal']:
                prior=dict(prior,objective=goal,trigger=goal)
            if prior and prior['effect']=='reminder' and 'instructions' in a and 'trigger' not in a:
                raise ValueError("Include the revised observation trigger to change this event watch.")
            if prior and prior['windows'] and 'minutes' in a and 'windows' not in a:
                raise ValueError("Edit the full windows, not only minutes.")
            saved=services.outcomes.contract(c,task)
            proposed={**saved,**a,'mode':mode,'until_stopped':bool(ongoing and not expires)}
            if g:proposed['target']=g['target']
            plan=services.authoring.compile_plan(_worker,proposed,row['title'],goal,cadence,now,prior)
            if plan['windows']:
                due=services.authoring.slot(plan,due-1)
                if expires and due>=expires:raise ValueError('No permitted check before expiry.')
            services.execution.revise(c,task,a)
            keep=cadence>=row["cadence"] and "at" not in a and goal==row["goal"] and expires==row["expires"] and stop==row["stop"] and mode==row["mode"]
            c.execute("""UPDATE work SET goal=?,cadence=?,stop=?,mode=?,expires=?,due=?,revision=revision+1,
                status='waiting',changed=?,approved=approved*?,claim=NULL,failures=0 WHERE id=?""",
                (goal,cadence,stop,mode,expires,due,now,int(keep),task))
        else:
            raise ValueError("Unknown action")
        c.execute("DELETE FROM previews WHERE task=?",(task,))
        services.coord.revise(c,task,"correct" if action=="edit" and goal!=row["goal"] else action)
        c.execute("UPDATE deliveries SET status='cancelled' WHERE task=? AND status='queued'",(task,))
        updated=c.execute("SELECT * FROM work WHERE id=?",(task,)).fetchone()
        if action=='edit':
            if row['status']=='paused' and plan['effect']!='reminder':
                c.execute("UPDATE work SET status='paused' WHERE id=?",(task,))
            report=services.authoring.attach(c,updated,plan,now)
            if row['status']=='paused' and plan['effect']!='reminder':
                c.execute("UPDATE outcome_plans SET health='paused' WHERE task=?",(task,))
                report['health']='paused'
            updated=c.execute("SELECT * FROM work WHERE id=?",(task,)).fetchone()
            return dict(view(updated),plan=report,**({'show_exactly':report['show_exactly']} if 'show_exactly' in report else {}))
        c.execute('DELETE FROM outcome_grants WHERE task=?',(task,))
        return view(updated)


def claim(task):
    now=int(time.time())
    with db() as c:
        row=c.execute("SELECT * FROM work WHERE id=? AND status='waiting' AND origin='q' AND worker='q' AND kind='watch' AND due<=?",(task,now)).fetchone()
        if not row:
            return
        if c.execute("""SELECT 1 FROM work w JOIN plans p ON p.task=w.id WHERE p.parent=?
                         AND w.status IN ('running','waiting')""",(task,)).fetchone():
            return
        plan=services.authoring.load(c,task,row['revision'])
        if plan and plan.get('effect')=='reminder' and not plan.get('granted'):
            c.execute("UPDATE work SET status='paused',due=NULL WHERE id=?",(task,))
            return
        if plan and not services.authoring.allowed(plan,now) and (not row["expires"] or now<row["expires"]):
            nxt=services.authoring.slot(plan,now)
            c.execute("UPDATE work SET due=? WHERE id=?",(min(nxt,row["expires"] or nxt),task))
            return
        token=uuid.uuid4().hex
        c.execute("UPDATE work SET status='running',claim=?,lease=? WHERE id=?",(token,now+840,task))
        details=services.coord.detail(c,task)
        if plan:details["authored"]=plan
        policy=c.execute("SELECT skip,travel,calendar FROM plus_policy WHERE parent=?",(task,)).fetchone()
        if policy:details['plus_policy']=dict(policy)
        details["goal_state"]=services.continuity.goal(c,row)
        details["planning"]=services.planner.details(c,row)
        details["outcome"]=services.outcomes.context(c,row)
        if row["cadence"] and not row["expires"]:
            details["outcome"]["prior_check"]=None
        details["outcome"]["reply_evidence"]=services.continuity.followup_history(c,task)
        planning=details["planning"]
        planning.update(routes=services.execution.next_routes(details["outcome"],planning["allowed_previews"]),
                        related=services.execution.resources(c,row["title"],task))
        services.execution.apply_recovery(planning)
        if "email" in planning["routes"]:
            planning["uploaded_cv_available"]=bool(services.campaign.current_cv(_worker))
        quantity=services.goals.context(c,task)
        if quantity:
            if quantity["metric"]=="applications" and "web_form" in planning["allowed_previews"] and not c.execute(
                    "SELECT 1 FROM job_runs WHERE task=?",(task,)).fetchone():
                # Independent candidates keep their own preview and receipt. Approval
                # and capacity are still checked for each employer on dispatch.
                planning["routes"]["web_form"]=services.execution.PREVIEWS["web_form"]
            details["quantity"]=quantity
            details["batch"]=services.batches.plan(c,row,quantity,now)
            services.shortlist.claim(c,row,details,token,now)
        return dict(row,claim=token,details=details)


class _WorkerAPI:
    """Preserve the worker's explicit interface without constructing it on every call."""
    __slots__=()
    _allowed=frozenset((
        "owner_profile judgment role_fit cv_facts voice initiative reporting journey plus "
        "home owner component db site view continuity execution shortlist goals batches "
        "SECRET key planner timestamp clean").split())

    def __getattr__(self,name):
        if name not in self._allowed:raise AttributeError(name)
        return getattr(services,name)


_worker=_WorkerAPI()


# Extra reads are bounded per episode. A normal scheduled check always wins.
_WATCH_RETRIES=(30,90,300,900)


def _health_hours(now):
    return not services.reporting.quiet(now)


def _watch_episode(c,row,now,degraded):
    task,rev=row["id"],row["revision"]
    if not degraded:
        c.execute("""UPDATE deliveries SET status='cancelled' WHERE task=? AND channel='telegram'
            AND status='queued' AND slot=(SELECT notice FROM watch_health WHERE task=?)""",(task,task))
        c.execute("DELETE FROM watch_health WHERE task=?",(task,))
        return 0
    c.execute("""INSERT INTO watch_health VALUES(?,?,?,1,NULL)
        ON CONFLICT(task) DO UPDATE SET
        started=CASE WHEN rev=excluded.rev THEN started ELSE excluded.started END,
        attempts=CASE WHEN rev=excluded.rev THEN attempts+1 ELSE 1 END,
        notice=CASE WHEN rev=excluded.rev THEN notice END,rev=excluded.rev""",(task,rev,now))
    return c.execute("SELECT attempts FROM watch_health WHERE task=?",(task,)).fetchone()[0]


def _health_notices(c,now):
    # A quiet-hours episode can resolve before morning. Queue only if still active.
    if not _health_hours(now):
        return
    for r in c.execute("""SELECT h.*,w.title,w.chat FROM watch_health h JOIN work w
            ON w.id=h.task AND w.revision=h.rev WHERE h.notice IS NULL AND h.attempts>=4
            AND w.changed-h.started>=900 AND w.status='waiting' AND w.due IS NOT NULL
            AND (w.expires IS NULL OR w.expires>?) LIMIT 12""",(now,)).fetchall():
        # Separate from positive occurrence slots, including verified partial events.
        slot=-r["started"]
        title=" ".join(r["title"].split())[:100]
        msg=(f'I’ve had trouble checking {title} for {r["attempts"]} checks. '
             'I’ll keep trying. If this is urgent, check the source directly or send me another link.')
        c.execute("""INSERT OR IGNORE INTO deliveries(task,slot,channel,target,revision,body,updated)
            VALUES(?,?,'telegram',?,?,?,?)""",(r["task"],slot,r["chat"],r["rev"],msg,now))
        c.execute("UPDATE watch_health SET notice=? WHERE task=?",(slot,r["task"]))


def finish(job, result, *, proofs=()):
    now=int(time.time())
    with db() as c:
        row=c.execute("SELECT * FROM work WHERE id=? AND status='running' AND claim=? AND revision=?",
                      (job["id"],job["claim"],job["revision"])).fetchone()
        if not row:
            return
        authored=services.authoring.load(c,row['id'],row['revision'])
        ongoing=bool(row['cadence'] and not row['expires'])
        recurring=bool(row["kind"]=="watch" and row["cadence"] and
                       (not row["expires"] or now<row["expires"]))
        if recurring and job.get("partial_sources") and result.get("coverage")!="unavailable":
            result["coverage"]="partial"
        if ongoing and authored:
            services.authoring.observed(_worker,c,row,result,authored,now)
        decision=services.planner.decide(_worker,c,row,result,now)
        if services.goals.get(c,row["id"]):
            outcome=services.goals.progress(c,_worker,row,result,proofs,now,decision)
            updated=c.execute('SELECT status FROM work WHERE id=?',(row['id'],)).fetchone()
            if updated:
                services.journey.record(c,services.journey.root(row['chat'],row['anchor'],row['id']),('work',row['id'],row['due']),
                    row['revision'],'batch',updated[0] if updated[0] in ('completed','blocked') else 'pending',
                    'reconcile','confirmed' if updated[0]=='completed' else 'incomplete',now=now)
            return outcome
        coverage=result.get("coverage")
        result=services.coord.validate(result,row)
        if recurring and coverage in ("partial","unavailable"):
            result["coverage"]=coverage
            # An independently reviewed event can be urgent even if another read failed.
            event=bool(authored and authored.get("effect")=="reminder" and result.get("_checks")
                       and (result.get("_receipt") or result.get("announcement_only") is True))
            verified_partial=(coverage=="partial" and result.get("_checks") and
                              result["state"] in ("done","watch") and decision.get("notify") and
                              not result.get("_gap") and not row["approved"])
            if not event and not verified_partial and decision.get("step")!="approval":
                result.update(state="blocked",temporary=True)
        if result["state"]=="blocked" and decision.get("step") in ("wait","continue"):
            result["temporary"]=True
        # One finished report does not close the recurring request. A stop
        # revokes its claim, so late completions cannot schedule the next run.
        if row["cadence"] and row["expires"] is None and result["state"]=="done":
            result=dict(result,state="watch")
            decision.update(step="wait",notify=True)
        state=result["state"]
        blocked=state=="blocked"
        retry=blocked and result.get("temporary") is True and decision.get("step")!="ask"
        summary=clean(result["summary"],2600)
        evidence=clean(result["evidence"],900)
        signal=clean(result["signal"],300)
        done=state=="done"
        plan=result.get("plan")
        blocker=plan.get("blocker") if isinstance(plan,dict) else None
        needs_owner=isinstance(blocker,str) and blocker in services.execution.OWNER
        if (recurring and blocked and not result.get("_prepared") and
                (not needs_owner or (ongoing and blocker!="uncertain_write"))):
            # A failed occurrence has no authority to retire its parent.
            retry=True
            decision.update(step="wait",notify=False)
        if retry:
            status="waiting"
            due=services.planner.wake(row,decision,now,row["failures"]+1,bool(row["cadence"]))
        elif blocked:
            status="blocked"
            due=None
        elif done:
            status="completed"
            due=None
        else:
            status="waiting"
            due=services.planner.wake(row,decision,now,row["failures"],bool(row["cadence"]))
        slot=row["due"]
        degraded=recurring and (blocked or coverage in ("partial","unavailable"))
        attempts=0
        if row["kind"]=="watch" and row["cadence"]:
            attempts=_watch_episode(c,row,now,degraded and status=="waiting")
        if recurring and due:
            # Recovery checks and a reply to a question may run off-schedule.
            # The original time for this revision stays the recurring anchor.
            first=c.execute("SELECT min(slot) FROM decisions WHERE task=? AND rev=?",
                            (row["id"],row["revision"])).fetchone()[0] or row["due"]
            period=row["cadence"]*60
            due=first+period*((now-first)//period+1)
        if due and authored and authored['windows']:
            due=services.authoring.slot(authored,now)
        if (attempts and attempts<=len(_WATCH_RETRIES) and not needs_owner
                and not result.get("_prepared") and not result.get("_receipt")
                and not row["approved"] and decision.get("step")!="approval"):
            early=now+_WATCH_RETRIES[attempts-1]
            if not authored or services.authoring.allowed(authored,early):
                due=min(due,early)
        if row["source"].startswith("plus:") and row["expires"] and now>=row["expires"]:
            c.execute("UPDATE work SET status='completed',claim=NULL,lease=NULL,due=NULL,changed=?,summary=? WHERE id=?",
                      (now,"Monitoring window closed.",row["id"]))
            _watch_episode(c,row,now,False)
            return
        if row["expires"] and (now>=row["expires"] or (due and due>=row["expires"])):
            if now>=row["expires"]:
                status="blocked"
                summary="The watch expired without a verified final result."
                due=None
                blocked=True
                retry=False
            elif due:
                due=row["expires"]
        if status=="completed" and done and decision.get("step")!="approval":
            base_summary=summary
            summary=services.plus.complete(_worker,c,row,result,summary,now)
            if base_summary!=summary:
                services.journey.record(c,services.journey.root(row['chat'],row['anchor'],row['id']),('inline',row['id'],slot),
                               row['revision'],'task','selected','ask' if summary.endswith('?') else 'prepare','confirmed',now=now)
        c.execute("""UPDATE work SET status=?,claim=NULL,lease=NULL,due=?,summary=?,evidence=?,
            prior=?,failures=?,changed=? WHERE id=?""",
            (status,due,summary,evidence,row["prior"] if retry else signal,
             attempts or (row["failures"]+1 if blocked else 0),now,row["id"]))
        notify=(not retry and (blocked or done or row["mode"]=="each" or
                (decision.get("notify",True) and signal!=row["prior"] and services.coord.normal(summary)!=services.coord.normal(row["summary"]))))
        if recurring and row['mode']=='change' and notify and not blocked and not done:
            # A quiet or failed poll in between must not re-announce the same update.
            recent=c.execute("""SELECT body FROM deliveries WHERE task=? AND revision=? AND target=?
                AND channel='telegram' AND slot>0 AND updated>? AND status IN ('queued','sending','accepted')
                ORDER BY slot DESC LIMIT 1""",(row['id'],row['revision'],row['chat'],now-86400)).fetchone()
            if recent and " ".join(recent[0].split())==" ".join(summary.split()):
                notify=False
        if degraded and not blocked:
            notify=bool(notify and decision.get("notify") and signal!=row["prior"] and not result.get("_prepared"))
        if decision.get("step")=="approval":
            notify=False
        services.journey.record(c,services.journey.root(row['chat'],row['anchor'],row['id']),('work',row['id'],slot),row['revision'],
                       'watch' if row['cadence'] else 'task','completed' if done else 'blocked' if blocked else 'pending',
                       'deliver' if notify else 'none','confirmed' if done else 'incomplete' if blocked else 'no_change',now=now)
        if authored:
            services.authoring.log_run(c,row,result,now,blocked)
        if attempts>=4:
            services.batches.reconcile(c,now)
        services.reporting.reconcile(_worker,c,now)
        _health_notices(c,now)
        services.planner.record(c,row,decision,now,due,notify,signal!=row["prior"] and not blocked)
        services.coord.checkpoint(c,row,result,status,now)
        services.outcomes.record(c,row,result,status,now)
        if result.get("_checks"):component("verified_outcomes").record(_worker,c,row,result,now)
        if (done or (row["cadence"] and state=="watch")) and result.get("_checks"):
            services.outcomes.learn(_worker,c,row,result,now)
        if retry or row["kind"]=="review":
            return
        c.execute("INSERT INTO results VALUES(?,?,?,?,?,?)",
                  (row["id"],slot,row["revision"],summary,evidence,now))
        if not notify:
            return
        def queue(channel,target,body):
            c.execute("""INSERT OR IGNORE INTO deliveries(task,slot,channel,target,revision,body,updated)
                VALUES(?,?,?,?,?,?,?)""",(row["id"],slot,channel,target,row["revision"],body,now))
        if row["approved"] and not blocked:
            public=services.coord.render_public(result.get("public_facts"),row)
            if public and (row["mode"]=="each" or not c.execute("""SELECT 1 FROM
                (SELECT body FROM deliveries WHERE task=? AND channel='whatsapp' ORDER BY slot DESC LIMIT 1)
                WHERE body=?""",(row["id"],public)).fetchone()):
                queue("whatsapp",row["audience"],public.strip())
            elif not public:
                summary+="\n\nI held the group update because I couldn't verify a shareable version."
        queue("telegram",row["chat"],summary)



def due_work():
    now=int(time.time())
    with db() as c:
        c.execute("""UPDATE work SET status='waiting',claim=NULL,lease=NULL
            WHERE status='running' AND lease<?""",(now,))
        c.execute("""UPDATE deliveries AS owner SET body=body||? WHERE channel='telegram' AND status='queued'
          AND EXISTS (SELECT 1 FROM deliveries d WHERE d.task=owner.task AND d.slot=owner.slot
          AND d.status='sending' AND d.channel='whatsapp' AND d.updated<?)""",
          ("\n\nWhatsApp delivery is unconfirmed. Group posts are paused.",now-180))
        c.execute("""UPDATE work SET approved=0 WHERE id IN
            (SELECT task FROM deliveries WHERE channel='whatsapp' AND status='sending' AND updated<?)""",
                  (now-180,))
        c.execute("UPDATE deliveries SET status='uncertain' WHERE status='sending' AND updated<?",(now-180,))
        c.execute("""UPDATE deliveries SET status='cancelled' WHERE status='queued' AND EXISTS
            (SELECT 1 FROM work WHERE work.id=deliveries.task AND
            (work.revision!=deliveries.revision OR work.status='cancelled'))""")
        # Restore lost wakes from committed read decisions only. Coalesce missed
        # slots into one fresh claim, never requeue a delivery or an approval.
        c.execute("""UPDATE work SET due=(SELECT wake FROM decisions d WHERE d.task=work.id
            AND d.rev=work.revision ORDER BY d.slot DESC LIMIT 1) WHERE id IN (
            SELECT w.id FROM work w JOIN watch_health h ON h.task=w.id AND h.rev=w.revision
            WHERE w.status='waiting' AND w.kind='watch' AND w.cadence>0 AND w.due IS NULL
            AND w.origin='q' AND w.worker='q' AND w.approved=0 AND (w.expires IS NULL OR w.expires>?)
            AND (SELECT step FROM decisions d WHERE d.task=w.id AND d.rev=w.revision
                 ORDER BY d.slot DESC LIMIT 1)='wait' LIMIT 12)""",(now,))
        services.authoring.repair(c,now)
        _health_notices(c,now)
        c.execute("DELETE FROM previews WHERE expires<?",(now,))
        c.execute("DELETE FROM artifacts WHERE created<? AND NOT EXISTS (SELECT 1 FROM plans WHERE plans.artifact=artifacts.digest AND plans.task=artifacts.task)",(now-30*86400,))
        c.execute("DELETE FROM outcome_runs WHERE stamp<?",(now-90*86400,))
        c.execute("DELETE FROM results WHERE created<?",(now-30*86400,))
        c.execute("UPDATE deliveries SET body='' WHERE body!='' AND status NOT IN ('queued','sending') AND updated<?",(now-86400,))
        return [r[0] for r in c.execute("SELECT id FROM work WHERE status='waiting' AND origin='q' AND worker='q' AND kind='watch' AND due<=? AND NOT EXISTS (SELECT 1 FROM work child JOIN plans p ON p.task=child.id WHERE p.parent=work.id AND child.status IN ('running','waiting')) ORDER BY due LIMIT 12",(now,))]


def delivery():
    now=int(time.time())
    with db() as c:
        _health_notices(c,now)
        c.execute("""UPDATE deliveries SET status='cancelled',body='',updated=?
            WHERE status='queued' AND task IN (SELECT task FROM coach_events WHERE expires<=?)""",(now,now))
        row=c.execute("""SELECT d.*,d.rowid AS seq,w.origin,w.chat,w.approved,w.audience,w.status AS task_status
            FROM deliveries d JOIN work w ON w.id=d.task WHERE d.status='queued' AND d.revision=w.revision
            AND w.status!='cancelled'
            AND (? OR NOT EXISTS (SELECT 1 FROM coach_events ce WHERE ce.task=d.task))
            AND NOT EXISTS (
               SELECT 1 FROM watch_health h WHERE h.task=d.task AND h.notice=d.slot
               AND (?=0 OR w.status NOT IN ('waiting','running') OR w.expires<=?))
            AND NOT EXISTS (
               SELECT 1 FROM deliveries pending WHERE pending.task=d.task AND pending.slot=d.slot
               AND pending.status='sending')
            ORDER BY d.rowid LIMIT 1""",(_health_hours(now),_health_hours(now),now)).fetchone()
        if not row:
            return
        c.execute("UPDATE deliveries SET status='sending',updated=? WHERE rowid=?",(int(time.time()),row["seq"]))
        return dict(row)


def current(d):
    with db() as c:
        row=c.execute("""SELECT revision,status,approved,audience,expires FROM work WHERE id=?""",
                      (d["task"],)).fetchone()
        if not row or row["revision"]!=d["revision"] or row["status"]=="cancelled":
            return False
        if not services.initiative.valid(_worker,c,d,int(time.time())):return False
        coach=c.execute("SELECT expires FROM coach_events WHERE task=?",(d['task'],)).fetchone()
        if coach:
            now=int(time.time())
            return (not services.reporting.quiet(now) and coach[0]>now and d['channel']=='telegram'
                    and d['target']==owner())
        return d["channel"]=="telegram" or (row["approved"] and row["audience"]==d["target"]
                                            and row["expires"] and row["expires"]>time.time())


def record_delivery(d,status,receipt=None):
    with db() as c:
        c.execute("UPDATE deliveries SET status=?,receipt=?,updated=? WHERE rowid=?",
                  (status,receipt,int(time.time()),d["seq"]))
        try:
            services.journey.delivered(c,d,status,receipt,int(time.time()))
            if status=="accepted" and receipt:
                services.initiative.prepare(_worker,c,d,int(time.time()))
                if d["channel"]=="telegram" and d["target"]==owner():
                    prepared=services.followups.prepare(_worker,d["target"],d.get("anchor"),d["body"])
                    services.followups.record(c,d["target"],d.get("anchor"),receipt,prepared,d["task"],d["revision"])
        except (sqlite3.Error,TypeError,KeyError,ValueError):
            pass  # A receipt must survive telemetry failure.
        if d["channel"]=="whatsapp" and status!="accepted":
            c.execute("""UPDATE deliveries SET body=body||? WHERE task=? AND slot=?
                       AND channel='telegram' AND status='queued'""",
                      ("\n\nWhatsApp delivery is unconfirmed. I’ve paused group posts to avoid duplicates.",d["task"],d["slot"]))
            c.execute("UPDATE work SET approved=0 WHERE id=? AND revision=?",(d["task"],d["revision"]))
