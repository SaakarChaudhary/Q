"""Bounded owner-turn state for conflicts between fast and queued Telegram paths."""
from collections import OrderedDict
import re
from threading import Lock
import time

_lock=Lock()
_turns=OrderedDict()
_cards=OrderedDict()
_CHANGE=re.compile(r"(?i)\b(?:remind me|keep an eye on|set (?:up )?(?:a |the )?(?:watch|reminder)|(?:change|move|cancel|stop|reschedule|delete|shift|remove)\b.{0,65}\b(?:reminders?|watch|monitor|tracking))\b")
_READ=re.compile(r"(?i)\b(?:tracking|monitoring|watching|reminded|reminders?|priorit\w*|first|tasks|scheduled|coming up|agenda|plate|due|waiting on me|open decisions|running)\b")
_REFUSAL=re.compile(r"(?i)\s*(?:no(?:pe)?|deny|don['’]?t|do not|please don['’]?t|don['’]?t run (?:it|that))[,!.?\s]+(?:but |and )?(?:why(?: (?:though|tho|is that|do you need (?:that|it|to)|did you ask))?|what for|what(?:'s| is) (?:that|it) for|explain(?: why)?|what were you trying to do)[?!. ]*")
_CALL_DURATION=re.compile(r"(?i)\b(\d{1,3}(?:\.\d+)?)\s*[- ]?(?:min(?:ute)?s?)\b")
_CALL=re.compile(r"(?i)\b(?:call(?:s|ing)?|voice agent|call length|talk time)\b")
_CORRECT=re.compile(r"(?i)\b(?:actually|wait|correction|i meant|instead|scratch that|more like|make that)\b")
_COST=re.compile(r"(?i)\b(?:quote|charge|pricing|margin|price|plan|pilot|worth|per min\w*|cost\w*)\b")

def remember(chat,mid,text,reply=None):
    if not str(mid).isdigit():return
    key=(str(chat),int(mid))
    durations=set(_CALL_DURATION.findall(text))
    value=next(iter(durations)) if len(durations)==1 and _CALL.search(text) else None
    now=time.monotonic()
    with _lock:
        if key in _turns:return
        topic=None
        if not reply and (value or _COST.search(text)):
            prior=[(m,r) for (c,m),r in _turns.items() if c==key[0] and m<key[1] and now-r['stamp']<240 and r['value']]
            if prior:
                last,r=max(prior)
                if key[1]-last<=16 and (not value or _CORRECT.search(text)):topic=r['topic']
        _turns[key]=dict(stamp=now,pending=bool(_CHANGE.search(text) or
            reply and re.search(r'(?i)\b(?:cancel|stop|move|change|remove)\b',text)),
            read=bool(_READ.search(text)),topic=topic or key[1],value=value)
        while len(_turns)>192:_turns.popitem(last=False)

def settle(chat,mid):
    if not str(mid).isdigit():return
    with _lock:
        row=_turns.get((str(chat),int(mid)))
        if row:row['pending']=False

def pending(chat,mid):
    if not str(mid).isdigit():return False
    with _lock:
        key=str(chat),int(mid)
        this=_turns.get(key)
        if not this or not this['read'] or this['pending']:return False
        return any(c==key[0] and m<key[1] and r['pending'] and time.monotonic()-r['stamp']<300
                   for (c,m),r in _turns.items())

def revised(chat,mid,answer):
    if not str(mid).isdigit() or not isinstance(answer,str):return answer
    key=str(chat),int(mid)
    with _lock:
        row=_turns.get(key)
        if not row or time.monotonic()-row['stamp']>300:return answer
        changed=[(m,r['value']) for (c,m),r in _turns.items()
                 if c==key[0] and m>key[1] and r['topic']==row['topic'] and r['value']]
    if not changed or not _COST.search(answer):return answer
    latest=max(changed)[1]
    if row['value']==latest:return answer
    # An aggregate often omits the original per-call duration entirely.
    aggregate=row['value'] and re.search(r"(?i)\bminutes?\s*(?:/|per |a )\s*(?:mo(?:nth)?|day|year)\b",answer)
    values=set(_CALL_DURATION.findall(answer))
    if not aggregate and (not _CALL.search(answer) or not values or latest in values):return answer
    if re.search(r'(?i)\b(?:sent|submitted|approved|saved|draft|queued|scheduled|confirmed|receipt|paid|booked|preview)\b|MEDIA:|https?://|\x60',answer):return answer
    return 'That estimate was based on the earlier call length. I’ll use the updated duration.'

def card(prompt,result,owner,description):
    mid=getattr(result,'message_id',None)
    rid=getattr(prompt,'request_id',None)
    session=getattr(prompt,'session_key',None)
    if not (getattr(result,'success',False) and mid and rid and session):return
    with _lock:
        _cards[str(owner),str(mid)]=(time.monotonic(),session,rid,description)
        while len(_cards)>32:_cards.popitem(last=False)

def refuse(chat,reply,text):
    """Only deny. An unrelated, stale or ambiguous request must not be resolved."""
    if not _REFUSAL.fullmatch(text):return
    try:
        from tools.approval import list_gateway_approvals,resolve_gateway_approval_card
    except ImportError:return
    with _lock:
        candidates=[(key,entry) for key,entry in _cards.items() if key[0]==str(chat)
                    and (not reply or key[1]==str(reply)) and time.monotonic()-entry[0]<900]
    active=[(key,entry) for key,entry in candidates
            if any(p.get('request_id')==entry[2] for p in list_gateway_approvals(entry[1]))]
    if len(active)!=1:return
    key,(_,session,rid,why)=active[0]
    if resolve_gateway_approval_card(session,'deny',rid,actor_id=str(chat),admitted=True):
        with _lock:_cards.pop(key,None)
        return "I declined that request. "+why
