"""Project verified future notices into one explicitly bound owner Space, never paid receipts."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from q_receipt_feed import GoogleSuper, authenticate, check, message_id, unique
from subscription_sync import amount_ok, CURRENCIES

SENDER = "do_not_reply@email.apple.com"
SUBJECT = re.compile(r"You will be charged for your iCloud\+ plan in [1-9][0-9]? days?")
APPLE = re.compile(r"This is a reminder that your (?P<plan>[1-9]\d{0,3} (?:GB|TB)) storage plan "
                   r"automatically renews (?P<cycle>monthly|annually|yearly) for "
                   r"(?P<currency>₹|\$|£|€|INR|USD|GBP|EUR) ?(?P<amount>\d{1,8}(?:\.\d{1,2})?) starting "
                   r"(?P<date>20\d\d-\d\d-\d\d \d\d:\d\d:\d\d) (?P<zone>[A-Za-z_/+-]+) until cancelled\.")
SYMBOLS = {'₹':'INR','£':'GBP','€':'EUR'}
LEDGER = 'renewalNoticesV1'
LIMIT = 65536


def key(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# Restrict generic notices to directly authenticated service domains and
# explicit upcoming language. No guesses from an amount, receipt or trial alone.
PROVIDERS={'netflix.com':'Netflix','spotify.com':'Spotify','adobe.com':'Adobe',
           'canva.com':'Canva','openai.com':'ChatGPT','microsoft.com':'Microsoft',
           'dropbox.com':'Dropbox','notion.so':'Notion','zoom.us':'Zoom'}
UPCOMING=re.compile(r"(?i)(?:your )?(?:[a-z0-9+ -]{1,42} )?(?:subscription|membership|plan) "
                    r"(?:renewal(?: reminder)?|(?:will )?renews?(?: soon)?(?: on [a-z0-9, -]{5,25})?)[.!]?")
_GENERIC=re.compile(
    r"(?i)\byour (?P<label>[a-z][a-z0-9+ -]{0,42}?) (?P<cycle>monthly|annual|yearly) "
    r"(?:plan|subscription|membership) (?:will (?:automatically )?renew|(?:automatically )?renews) "
    r"on (?P<day>20\d\d-\d\d-\d\d|[a-z]{3,9} \d{1,2}, 20\d\d|\d{1,2} [a-z]{3,9} 20\d\d) "
    r"for (?P<currency>₹|INR|USD|GBP|EUR|£|€) ?(?P<amount>\d{1,8}(?:\.\d{1,2})?)(?:\.(?: |$)|$)")


def provider(sender):
    host=sender.rpartition('@')[2].lower()
    return next((name for domain,name in PROVIDERS.items()
                 if host==domain or host.endswith('.'+domain)),None)


def generic(text,merchant,address,ident,sent,now):
    hits=list(_GENERIC.finditer(text))
    check(len(hits)==1 and not re.search(
        r"(?i)\b(?:cancelled|canceled|refunded|trial|expired|failed|will not|won't|do not renew|payment received)\b",text))
    m=hits[0]
    label=m['label'].strip()
    check(re.fullmatch(re.escape(merchant)+r"(?: [a-zA-Z0-9+ -]{1,24})?",label,re.I))
    currency=SYMBOLS.get(m['currency'],m['currency'].upper())
    check(currency in CURRENCIES and amount_ok(m['amount'],currency))
    for fmt in ('%Y-%m-%d','%B %d, %Y','%b %d, %Y','%d %B %Y','%d %b %Y'):
        try:
            day=datetime.strptime(m['day'],fmt).date()
            break
        except ValueError:continue
    else:raise ValueError('unknown date')
    # For a date-only notice, retain the calendar day and expire the
    # readback at its end. Never represent this as a precise charge time.
    zone=ZoneInfo('Asia/Kolkata')
    check(sent.tzinfo and sent<=now+timedelta(minutes=5) and
          0<=(day-sent.astimezone(zone).date()).days<=60)
    if day<now.astimezone(zone).date():return
    until=datetime.combine(day+timedelta(days=1),datetime.min.time(),tzinfo=zone)
    return dict(series=key('renewal',label.casefold(),address.casefold()),source=key(address,ident),
                issued=int(sent.timestamp()),at=int(until.timestamp()),family=merchant,
                row=dict(name=label,currency=currency,amount=m['amount'],
                         cycle='monthly' if m['cycle'].lower()=='monthly' else 'annual',date=day.isoformat()))


def notice(data, ident, address, now):
    check(not any(data.get(k) for k in ('partial','truncated','nextPageToken','next_page_token')))
    rows=data.get('messages',[data])
    check(len(rows)==1)
    row=rows[0]
    check(message_id(row)==ident and not row.get('partial') and not row.get('truncated'))
    check(isinstance(row['labelIds'],list) and not {'SPAM','SENT','DRAFT','TRASH'}.intersection(row['labelIds']))
    payload=row['payload']
    subject=row['subject']
    sender=parseaddr(row.get('sender',SENDER))[1].lower()
    merchant=provider(sender)
    check((sender==SENDER and SUBJECT.fullmatch(subject)) or (merchant and UPCOMING.fullmatch(subject)))
    authenticate(payload['headers'],dict(mailbox=address,sender=sender,subject=subject))
    parts=payload.get('parts',[]) if payload['mimeType']=='multipart/alternative' else [payload]
    plain=[p for p in parts if p['mimeType']=='text/plain']
    check(len(plain)==1 and not plain[0].get('filename') and not plain[0].get('parts'))
    body=plain[0]['body']
    check(not body.get('attachmentId') and len(body['data'])<=32768)
    content=base64.b64decode(body['data']+'='*(-len(body['data'])%4),altchars=b'-_',validate=True)
    check(len(content)==body['size'])
    text=' '.join(content.decode('utf8').split())
    if merchant:
        return generic(text,merchant,address,ident,datetime.fromisoformat(row['messageTimestamp'].replace('Z','+00:00')),now)
    matches=list(APPLE.finditer(text))
    check(len(matches)==1 and text.count('automatically renews')==1 and 'The iCloud Team' in text)
    values=matches[0].groupdict()
    currency=SYMBOLS.get(values['currency'],values['currency'])
    # An unqualified $ is ambiguous.
    check(currency in CURRENCIES and amount_ok(values['amount'],currency))
    zone=ZoneInfo(values['zone'])
    local=datetime.fromisoformat(values['date'])
    instant=local.replace(tzinfo=zone)
    check(instant.utcoffset()==instant.replace(fold=1).utcoffset())
    check(instant.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)==local)
    sent=datetime.fromisoformat(row['messageTimestamp'].replace('Z','+00:00'))
    check(sent.tzinfo and sent<=now+timedelta(minutes=5) and sent<instant<=sent+timedelta(days=45))
    if instant<=now:return
    return dict(series=key('apple-icloud',address.casefold()),source=key(address,ident),
                issued=int(sent.timestamp()),at=int(instant.timestamp()),family='icloud',
                row=dict(name='iCloud+ '+values['plan'],currency=currency,amount=values['amount'],
                         cycle='monthly' if values['cycle']=='monthly' else 'annual',
                         date=instant.astimezone(ZoneInfo('Asia/Kolkata')).date().isoformat()))


def merge(value, notices):
    """Protect user-created, edited and removed rows. A later notice changes only its own series."""
    check(isinstance(value,dict) and isinstance(value.get('subscriptions'),list))
    result=json.loads(json.dumps(value))
    rows=result['subscriptions']
    check(all(isinstance(r,dict) and isinstance(r.get('name'),str) for r in rows))
    for item in sorted(notices,key=lambda v:v['issued']):
        ledger=result.get(LEDGER,{})
        check(isinstance(ledger,dict))
        series=item['series']
        old=ledger.get(series)
        row=item['row']
        if old:
            if old['source']==item['source'] or old['issued']>=item['issued']:continue
            matches=[i for i,r in enumerate(rows) if r.get('renewalSeries')==series]
            if len(matches)!=1 or key(rows[matches[0]])!=old.get('projection'):continue
            i=matches[0]
        else:
            if any(r.get('renewalSeries')==series or
                   (not r.get('renewalSeries') and (row['name'].casefold()==r['name'].strip().casefold()
                    or (item['family']=='icloud' and re.search(r'(?i)\bicloud\b',r['name'])))) for r in rows):
                continue
            i=len(rows)
        entry=dict(row,renewalSeries=series)
        rows[i:i+1]=[entry]
        result[LEDGER]=ledger
        ledger[series]=dict(source=item['source'],issued=item['issued'],at=item['at'],projection=key(entry))
    check(len(json.dumps(result,ensure_ascii=False,separators=(',',':')).encode())<=LIMIT)
    return result


def atomic(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(json.dumps(data,ensure_ascii=False,separators=(',',':')).encode())
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp,path)
        finally:tmp.unlink(missing_ok=True)


def project(home,space,notices,apply):
    check(re.fullmatch('[0-9a-f]{32}',space))
    folder=home/'space-state'
    path=folder/(space+'.json')
    app=home/'spaces'/(space+'.json')
    check(not path.is_symlink() and not app.is_symlink())
    with (folder/'.renewals.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for attempt in range(3):
            target=json.loads(app.read_bytes(),object_pairs_hook=unique)
            check(target['id']==space and target['title']=='Subscriptions' and target['expires']>time.time())
            check('subscriptions' in target['html'] and 'state.save' in target['html'])
            state=json.loads(path.read_bytes(),object_pairs_hook=unique) if path.exists() else dict(revision=None,value={})
            value=state['value'] or {}
            merged=merge(value or {'subscriptions':[]},notices)
            if not notices or value==merged:return 'unchanged'
            if not apply:return 'preview'
            request=folder/'.renewals.pending'
            atomic(request,dict(space=space,version=hashlib.sha256(target['html'].encode()).hexdigest(),
                                until=int(time.time())+15,revision=state['revision'],value=merged))
            for _ in range(80):
                time.sleep(.2)
                if request.exists():continue
                saved=json.loads(path.read_bytes(),object_pairs_hook=unique) if path.exists() else {}
                if saved.get('value')==merged:return 'verified'
                if saved.get('revision')==state['revision']:raise ValueError('Space rejected write')
                break
            else:raise TimeoutError('Space did not acknowledge')
    raise ValueError('Space changed repeatedly')


def collect(client,now,account_key):
    found=[]
    invalid=0
    for account in client.accounts:
        if key(account)!=account_key:continue
        address=client.address(account).casefold()
        query='newer_than:12d {subject:"You will be charged for your iCloud+ plan" subject:renews subject:renewal subject:"will renew"} -in:sent -in:drafts -in:spam -in:trash'
        # The live provider returns an empty string for a finished page.
        # Accept that representation only here, after checking completeness.
        response=client.multi('GOOGLESUPER_FETCH_EMAILS',[(account,dict(user_id='me',query=query,
            max_results=25,include_payload=False,verbose=False))])['results']
        check(len(response)==1 and response[0]['response']['successful'] is True
              and not response[0]['response'].get('error'))
        page=response[0]['response']['data']
        check(isinstance(page['messages'],list) and len(page['messages'])<=25)
        check(not page.get('partial') and not page.get('truncated')
              and all(page.get(k) in (None,'') for k in ('nextPageToken','next_page_token')))
        for candidate in page['messages']:
            if 'sender' in candidate:
                sender=parseaddr(candidate['sender'])[1].lower()
                subject=candidate.get('subject','')
                if not ((sender==SENDER and SUBJECT.fullmatch(subject)) or (provider(sender) and UPCOMING.fullmatch(subject))):continue
            ident=message_id(candidate)
            data=client.run(account,'FETCH_MESSAGE_BY_MESSAGE_ID',user_id='me',message_id=ident)
            try:item=notice(data,ident,address,now)
            except (KeyError,ValueError,TypeError,OverflowError):invalid+=1;continue
            if item:found.append(item)
        return found,invalid
    raise ValueError('Mailbox unavailable')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    os.umask(0o077)
    try:
        home=Path.home()/'.hermes/profiles/q'
        now=datetime.now(timezone.utc)
        items,invalid=collect(GoogleSuper(cache_profiles=True),now,os.environ['Q_RENEWAL_ACCOUNT'])
        result=project(home,os.environ['Q_SUBSCRIPTION_SPACE'],items,args.apply)
        print(json.dumps(dict(status=result,upcoming=len(items),rejected=invalid)))
        if invalid:sys.exit(2)
    except Exception as error:
        print('Renewal import failed:',type(error).__name__,file=sys.stderr)
        sys.exit(1)
