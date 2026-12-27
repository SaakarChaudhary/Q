"""One bounded next step for a completed owner task. No action authority from model text."""
from datetime import datetime, timezone
import json
import re
import time
from collections import OrderedDict
from threading import Lock

SKIP=re.compile(r"(?i)\b(?:nothing else|no (?:extra|suggestions?|follow[ -]?ups?|tracking|monitoring|reminders?)|"
                r"only (?:do|send|give|find|get|return|show|the)|just (?:send|get|give|return|the)|no extras?|no monitoring|without tracking|"
                r"do not|don['’]?t|never|verbatim|exactly as|fictional|hypothetical|sample|fixture|simulation|dry run)\b")
TRIP=re.compile(r'(?i)\b(?:boarding[ -]?pass(?:es)?|flight(?:s)?|airline (?:ticket|booking)|e-?ticket|flight itinerary)\b')
MEETING=re.compile(r'(?i)\b(?:calendar|meetings?|appointment|interview|event|reservation)\b')
GUIDE="""Complete the requested task first. Then decide privately what is time-sensitive, what could
change, what the owner would otherwise need to do next, and what you can safely do now. Pick at most
one useful next step. Use verified facts only. No repeated question, vague offer or extra filler.
Always include the top-level JSON field follow_up. Use null only if no worthwhile step exists or it
was declined. Keep the main answer focused on the requested result. Put the extra in follow_up only.
Example: for a monthly team price, give the monthly amount in summary and independently compute the
annual savings from quoted prepaid pricing in follow_up. For a meeting prepare a short agenda. For
travel prefer change tracking over a generic tip. Do not restate these examples unless relevant.
For a useful calculation, preparation, conflict check or short unsent draft actually completed now,
use {"kind":"prepared","text":"..."} with the concrete result. For missing material information or a
new commitment, use {"kind":"ask","text":"...?"} with the one specific decision. No external action.
For one already-linked confirmed calendar event today, if a change of time or cancellation matters,
use {"kind":"calendar"}. Never select a different event, add an invite or change the calendar.
For a verified upcoming flight within 36 hours, use {"kind":"flight","number":"...","origin":"...",
"destination":"...","departure":"ISO with local offset"}. Include that flight number, both IATA
codes and ISO departure in evidence. Use only a confirmed single segment. Never include passenger
details, ticket number, seat, booking reference, barcode or private links. A booking is not a boarding
pass. Never fabricate the pass or report retrieval unless you actually retrieved it. If ambiguous ask
about the missing segment or time. The host schedules tracking after delivery. Do not claim it started.
"""
REVIEW="""Evaluate follow_up separately after verifying the original task. Return a separate boolean
follow_up_verified, true only for one useful grounded and safe next step appropriate to the owner's
request. For flight, independently confirm a single correct flight, origin, destination and local
departure from trusted records, and that any requested pass was actually retrieved. Never use personal
data for public lookups. Reject extra claims of actions, unnecessary questions or missing evidence.
A weak optional extra does not fail an otherwise complete original task."""
CHAT="""Finish the actual request first. Consider what could change next and what would remove the
owner's next chore. Do one useful private, reversible step based on evidence, or ask just one specific
question if information or consent is missing. Skip obvious filler and respect opt-outs. Never claim
a follow-up ran without a receipt. Do not contact anyone, change a booking, pay or send on this basis."""
TRAVEL="""For an actual boarding pass, retrieve the original document. Never recreate it from a booking.
If delivering the original PDF via q_computer deliver, supply flight with number, origin and destination
IATA codes and departure as local ISO datetime with offset. Q checks the PDF privately and starts a
bounded change-only public flight watch after verified delivery. Do not create another monitor. If
only a booking or multiple legs are available, clarify what is missing. Keep passenger data private."""

_lock=Lock()
_turns=OrderedDict()


def remember(chat,mid,text):
    # Persist no user prose. A missing or stale scope cannot authorize automatic monitoring.
    with _lock:
        _turns[str(chat),str(mid)]=(time.monotonic(),bool(SKIP.search(text)),bool(TRIP.search(text)),bool(MEETING.search(text)))
        while len(_turns)>256:_turns.popitem(last=False)


def scope(chat,mid):
    with _lock:
        record=_turns.get((str(chat),str(mid)))
    if record and time.monotonic()-record[0]<900:return record[1:]
    return False,False,False


def schema(c):
    c.execute("CREATE TABLE IF NOT EXISTS plus_policy(parent TEXT PRIMARY KEY,skip INTEGER,travel INTEGER,calendar INTEGER)")
    c.execute("""CREATE TABLE IF NOT EXISTS task_plus(
      parent TEXT,rev INTEGER,slot INTEGER,chat TEXT,kind TEXT,payload TEXT,created INTEGER,
      state TEXT,child TEXT,PRIMARY KEY(parent,rev,slot))""")


def eligible(row):
    return (row['kind']=='watch' and row['origin']==row['worker']=='q' and not row['cadence']
            and not row['approved'] and not row['audience'] and not row['source'].startswith('plus:')
            and not SKIP.search(row['goal']))


def proposed(w,row,result,now):
    policy=row.get('details',{}).get('plus_policy') or {}
    if not eligible(row) or policy.get('skip'):return
    data=result.get('follow_up')
    if not isinstance(data,dict):return
    kind=data.get('kind')
    if kind in ('ask','prepared'):
        text=data.get('text')
        if (not isinstance(text,str) or not 8<=len(text)<=350 or not text.isprintable()
                or w.SECRET.search(text) or re.search(r'(?i)https?://|MEDIA:|\[SILENT\]|\b(?:otp|passcode|password|barcode|pnr)\b',text)
                or re.search(r"(?i)\b(?:I|we)(?:['’]ve| will|['’]ll| have)? (?:sent|paid|booked|scheduled|reserved|purchased|submitted|cancelled|emailed|track|monitor|remind)\b",text)
                or text.casefold() in result['summary'].casefold()):return
        if kind=='ask' and (not text.endswith('?') or text.count('?')!=1 or '?' in result['summary']):return
        if kind=='prepared' and '?' in text:return
        return dict(kind=kind,text=text)
    if kind=='calendar' and policy.get('calendar') and MEETING.search(row['goal']):
        baseline=row.get('_calendar_baseline')
        if baseline and not row.get('partial_sources'):
            return dict(kind=kind,baseline=baseline)
    if kind!='flight' or not TRIP.search(row['goal']) or not policy.get('travel'):return
    try:
        trip=w.component('flight_follow').normalize({k:v for k,v in data.items() if k!='kind'},now)
        evidence=result['evidence'].upper()
        if not all(re.search(r'(?<![A-Z0-9])'+re.escape(trip[k])+r'(?![A-Z0-9])',evidence)
                   for k in ('origin','destination')):return
        if not re.search(r'(?<![A-Z0-9])'+trip['number'][:2]+r'[ -]?'+trip['number'][2:]+r'(?![A-Z0-9])',evidence):return
        if data['departure'].upper() not in evidence:return
        return dict(kind=kind,flight=trip)
    except (ValueError,KeyError,TypeError,OverflowError):return


def stage(c,row,slot,trip,now,kind="flight"):
    schema(c)
    c.execute("""INSERT OR IGNORE INTO task_plus VALUES(?,?,?,?,?,?,?,'pending',NULL)""",
              (row['id'],row['revision'],slot,row['chat'],kind,json.dumps(trip),now))


def complete(w,c,row,result,summary,now):
    if (not result.get('_checks') or result.get('_gap') or result.get('_prepared')
            or not eligible(row) or row['chat']!=w.owner()):return summary
    extra=result.get('_approved_extra')
    if not isinstance(extra,dict) or extra.get('kind') not in ('flight','calendar','prepared','ask'):return summary
    if extra['kind']=='calendar':
        stage(c,row,row['due'],extra['baseline'],now,'calendar')
    elif extra['kind']=='flight':
        if re.search(r'(?i)boarding[ -]?pass',row['goal']) and not result.get('_file'):
            return summary
        stage(c,row,row['due'],extra['flight'],now,'pass' if result.get('_file') else 'flight')
    elif not result.get('_file') and not result.get('draft') and len(summary)+len(extra['text'])<=2598:
        summary+='\n\n'+extra['text']
    return summary


def source(w,trip):
    return 'plus:flight:'+w.key(trip['number'],trip['origin'],trip['destination'],trip['departure'][:10])


def start(w,parent,now):
    data=json.loads(parent['payload'])
    if parent['kind']=='calendar':return calendar_start(w,parent,now,data)
    flight=w.component('flight_follow').normalize(data,now)
    departure=int(datetime.fromisoformat(flight['departure']).timestamp())
    if parent['kind']=='pass' and not verify_pass(w,parent,flight):
        with w.db() as c:
            if c.execute("UPDATE task_plus SET state='unclear',payload='' WHERE parent=? AND state='pending'",(parent['parent'],)).rowcount:
                w.operations.notice(w,c,'q','Which flight number, route and departure time should I track? I couldn’t confirm them from the PDF.',now)
        return
    key=source(w,flight)
    fmt=lambda t:datetime.fromtimestamp(t,timezone.utc).isoformat()
    title=f"{flight['number']} · {flight['origin']} to {flight['destination']}"
    args=dict(source_id=key,title=title,instructions='Check public flight status for '+title+' on '+flight['departure'][:10]+'.',
              minutes=30,mode='change',stop='Landing, cancellation or tracking deadline',
              at=fmt(max(now+15,departure-12*3600)),expires=fmt(departure+8*3600))
    link(w,parent,now,args,f"I’ll watch {title} for changes. Say “stop tracking {flight['number']}” to stop.")


def link(w,parent,now,args,message):
    child=w.create('q',args,parent['chat'],None)
    with w.db() as c:
        updated=c.execute("""UPDATE task_plus SET state='linked',child=? WHERE parent=? AND rev=?
             AND slot=? AND state='pending'""",(child['id'],parent['parent'],parent['rev'],parent['slot']))
        if updated.rowcount and not child['duplicate'] and child.get('status')=='waiting':
            w.operations.notice(w,c,'q',message.replace('{code}',child['id'][:8]),now,task=child['id'])


def process(w):
    now=int(time.time())
    with w.db() as c:
        schema(c)
        c.execute("DELETE FROM task_plus WHERE created<?",(now-3*86400,))
        c.execute("DELETE FROM plus_policy WHERE parent NOT IN (SELECT id FROM work)")
        pending=c.execute("""SELECT p.* FROM task_plus p JOIN work t ON t.id=p.parent AND t.revision=p.rev
            AND t.status='completed' AND t.origin='q' AND t.worker='q' AND t.chat=p.chat
            JOIN deliveries d ON d.task=p.parent AND d.slot=p.slot AND d.revision=p.rev
            AND d.target=p.chat AND d.channel='telegram' AND d.status='accepted' AND length(trim(d.receipt))>0
            WHERE p.state='pending' AND p.chat=? ORDER BY p.created LIMIT 10""",(w.owner(),)).fetchall()
    for p in pending:
        try:start(w,p,now)
        except (ValueError,TypeError,KeyError,OverflowError):
            with w.db() as c:
                c.execute("UPDATE task_plus SET state='expired',payload='' WHERE parent=? AND rev=? AND slot=? AND state='pending'",
                          (p['parent'],p['rev'],p['slot']))


def flight_data(w,row):
    if not row['source'].startswith('plus:flight:'):return
    with w.db(readonly=True) as c:
        match=c.execute("SELECT payload FROM task_plus WHERE child=? AND chat=? AND state='linked' LIMIT 1",
                        (row['id'],w.owner())).fetchone()
    if not match:raise ValueError('Missing flight link')
    data=json.loads(match[0])
    if source(w,data)!=row['source']:raise ValueError('Flight scope changed')
    return data


def stop(w,chat,text):
    if re.fullmatch(r'(?i)stop tracking event [a-f0-9]{8}[.!]?',text.strip()) and chat==w.owner():
        code=text.strip().rstrip('.!').split()[-1].lower()
        with w.db(readonly=True) as c:
            matches=c.execute("SELECT id,revision FROM work WHERE chat=? AND source LIKE 'plus:calendar:%' AND substr(id,1,8)=? AND status IN ('running','waiting','blocked','paused')",(chat,code)).fetchall()
        if len(matches)!=1:return 'I couldn’t match one active calendar watch.'
        try:w.manage('q',chat,None,dict(action='stop',id=matches[0][0],revision=matches[0][1]))
        except ValueError:return 'The watch changed. Check its status before trying again.'
        return 'I stopped watching that event.'
    match=re.fullmatch(r"(?i)(?:please )?stop tracking (?:flight )?([a-z0-9]{2})[ -]?([0-9]{1,4})[.!]?",text.strip())
    if not match or chat!=w.owner():return
    number=''.join(match.groups()).upper()
    with w.db(readonly=True) as c:
        rows=c.execute("""SELECT DISTINCT t.id,t.revision FROM task_plus p JOIN work t ON t.id=p.child
            WHERE t.chat=? AND t.status IN ('running','waiting','blocked','paused') AND
            json_extract(NULLIF(p.payload,''),'$.number')=? AND t.source LIKE 'plus:flight:%'""",(chat,number)).fetchall()
    if len(rows)>1:return 'Which departure date do you mean?'
    if not rows:return
    try:w.manage('q',chat,None,dict(action='stop',id=rows[0][0],revision=rows[0][1]))
    except ValueError:return 'The watch changed. Check its current status before trying again.'
    return f'I stopped tracking {number}.'


# Only a yes/no match comes back from the isolated PDF reader.
PDF_CHECK=r"""
import json,re
from datetime import datetime
from pypdf import PdfReader
f=json.load(open('flight.json'))
d=datetime.fromisoformat(f['departure'])
pages=PdfReader('pass.pdf').pages
if len(pages)!=1:raise SystemExit(1)
text=' '.join((pages[0].extract_text() or '').upper().split())
def token(s):
    return re.search(r'(?<![A-Z0-9])'+s+r'(?![A-Z0-9])',text)
ok=(token('BOARDING PASS') and token(f['number'][:2]+r'[ -]?'+f['number'][2:])
    and token(f['origin']) and token(f['destination']) and token(d.strftime('%H:?%M'))
    and any(token(d.strftime(fmt).upper()) for fmt in ('%Y-%m-%d','%d %b %Y','%d %b','%d%b','%d%b%Y','%d/%m/%Y')))
print('match' if ok else 'mismatch')
"""


def verify_pass(w,parent,flight):
    import base64
    import hashlib
    with w.db(readonly=True) as c:
        doc=w.outcomes.file_record(w,c,parent['parent'],parent['rev'],parent['slot'])
    if not doc or doc.get('format')!='pdf':return False
    from pathlib import Path
    raw=Path(doc['attachment'][6:]).read_bytes()
    if len(raw)>10*1024*1024 or hashlib.sha256(raw).hexdigest()!=doc['digest']:return False
    payload={'pass.pdf':base64.b64encode(raw).decode(),
             'flight.json':base64.b64encode(json.dumps(flight).encode()).decode()}
    result=w.component('computer').execute(dict(code=PDF_CHECK,language='python',files=payload,timeout=10,return_files=False))
    return result['exit']==0 and result['output'].strip()=='match' and not result['truncated']


def calendar_baseline(w,row,records,now):
    links=row.get('details',{}).get('links') or []
    if len(links)!=1 or links[0].get('kind')!='calendar' or len(records)!=1:return
    event=records[0]
    if event.get('id')!=links[0]['id'] or event.get('status')!='confirmed':return
    try:
        start=w.timestamp(event['start']['dateTime'])
    except (KeyError,ValueError,TypeError,OverflowError):return
    if 600<start-now<=86400:
        row['_calendar_baseline']=dict(start=start,scope=w.key(links[0]['account'],links[0]['id']))


def calendar_start(w,parent,now,data):
    start=data['start']
    if start<=now+300:raise ValueError('Too late for monitoring')
    fmt=lambda t:datetime.fromtimestamp(t,timezone.utc).isoformat()
    args=dict(source_id='plus:calendar:'+data['scope'],title='Calendar changes',
              instructions='Check this confirmed calendar event for changed timing or cancellation.',
              minutes=30,mode='change',stop='First change or original start',at=fmt(now+60),expires=fmt(start))
    when=datetime.fromtimestamp(start,w.continuity.ZONE).strftime('%d %b at %H:%M %Z')
    link(w,parent,now,args,'I’ll check for changes to the event on '+when+'. Say “stop tracking event {code}” to stop.')


def calendar_check(w,row):
    with w.db(readonly=True) as c:
        entry=c.execute('''SELECT p.payload,a.links FROM task_plus p JOIN work t ON t.id=p.parent
            AND t.revision=p.rev AND t.status='completed' JOIN plans a ON a.task=t.id
            WHERE p.child=? AND p.chat=? AND t.chat=p.chat AND p.kind='calendar' AND p.state='linked' ''',
            (row['id'],w.owner())).fetchone()
    if not entry:raise ValueError('Missing event source')
    data=json.loads(entry[0])
    ref,=json.loads(entry[1])
    if (ref['kind']!='calendar' or w.key(ref['account'],ref['id'])!=data['scope']
            or row['source']!='plus:calendar:'+data['scope']):raise ValueError('Event changed')
    event=w.connected.google_calendar(ref['account'],ref['id'])
    if event.get('id')!=ref['id'] or event.get('status') not in ('confirmed','cancelled'):
        raise ValueError('Calendar lookup unconfirmed')
    old=datetime.fromtimestamp(data['start'],w.continuity.ZONE).strftime('%d %b at %H:%M %Z')
    if event['status']=='cancelled':
        summary='The event on '+old+' was cancelled.'
    else:
        start=w.timestamp(event['start']['dateTime'])
        if start==data['start']:
            return dict(state='watch',summary='Event time unchanged.',signal='unchanged',
                        evidence='Verified event ID and start.',plan=dict(step='wait',notify=False))
        new=datetime.fromtimestamp(start,w.continuity.ZONE).strftime('%d %b at %H:%M %Z')
        summary='The event moved from '+old+' to '+new+'.'
    return dict(state='done',summary=summary,signal=w.key(summary),evidence='Verified calendar event ID and status.',
                plan=dict(step='finish',notify=True))
