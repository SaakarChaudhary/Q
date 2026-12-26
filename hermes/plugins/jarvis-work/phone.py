"""Owner-only English phone calls. Only an explicit Telegram command can spend."""
import http.client
import json
import os
import re
import secrets
import stat
import time
import uuid

SCHEMA = {
    'name':'q_call',
    'description':('Preview a single English phone call in India. Never dials from a tool. '
        'Use only for an explicit request. Echo the exact preview and approval code. '
        'Never imply a call connected from a queue receipt. No campaigns.'),
    'parameters':{'type':'object','additionalProperties':False,'required':['action'],
        'properties':{'action':{'type':'string','enum':['preview','setup']},
            'number':{'type':'string'},'brief':{'type':'string','maxLength':350}}}}
COMMAND=re.compile(r'/?(dial|cancelcall|callstatus) ([a-f0-9]{12})')
UNAVAILABLE="Calling is off for this number. A verified outbound line and an approved destination are required. No call placed."


def settings(w):
    path=w.home('q')/'phone.json'
    if not path.exists():return {}
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as file:
        st=os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077 or st.st_size>65536:
            raise ValueError('Invalid phone settings')
        data=json.load(file)
    if not isinstance(data,dict) or data.get('owner')!=w.owner():return {}
    return data


def route(cfg,number):
    target=cfg.get('destinations',{}).get(number,{})
    kind=target.get('purpose')
    item=cfg.get('routes',{}).get(kind,{})
    line=item.get('caller','')
    if not (cfg.get('enabled') is True and cfg.get('api_key') and target.get('authorized') is True
            and target.get('valid_until',0)>time.time() and item.get('provider_approved') is True
            and kind in ('test','enquiry','service','promotion')
            and (kind=='test' or cfg.get('test_completed') is True) and
            item.get('english_disclosure_verified') is True and item.get('retry_disabled') is True
            and type(item.get('max_seconds')) is int and 1<=item['max_seconds']<=180
            and type(cfg.get('daily_limit')) is int and 1<=cfg['daily_limit']<=10
            and type(item.get('paise_per_minute')) is int and 0<item['paise_per_minute']<=10000
            and re.fullmatch(r'\+91[1-9]\d{9,12}',line,re.ASCII)
            and (kind=='promotion')==line.startswith('+91140')
            and (kind!='promotion' or target.get('explicit_consent') is True)):
        return
    return dict(purpose=kind,caller=line,agent=str(uuid.UUID(item['agent_id'])),
                version=str(uuid.UUID(item['agent_version_id'])),seconds=item['max_seconds'],
                rate=item['paise_per_minute'],limit=cfg['daily_limit'],until=target['valid_until'])


def table(c):
    c.execute("""CREATE TABLE IF NOT EXISTS q_phone(
        ref TEXT PRIMARY KEY,owner TEXT,anchor TEXT,created INTEGER,
        preview TEXT,state TEXT,claimed INTEGER,execution TEXT, UNIQUE(owner,anchor))""")
    c.execute("UPDATE q_phone SET preview=NULL,state='expired' WHERE state='pending' AND created<=?",
              (time.time()-300,))


def preview(w,chat,anchor,number,brief):
    number=re.sub(r'[ ()-]','',number)
    if re.fullmatch(r'[6-9][0-9]{9}',number):number='+91'+number
    if not re.fullmatch(r'\+91[1-9][0-9]{9}',number):return 'Use one Indian phone number with area code.'
    if (not brief.strip() or len(brief)>350 or not brief.isprintable() or w.SECRET.search(brief)
        or re.search(r'(?i)\b(otp|password|passcode|pin|cvv|card number|wire transfer|impersonate)\b',brief)):
        return 'Use a short, non-sensitive call brief.'
    cfg=settings(w)
    plan=route(cfg,number)
    if not plan:return UNAVAILABLE
    now=int(time.time())
    payload=json.dumps(dict(number=number,brief=brief,route=plan),sort_keys=True)
    ref=secrets.token_hex(6)
    with w.db() as c:
        table(c)
        existing=c.execute('SELECT ref,preview,state FROM q_phone WHERE owner=? AND anchor=?',(chat,anchor)).fetchone()
        if existing:
            if existing[1]!=payload or existing[2]!='pending':return 'This request already has a call record. No new call.'
            ref=existing[0]
        else:
            c.execute("INSERT INTO q_phone VALUES(?,?,?,?,?,'pending',NULL,NULL)",(ref,chat,anchor,now,payload))
    estimate=plan['rate']*((plan['seconds']+59)//60)/100
    return (f"English AI call ({plan['purpose']}) from {plan['caller']} to {number}\n{brief}\n"
            f"Configured duration {plan['seconds']}s. Estimate ₹{estimate:.2f} before extras. "
            f"Limit {plan['limit']} per day. Bolna processes the call and may retain audio.\n"
            f"Within five minutes send /dial {ref} or /cancelcall {ref}")


def handle(w,identity,args):
    try:
        origin,chat,anchor=identity()
        if origin!='q' or chat!=w.owner() or not str(anchor).isdigit():raise ValueError
        if args.get('action')=='setup':
            return json.dumps(dict(configured=settings(w).get('enabled') is True,language='English'))
        if args.get('action')!='preview':raise ValueError
        return json.dumps(dict(show_exactly=preview(w,chat,str(anchor),args['number'],args['brief'])),ensure_ascii=False)
    except Exception:return json.dumps(dict(error='Call preview unavailable. No call placed.'))


def api(cfg,path,payload=None):
    conn=http.client.HTTPSConnection('api.bolna.ai',timeout=8)
    try:
        conn.request('POST' if payload else 'GET',path,json.dumps(payload) if payload else None,
                     {'Authorization':'Bearer '+cfg['api_key'],'Content-Type':'application/json'})
        response=conn.getresponse()
        if not 200<=response.status<300:raise ValueError
        return json.loads(response.read(1048576))
    finally:conn.close()


def command(w,chat,mid,action,ref):
    if chat!=w.owner() or not str(mid).isdigit():return 'Private chat only.'
    with w.db() as c:
        table(c)
        row=c.execute('SELECT anchor,preview,state,execution FROM q_phone WHERE ref=? AND owner=?',(ref,chat)).fetchone()
        if not row or int(row[0])>=int(mid):return 'No matching earlier call request.'
        anchor,raw,state,execution=row
        if action=='cancelcall':
            if state!='pending':return 'No pending preview. This cannot cancel an already submitted call.'
            c.execute("UPDATE q_phone SET state='cancelled',preview=NULL WHERE ref=?",(ref,))
            return 'Cancelled. No call placed.'
        if action=='callstatus':
            if not execution:return f'Call state: {state}.'
        elif action=='dial':
            if state!='pending':return f'Call state: {state}. No new attempt.'
            now=int(time.time())
            payload=json.loads(raw)
            cfg=settings(w)
            plan=route(cfg,payload['number'])
            if not plan or plan!=payload['route']:return 'Call settings changed. Request a fresh preview.'
            if c.execute("SELECT count(*) FROM q_phone WHERE owner=? AND claimed>?",(chat,now-86400)).fetchone()[0]>=plan['limit']:
                return 'Rolling 24-hour call limit reached. No call placed.'
            c.execute("UPDATE q_phone SET state='unconfirmed',claimed=?,preview=NULL WHERE ref=?",(now,ref))
        else:return 'Unknown command.'
    if action=='callstatus':
        try:
            result=api(settings(w),'/executions/'+str(uuid.UUID(execution)))
            status=result['status']
            if status not in ('queued','initiated','ringing','in-progress','call-disconnected','completed',
                              'failed','busy','no-answer','canceled','cancelled'):raise ValueError
            if status!='completed':return 'Provider status: '+status+'.'
            summary=result.get('summary')
            if not isinstance(summary,str) or not summary.strip() or w.SECRET.search(summary):
                return 'Call completed. No shareable summary available.'
            return 'Call completed. Unverified provider summary:\n'+' '.join(summary.split())[:500]
        except Exception:return 'Status unavailable. No new call attempted.'
    try:
        result=api(cfg,'/call',dict(agent_id=plan['agent'],agent_version_id=plan['version'],
            recipient_phone_number=payload['number'],from_phone_number=plan['caller'],
            user_data={'brief':payload['brief']}))
        execution=str(uuid.UUID(result['execution_id']))
        with w.db() as c:
            c.execute("UPDATE q_phone SET state='submitted',execution=? WHERE ref=?",(execution,ref))
        return f'Submitted to Bolna. Check /callstatus {ref} for the outcome.'
    except Exception:return 'Call submission unconfirmed. Check Bolna before requesting another call. No automatic retry.'
