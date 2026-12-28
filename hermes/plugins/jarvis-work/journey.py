"""Private outcome ledger. The parallel measurement window never gates live actions."""
import hashlib
import json
import sqlite3
import time

WEEK=7*86400
FAMILIES={'lookup','attachment','space','batch','task','reminder','watch','decision','application','correction','chat','report'}
ACTIONS={'prepare','ask','observe','verify','close','none','review','deliver','reconcile'}
STATES={'opened','selected','completed','accepted','uncertain','blocked','expired','cancelled','suppressed','corrected','pending','answered','failed','verified','shadow','skipped'}
REASONS={'scope','new','explicit','duplicate','quiet','receipt','optout','ambiguous','incomplete','no_change',
         'deadline','superseded','approval','shared','review','unsupported','confirmed','urgent','missing','no_action'}


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS q_observation(
        id INTEGER PRIMARY KEY CHECK(id=1), started INTEGER, salt BLOB)""")
    c.execute("INSERT OR IGNORE INTO q_observation VALUES(1,?,randomblob(32))",(int(time.time()),))
    c.execute("""CREATE TABLE IF NOT EXISTS q_journey(
        event TEXT PRIMARY KEY, parent TEXT NOT NULL, subject TEXT NOT NULL, revision INTEGER,
        family TEXT, state TEXT, action TEXT, reason TEXT, receipt TEXT, stamp INTEGER)""")
    c.execute("CREATE INDEX IF NOT EXISTS q_journey_parent ON q_journey(parent,stamp)")
    c.execute("CREATE INDEX IF NOT EXISTS q_journey_time ON q_journey(stamp)")
    c.execute("""CREATE TABLE IF NOT EXISTS q_observation_pause(
        family TEXT PRIMARY KEY)""")
    c.execute("""CREATE TABLE IF NOT EXISTS q_shadow(
        subject TEXT PRIMARY KEY, parent TEXT, family TEXT, action TEXT, reason TEXT,
        impact INTEGER, created INTEGER, deadline INTEGER, resolved INTEGER)""")


def opaque(salt,*keys):
    return hashlib.blake2b(json.dumps(keys,separators=(',',':')).encode(),
                           key=salt,digest_size=16).hexdigest()


def record(c,parent,subject,revision,family,state,action='none',reason='new',receipt=None,now=None):
    """No message text, URLs, user identifiers or receipt contents in these tables."""
    if family not in FAMILIES or action not in ACTIONS or reason not in REASONS or state not in STATES:
        return False
    try:
        row=c.execute("SELECT salt FROM q_observation WHERE id=1").fetchone()
        if not row:return False
        salt=row[0]
        link=opaque(salt,parent)
        key=opaque(salt,subject,revision)
        event=opaque(salt,key,family,state,action,reason)
        return bool(c.execute("INSERT OR IGNORE INTO q_journey VALUES(?,?,?,?,?,?,?,?,?,?)",
            (event,link,key,int(revision),family,state,action,reason,
             opaque(salt,receipt) if receipt else None,int(now or time.time()))).rowcount)
    except (sqlite3.Error,TypeError,ValueError):
        # Telemetry is never grounds for repeating a send.
        return False


def candidate(c,parent,subject,rev,family,action,reason,now,impact=1,deadline=None):
    # Deliberately no dispatch path or timer-based promotion. The existing
    # explicitly scoped flight and calendar watches still run independently.
    observation=c.execute("SELECT started FROM q_observation WHERE id=1").fetchone()
    if not observation or now>=observation[0]+WEEK:return
    if c.execute("SELECT 1 FROM q_observation_pause WHERE family=?",(family,)).fetchone():
        record(c,parent,subject,rev,family,'suppressed',reason='scope',now=now)
        return
    if not record(c,parent,subject,rev,family,'shadow',action,reason,now=now):return
    salt=c.execute("SELECT salt FROM q_observation WHERE id=1").fetchone()[0]
    c.execute("INSERT OR IGNORE INTO q_shadow VALUES(?,?,?,?,?,?,?,?,NULL)",
        (opaque(salt,subject,rev),opaque(salt,parent),family,action,reason,impact,now,deadline))


def root(chat,anchor,task):
    return ('turn',str(chat),str(anchor)) if anchor else ('task',task)


def delivered(c,d,status,receipt,now):
    task=c.execute("""SELECT w.anchor,w.chat,w.kind,w.status,w.cadence,w.source,w.revision,
        EXISTS(SELECT 1 FROM files WHERE task=w.id AND rev=w.revision AND slot=?),
        EXISTS(SELECT 1 FROM goals WHERE task=w.id),
        EXISTS(SELECT 1 FROM goal_questions WHERE task=w.id AND revision=w.revision AND slot=?)
        FROM work w WHERE w.id=? AND origin='q'""",(d['slot'],d['slot'],d['task'])).fetchone()
    if not task or d['channel']!='telegram' or task[1]!=d['target']:return
    anchor,chat,kind,phase,cadence,source,rev,file,batch,question=task
    if rev!=d['revision']:return
    family=('decision' if question else 'batch' if batch else 'attachment' if file else
            'reminder' if kind=='reminder' else 'watch' if cadence else 'task' if kind=='watch' else 'report')
    parent=root(chat,anchor,d['task'])
    subject=('work',d['task'],d['slot'])
    confirmed=status=='accepted' and bool(receipt)
    if not record(c,parent,subject,rev,family,'accepted' if confirmed else 'uncertain',
                  'deliver','receipt' if confirmed else 'missing',receipt,now):return
    if not confirmed or phase!='completed' or family not in ('batch','attachment','task'):return
    if source.startswith('plus:'):return
    policy=c.execute('SELECT skip FROM plus_policy WHERE parent=?',(d['task'],)).fetchone()
    existing=c.execute('SELECT 1 FROM task_plus WHERE parent=? AND rev=?',(d['task'],rev)).fetchone()
    if existing or (policy and policy[0]):
        record(c,parent,subject,rev,family,'suppressed',reason='duplicate' if existing else 'optout',now=now)
        return
    # An artifact receipt proves delivery, not informed consent to another action.
    candidate(c,parent,subject,rev,family,'reconcile' if batch else 'verify' if file else 'review',
              'confirmed',now)


def rank(c,shadow,now,plus):
    for ref,item in shadow.items():
        response=item.get('response_type')
        family='application' if response else 'report'
        parent=('case',item.get('submission_ref') or ref)
        deadline=item.get('at')
        subject=('rank',ref,response,deadline)
        action=plus.response_step(item) if response else 'ask' if item.get('unknown') else 'prepare'
        if action=='none' or item.get('rank',4)>3:
            record(c,parent,subject,1,family,'suppressed',reason='no_action' if action=='none' else 'scope',now=now)
            continue
        candidate(c,parent,subject,1,family,action,'missing' if item.get('unknown') else
                  'deadline' if deadline else 'review',now,deadline=deadline)


def sweep(w):
    now=int(time.time())
    with w.db() as c:
        start,salt=c.execute('SELECT started,salt FROM q_observation WHERE id=1').fetchone()
        c.execute('DELETE FROM q_journey WHERE stamp<?',(now-30*86400,))
        c.execute('DELETE FROM q_shadow WHERE created<?',(now-30*86400,))
        # Keep approval status at each revision. No action payload is copied.
        for task,rev,ref,state,receipt,stamp in c.execute("""SELECT task,revision,id,state,receipt,changed
                FROM approvals WHERE origin='q' AND changed>=? AND task IS NOT NULL ORDER BY changed DESC LIMIT 100""",
                (max(start,now-86400),)).fetchall():
            owner=c.execute('SELECT chat,anchor FROM work WHERE id=?',(task,)).fetchone()
            record(c,root(*owner,task) if owner else ('task',task),('approval',ref),rev,'decision',
                   state if state in STATES else 'pending','review','approval',receipt,stamp)
        # Actual grouping and reply binding run in batches.reconcile and batches.ask.
        # A confirmed receipt for the very same vacancy ends a stale hold.
        for q in c.execute("""SELECT t.*,g.identity AS obsolete FROM goal_questions g
                JOIN work t ON t.id=g.task AND t.revision=g.revision
                JOIN goal_items i ON i.task=t.id AND i.identity=g.identity
                JOIN job_cases j ON j.task=t.id AND j.employer=i.identity AND j.source=i.source
                WHERE t.origin='q' AND t.chat=? AND t.status='waiting' AND t.expires>?
                AND g.answer IS NULL AND i.stage='question' AND j.stage='confirmed'
                AND j.receipt IS NOT NULL AND j.receipt!=''""",(w.owner(),now)).fetchall():
            if w.batches.retire(c,q,q['obsolete'],now):
                c.execute("UPDATE work SET due=? WHERE id=? AND status='waiting'",(now,q['id']))
                record(c,root(q['chat'],q['anchor'],q['id']),('hold',q['id'],q['obsolete']),
                       q['revision'],'decision','corrected','reconcile','receipt',now=now)
        current=set()
        for field,count,deadline,ids in c.execute("""SELECT q.field,COUNT(DISTINCT t.id),MIN(t.expires),GROUP_CONCAT(q.id)
            FROM goal_questions q JOIN work t ON q.task=t.id AND q.revision=t.revision
            JOIN goal_items i ON i.task=q.task AND i.identity=q.identity
            WHERE t.origin='q' AND t.chat=? AND t.status IN ('waiting','running') AND t.expires>?
            AND i.stage='question' AND q.answer IS NULL AND q.field IN ('availability','notice_period','contract_duration','contract_type','skills')
            GROUP BY q.field HAVING COUNT(DISTINCT t.id)>1""",(w.owner(),now)).fetchall():
            subject=('merged',field,sorted(ids.split(',')))
            current.add(opaque(salt,subject,1))
            candidate(c,('merged',field),subject,1,'decision','ask','shared',now,count,deadline)
        for (ref,) in c.execute("SELECT subject FROM q_shadow WHERE family='decision' AND resolved IS NULL").fetchall():
            if ref not in current:c.execute('UPDATE q_shadow SET resolved=? WHERE subject=?',(now,ref))
        # Expiry is not evidence of resolution. Leave overdue observations open.


def report(c,now):
    start=c.execute('SELECT started FROM q_observation WHERE id=1').fetchone()[0]
    end=start+WEEK
    return dict(started=start,ends=end,review_due=now>=end,automatic_promotion=False,
        live_actions=[list(row) for row in c.execute("SELECT family,action,state,count(*) FROM q_journey WHERE state IN ('verified','selected','corrected') GROUP BY 1,2,3")],
        paused=[row[0] for row in c.execute('SELECT family FROM q_observation_pause') if row[0] in FAMILIES],
        distinct_proposed_parents=c.execute("SELECT count(distinct parent) FROM q_shadow WHERE created>=? AND created<?",(start,end)).fetchone()[0],
        candidate_columns=['family','action','reason','count','affected','past_due_without_timely_resolution'],
        owner_turns=c.execute("SELECT count(*) FROM q_journey WHERE family='chat' AND state='opened' AND stamp>=? AND stamp<?",(start,end)).fetchone()[0],
        repeated_alerts_held=c.execute("SELECT count(*) FROM q_journey WHERE family='report' AND reason='duplicate' AND stamp>=? AND stamp<?",(start,end)).fetchone()[0],
        events=c.execute('SELECT count(*) FROM q_journey WHERE stamp>=? AND stamp<?',(start,end)).fetchone()[0],
        by_outcome=[list(r) for r in c.execute("""SELECT family,state,action,reason,count(*) FROM q_journey
            WHERE stamp>=? AND stamp<? GROUP BY 1,2,3,4 ORDER BY 1,2,3,4""",(start,end))],
        candidates=[list(r) for r in c.execute("""SELECT family,action,reason,count(*),sum(impact),
            sum(deadline IS NOT NULL AND deadline<=? AND (resolved IS NULL OR resolved>deadline))
            FROM q_shadow WHERE created>=? AND created<? GROUP BY 1,2,3""",(now,start,end))])


if __name__=='__main__':
    from pathlib import Path
    path=Path.home()/'.hermes/shared-context/work.sqlite3'
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as conn:
        print(json.dumps(report(conn,int(time.time())),indent=2))
