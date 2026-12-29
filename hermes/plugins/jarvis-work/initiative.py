"""Owner-only, receipt-backed preparation. This module has no provider write capability."""
import hashlib
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

ZONE=ZoneInfo('Asia/Kolkata')
ATTENTION=re.compile(r"(?i)\s*(?:hey q[, ]+)?(?:what(?:['’]?s| is) (?:the most urgent thing|my next priority)|what (?:needs my attention right now|should I (?:tackle|do|handle|prioriti[sz]e) (?:first|next)|am I blocking)|(?:show|list) (?:me )?(?:my )?(?:priorities))(?: right now| today| now)?[?!. ]*")
RESTRAIN=re.compile(r"(?i)\b(?:just (?:the|answer|give|say|send|tell|reply)|only (?:the|answer|reply|send)|nothing else|no (?:advice|extra\w*|suggestions?|follow[ -]?ups?|tracking|monitoring)|verbatim|exact wording|one word|no action|no need to|leave it|stop|cancel|forget it)\b")
GUIDE="""Work toward the outcome behind this request. Resolve all independent parts now, even when one part is blocked.
Use verified records. Tentative guests are additional possibilities, not confirmations. Preserve the confirmed headcount, give separate totals and portions if they join. Do not use assumed events as real conflicts, including in later turns. A calculation about an event never proves it was scheduled. Use current ledger evidence for deadlines.
After the result, do the single most valuable safe private step in this turn. Prefer a completed calculation,
short draft, verified alternative or conflict check over asking if you should do it. Use the earliest consequential
deadline, allowing for preparation and travel. If timing depends on missing facts, say which fact matters.
Group equivalent decisions, show whom each covers and ask only what unlocks progress. Otherwise stop.
Respect opt-outs. No new commitments, persistent preferences, contacts, publications, purchases or recurring
jobs from inference. Only use authorized bounded monitors. Report completion only with matching evidence.
Lead with the result. Mention what changes for the owner and the next decision only when useful."""

def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS q_priority(
        ref TEXT PRIMARY KEY, position INTEGER, by_time INTEGER, effect TEXT, updated INTEGER)""")
    c.execute("""CREATE TABLE IF NOT EXISTS q_attention(
        key TEXT PRIMARY KEY, notice TEXT UNIQUE, expires INTEGER, stamp INTEGER)""")
    c.execute("""CREATE TABLE IF NOT EXISTS q_prepared(
        task TEXT, rev INTEGER, slot INTEGER, kind TEXT, count INTEGER, stamp INTEGER,
        PRIMARY KEY(task,rev,slot))""")

def prioritize(c,items,now):
    """Rebuild from live screened records. Don't make old mail look fresh."""
    c.execute("DELETE FROM q_priority WHERE ref NOT IN (SELECT fingerprint FROM opportunity WHERE expires>?)",(now,))
    for pos,item in enumerate(items):
        if item.get('interrupt') is False:continue
        ref=item['_ref']
        when=item.get('latest_safe_start') or item.get('at') or item.get('deadline')
        effect=item.get('response_type') or item['kind']
        if effect in ('human_acknowledgement','receipt','acknowledgement','unclassified'):continue
        c.execute("INSERT OR REPLACE INTO q_priority VALUES(?,?,?,?,?)",
                  (ref,pos,when if type(when) in (int,float) else None,effect,now))

def stamp(ts):
    return datetime.fromtimestamp(ts,ZONE).strftime('%d %b at %H:%M IST')

def pending(c,chat,now):
    """Only the latest visible revision can ask for attention. Never repeat the payload."""
    for task,rev,title,expires,ref,changed,kind in c.execute("""
      SELECT t.id,t.revision,t.title,min(a.expires,coalesce(t.expires,a.expires)),a.id,p.changed,'approval'
        FROM approvals a JOIN proposal_delivery p ON p.approval=a.id AND p.state='shown'
        JOIN work t ON t.id=a.task AND t.revision=a.revision AND t.revision=p.revision
        LEFT JOIN plus_policy s ON s.parent=t.id
        WHERE t.chat=? AND t.origin='q' AND a.origin='q' AND a.state='pending'
        AND t.status IN ('waiting','running','blocked') AND ifnull(s.skip,0)=0
      UNION ALL
      SELECT t.id,t.revision,t.title,t.expires,d.receipt,d.updated,'decision'
        FROM goal_questions q JOIN work t ON t.id=q.task AND t.revision=q.revision
        JOIN goal_items i ON i.task=t.id AND i.identity=q.identity AND i.stage='question'
        JOIN deliveries d ON d.task=t.id AND d.revision=t.revision AND d.slot=q.slot
        LEFT JOIN plus_policy s ON s.parent=t.id
        WHERE t.chat=? AND t.origin='q' AND t.status IN ('waiting','running')
        AND d.channel='telegram' AND d.target=t.chat AND d.status='accepted'
        AND d.receipt IS NOT NULL AND q.answer IS NULL AND ifnull(s.skip,0)=0
        GROUP BY t.id,t.revision,d.receipt""",(chat,chat)):
        if expires and expires>now:
            key=hashlib.sha256(repr((task,rev,ref,kind,expires)).encode()).hexdigest()
            yield key,task,kind,expires,changed,title

def priorities(w,chat,now):
    if chat!=w.owner():return
    rows=[]
    with w.db(readonly=True) as c:
        for key,task,kind,end,_,title in pending(c,chat,now):
            if w.SECRET.search(title):continue
            what='Review the original approval' if kind=='approval' else 'Answer the open question'
            rows.append((end,0,what+' for '+title[:88]+' before '+stamp(end)+'.'))
        for item in w.conversation.owner_questions(c,chat,now):
            if not w.SECRET.search(item["title"]):
                end=c.execute('SELECT expires FROM work WHERE id=?',(item['id'],)).fetchone()[0]
                rows.append((end or now+86400,0,'Answer the open question for '+item['title'][:88]+'.'))
        for at,title in c.execute("""SELECT due,title FROM work WHERE chat=? AND origin='q' AND kind='reminder'
                AND status='waiting' AND due BETWEEN ? AND ? ORDER BY due LIMIT 5""",(chat,now,now+86400)):
            if not w.SECRET.search(title):rows.append((at,2,title[:110]+' · '+stamp(at)))
        for when,rank,summary in c.execute("""SELECT p.by_time,p.position,o.summary FROM q_priority p
                JOIN opportunity o ON p.ref=o.fingerprint WHERE o.expires>? AND p.updated>?
                ORDER BY p.position LIMIT 12""",(now,now-86400)):
            if summary and not w.SECRET.search(summary):rows.append((when or now+86400,1+rank/100,summary[:320]))
        gap=c.execute("""SELECT w.title,h.attempts,w.due,w.id,w.revision FROM work w JOIN watch_health h
            ON w.id=h.task AND w.revision=h.rev WHERE w.chat=? AND w.origin='q'
            AND w.status='waiting' AND (w.expires IS NULL OR w.expires>?)
            AND h.attempts>=4 ORDER BY h.attempts DESC LIMIT 1""",(chat,now)).fetchone()
        if gap and not w.SECRET.search(gap[0]):
            plan=w.authoring.load(c,gap[3],gap[4]) or {}
            source=plan.get('source_url','')
            link=' '+source if re.fullmatch(r'https://(?:www\.)?(?:x|twitter)\.com/\w{1,15}/?',source) else ''
            retry=' My next check is '+stamp(gap[2])+'.' if gap[2] and gap[2]>now else ''
            rows.append((now+86400,3,f"{gap[0][:75]} needs attention. {gap[1]} checks had incomplete coverage."+retry+link))
    unique=list(dict.fromkeys(r[2] for r in sorted(rows)))
    if unique:return '\n'.join(unique[:3])
    return 'I found no open decisions or ranked alerts in Q, and no reminders due in the next 24 hours.'

def due(w,c,now):
    """One escalation per decision in its final hour, never for an unshown prompt."""
    chat=w.owner()
    c.execute("DELETE FROM q_attention WHERE expires<?",(now-30*86400,))
    c.execute("DELETE FROM q_prepared WHERE stamp<?",(now-30*86400,))
    items=sorted(pending(c,chat,now),key=lambda r:r[3])
    current={r[0] for r in items}
    for key,notice in c.execute("SELECT key,notice FROM q_attention WHERE expires>?",(now-86400,)).fetchall():
        if key not in current:
            c.execute("UPDATE deliveries SET status='cancelled',body='',updated=? WHERE task=? AND status='queued'",(now,notice))
    if w.reporting.quiet(now) or c.execute("SELECT 1 FROM q_attention WHERE stamp>?",(now-1800,)).fetchone():return
    for key,task,kind,end,shown,title in items:
        if end-now>3600 or not shown or shown>now-3600 or w.SECRET.search(title):continue
        if c.execute("SELECT 1 FROM q_attention WHERE key=?",(key,)).fetchone():continue
        action='review the original approval' if kind=='approval' else 'answer the earlier question'
        msg=f'{title[:88]} is waiting on you until {stamp(end)}. To continue, {action}.'
        notice=w.operations.owner_notice(c,chat,'q',msg,now,task=task)
        c.execute("INSERT INTO q_attention VALUES(?,?,?,?)",(key,notice,end,now))
        break

def valid(w,c,d,now):
    row=c.execute("SELECT key FROM q_attention WHERE notice=?",(d['task'],)).fetchone()
    if not row:return True
    return not w.reporting.quiet(now) and any(r[0]==row[0] for r in pending(c,w.owner(),now))

def prepare(w,c,d,now):
    """Run inside the delivery receipt transaction. No provider calls or content copies."""
    if d['channel']!='telegram' or d['target']!=w.owner():return
    task,rev,slot=d['task'],d['revision'],d['slot']
    row=c.execute("""SELECT t.anchor,t.kind,f.format,f.count,g.target,t.source
         FROM work t LEFT JOIN files f ON f.task=t.id AND f.rev=t.revision AND f.slot=?
         LEFT JOIN goals g ON g.task=t.id LEFT JOIN plus_policy s ON s.parent=t.id
         WHERE t.id=? AND t.revision=? AND t.chat=? AND t.origin='q' AND t.status='completed'
         AND coalesce(s.skip,0)=0 AND t.approved=0 AND t.audience IS NULL
         AND NOT EXISTS (SELECT 1 FROM task_plus WHERE parent=t.id AND rev=t.revision)""",
         (slot,task,rev,d['target'])).fetchone()
    if not row or row[5].startswith('plus:'):return
    anchor,kind,fmt,count,target,_=row
    if fmt:
        # The sender has verified the digest, destination, size and remote filename.
        family,effect='attachment','verify'
        count=c.execute("""SELECT count(*) FROM deliveries d JOIN files f ON f.task=d.task AND f.rev=d.revision
             AND d.slot=f.slot WHERE f.digest=(SELECT digest FROM files WHERE task=? AND rev=? AND slot=?)
             AND d.target=? AND d.status='accepted' AND d.channel='telegram' AND d.receipt IS NOT NULL""",
             (task,rev,slot,d['target'])).fetchone()[0]
    elif target:
        family,effect='batch','reconcile'
        verified=c.execute("SELECT count(DISTINCT receipt) FROM goal_items WHERE task=? AND stage='confirmed' AND receipt IS NOT NULL",(task,)).fetchone()[0]
        count=max(0,target-verified)
    elif kind=='watch':
        family,effect='task','review'
        count=c.execute("SELECT count(*) FROM approvals WHERE task=? AND revision=? AND state IN ('pending','uncertain')",(task,rev)).fetchone()[0]
    else:return
    if c.execute("INSERT OR IGNORE INTO q_prepared VALUES(?,?,?,?,?,?)",(task,rev,slot,family,count,now)).rowcount:
        w.journey.record(c,w.journey.root(d['target'],anchor,task),('work',task,slot),rev,
                         family,'verified',effect,'receipt',now=now)

def context(c,chat,view,now):
    if view.get('reply_state') or not view.get('reply'):return ''
    row=c.execute("""SELECT p.kind,p.count FROM q_prepared p JOIN deliveries d
      ON d.task=p.task AND d.revision=p.rev AND d.slot=p.slot JOIN work t ON t.id=p.task AND t.revision=p.rev
      WHERE d.target=? AND d.receipt=? AND d.status='accepted' AND d.channel='telegram'
      AND t.chat=d.target AND t.status='completed' AND p.stamp>?""",(chat,str(view['reply']),now-7*86400)).fetchone()
    if not row:return ''
    label={'attachment':'verified deliveries of this same file at that point','batch':'unverified items against target at completion',
           'task':'unresolved approvals at completion'}[row[0]]
    return f"\nPrivate receipt check for this exact reply: {label} = {row[1]}. Recheck mutable state before acting. No permission implied."


def guidance(w,text):
    """Choose one concrete next step from the request, without fetching more personal data."""
    if RESTRAIN.search(text) or w.plus.SKIP.search(text):return ''
    if w.conversation.certainty(text) in ('hypothetical','tentative','retracted'):
        return GUIDE+" Keep this conditional. Do not create reminders, watches or lasting preferences from unconfirmed details."
    if re.search(r'(?i)\b(?:write|draft|rewrite|edit|translate|rephrase|format)\b',text):
        return "Return the requested content directly. Keep it unsent unless separately authorized."
    if re.search(r'(?i)\b(?:hi|thanks|okay|ok|sure|hello|hey|lol)\b[!. ]*$',text) and len(text)<15:return ''
    hint=w.component('next_step').suggest(text,{'calendar':False,'web':True})
    if not hint:
        for topic,step in (
            (r'\b(?:subscription|renewal|monthly|per month|a month)\b',
             "Show the yearly equivalent at the same rate or the break-even point where relevant. Separate tax, lock-in and unknown fees."),
            (r'\b(?:meeting|appointment|prep|commute|leave by|call starts)\b',
             "Subtract known preparation and travel from the local start, give the latest safe start and flag only missing material inputs."),
            (r'\b(?:screening|application|interview|recruiter|employer)\b',
             "Distinguish acknowledgment from a request, rank expiring decisions and prepare a concise unsent reply if useful."),
            (r'\b(?:invoice|payment|quote|vendor|supplier|customer|proposal|client)\b',
             "Check the decision deadline, owner and cost. Prepare the next handoff or a concise unsent follow-up if useful."),
            (r'\b(?:trip|boarding|flight|travel|train|connection)\b',
             "Check the affected leg, local date, connections and next practical alternative. Use only verified times."),
        ):
            if re.search(topic,text,re.I):
                hint=step
                break
    return GUIDE+(' '+hint if hint else '')


HEALTH = re.compile(r"(?i)\s*(?:hey q[, ]+)?(?:what(?:['’]?s| is) (?:broken|stuck|blocked|failing|not working)(?: (?:right now|on your end|with my tasks))?|how are (?:my|the) (?:background tasks|automations|watches) doing|check (?:your|my) (?:automations|background tasks|system health)|are (?:my|the) (?:automations|background tasks|watches) working)[?!. ]*")


def problems(w,chat,now):
    if chat!=w.owner():
        raise ValueError()
    with w.db(readonly=True) as c:
        watches=c.execute("""SELECT w.title,h.attempts,w.due FROM work w
            JOIN watch_health h ON w.id=h.task AND w.revision=h.rev
            WHERE w.chat=? AND w.origin='q' AND w.status IN ('waiting','running')
            AND (w.expires IS NULL OR w.expires>?) AND h.attempts>=4
            ORDER BY h.attempts DESC LIMIT 3""",(chat,now)).fetchall()
        held=c.execute("""SELECT title,expires FROM work WHERE chat=? AND origin='q'
            AND status='blocked' AND worker='q' ORDER BY changed DESC""",(chat,)).fetchall()
    def safe(title):
        return 'Private task' if w.SECRET.search(title) else ' '.join(title.split())[:75]
    return [(safe(t),n,due) for t,n,due in watches],[(safe(t),end) for t,end in held]


def health(w,chat):
    now=int(time.time())
    watches,held=problems(w,chat,now)
    lines=[]
    for title,n,due in watches:
        next_check=' Next check '+stamp(due)+'.' if due and due>now else ''
        lines.append(f'{title} had {n} incomplete checks. I can’t rule out missed updates.'+next_check)
    if held:
        expired=sum(bool(end and end<=now) for _,end in held)
        lines.append(f'{len(held)} blocked Q tasks on file, {expired} past deadline. '+', '.join(t for t,_ in held[:2])+'.')
        lines.append('I’ll check for receipts before any retry. I haven’t restarted expired work.')
    if not lines:
        lines.append('I found no blocked tasks or persistent gaps in your watches.')
    try:
        probe=w.component('computer').execute(dict(language='python',code='print(sum(range(11)))',
              timeout=5,files={},return_files=False))
        ready=probe['exit']==0 and probe['output'].strip()=='55' and not probe['truncated']
    except Exception:
        ready=False
    lines.append('I verified the calculation sandbox.' if ready else 'The calculation sandbox failed its check.')
    return '\n'.join(lines)


REPEATS=re.compile(r"(?i)\s*(?:why (?:did i get|did you send(?: me)?) (?:the )?same (?:alert|update|notification) twice|(?:check|show me|any) (?:for )?(?:repeated|duplicate) (?:alerts|updates|notifications))[?.! ]*")


def duplicates(w,chat):
    if chat!=w.owner():raise ValueError()
    seen=set()
    with w.db(readonly=True) as c:
        for task,rev,title,body in c.execute("""SELECT d.task,d.revision,w.title,d.body
              FROM deliveries d JOIN work w ON w.id=d.task AND w.revision=d.revision
              WHERE w.chat=? AND w.origin='q' AND w.kind='watch' AND d.target=w.chat
              AND d.channel='telegram' AND d.status='accepted' AND d.slot>0
              AND d.updated>? ORDER BY d.updated DESC LIMIT 128""",(chat,int(time.time())-7*86400)):
            if 'No verified time, so no reminder was added.' not in body:continue
            plan=w.authoring.load(c,task,rev)
            if not plan:continue
            post=w.authoring.notice_key(plan,body)
            if not post:continue
            key=task,rev,post
            if key in seen and not w.SECRET.search(title):
                return (f"I sent the same {title[:75]} announcement twice. Both alerts linked to the same post. "
                        "I now check the post ID before repeating an alert without a time. A verified time can still trigger a reminder.")
            seen.add(key)
    return 'I found no repeated untimed X announcements among the last 128 watch alerts from this week.'
