"""Owner-only, native views. Generated HTML never receives the work ledger."""
import fcntl
import hashlib
from functools import lru_cache
import stat
import json
import marshal
import importlib.util
from pathlib import Path
import os
import re
import sqlite3
import tempfile
import time

REMINDERS='00000000000000000000000000000001'
TASKS='00000000000000000000000000000002'


# Only the last file identity, projection digest and heartbeat. No reminder content.
_last_snapshot=None


def atomic(folder,path,value):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        draft=os.path.join(tmp,'draft')
        with open(draft,'x',encoding='utf8') as stream:
            os.chmod(draft,0o600)
            json.dump(value,stream,ensure_ascii=False)
        os.replace(draft,path)
        return signature(path.lstat())


@lru_cache(maxsize=1)
def _dashboard():
    # Reminder commits also call sync through the minimal globals adapter.
    spec=importlib.util.spec_from_file_location('upcoming',Path(__file__).with_name('upcoming.py'))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def refresh(w,c):
    folder=w.home('q')/'spaces'
    global _last_snapshot
    marker=folder/(REMINDERS+'.json')
    if folder.is_symlink() or not marker.is_file():return
    out=folder/'.reminders'
    # Writers reread committed records under the lock. An earlier transaction
    # finishing late cannot replace a newer snapshot with stale data.
    with (folder/'.sync.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if marker.is_symlink() or not marker.is_file():return
        owner=w.owner()
        cursor=c.cursor()
        cursor.row_factory=None
        rows=cursor.execute("""SELECT r.id,r.revision,r.title,coalesce(r.due,d.slot) due,
            max(r.changed,coalesce(d.updated,0)) changed,
            CASE WHEN r.status='cancelled' THEN 'cancelled'
              WHEN d.status='accepted' THEN 'delivered'
              WHEN d.status IN ('blocked','uncertain','failed') THEN 'failed'
              WHEN r.status='waiting' THEN 'waiting' ELSE 'queued' END status
            FROM work r LEFT JOIN deliveries d ON d.task=r.id AND d.revision=r.revision
             AND d.target=r.chat AND d.channel='telegram'
            WHERE r.origin='q' AND r.worker='q' AND r.chat=? AND r.kind='reminder'
            ORDER BY r.status='waiting' DESC, CASE WHEN r.status='waiting' THEN r.due END, changed DESC
            LIMIT 201""",(owner,)).fetchall()
        now=int(time.time())
        # Always query under flock, even within the same second. Skip decoding
        # the last file only if both the committed projection and file match.
        dashboard=_dashboard()
        try:
            extra={"ownerHash":hashlib.sha256(owner.encode()).hexdigest()}
            editable={r[0] for r in rows[:200] if r[-1]=='waiting' and dashboard.eligible(c,r[0],now)}
        except (sqlite3.Error,ValueError,TypeError,KeyError,RecursionError):
            # A partial migration must not freeze reminder delivery history.
            extra=dict(workWarning=True,ownerHash=hashlib.sha256(owner.encode()).hexdigest())
            editable=set()
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='personal_tasks'").fetchone():
            tasks=w.component("personal_tasks")
            task_cursor=c.cursor()
            task_cursor.row_factory=sqlite3.Row
            extra["tasks"]=tasks.list_rows(task_cursor,owner,True)
            for item in extra["tasks"]:
                item["actions"]=["edit","complete"] if item["status"]=="open" else ["reopen"]
        digest=hashlib.sha256(marshal.dumps((rows,extra,sorted(editable)),2)).digest()
        try:stamp=signature(out.lstat())
        except FileNotFoundError:stamp=None
        last=_last_snapshot
        known=last and last[:2]==(out,stamp)
        if known and last[2]==digest and 0<=now-last[3]<90:return
        names=[col[0] for col in cursor.description]
        items=[dict(zip(names,row)) for row in rows[:200]]
        for item in items:
            item['actions']=['edit','cancel'] if item['id'] in editable else []
        truncated=len(rows)>200
        try:
            if stamp and not known and not out.is_symlink():
                prev=json.loads(out.read_text())
                if "work" not in prev and all(prev.get(k)==v for k,v in extra.items()) and prev.get('items')==items and prev.get('truncated')==truncated and 0<=now-prev['asOf']<90:
                    _last_snapshot=(out,stamp,digest,prev['asOf'])
                    return
        except (OSError,ValueError,KeyError,AttributeError,TypeError):pass
        stamp=atomic(folder,out,dict(items=items,asOf=now,truncated=truncated,**extra))
        _last_snapshot=(out,stamp,digest,now)


def sync(w,c,*,requested=False):
    folder=w.home('q')/'spaces'
    target=folder/(REMINDERS+'.json')
    if folder.is_symlink() or target.is_symlink():raise ValueError('Invalid Space path.')
    if not target.exists():
        if (folder/'.trash'/target.name).exists():
            if requested:raise ValueError('Reminders is in Trash. Restore it to reconnect.')
            return
        if not requested:
            waiting="SELECT chat FROM work WHERE kind='reminder' AND origin='q' AND status='waiting'"
            first=c.execute(waiting+" LIMIT 1").fetchone()
            if not first:return
            owner=w.owner()
            if first[0]!=owner and not c.execute(waiting+" AND chat=? LIMIT 1",(owner,)).fetchone():return
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        # Serialize provisioning with publication/deletion, then recheck before creating.
        c.execute('BEGIN IMMEDIATE')
        try:
            if (folder/'.trash'/target.name).exists():return
            if not target.exists():
                paths=list(folder.glob('*.json'))
                if len(paths)>=100:raise ValueError('Library full.')
                if any(metadata(p)['title'].casefold()=='reminders' for p in paths):
                    raise ValueError('A custom Reminders Space already exists. Rename it to use the linked view.')
                atomic(folder,target,dict(id=REMINDERS,title='Reminders',version='native-reminders-v1',pattern='tracker',
                    style='q',html='',updated=int(time.time()),expires=4102444800,
                    purpose='Personal reminders and delivery history.'))
        finally:c.commit()
    refresh(w,c)
    return json.loads(target.read_text()) if requested else None


def connect(w,chat):
    if chat!=w.owner():raise ValueError('Use the owner chat.')
    with w.db():pass
    item=sync(w,w._connection(False),requested=True)
    if not item:raise ValueError('Restore Reminders from Trash.')
    return item


def signature(info):
    return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns


@lru_cache(maxsize=256)
def _metadata(path,stamp):
    # Never retain HTML, verification reports, or state. Writers replace atomically.
    with open(path,'rb',opener=lambda name,flags:os.open(name,flags|os.O_NOFOLLOW)) as stream:
        if signature(os.fstat(stream.fileno()))!=stamp:
            raise ValueError('Space changed. Check list again.')
        app=json.load(stream)
    return tuple((k,app[k]) for k in ('id','title','purpose','pattern','version','updated','expires') if k in app)


def metadata(path):
    if not re.fullmatch('[a-f0-9]{32}',path.stem):
        raise ValueError('Choose a Space from list.')
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode):raise ValueError('Space not found.')
    try:
        return dict(_metadata(path,signature(info)))
    except ValueError:
        # A publisher may have atomically replaced the file after lstat.
        fresh=path.lstat()
        if not stat.S_ISREG(fresh.st_mode) or signature(fresh)==signature(info):raise
        return dict(_metadata(path,signature(fresh)))


def catalog(w):
    items=[]
    for p in (w.home('q')/'spaces').glob('*.json'):
        try:
            app=metadata(p)
            if app.get('id')!=p.stem or app.get('expires',0)<=time.time():continue
            items.append({k:app.get(k,'') for k in ('id','title','purpose','pattern')})
        except (OSError,ValueError,TypeError,AttributeError):continue
    return items


def suggest(w,text,chat):
    if not text or chat!=w.owner():return {}
    planner=w.component('next_step')
    items=[]
    def load_spaces():
        items.extend(catalog(w))
        return items
    def connections():
        try:
            for row in w.recent_activity(chat):
                if row.get('kind') in ('connected','observed','recovered'):
                    yield row['app']
        except (OSError,ValueError,KeyError,sqlite3.Error):pass
    plan=planner.plan(text,load_spaces=load_spaces,connected=connections())
    if not plan['purpose']:return {}
    if (plan['purpose'] and re.search(r'(?i)\bsubscriptions?\b',text)
        and not re.search(r'(?i)\b(?:gmail|inbox|mail|emails?|receipts?|offline|private|manual|only|no|without)\b',text)):
        plan['next_step']='Should I check this month’s and last month’s receipts for recurring charges?'
    plan['related']=[x for x in items if x['id'] in plan['related']]
    return plan
