"""Private scheduled reports. Identity is bound by Hermes, never by model arguments."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Kolkata')
SILENT = '[SILENT]'
SCHEMA = dict(name='q_notepad',description=(
    'Private notes for this scheduled job only. Use list, get or set with a short key and a string value. '
    'No shell. For one genuinely urgent security incident or imminent deadline, use urgent with the exact '
    'single alert as value and key security, safety or deadline. Return that alert alone.'),
    parameters=dict(type='object',additionalProperties=False,required=['action'],properties={
        'action':dict(type='string',enum=['list','get','set','urgent']),
        'key':dict(type='string',maxLength=128),'value':dict(type='string',maxLength=16000)}))


DAY_START, DAY_END = 6, 22


def quiet(now):
    return not DAY_START <= datetime.fromtimestamp(now,ZONE).hour < DAY_END


def quiet_policy():
    return (f"Routine scheduled reports are held from {DAY_END:02d}:00 to {DAY_START:02d}:00 IST. "
            "Urgent security, safety or deadline alerts can still come through.")


def asks_policy(text):
    return re.fullmatch(r"(?i)(?:what(?: are|'re) (?:your |my |the )?quiet hours|when (?:are you quiet|do you hold routine reports))"
                        r"(?: for (?:routine |scheduled )*(?:reports|notifications|updates|alerts))?(?: in IST)?[?.!]*",text)



def digest(text):
    return _exact(' '.join(text.split()))


def _exact(text):
    return hashlib.sha256(text.encode()).hexdigest()


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS report_hold(
        job TEXT, fingerprint TEXT, created INTEGER, body TEXT, delivery TEXT,
        PRIMARY KEY(job,fingerprint))""")
    c.execute("""CREATE TABLE IF NOT EXISTS report_seen(
        job TEXT, fingerprint TEXT, execution TEXT, created INTEGER,
        PRIMARY KEY(job,fingerprint,execution))""")
    c.execute("""CREATE TABLE IF NOT EXISTS report_priority(
        job TEXT, execution TEXT, fingerprint TEXT, created INTEGER, PRIMARY KEY(job,execution))""")


def scope(w):
    from cron.execution_identity import current_cron_execution
    from hermes_constants import get_hermes_home
    run=current_cron_execution()
    if not run or not run.execution_id or run.job_id not in w.cron_guard.REPORTS:
        return
    home=w.home('q')
    if Path(get_hermes_home()).resolve()!=home.resolve():
        return
    jobs=json.loads((home/'cron/jobs.json').read_text())['jobs']
    if any(j.get('enabled') and j['id']==run.job_id and j.get('deliver')=='telegram:'+str(w.owner())
           and j.get('schedule',{}).get('kind')=='cron' for j in jobs):
        return run


def tool(w,args):
    try:
        run=scope(w)
        if not run or not isinstance(args,dict) or set(args)-{'action','key','value'}:
            raise ValueError()
        from cron import notepad
        action=args.get('action')
        key=args.get('key','')
        value=args.get('value')
        if action=='list':
            return json.dumps({'keys':[item['key'] for item in notepad.list_notes(run.job_id)]})
        if not isinstance(key,str) or not re.fullmatch(r'[a-zA-Z0-9_.:@/-]{1,128}',key):
            raise ValueError()
        if action=='get':
            return json.dumps({'value':notepad.get_note(run.job_id,key)})
        if not isinstance(value,str) or not value.strip() or len(value.encode())>16000 or w.SECRET.search(value):
            raise ValueError()
        if action=='urgent' and key in ('security','safety','deadline') and len(value)<=1500 and '\n' not in value:
            with w.db() as c:
                schema(c)
                c.execute("INSERT OR REPLACE INTO report_priority VALUES(?,?,?,?)",
                          (run.job_id,run.execution_id,_exact(value),int(time.time())))
            return json.dumps({'marked':True})
        if action!='set':
            raise ValueError()
        notepad.set_note(run.job_id,key,value)
        return json.dumps({'saved':notepad.get_note(run.job_id,key)==value})
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError,ImportError,AttributeError):
        return json.dumps({'error':'Note unavailable. Keep the report private and retry with a compact non-sensitive record.'})


def delivered(folder,job):
    path=folder/'executions.db'
    if not path.is_file():
        return set()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        return {str(x[0]) for x in db.execute("""SELECT id FROM executions WHERE job_id=?
            AND status='completed' AND delivery_outcome='delivered' ORDER BY started_at DESC LIMIT 100""",(job,))}


_ADVICE = re.compile(
    r"(?i)(?:(?:I[’']d|You should) )?(?:keep [^.!?\n]{1,120} (?:free|clear|open)|"
    r"(?:block|reserve|hold|set aside) [^.!?\n]{1,120})"
    r"(?: for [^.!?\n]{1,80})?[.]?\s+(?P<url>https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_./~-]+)")


def _superseded(w,c,part):
    """Match both the cited publication and the precise old slot, never a topic or date alone."""
    match=_ADVICE.fullmatch(part)
    if not match or not c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='watch_events'").fetchone():
        return False
    url=match['url']
    # Never discard a second slot or a quoted instruction with the matching one.
    if len(re.findall(r'\b\d{1,2}:\d{2}\b',part))!=1 or any(ch in part for ch in '"“”`'):
        return False
    # watch_events advances a revision only after a reviewed, explicit correction.
    # A publication may appear under several monitors. Ambiguous purposes stay put.
    rows=c.execute("""SELECT DISTINCT e.reminder_id,o.due,e.due,e.revision,o.published_ms,e.published_ms
        FROM watch_observations o JOIN watch_events e
          ON e.chat=o.chat AND e.event_id=o.event_id
        WHERE o.chat=? AND o.url=?""",(w.owner(),url)).fetchall()
    if len(rows)!=1:
        return False
    _,old,due,revision,posted,current=rows[0]
    if revision<=1 or old==due or posted>=current:
        return False
    def matches(stamp):
        dt=datetime.fromtimestamp(stamp,ZONE)
        return any(re.search(r'(?<!\w)'+re.escape(dt.strftime(fmt))+r'(?!\w)',part)
                   for fmt in ('%d %b %Y, %H:%M %Z','%Y-%m-%d %H:%M:%S %Z','%Y-%m-%d %H:%M %Z'))
    return matches(old) and not matches(due)


def reconcile(w,c,now):
    """Recheck unclaimed digests in the caller's transaction, preserving unrelated paragraphs."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='report_hold'").fetchone():
        return
    queued=c.execute("""SELECT d.rowid,d.task,d.body,h.job FROM deliveries d
        JOIN report_hold h ON h.delivery=d.task
        WHERE d.status='queued' AND d.channel='telegram' AND d.target=? AND d.revision=1
        GROUP BY d.rowid HAVING count(DISTINCT h.job)=1""",(w.owner(),)).fetchall()
    for seq,task,body,job in queued:
        keep=[]
        parts=list(w.voice.report_parts(body))
        for part in parts:
            fp=digest(part)
            if not _superseded(w,c,part) or not c.execute(
                    "DELETE FROM report_hold WHERE job=? AND fingerprint=? AND delivery=?",
                    (job,fp,task)).rowcount:
                keep.append(part)
                continue
            _withdrawn(w,c,job,fp,now)
        revised='\n\n'.join(keep)
        if len(keep)<len(parts):
            c.execute("""UPDATE deliveries SET body=?,status=?,updated=?
                         WHERE rowid=? AND status='queued'""",
                      (revised,'queued' if revised else 'cancelled',now,seq))


def _withdrawn(w,c,job,fp,now):
    if hasattr(w,'journey'):
        w.journey.record(c,('report',job),('held',job,fp),1,'report','suppressed',
                         'reconcile','superseded',now=now)


def filter_report(w,body,now=None):
    """Keep individual events, suppress confirmed repeats and defer non-urgent overnight text."""
    now=int(time.time()) if now is None else now
    run=scope(w)
    if not run:
        return body
    # Bind the urgent exception to the submitted text, before any cleanup.
    submitted=_exact(body)
    body=w.voice.render(body)
    if not body:
        return SILENT
    job=run.job_id
    execution=str(run.execution_id)
    folder=w.home('q')/'cron'
    try:
        accepted=delivered(folder,job)
    except (sqlite3.Error,OSError):
        accepted=set()
    with w.db() as c:
        schema(c)
        c.execute('DELETE FROM report_priority WHERE created<?',(now-3600,))
        c.execute('DELETE FROM report_seen WHERE created<?',(now-86400,))
        urgent=c.execute('SELECT 1 FROM report_priority WHERE job=? AND execution=? AND fingerprint=?',
                         (job,execution,submitted)).fetchone()
        keep=[]
        for part in dict.fromkeys(w.voice.report_parts(body.strip())):
            fp=digest(part)
            def trace(reason):
                if hasattr(w,'journey'):
                    w.journey.record(c,('report',job),('part',execution,fp),1,'report',
                        'selected' if reason in ('new','urgent') else 'suppressed','deliver',reason,now=now)
            if _superseded(w,c,part):
                trace("superseded")
                continue
            if not urgent and w.voice.routine_silence(part):
                trace("no_change")
                continue
            if any(r[0] in accepted for r in c.execute(
                    "SELECT execution FROM report_seen WHERE job=? AND fingerprint=? AND created>?",
                    (job,fp,now-86400))):
                trace("duplicate")
                continue
            held=c.execute("""SELECT h.delivery,d.status FROM report_hold h LEFT JOIN deliveries d
                ON h.delivery=d.task WHERE h.job=? AND h.fingerprint=? AND (h.created>? OR d.status='queued')""",
                (job,fp,now-86400)).fetchone()
            if held and (held[1] in ('accepted','queued','sending','uncertain') or not held[0] and not urgent):
                trace("duplicate")
                continue
            if quiet(now) and not urgent:
                trace("quiet")
                c.execute("INSERT OR REPLACE INTO report_hold VALUES(?,?,?,?,NULL)",(job,fp,now,part))
                continue
            if urgent and held and not held[0]:
                c.execute('DELETE FROM report_hold WHERE job=? AND fingerprint=?',(job,fp))
            trace("urgent" if urgent else "new")
            keep.append(part)
            c.execute("INSERT OR IGNORE INTO report_seen VALUES(?,?,?,?)",(job,fp,execution,now))
        return '\n\n'.join(keep) or SILENT


def flush(w,c,jobs,now):
    schema(c)
    reconcile(w,c,now)
    c.execute("""DELETE FROM report_hold WHERE created<? AND NOT EXISTS (
        SELECT 1 FROM deliveries WHERE task=report_hold.delivery AND status='queued')""",(now-86400,))
    if quiet(now):
        return
    enabled={j['id'] for j in jobs if j.get('enabled') and j.get('deliver')=='telegram:'+str(w.owner())
             and j['id'] in w.cron_guard.REPORTS and j.get('schedule',{}).get('kind')=='cron'}
    pending=c.execute('SELECT job,fingerprint,body FROM report_hold WHERE delivery IS NULL ORDER BY created,rowid').fetchall()
    batches={}
    for job,fp,part in pending:
        if job not in enabled:
            c.execute('DELETE FROM report_hold WHERE job=? AND fingerprint=?',(job,fp))
            continue
        # Holds may predate this policy. Never enqueue an empty notification.
        part=w.voice.render(part)
        stale=_superseded(w,c,part)
        if stale:
            _withdrawn(w,c,job,fp,now)
        if stale or not part or w.voice.routine_silence(part):
            c.execute('DELETE FROM report_hold WHERE job=? AND fingerprint=?',(job,fp))
            continue
        group=batches.setdefault(job,[[]])
        if group[-1] and sum(len(p)+2 for _,p in group[-1])+len(part)>3300:
            group.append([])
        group[-1].append((fp,part))
    for job,groups in batches.items():
        for batch in groups:
            uid=w.operations.notice(w,c,'q','\n\n'.join(p for _,p in batch),now)
            c.executemany("UPDATE report_hold SET delivery=?,body='' WHERE job=? AND fingerprint=?",
                          [(uid,job,fp) for fp,_ in batch])


def retryable(job,now):
    """Read-only recurring scans only. Never replay a delivery or an external write."""
    tools=set(job.get('enabled_toolsets') or [])
    if (not job.get('enabled') or job.get('state')!='scheduled' or job.get('last_status')!='error'
            or job.get('schedule',{}).get('kind')!='cron'
            or not {'web','q-notes','no_mcp'}<=tools
            or tools-{'web','q-notes','no_mcp','shared-agent-context'}
            or job.get('script') not in (None,'','q-news-scan.py')
            or any(job.get(k) for k in ('monitor_script','monitor_url','no_agent','last_delivery_error',
                'last_delivery_unverified','manual_run_at','fire_claim','run_claim','quota_hold_until','hooks'))
            or not re.search(r'(?i)timeout|timed out|temporar|connection reset|unavailable|\b50[234]\b',
                             str(job.get('last_error') or ''))):
        return False
    try:
        last=datetime.fromisoformat(job['last_run_at']).timestamp()
        upcoming=datetime.fromisoformat(job['next_run_at']).timestamp()
    except (ValueError,TypeError,KeyError):
        return False
    return 90<=now-last<=900 and upcoming>now+600


def restore_read(job_id,stamp,fingerprint):
    """Use the scheduler's own job lock and extra-fire restoration contract."""
    from cron import jobs
    def apply(records,i,job):
        now=jobs._hermes_now()
        if job.get('last_run_at')!=stamp or retry_key(job)!=fingerprint or not retryable(job,now.timestamp()):
            return False
        from hermes_constants import get_hermes_home
        path=Path(get_hermes_home())/'cron/executions.db'
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            latest=db.execute("""SELECT status,delivery_outcome FROM executions
                WHERE job_id=? ORDER BY claimed_at DESC LIMIT 1""",(job_id,)).fetchone()
        if latest!=('failed','suppressed'):
            return False
        records[i]=dict(job,**{jobs.extra_fire.RESTORE_KEY:jobs.extra_fire.restore_target(job)},
                        manual_run_at=now.isoformat(),next_run_at=now.isoformat(),manual_run_prompt=None)
        jobs.save_jobs(records)
        return True
    return jobs._with_job(job_id,apply)


def retry_key(job):
    return hashlib.sha256(json.dumps([job.get(k) for k in ('prompt','script','enabled_toolsets',
        'deliver','schedule','next_run_at','last_run_at','failure_deliver')],sort_keys=True).encode()).hexdigest()


def recover(w,job):
    import os
    import subprocess
    root=Path.home()/'.hermes/hermes-agent'
    launcher=root/'.hermes/bin/hermes'
    if not launcher.is_file():return False
    env=dict(os.environ,HERMES_HOME=str(w.home('q')))
    try:
        python=json.loads(subprocess.check_output([launcher,'--print-runtime-command'],env=env,
                          stderr=subprocess.DEVNULL,timeout=8))[0]
        code="""import os,sys,runpy
sys.path.insert(0,os.getcwd())
import hermes_bootstrap
restore=runpy.run_path(sys.argv[1])['restore_read']
sys.exit(0 if restore(sys.argv[2],sys.argv[3],sys.argv[4]) else 1)"""
        return subprocess.run([python,'-IB','-c',code,__file__,job['id'],job['last_run_at'],retry_key(job)],
                   cwd=root,env=env,capture_output=True,timeout=12).returncode==0
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):
        return False
