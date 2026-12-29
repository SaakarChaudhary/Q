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
        for _ in range(60):
            time.sleep(.15)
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
        for i,row in enumerate(visible):
            if not row or a.get('query','').casefold() not in encode(row).decode().casefold():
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
    authorize(text, action, app, name, visible)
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
    return dict(verified=True,revision=saved,action=action,fields=new,total=len(rows))
