"""Owner dashboard projection and bounded, revision-checked local command inbox."""
from datetime import datetime
import fcntl
import hashlib
import json
import os
import re
import stat
import time


def epoch(value):
    if isinstance(value, str):
        try:
            value = int(value) if value.isdigit() else int(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp())
        except (ValueError, OverflowError, OSError):
            return None
    return value if type(value) is int and 0 < value < 8640000000000 else None


def decoded(value):
    try:
        return json.loads(value)
    except (ValueError, TypeError, RecursionError):
        return value


def health(value):
    if isinstance(value,str) and value.lower() in (
            'scheduled','recovered','approval','active','healthy','ok','full','complete','partial','success','failed','error',
            'degraded','missing','unavailable','unknown','paused','blocked','pending','stale','verified'):
        return value.lower()
    return ''


def coverage(value):
    data = decoded(value)
    if not isinstance(data,dict):
        return health(data)
    parts = []
    for source, result in data.items():
        if isinstance(result,dict):
            result = result.get('status')
        label = source if source in ('posts','replies','timeline','search','feed','price','calendar','source') else 'source'
        if health(result):
            parts.append(label+' '+health(result))
    return ', '.join(parts[:10])


def cron(w,owner):
    path = w.home('q')/'cron/jobs.json'
    if path.is_symlink() or not path.is_file():
        return
    with path.open() as stream:
        jobs = json.load(stream)['jobs']
    for job in jobs:
        if job.get('enabled') is not True or job.get('state') not in ('scheduled','running'):
            continue
        origin = job.get('origin') or {}
        own = origin.get('platform')=='telegram' and str(origin.get('chat_id'))==owner
        if origin and not own:
            continue
        if job.get('deliver') not in ('local','telegram:'+owner) and not (own and job.get('deliver')=='origin'):
            continue
        last = epoch(job.get('last_run_at'))
        yield dict(group='routine',title=str(job.get('name') or 'Scheduled task')[:200],
                   status=job['state'],due=epoch(job.get('next_run_at')),last=last,
                   success=last if job.get('last_status') in ('ok','success') else None,
                   health='delivery issue' if job.get('last_delivery_error') or job.get('last_delivery_unverified')
                   else health(job.get('last_status')),actions=[])


def plan_for(c,row):
    return c.execute('SELECT plan,health,coverage,last_run FROM outcome_plans WHERE task=? AND rev=?',
                     (row['id'],row['revision'])).fetchone()


def eligible(c,task,now):
    return bool(c.execute("""SELECT 1 FROM work w WHERE id=? AND (expires IS NULL OR expires>?)
        AND NOT coalesce(approved,0) AND coalesce(audience,'')=''
        AND NOT EXISTS(SELECT 1 FROM goals WHERE task=w.id)
        AND NOT EXISTS(SELECT 1 FROM approvals WHERE task=w.id AND state IN
            ('ready','pending','sending','uncertain','waiting'))
        AND NOT EXISTS(SELECT 1 FROM deliveries WHERE task=w.id AND status IN ('sending','uncertain','queued'))""",
        (task,now)).fetchone())


def allowed(row,plan,now):
    if row['status']!='waiting' and row['status']!='paused':
        return []
    if row['kind']=='reminder':
        return ['edit','cancel'] if row['status']=='waiting' else []
    if row['kind']!='watch' or (row['expires'] and row['expires']<=now):
        return []
    actions = ['resume' if row['status']=='paused' else 'pause','cancel']
    config = decoded(plan[0]) if plan else {}
    if not isinstance(config,dict):
        return []
    if plan and (plan[1]=='approval' or (config.get('effect')=='reminder' and not config.get('granted'))):
        return ['cancel']
    if row['cadence'] and not config.get('windows'):
        schedule = config.get('schedule',{})
        if isinstance(schedule,dict) and not schedule.get('windows') and schedule.get('kind') in (None,'interval','fixed'):
            actions.insert(0,'edit')
    return actions


def has_plans(c):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='outcome_plans'").fetchone())


def project(w,c,owner,now):
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    plans = 'outcome_plans' in tables
    items = []
    rows = c.execute("""SELECT w.id,w.kind,w.title,w.revision,w.status,w.changed,w.due,w.cadence,w.mode,w.expires,
        (SELECT max(expires) FROM approvals WHERE task=w.id AND revision=w.revision
            AND state='pending' AND expires>?) approval,
        (SELECT max(slot) FROM decisions WHERE task=w.id AND rev=w.revision) last,
        (SELECT max(created) FROM results WHERE task=w.id AND revision=w.revision) success
        FROM work w WHERE w.origin='q' AND w.worker='q' AND w.chat=? AND w.kind IN ('watch','action')
        AND w.status IN ('waiting','running','blocked','paused','completed')
        ORDER BY w.status='completed',w.changed DESC LIMIT 201""",(now,owner))
    for row in rows:
        plan = plan_for(c,row) if plans else None
        approval = row['approval']
        if plan and 'outcome_grants' in tables:
            grant = c.execute('SELECT expires FROM outcome_grants WHERE task=? AND rev=? AND owner=?',
                              (row['id'],row['revision'],owner)).fetchone()
            if grant and grant[0]>now:
                approval = grant[0]
        status = row['status']
        group = ('completed' if status=='completed' else 'approval' if approval else
                 'blocked' if status=='blocked' else 'routine' if row['mode']=='each' else 'monitor')
        if group=='monitor' and row['kind']=='action':
            group='routine'
        last = epoch(plan[3]) if plan else None
        condition = health(plan[1]) if plan else ''
        success = None if status=='blocked' else epoch(row['success'])
        if last and condition in ('ok','healthy','success','full'):
            success = last
        if plan and 'outcome_runs' in tables:
            slot, verified = c.execute("""SELECT max(slot),max(CASE WHEN health='ok' THEN stamp END)
                FROM outcome_runs WHERE task=? AND rev=?""",(row['id'],row['revision'])).fetchone()
            last = slot or last
            success = verified or (success if condition!='degraded' else None)
        config = decoded(plan[0]) if plan else {}
        windowed = isinstance(config,dict) and bool(config.get('windows'))
        actions = allowed(row,plan,now)
        if actions and not eligible(c,row['id'],now):
            actions = []
        items.append(dict(id=row['id'],title=row['title'][:200],revision=row['revision'],group=group,
                          status=status,changed=row['changed'],due=row['due'] if status in ('waiting','running') else None,
                          minutes=None if windowed else row['cadence'],
                          approval=approval,last=last or row['last'],success=success,health=condition,
                          coverage=coverage(plan[2]) if plan else '',
                          actions=actions))
    if {'watch_observations','watch_events'} <= tables:
        monitors = {item['id']:item for item in items}
        for monitor, reminder in c.execute("""SELECT DISTINCT o.monitor,e.reminder_id FROM watch_observations o
                JOIN watch_events e ON e.chat=o.chat AND e.event_id=o.event_id
                JOIN work r ON r.id=e.reminder_id AND r.chat=o.chat
                WHERE o.chat=? AND r.kind='reminder' AND r.worker='q' AND r.origin='q'
                AND r.status='waiting' ORDER BY r.due LIMIT 200""",(owner,)):
            if monitor in monitors:
                monitors[monitor].setdefault('linked',[]).append(reminder)
    warning = False
    try:
        for item in cron(w,owner):
            items.append(item)
            if len(items)>200:
                break
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        warning = True
    return dict(work=items[:200],workTruncated=len(items)>200,cronWarning=warning,
                ownerHash=hashlib.sha256(owner.encode()).hexdigest())


def refresh(w):
    """Called outside worker transactions. Leave a trashed native Space alone."""
    with w.db() as c:
        needed = c.execute("""SELECT 1 FROM work WHERE origin='q' AND worker='q' AND chat=?
            AND kind IN ('watch','action') AND status IN ('waiting','running','paused','blocked','completed')
            LIMIT 1""",(w.owner(),)).fetchone()
    links = w.space_links
    folder = w.home('q')/'spaces'
    if folder.is_symlink() or (folder/'.trash'/(links.REMINDERS+'.json')).exists():
        return
    if not needed and not (folder/(links.REMINDERS+'.json')).exists():
        try:
            needed = next(cron(w,w.owner()),None)
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            pass
    links.sync(w,w._connection(False),requested=bool(needed and not (folder/(links.REMINDERS+'.json')).exists()))


def apply(w,key,value):
    now = int(time.time())
    owner = w.owner()
    task,rev,action,fields = (value[k] for k in ('task','revision','action','fields'))
    if (set(value)!={'owner','at','task','revision','action','fields'} or value['owner']!=owner or type(value['at']) is not int or not 0<=now-value['at']<=300
            or not isinstance(task,str) or type(rev) is not int or not isinstance(fields,dict)
            or hashlib.sha256(f'{task}:{rev}'.encode()).hexdigest()!=key):
        raise ValueError()
    marker = w.home('q')/'spaces'/(w.space_links.REMINDERS+'.json')
    if marker.is_symlink() or not marker.is_file():
        raise ValueError()
    if action=='bulk':
        return bulk(w,task,rev,fields)
    with w.db(readonly=True) as c:
        personal=c.execute("SELECT 1 FROM personal_tasks WHERE owner=? AND id=?",(owner,task)).fetchone()
    if personal:
        if action not in ("edit","complete","reopen") or fields.keys()-{"title","due","at"}:
            raise ValueError()
        return w.component("personal_tasks").execute(w,dict(action=action,id=task,revision=rev,**fields))
    with w.db(readonly=True) as c:
        row = c.execute("""SELECT id,kind,status,revision,cadence,expires FROM work
            WHERE id=? AND revision=? AND origin='q' AND worker='q' AND chat=?""",(task,rev,owner)).fetchone()
        if not row or not eligible(c,task,now) or action not in allowed(row,plan_for(c,row) if has_plans(c) else None,now):
            raise ValueError()
    if action!='edit':
        if fields:
            raise ValueError()
    elif row['kind']=='reminder':
        if not fields or fields.keys()-{'title','due'}:
            raise ValueError()
        if 'due' in fields and (epoch(fields['due']) or 0)<=now:
            raise ValueError()
        if 'due' in fields and type(fields['due']) is not int:
            raise ValueError()
        if 'title' in fields:
            title = fields['title']
            if not isinstance(title,str) or not title.strip() or len(title)>200 or re.search(r'[\x00-\x1f]',title):
                raise ValueError()
    elif set(fields)!={'minutes'} or type(fields['minutes']) is not int or not 1<=fields['minutes']<=525600:
        raise ValueError()
    # The handler rechecks scope and revision in its own write transaction.
    return w.component('authoring').control(w,task,rev,action,**fields)


def bulk(w,task,rev,fields):
    """Apply a selection in one transaction. A stale or invalid row rolls it all back."""
    if set(fields)!={'records','kind','operation','changes'}:
        raise ValueError()
    records,kind,operation,changes=(fields[k] for k in ('records','kind','operation','changes'))
    if kind not in ('tasks','reminders') or not isinstance(records,list) or not 1<=len(records)<=200:
        raise ValueError()
    if not isinstance(changes,dict) or (operation=='edit')!=bool(changes):
        raise ValueError()
    if kind=='tasks':
        if operation not in ('edit','complete') or changes.keys()-{'due','at'}:
            raise ValueError()
        if not (w.home('q')/'spaces'/(w.space_links.TASKS+'.json')).is_file():
            raise ValueError()
    elif operation not in ('edit','cancel') or changes.keys()-{'at'}:
        raise ValueError()
    if records[0]!=[task,rev]:
        raise ValueError()
    personal=w.component('personal_tasks')
    seen=set()
    with w.db() as c:
        for record in records:
            if not isinstance(record,list) or len(record)!=2:
                raise ValueError()
            ident,revision=record
            if not isinstance(ident,str) or type(revision) is not int or ident in seen:
                raise ValueError()
            seen.add(ident)
            current=c.execute("SELECT 1 FROM personal_tasks WHERE owner=? AND id=?",(w.owner(),ident)).fetchone()
            if bool(current)!=(kind=='tasks'):
                raise ValueError()
            personal.execute(w,dict(action=operation,id=ident,revision=revision,**changes),transaction=c)


def process(w):
    """A crash after commit is safe because control advances the work revision."""
    folder = w.home('q')/'space-state'
    if folder.is_symlink() or not folder.is_dir():
        return
    with (folder/'.upcoming.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for path in folder.glob('.upcoming-*'):
            if not re.fullmatch(r'\.upcoming-[a-f0-9]{64}',path.name):
                continue
            try:
                with open(path,opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_size>8192:
                        continue
                    record = json.load(stream)
                value = record['value']
                if value.get('result'):
                    if time.time()-info.st_mtime>900:
                        path.unlink()
                    continue
                try:
                    apply(w,path.name[-64:],value)
                    result = 'applied'
                except (ValueError,TypeError,KeyError):
                    result = 'refused'
                w.space_links.atomic(folder,path,dict(revision=record['revision'],value=dict(result=result)))
            except (OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError):
                continue
