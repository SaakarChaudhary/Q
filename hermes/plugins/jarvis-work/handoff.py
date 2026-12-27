"""Private, short-lived consent requests. Only a hostname crosses the Mac polling channel."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import secrets
import time
from urllib.parse import urlsplit

# Never request enrollment of a global identity-provider session.
PROVIDERS=('google.com','googleusercontent.com','apple.com','microsoftonline.com','live.com',
           'x.com','twitter.com','composio.dev','composio.app','telegram.org','t.me')


def allowed(host):
    return (isinstance(host,str) and len(host)<=253 and
            bool(re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',host)) and
            not any(host==x or host.endswith('.'+x) for x in PROVIDERS+('localhost','internal','local','onion','home.arpa')))


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS q_handoffs(
        id TEXT PRIMARY KEY, owner TEXT, host TEXT, generation INTEGER,
        created INTEGER, expires INTEGER, notice TEXT UNIQUE, claimed INTEGER, closed INTEGER)""")


def paths(w,key):
    if not re.fullmatch('[a-f0-9]{32}',key):raise ValueError('Invalid sign-in request')
    return tuple(w.home('q')/part/('.connect-'+key) for part in ('spaces','space-state'))


def request(w,c,site,now,task=None):
    host=urlsplit(site).hostname
    if not allowed(host) or site!='https://'+host:return
    owner=w.owner()
    schema(c)
    generation=w.site.generation(w.ROOT,site)
    prior=c.execute("""SELECT id FROM q_handoffs WHERE owner=? AND host=? AND generation=?
        AND closed IS NULL AND expires>? AND (claimed IS NULL OR claimed>?)""",
        (owner,host,generation,now,now-600)).fetchone()
    if prior:return prior[0]
    key=secrets.token_hex(16)
    path,_=paths(w,key)
    if path.parent.is_symlink():raise ValueError('Unexpected Space folder')
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    expires=now+3600
    w.space_links.atomic(path.parent,path,dict(id=key,host=host,expires=expires,kind='mac'))
    text=(f'Sign in to {host} on your Mac. Approve any passkey prompt there. '
          'Keep passwords and codes out of chat.'+
          (' I’ll recheck the task after you connect.' if task else ''))
    notice=w.operations.notice(w,c,'q',text,now,task=task)
    c.execute('INSERT INTO q_handoffs VALUES(?,?,?,?,?,?,?,NULL,NULL)',
              (key,owner,host,generation,now,expires,notice))
    return key


def button(w,d):
    if d['channel']!='telegram' or d['target']!=w.owner():return
    with w.db() as c:
        schema(c)
        row=c.execute('SELECT * FROM q_handoffs WHERE notice=? AND owner=?',(d['task'],d['target'])).fetchone()
    if not row:return
    if row['closed'] or row['expires']<=time.time():return 'blocked',None
    native=dict(text=d['body'],reply_markup=dict(inline_keyboard=[[dict(
        text='Sign in on Mac',web_app=dict(url=w.component('spaces').BASE+row['id']))]]))
    receipt=w.component('widgets')._dispatch(w,lambda:('q',d['target'],str(d['slot'])),
                                            dict(action='space'),native=native)
    return receipt['status'],str(receipt.get('message_id') or '') or None


def valid(w,c,r,now):
    if r['owner']!=w.owner() or r['expires']<=now or not allowed(r['host']):return False
    if w.site.generation(w.ROOT,'https://'+r['host'])!=r['generation']:return False
    # A stopped or edited task cannot open a new connection through its old card.
    link=c.execute('SELECT 1 FROM notice_tasks WHERE notice=?',(r['notice'],)).fetchone()
    if link:
        return bool(c.execute("""SELECT 1 FROM site_pauses p JOIN work t ON t.id=p.task AND t.revision=p.revision
            WHERE p.site=? AND p.resumed IS NULL AND t.status='blocked' AND t.chat=? AND t.origin='q'
            AND (t.expires IS NULL OR t.expires>?)""",('https://'+r['host'],r['owner'],now)).fetchone())
    return True


def sweep(w,poll=False):
    now=int(time.time())
    with w.db() as c:
        schema(c)
        c.execute("DELETE FROM q_handoffs WHERE closed<?",(now-86400,))
        for r in c.execute('SELECT * FROM q_handoffs WHERE closed IS NULL ORDER BY created').fetchall():
            path,signal=paths(w,r['id'])
            if not valid(w,c,r,now):
                c.execute('UPDATE q_handoffs SET closed=? WHERE id=?',(now,r['id']))
                path.unlink(missing_ok=True)
                signal.unlink(missing_ok=True)
                continue
            if not poll or r['claimed'] or not signal.is_file() or signal.is_symlink():continue
            try:
                if signal.stat().st_size>512:continue
                ack=json.loads(signal.read_text())
                if ack['id']!=r['id'] or not r['created']<=ack['requested']<=now:continue
            except (KeyError,OSError,ValueError,TypeError):continue
            if c.execute("UPDATE q_handoffs SET claimed=? WHERE id=? AND claimed IS NULL",(now,r['id'])).rowcount:
                return dict(host=r['host'],expires=r['expires'])


def defer_read(w,chat,anchor,url,goal,step):
    if not allowed(urlsplit(step.site).hostname) or w.site.origin(url)!=step.site:return
    now=int(time.time())
    if (not goal or w.SECRET.search(goal) or len(url)>220 or
            re.search(r'(?i)\b(?:send|submit|pay|book|buy|delete|post|register|apply|change|cancel|approve|transfer|password|otp|passkey|token)\b',goal)):
        with w.db() as c:return request(w,c,step.site,now)
    # A one-shot read, never a replay of an approval or form submission.
    args=dict(title='Read '+urlsplit(url).hostname,source_id='connect:'+w.key(chat,anchor,url),
              instructions='Read the linked page only. Answer this question without taking actions: '+goal[:900],
              links=[dict(kind='site',id=url)],at=datetime.fromtimestamp(now+300,timezone.utc).isoformat(),
              expires=datetime.fromtimestamp(now+86400,timezone.utc).isoformat())
    try:
        job=w.create('q',args,chat,str(anchor))
        if job['duplicate']:return job['id']
        with w.db() as c:
            if w.resume.pause(w,c,job['id'],job['revision'],step,now):return job['id']
    except ValueError:
        pass
    with w.db() as c:return request(w,c,step.site,now)


if __name__=='__main__':
    signals=Path.home()/'.hermes/profiles/q/space-state'
    if any(signals.glob('.connect-*')):
        import work
        print(json.dumps(sweep(work,poll=True)))
    else:
        print('null')
