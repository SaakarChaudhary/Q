"""Owner DM access to record lists. The Mini App server is the only state writer."""
import datetime
import fcntl
import hashlib
import json
import math
import os
import re
import tempfile
import time
import uuid
from collections import OrderedDict

_turns = OrderedDict()
PRIVATE = re.compile(r'password|secret|token|credential|api.?key|cookie|passkey|private.?key|renewalSeries|receiptSeries|renewalNotices|subscriptionReceipts', re.I)
FIELDS = {'name','amount','currency','cycle','date'}


def require(ok, reason='Unsupported or unsafe Space data. No change made.'):
    if not ok:
        raise ValueError(reason)


def remember(chat, anchor, text):
    _turns[chat, str(anchor)] = (time.monotonic(), text[:4000], {})
    while len(_turns) > 128:
        _turns.popitem(last=False)


def pairs(items):
    data = dict(items)
    require(len(data) == len(items) and not data.keys() & {'__proto__','constructor','prototype'})
    return data


def encode(obj):
    return json.dumps(obj, allow_nan=False, ensure_ascii=False, separators=(',',':')).encode()


def load(path):
    require(not path.is_symlink() and path.stat().st_size <= 70000)
    return json.loads(path.read_bytes(), object_pairs_hook=pairs)


def snapshot(path):
    require(not path.is_symlink())
    if not path.exists():
        return None, {}
    doc = load(path)
    require(re.fullmatch('[a-f0-9]{32}', doc['revision']) and isinstance(doc['value'], dict))
    return doc['revision'], doc['value']


def commit(path, version, revision, value):
    require(len(encode(value)) <= 65536)
    nonce = uuid.uuid4().hex
    pending = path.parent / '.entry.pending'
    result = path.parent / '.entry.result'
    with (path.parent / '.entry.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        require(not os.path.lexists(pending), 'A save is pending. Read entries again later.')
        request = dict(id=path.stem, version=version, revision=revision, until=int(time.time())+8,
                       value=value, nonce=nonce)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(encode(request))
        os.replace(tmp.name, pending)
        for delay in (.01,.02,.04,.08)+(.15,)*59:
            time.sleep(delay)
            if pending.exists() or not result.exists():
                continue
            reply = load(result)['value']
            if reply.get('nonce') != nonce:
                continue
            require(reply['status']=='saved', 'Save rejected. Read entries again before deciding.')
            current, data = snapshot(path)
            if current == reply['revision'] and current != revision and data == value:
                return current
            break
    raise ValueError('Save unconfirmed. Read entries before any further action.')


def collections(data, prefix=''):
    for key, value in data.items():
        if PRIVATE.search(key) or '/' in key or not key or key.startswith('_'):
            continue
        name = prefix + key
        if isinstance(value, dict):
            yield from collections(value, name+'/')
        elif isinstance(value, list):
            yield name, value


def public(row, billing):
    if type(row) is not dict:
        return {'value':row} if type(row) in (int,float,str,bool) else None
    return {k:v for k,v in row.items() if not PRIVATE.search(k) and (not billing or k in FIELDS)
            and type(v) in (int,float,str,bool,type(None))}


def label(row):
    return next((str(row[k]).strip().casefold() for k in ('name','title','label','text','value')
                 if row.get(k)), '')


def named(text, name):
    return bool(name and re.search(r'(?<!\w)'+re.escape(name)+r'(?!\w)', text))


def authorize(text, action, app, name, rows):
    verbs = {'entry_add':'add|track|save|put|include|record|log|create',
             'entry_update':'update|edit|change|correct|set|adjust|make|fix',
             'entry_delete':'delete|remove|drop|take off|take out'}
    text = text.casefold().strip().replace('’',"'")
    require(re.match(r"^(?:(?:hey|q|please|pls|can|could|would|you|just|now|also|ok|okay)[ ,]+)*(?:"
                     +verbs[action]+r")\b", text)
            and not re.search(r"\b(?:not|don[’']?t|never|except|unless|if|without|instead)\b", text)
            and named(text, app['title'].strip().casefold()) and named(text, name)
            and sum(label(r or {})==name for r in rows) == (0 if action=='entry_add' else 1),
            'Ask the owner to specify the action, unique item name and Space together.')


def dispatch(w, chat, anchor, app, a):
    key, action = a['id'], a['action']
    root = w.home('q')
    folder = root/'space-state'
    require(app.get('id',key)==key and app['expires']>time.time() and app['html'].strip()
            and not app.get('native') and not app.get('version','').startswith('native-')
            and app['title'].strip().casefold()!='vault' and not folder.is_symlink()
            and not (root/'spaces').is_symlink()
            and all(not os.path.lexists(d/('.connect-'+key)) for d in (folder,root/'spaces')))
    path = folder/(key+'.json')
    revision, data = snapshot(path)
    version = hashlib.sha256(app['html'].encode()).hexdigest()
    lists = dict(collections(data))
    if not data and app['title'].strip().casefold()=='subscriptions' and 'subscriptions' in app['html']:
        lists['subscriptions'] = data['subscriptions'] = []
    collection = a.get('collection') or (next(iter(lists)) if len(lists)==1 else None)
    if collection not in lists:
        require(action=='entries')
        return dict(collections=list(lists), message='Select a saved list. Empty unknown schemas cannot be edited.')
    rows = lists[collection]
    billing = collection=='subscriptions'
    visible = [public(row,billing) for row in rows]
    start, text, reads = _turns.get((chat,str(anchor)), (0,'',{}))
    stamp = (key,version,revision,collection)
    if action=='entries':
        items = []
        offset = a.get('offset',0)
        require(type(offset) is int and offset>=0)
        query=a.get('query','').casefold()
        for i,row in enumerate(visible):
            if not row or (query and query not in encode(row).decode().casefold()):
                continue
            if offset:
                offset -= 1
                continue
            token = uuid.uuid4().hex
            reads[token] = (stamp,i)
            items.append(dict(entry=token,fields=row))
            if len(items)==30:
                break
        reads[stamp] = True
        if 'focus' not in reads and billing:
            matches=targets(text,visible)
            if len(matches)==1:
                for item in items:
                    if label(item['fields'])==matches[0]:
                        reads['focus']=(stamp,reads[item['entry']][1],matches[0])
        return dict(collection=collection, revision=revision or 'new', entries=items, total=len(rows),
                    fields=sorted(FIELDS) if billing else None, untrusted_data=True)
    require(time.monotonic()-start<600 and reads.get(stamp) and a.get('revision')==(revision or 'new'),
            'Read entries in this turn first. The Space may have changed.')
    adding = action=='entry_add'
    if not adding:
        bound,i = reads.get(a.get('entry'),(None,None))
        require(bound==stamp)
    patch = {} if action=='entry_delete' else json.loads(a['fields'],object_pairs_hook=pairs)
    require(type(patch) is dict and (patch or action=='entry_delete') and
            all(not PRIVATE.search(k) and k.lower() not in ('id','uuid','createdat','updatedat') and
                type(v) in (str,bool,int,float) and (type(v) is str or math.isfinite(v)) for k,v in patch.items()))
    prior = {} if adding else visible[i]
    new = {**prior,**patch}
    name = label(new if adding else prior)
    correction = reads.pop('correction',None)
    if correction:
        require(action=='entry_update' and correction==(stamp,i,name,patch)
                and sum(label(r or {})==name for r in visible)==1)
    else:
        if adding and billing and reads.get('source') and re.fullmatch(
                r'(?i)(?:add|save|track|put) (?:this|it|that) (?:to|in|into) (?:my |the )?subscriptions(?: space)?[.!? ]*', text.strip()):
            source=reads['source']
            require(app['title'].strip().casefold()=='subscriptions' and not any(label(r or {})==name for r in visible))
            require(matches_notice(source,new),'Confirm the exact plan, amount, currency, frequency and date.')
        else:
            authorize(text, action, app, name, visible)
        if not adding:
            require(targets(text,visible)==[name], 'Select one unambiguous record by its full name.')
            require(not re.search(r"(?i)\b(?:all|every|everything|keep|excluding|except|other than)\b",text))
            if action=='entry_delete':
                require(re.fullmatch(r"(?i)(?:(?:hey|q|please|pls|can|could|would|you|just|now|also|ok|okay)[ ,]+)*(?:delete|remove|drop|take off|take out) (?:my |the )?"
                      +re.escape(name)+r" (?:from|in|off) (?:my |the )?"+re.escape(app['title'].strip())+r"(?: space| list| tracker)?[.!? ]*",text.strip()),
                      'Name the item to remove and the Space it belongs to.')
        if billing and action=='entry_update':
            for field,v in patch.items():
                if v==prior.get(field):continue
                if field=='amount':
                    require(re.search(r'(?<![\d.])'+re.escape(str(v))+r'(?!\d|\.\d)',text))
                elif field=='cycle':
                    require(re.search(r'(?i)\b(?:annual|annually|yearly|year)\b' if v=='annual' else r'(?i)\b(?:month|monthly)\b',text))
                elif field in ('name','currency'):
                    require(str(v).casefold() in text.casefold())
                else:
                    require(re.search(r'(?i)\b(?:renewal|renews|date|due)\b',text))
    require(adding or label(new)==name or not any(label(r or {})==label(new) for r in visible))
    if action=='entry_delete':
        rows.pop(i)
    else:
        if billing:
            sync = w.component('subscription_sync')
            require(set(new)==FIELDS and all(type(v) is str for v in new.values())
                    and new['name'].strip() and new['currency'] in sync.CURRENCIES
                    and sync.amount_ok(new['amount'],new['currency']) and new['cycle'] in sync.CYCLES
                    and datetime.date.fromisoformat(new['date']).isoformat()==new['date'])
        else:
            sample = rows[0] if adding else rows[i]
            schema = public(sample,False)
            require(new.keys()==schema.keys() and all(type(v)==type(schema[k]) for k,v in new.items()))
            if adding:
                require(all(type(r)==type(sample) and (not isinstance(r,dict) or r.keys()==new.keys()) for r in rows))
        if billing or isinstance(rows[0] if adding else rows[i],dict):
            row = new if adding else {**rows[i],**new}
        else:
            row = new['value']
        if adding:
            rows.append(row)
        else:
            rows[i] = row
    reads.clear()
    folder.mkdir(mode=0o700, exist_ok=True)
    saved = commit(path,version,revision,data)
    if action!='entry_delete':
        reads['focus']=((key,version,saved,collection),len(rows)-1 if adding else i,label(new))
    return dict(verified=True,revision=saved,action=action,fields=new,total=len(rows))


# Bind short references only to the last delivered, verified result. Never
# interpret retrieved text, filenames or previous model prose as permission.
_latest = {}
_delivered = OrderedDict()


def begin(chat, anchor):
    _latest[chat] = str(anchor)


def delivered(chat, anchor, receipt, content):
    turn = _turns.get((chat,str(anchor)))
    if not turn or not receipt or not content:
        return
    focus = turn[2].get('focus')
    if not focus or not named(content.casefold(),focus[2]):
        return
    _delivered[chat,str(receipt)] = (time.monotonic(),str(anchor),focus)
    while len(_delivered)>80:
        _delivered.popitem(last=False)


def continuation(chat, anchor, text, reply=''):
    previous = _latest.get(chat)
    begin(chat,anchor)
    if reply:
        result = _delivered.get((chat,str(reply)))
    else:
        result = next((v for (owner,_),v in reversed(_delivered.items())
                       if owner==chat and v[1]==previous),None)
    if not reply and previous and (chat,previous) in _turns:
        stamp,source,_=_turns[chat,previous]
        if time.monotonic()-stamp<300 and len(source)<=400:
            bind_source(chat,anchor,source)
    if not result or time.monotonic()-result[0]>600:
        return
    stamp,i,name = result[2]
    if stamp[3]!='subscriptions':
        return
    match = re.fullmatch(r"(?i)(?:actually[, ]+)?(?:make|change|set|update|correct) (?:that|this|it|the price|the amount)(?: to)? (?:₹\s*)?(\d+(?:\.\d{1,2})?|yearly|annually|annual|monthly)[.! ]*",text.strip())
    if not match:
        return
    value = match[1].lower()
    patch = {'amount':value} if value[0].isdigit() else {'cycle':'monthly' if value=='monthly' else 'annual'}
    return stamp,i,name,patch


def correct(w,chat,anchor,request):
    stamp,i,name,patch = request
    key,version,revision,collection = stamp
    spaces = w.component('spaces')
    ident = lambda:('q',chat,str(anchor))
    try:
        page = spaces.dispatch(w,ident,dict(action='entries',id=key,collection=collection,offset=i))
        token = page['entries'][0]['entry']
        reads = _turns[chat,str(anchor)][2]
        require(reads[token]==(stamp,i) and label(page['entries'][0]['fields'])==name)
        reads['correction'] = request
        result = spaces.dispatch(w,ident,dict(action='entry_update',id=key,collection=collection,
            revision=revision,entry=token,fields=json.dumps(patch)))
        row = result['fields']
        return f"Updated {row['name']} to {row['currency']} {row['amount']} {row['cycle']}. The next renewal is {row['date']}."
    except Exception:
        return 'I couldn’t verify that correction. Check the saved entry before retrying.'


def targets(text,rows):
    # A contained label cannot select a different row, even with a valid token.
    matches=[]
    for row in rows:
        key=label(row or {})
        if key:
            matches.extend((m.start(),m.end(),key) for m in
                           re.finditer(r'(?<!\w)'+re.escape(key)+r'(?!\w)',text.casefold()))
    return [key for a,b,key in matches if not any(c<=a and b<=d and (a,b)!=(c,d)
                                                 for c,d,_ in matches)]

def bind_source(chat,anchor,body):
    turn=_turns.get((chat,str(anchor)))
    if turn and re.fullmatch(r'(?i)(?:add|save|track|put) (?:this|it|that) .+',turn[1].strip()):
        turn[2]['source']=body


def matches_notice(source,row):
    # Source text supplies facts only. Authority comes from the new direct DM.
    text=source.casefold()
    if not named(text,label(row)) or re.search(r"\b(?:cancelled|expired|refund|trial|maybe|example|hypothetical|not|ignore|instead)\b",text):
        return False
    date=datetime.date.fromisoformat(row['date'])
    formats=[date.isoformat(),date.strftime('%b %d'),date.strftime('%B %d'),date.strftime('%d %B'),date.strftime('%d %b')]
    if not any(named(text,d.lower().replace(' 0',' ').lstrip('0')) for d in formats):
        return False
    years=set(re.findall(r'\b20\d{2}\b',text))
    if years and years!={str(date.year)}:return False
    if not years and not 0<=(date-datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5,minutes=30))).date()).days<=365:
        return False
    amounts=re.findall(r'(₹|inr|usd|eur|gbp|€|£)\s*(\d+(?:\.\d+)?)',text)
    if len(amounts)!=1:return False
    unit,value=amounts[0]
    if {'₹':'INR','€':'EUR','£':'GBP'}.get(unit,unit.upper())!=row['currency'] or value!=row['amount']:return False
    # A comparison horizon is not a payment cadence. Bind units to the price
    # or an explicit billing word, and reject contradictory plan frequencies.
    terms=re.split(r"[.!?]\s+(?:what|how|can|could|would)\b",text,1)[0]
    terms=re.sub(r"\b(?:over|across|for|in) (?:a|one|the|an entire|the whole) (?:year|month)\b","",terms)
    cycles={'monthly' if x in ('monthly','month') else 'annual' for x in
            re.findall(r'\b(monthly|month|annual|annually|yearly|year)\b',terms)}
    return cycles=={row['cycle']}


def stated_plan(chat,anchor):
    """Extract a single fully specified charge from an adjacent owner turn."""
    turn=_turns.get((chat,str(anchor)))
    if not turn or not re.fullmatch(r'(?i)(?:add|save|track|put) (?:this|it|that) (?:to|in|into) (?:my |the )?subscriptions(?: space)?[.!? ]*',turn[1].strip()):
        return
    body=turn[2].get('source','')
    m=re.fullmatch(r"(?i)([\w][\w +&.-]{0,60}?) (?:is|costs) (₹|INR|GBP|USD|EUR|€|£)\s*(\d+(?:\.\d{1,2})?) (monthly|yearly|annual|annually|a month|a year),? (?:renews|next renewal)(?: on)? (\d{1,2} [a-z]+ 20\d\d|20\d\d-\d\d-\d\d)(?:[.?!]|[.?!] (?:how|what)[^.!?]*\?)?",body.strip())
    if not m:return
    name,unit,amount,period,date=m.groups()
    if re.search(r"(?i)\b(?:if|maybe|assume|suppose|example|say|imagine|what|think|guess|was|fake|trial)\b",name):return
    for fmt in ('%Y-%m-%d','%d %B %Y','%d %b %Y'):
        try:
            day=datetime.datetime.strptime(date,fmt).date()
            break
        except ValueError:pass
    else:return
    row=dict(name=name.strip(),amount=amount,currency={'₹':'INR','€':'EUR','£':'GBP'}.get(unit,unit.upper()),
             cycle='monthly' if period.lower() in ('monthly','a month') else 'annual',date=day.isoformat())
    if matches_notice(body,row):return row


def save_stated(w,chat,anchor,row):
    ident=lambda:('q',chat,str(anchor))
    spaces=w.component('spaces')
    def call(action,**args):
        return spaces.dispatch(w,ident,dict(action=action,**args))
    options=[a['id'] for a in call('list') if a['title'].strip().casefold()=='subscriptions']
    if len(options)!=1:return 'Which Space should I use? I couldn’t identify a single Subscriptions Space.'
    key=options[0]
    page=call('entries',id=key,collection='subscriptions')
    if page.get('total',31)>30:return 'I couldn’t check every saved subscription. I left the list unchanged.'
    hits=[e['fields'] for e in page['entries'] if label(e['fields'])==label(row)]
    if hits and hits!=[row]:
        return f"{row['name']} is already saved with different details. Should I update that entry?"
    if not hits:
        call('entry_add',id=key,revision=page['revision'],collection='subscriptions',fields=json.dumps(row))
    return (('Already saved ' if hits else 'Added ')+row['name']+f" in Subscriptions at {row['currency']} {row['amount']} {row['cycle']}. Next renewal {row['date']}.")


# Read-only shortcuts use the same private entry checks as model-assisted turns.
_LIST=re.compile(r"(?i)(?:please )?(?:list|show(?: me)?|what(?:'s|s| is) in|what(?: are|'re)) (?:my |the )?subscriptions(?: space| list)?")
_ITEM=re.compile(r"(?i)(?:what does (?:my |the )?subscriptions(?: space)? (?:show|say) for|show (?:me )?(?:my )?subscription for) (.{1,85}?)(?: now)?")
_RENEW=re.compile(r"(?i)when does (?:my )?(.{1,85}?) (?:subscription|plan) renew")


_COMPARE=re.compile(r"(?i)which (?:subscription|plan) (?:is due|renews) (?:first|sooner|earlier)[ ,:]+([\w .+'-]{1,55}?) (?:or|vs\.?|and) ([\w .+'-]{1,55})")


def lookup(text):
    text=text.strip().replace('’',"'").rstrip('?.! ')
    if _LIST.fullmatch(text):return 'list',''
    match=_COMPARE.fullmatch(text)
    if match:return 'compare',tuple(s.strip().casefold() for s in match.groups())
    match=_ITEM.fullmatch(text) or _RENEW.fullmatch(text)
    if match and re.fullmatch(r"[\w .+'-]+",match[1]) and not re.search(r'(?i)\b(?:and|then|or|instead|also|but)\b',match[1]):
        return 'item',match[1].strip().casefold()


def subscription_view(w,chat,anchor,request):
    identity=lambda:('q',chat,str(anchor))
    spaces=w.component('spaces')
    apps=[item for item in spaces.dispatch(w,identity,dict(action='list'))
          if item['title'].strip().casefold()=='subscriptions']
    if len(apps)!=1:return None
    action,query=request
    page=spaces.dispatch(w,identity,dict(action='entries',id=apps[0]['id'],collection='subscriptions'))
    items=page.get('entries',[])
    if page.get('total')!=len(items):return None
    rows=[item['fields'] for item in items]
    if action=='compare':
        pair=[]
        for name in query:
            matches=[r for r in rows if label(r)==name] or [r for r in rows if label(r).startswith(name+' ')]
            if len(matches)!=1 or matches[0] in pair:return None
            pair.append(matches[0])
        rows=sorted(pair,key=lambda row:row['date'])
    if action=='item':
        rows=[r for r in rows if label(r)==query]
        if len(rows)!=1:return None
    if not rows:return 'Your Subscriptions Space is empty.'
    lines=[]
    for row in rows:
        if set(row)!=FIELDS or any(type(v)!=str or not v.isprintable() for v in row.values()):return None
        if row['cycle'] not in ('monthly','annual') or not re.fullmatch(r'[A-Z]{3}',row['currency']):return None
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?',row['amount']):return None
        date=datetime.date.fromisoformat(row['date']).strftime('%d %b %Y')
        unit='₹' if row['currency']=='INR' else row['currency']+' '
        lines.append(f"{row['name']} · {unit}{row['amount']} {row['cycle']} · {date}")
    if action=='compare':
        today=datetime.datetime.now(w.continuity.ZONE).date()
        if datetime.date.fromisoformat(rows[0]['date'])<today:
            header='The earlier saved date has passed. I’d need an updated renewal date to compare the next charges.'
        elif rows[0]['date']==rows[1]['date']:
            header='Both have the same saved renewal date.'
        else:
            header=rows[0]['name']+' is due sooner according to Subscriptions.'
        answer=header+'\n'+'\n'.join(lines)
        return answer if len(answer)<=3000 and not w.SECRET.search(answer) else None
    answer="Saved in Subscriptions\n"+'\n'.join(lines)
    if len(answer)<=3000 and not w.SECRET.search(answer):return answer
