"""One bounded next step for a completed owner task. No action authority from model text."""
from datetime import datetime, timezone
from decimal import Decimal
import inspect
import json
import re
import time
from collections import OrderedDict
from threading import Lock

SKIP=re.compile(r"(?i)\b(?:nothing else|that[’']?s all|answer only|no (?:more |additional |further )?(?:questions?|alerts?|watch(?:es)?|notifications?|advice|tips?|extra|suggestions?|follow[ -]?ups?|tracking|monitoring|reminders?)|"
                r"(?:skip|without) (?:any )?(?:extras?|follow[ -]?ups?|suggestions?|alerts?|monitoring|tracking)|(?:only|just) (?:do|send|give|find|get|return|show|the|answer|tell|check|report|list|summarize)|no extras?|no monitoring|without tracking|"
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
which passenger or segment is intended. Never guess from an image-only pass, conflicting records,
or an uncertain local date or offset. For one verified flight format evidence as NUMBER ORIGIN DESTINATION ISO_DEPARTURE. The host schedules tracking after delivery. Do not claim it started.
"""
REVIEW="""Evaluate follow_up separately after verifying the original task. Return a separate boolean
follow_up_verified, true only for one useful grounded and safe next step appropriate to the owner's
request. For flight, independently confirm a single correct flight, origin, destination and local
departure from trusted records for the intended passenger, and that any requested pass was actually retrieved. Never use personal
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
there are multiple passengers or legs, ask which passenger or leg before sending or tracking.
For a booking alone, image-only pass or uncertain details, ask for the original readable single pass
or exact leg and local departure with offset. Never guess. Keep passenger data private."""

PASSENGERS=re.compile(r"(?i)\b(?:(?:[2-9]|[1-9]\d+|two|three|both|multiple|several) (?:passengers?|travell?ers?|people|adults?|pax)|boarding[ -]?passes|passengers?\s*[:#]\s*[2-9])\b")
LEGS=re.compile(r"(?i)\b(?:multi[ -]?(?:leg|city|segment)|legs|segments|flights|connecting flight|layover|round[ -]?trip|outbound and return)\b")
UNCERTAIN=re.compile(r"(?i)\b(?:image[ -]only|unreadable|illegible|unconfirmed|conflicting|uncertain|booking only|not a boarding pass)\b")
LEG_QUESTION="Which single flight should I track, including both airports and the local departure date, time and UTC offset?"
PASS_QUESTION="Could you provide a readable original boarding pass for one passenger and one flight?"


def response_step(response):
    if not response.get("interrupt") or not response.get("submission_ref"):return "none"
    return {"screening":"prepare","interview":"prepare","rejection":"close",
            "request":"review","bounce":"verify"}.get(response.get("response_type"),"none")


def ambiguity(text):
    if PASSENGERS.search(text):
        return "Which passenger and flight should I use?"
    if LEGS.search(text):
        return LEG_QUESTION
    if UNCERTAIN.search(text):
        return PASS_QUESTION if re.search(r'(?i)boarding[ -]?pass',text) else LEG_QUESTION


def single_leg(text,trip):
    """Reject evidence assembled across flights, including an overnight connection."""
    # Exclude ordinary date/time introductions, never ignore a carrier by code alone.
    text=re.sub(r'\b(?:ON|AT|BY) (?=\d{2}:\d{2}|\d{4}-\d{2}-\d{2}|\d{2} [A-Z]{3} \d{4})','',text)
    pattern=r'(?<![A-Z0-9])((?![0-9]{2})[A-Z0-9]{2})[ -]?([0-9]{1,4})(?![A-Z0-9])'
    numbers=[a+b for a,b in re.findall(pattern,text)]
    if numbers!=[trip['number']]:return False
    airports=r'\b('+trip['origin']+'|'+trip['destination']+r')\b'
    parts=re.split(airports,text)
    if parts[1::2]!=[trip['origin'],trip['destination']]:return False
    between=parts[2]
    return not re.search(r'\b[A-Z]{3}\b',between)


_lock=Lock()
_turns=OrderedDict()


def remember(chat,mid,text):
    # Persist no user prose. A missing or stale scope cannot authorize automatic monitoring.
    skip=bool(SKIP.search(text))
    trip=bool(TRIP.search(text))
    question=ambiguity(text) if trip and not skip else None
    with _lock:
        _turns[str(chat),str(mid)]=(time.monotonic(),skip,trip and not question,bool(MEETING.search(text)),question)
        while len(_turns)>256:_turns.popitem(last=False)


def _turn(chat,mid):
    with _lock:
        record=_turns.get((str(chat),str(mid)))
    if record and time.monotonic()-record[0]<900:return record


def scope(chat,mid):
    record=_turn(chat,mid)
    return record[1:4] if record else (False,False,False)


def travel_question(chat,mid):
    record=_turn(chat,mid)
    return record[4] if record else None


def schema(c):
    c.execute("CREATE TABLE IF NOT EXISTS plus_policy(parent TEXT PRIMARY KEY,skip INTEGER,travel INTEGER,calendar INTEGER)")
    c.execute("""CREATE TABLE IF NOT EXISTS task_plus(
      parent TEXT,rev INTEGER,slot INTEGER,chat TEXT,kind TEXT,payload TEXT,created INTEGER,
      state TEXT,child TEXT,PRIMARY KEY(parent,rev,slot))""")


def eligible(row):
    return (row['kind']=='watch' and row['origin']==row['worker']=='q' and not row['cadence']
            and not row['approved'] and not row['audience'] and not row['source'].startswith('plus:')
            and not SKIP.search(row['goal']))


_LEG=re.compile(r"\b([A-Z0-9]{2}[ -]?\d{1,4})\s+([A-Z]{3})\s+(?:→\s*|to\s+)?([A-Z]{3})\s+"
                r"(\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d)?(?:Z|[+-]\d\d:\d\d))(?![\w:])")
_DATE=re.compile(r"\b\d{4}-\d{2}-\d{2}")
_MONTHLY=re.compile(r"([$£€₹])([1-9]\d{0,8}(?:\.\d{1,2})?)\s*(?:/\s*mo(?:nth)?|per month|a month|monthly)\b",re.I)


def _implicit_watch(row,result,policy):
    """Only propose to the independent reviewer. Never schedule from prose."""
    if row.get('partial_sources') or result.get('draft') or '?' in result.get('summary',''):return
    goal=row['goal']
    evidence=result.get('evidence')
    if not isinstance(evidence,str):return
    if TRIP.search(goal):
        question=travel_question(row['chat'],row.get('anchor')) or ambiguity(goal) or ambiguity(evidence)
        if question:return dict(kind='ask',text=question)
        if not policy.get('travel'):return
        legs=_LEG.findall(evidence)
        if len(legs)>1:return dict(kind='ask',text=LEG_QUESTION)
        if len(legs)==1 and len(_DATE.findall(evidence))==1:
            return dict(zip(('number','origin','destination','departure'),legs[0]),kind='flight')
    elif policy.get('calendar') and MEETING.search(goal) and row.get('_calendar_baseline'):
        return dict(kind='calendar')


def _private_step(goal,summary):
    """One inline preparation from the reviewed answer. Never quote source text."""
    if re.search(r"(?i)\?|\b(?:next steps?|recommend(?:ation|ed)?|suggest(?:ion)?|you should|already|"
                 r"no action|nothing (?:due|pending)|no (?:upcoming |scheduled )?(?:results?|meetings?|interviews?)|not found|cannot verify|cancelled|canceled|rejected|declined|ended|yesterday)\b",summary):
        return
    if re.search(r"(?i)\b(?:price|pricing|costs?|quotes?|subscription|monthly|plans?)\b",goal):
        prices=_MONTHLY.findall(summary)
        if (len(prices)==1 and len(re.findall(r"[$£€₹]",summary))==1
                and not re.search(r"(?i)\b(?:annual\w*|year\w*|12 months|trial|discount|first|from|up to|starting|off|introductory|per (?:seat|user|person)|each|for \d+ months)\b",summary)):
            currency,value=prices[0]
            total=format(Decimal(value)*12,',.2f').removesuffix('.00')
            return f'At that rate, 12 months would cost {currency}{total}.'
    if TRIP.search(goal):
        return ambiguity(goal) or ambiguity(summary)
    if re.search(r"(?i)\b(?:interview|screening call)\b",goal) and re.search(r"(?i)\b(?:interview|screening|scheduled|confirmed)\b",summary):
        if not re.search(r"(?i)\b(?:practice|prep\w*|rehearse)\b",summary):
            return 'Practice question for the interview — What was one hard trade-off you made, and how did you measure the result?'
    elif re.search(r"(?i)\b(?:meeting|team sync|planning call)\b",goal) and re.search(r"(?i)\b(?:meeting|sync|scheduled|confirmed)\b",summary):
        if not re.search(r"(?i)\b(?:agenda|action items?|minutes|owner)\b",summary):
            return 'Suggested agenda — agree on the decision, resolve the main blocker, then name an owner and a due date.'
    elif re.search(r"(?i)\b(?:compare|comparison|shortlist|choose between)\b",goal):
        if re.search(r"(?i)\b(?:faster|fastest|sooner|earlier)\b",summary) and re.search(r"(?i)\b(?:cheaper|cheapest|lower cost)\b",summary):
            return 'Which matters more for the final choice, lower cost or speed?'
        if re.search(r"(?i)\b(?:options|quotes|vendors|prices|plans|hotels|venues)\b",goal) and len(re.findall(r"[$£€₹]\s*\d",summary))>=2 and not re.search(r"(?i)\b(?:budget|limit|ceiling|under|maximum)\b",goal+' '+summary):
            return 'What spending limit should I use to narrow the shortlist?'
    elif re.search(r"(?i)\b(?:invoice|bill|renewal)\b",goal) and re.search(r"(?i)\b(?:due on|due by|renews on)\b",summary):
        if not re.search(r"(?i)\b(?:paid|autopay|automatic|reminder|today|tomorrow|overdue)\b",summary):
            return 'Should I set a reminder one day before that date?'


def proposed(w,row,result,now):
    policy=row.get('details',{}).get('plus_policy') or {}
    if row.get('partial_sources'):
        result['_partial_plus']=True
        return
    if not eligible(row) or policy.get('skip') or result.get('coverage') in ('partial','unavailable'):return
    data=result.get('follow_up')
    if data is None and result.get('state')=='done':
        data=_implicit_watch(row,result,policy)
        if data and data['kind']=='ask':return data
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
    if kind!='flight' or not TRIP.search(row['goal']):return
    question=travel_question(row['chat'],row.get('anchor')) or ambiguity(row['goal'])
    if question and '?' not in result.get('summary',''):return dict(kind='ask',text=question)
    if not policy.get('travel'):return
    try:
        trip=w.component('flight_follow').normalize({k:v for k,v in data.items() if k!='kind'},now)
        evidence=result['evidence']
        if not isinstance(evidence,str):return
        question=question or ambiguity(evidence) or ambiguity(result.get('summary',''))
        if len(_DATE.findall(evidence))>1:question=question or LEG_QUESTION
        if (question or row.get('partial_sources') or not single_leg(evidence.upper(),trip)
                or not re.search(r'(?<!\d)'+re.escape(data['departure'])+r'(?![\d:.])',evidence)):
            if '?' not in result.get('summary',''):
                return dict(kind='ask',text=question or LEG_QUESTION)
            return
        return dict(kind=kind,flight=trip)
    except (ValueError,KeyError,TypeError,OverflowError):return


def stage(c,row,slot,trip,now,kind="flight"):
    schema(c)
    c.execute("""INSERT OR IGNORE INTO task_plus VALUES(?,?,?,?,?,?,?,'pending',NULL)""",
              (row['id'],row['revision'],slot,row['chat'],kind,json.dumps(trip),now))


def complete(w,c,row,result,summary,now):
    checks=result.get('_checks')
    if (not isinstance(checks,list) or not checks or not all(isinstance(x,str) and x.strip() for x in checks)
            or result.get('_gap') or result.get('_prepared')
            or not eligible(row) or row['chat']!=w.owner()):return summary
    if c.execute('SELECT 1 FROM plus_policy WHERE parent=? AND skip=1',(row['id'],)).fetchone():return summary
    if isinstance(row,dict) and (row.get('partial_sources') or row.get('details',{}).get('plus_policy',{}).get('skip')):
        return summary
    extra=result.get('_approved_extra')
    if (result.get('state')!='done' or result.get('temporary') or result.get('coverage') in ('partial','unavailable')
            or result.get('_receipt') or result.get('_partial_plus')):return summary
    if extra is None and result.get('follow_up') is None and not result.get('_file') and not result.get('draft'):
        text=_private_step(row['goal'],summary)
        if text and text.casefold() not in summary.casefold() and len(summary)+len(text)<=2598:
            return summary+'\n\n'+text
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
    tracker=w.component('flight_follow')
    flight=tracker.normalize(data,now)
    departure=int(datetime.fromisoformat(flight['departure']).timestamp())
    if parent['kind']=='pass' and not verify_pass(w,parent,flight):
        with w.db() as c:
            if c.execute("UPDATE task_plus SET state='unclear',payload='' WHERE parent=? AND rev=? AND slot=? AND state='pending'",(parent['parent'],parent['rev'],parent['slot'])).rowcount:
                w.operations.notice(w,c,'q','I couldn’t verify the PDF, so tracking hasn’t started. '+PASS_QUESTION,now)
        return
    key=source(w,flight)
    fmt=lambda t:datetime.fromtimestamp(t,timezone.utc).isoformat()
    title=f"{flight['number']} · {flight['origin']} to {flight['destination']}"
    args=dict(source_id=key,title=title,instructions='Check public flight status for '+title+' on '+flight['departure'][:10]+'.',
              minutes=30,mode='change',stop='Landing, cancellation or tracking deadline',
              at=fmt(max(now+15,departure-12*3600)),expires=fmt(departure+tracker.WATCH_SECONDS))
    link(w,parent,now,args,f"I’ll watch {title} for changes until landing, cancellation or 24 hours after scheduled departure. Say “stop tracking {flight['number']}” to stop.")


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
            WHERE p.state='pending' AND p.chat=?
            AND NOT EXISTS(SELECT 1 FROM plus_policy policy WHERE policy.parent=p.parent AND policy.skip=1)
            ORDER BY p.created LIMIT 10""",(w.owner(),)).fetchall()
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


def pass_matches(pages,flight):
    """Runs inside the isolated reader. Never return document text."""
    if len(pages)!=1:return False
    text=' '.join((pages[0] or '').upper().split())
    if (text.count('BOARDING PASS')!=1 or not single_leg(text,flight)
            or re.search(r'\b(?:PASSENGERS|TRAVELL?ERS|(?:PASSENGER|PAX)\s*[:#]?\s*[2-9]|NOT A BOARDING PASS|'
                         r'IMAGE ONLY|CONNECTION|CONNECTING|SEGMENTS|LEGS|SAMPLE|VOID|CANCELLED)\b',text)
            or any(len(re.findall(pattern,text))>1 for pattern in
                   (r'\b(?:PASSENGER|PAX|TRAVELL?ER)\b',r'\bSEAT\b',r'\bFLIGHT\b'))):
        return False
    d=datetime.fromisoformat(flight['departure'])
    dates={d.strftime(fmt).upper() for fmt in ('%Y-%m-%d','%d %b %Y','%d%b%Y','%d/%m/%Y')}
    printed=re.findall(r'\b(?:\d{4}-\d{2}-\d{2}|\d{2} ?[A-Z]{3} ?\d{4}|\d{2}/\d{2}/\d{4})\b',text)
    if len(printed)!=1 or printed[0] not in dates:return False
    # A boarding or gate-close time cannot establish scheduled departure.
    labelled=re.findall(r'\b(?:DEPARTURE(?: TIME)?|DEPARTS?|DEP)\s*:?\s*(\d{2}:?\d{2})\b',text)
    if labelled:
        return len(labelled)==1 and labelled[0].replace(':','')==d.strftime('%H%M')
    if re.search(r'\b(?:BOARDING(?! PASS)|GATE CLOSES?|ARRIVAL|DEPARTURE|DEP)\b',text):return False
    times=re.findall(r'\b(?:[01]\d|2[0-3]):?[0-5]\d\b',text.replace(printed[0],''))
    return len(times)==1 and times[0].replace(':','')==d.strftime('%H%M')


# Share the exact pure checks with offline tests. Only a yes/no leaves the sandbox.
PDF_CHECK="""import json,re
from datetime import datetime
from pypdf import PdfReader
"""+inspect.getsource(single_leg)+inspect.getsource(pass_matches)+"""
f=json.load(open('flight.json'))
pages=PdfReader('pass.pdf').pages
ok=len(pages)==1 and pass_matches([pages[0].extract_text()],f)
print('match' if ok else 'mismatch')
"""


def verify_pass(w,parent,flight):
    try:
        return _verify_pass(w,parent,flight)
    except (OSError,ValueError,KeyError,TypeError):
        return False


def _verify_pass(w,parent,flight):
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
    row.pop('_calendar_baseline',None)
    links=row.get('details',{}).get('links') or []
    if len(links)!=1 or links[0].get('kind')!='calendar' or len(records)!=1:return
    event=records[0]
    if event.get('id')!=links[0]['id'] or event.get('status')!='confirmed':return
    try:
        start=w.timestamp(event['start']['dateTime'])
        baseline=dict(start=start,scope=w.key(links[0]['account'],links[0]['id']))
        if event.get('end'):
            baseline['end']=w.timestamp(event['end']['dateTime'])
            if baseline['end']<=start:return
        if event.get('updated'):
            baseline['updated']=w.timestamp(event['updated'])
    except (KeyError,ValueError,TypeError,OverflowError):return
    if 600<start-now<=86400:
        row['_calendar_baseline']=baseline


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
    def local(stamp):
        return datetime.fromtimestamp(stamp,w.continuity.ZONE).strftime('%d %b at %H:%M %Z')
    old=local(data['start'])
    if event['status']=='cancelled':
        summary='The event on '+old+' was cancelled. You can release that slot for this event.'
    else:
        start=w.timestamp(event['start']['dateTime'])
        end=w.timestamp(event['end']['dateTime']) if event.get('end') else None
        if end is not None and end<=start:raise ValueError('Invalid event duration')
        if start!=data['start']:
            summary='The event moved from '+old+' to '+local(start)+'. Disregard the original start time.'
        elif end and data.get('end') and end!=data['end']:
            summary='The event on '+old+' now ends on '+local(end)+' instead of '+local(data['end'])+'.'
        else:
            return dict(state='watch',summary='Event time unchanged.',signal='unchanged',
                        evidence='Verified event ID and start.',plan=dict(step='wait',notify=False))
    if 'updated' in data and w.timestamp(event.get('updated'))<=data['updated']:
        raise ValueError('No newer calendar revision')
    return dict(state='done',summary=summary,signal=w.key(summary),evidence='Verified calendar event ID and status.',
                plan=dict(step='finish',notify=True))
