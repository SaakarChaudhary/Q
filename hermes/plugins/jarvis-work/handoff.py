"""Private, short-lived consent requests with optional owner-supplied public path."""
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
    c.execute("CREATE TABLE IF NOT EXISTS q_handoff_pages(id TEXT PRIMARY KEY, path TEXT, mode TEXT)")
    c.execute("""CREATE TABLE IF NOT EXISTS q_handoffs(
        id TEXT PRIMARY KEY, owner TEXT, host TEXT, generation INTEGER,
        created INTEGER, expires INTEGER, notice TEXT UNIQUE, claimed INTEGER, closed INTEGER)""")


def paths(w,key):
    if not re.fullmatch('[a-f0-9]{32}',key):raise ValueError('Invalid sign-in request')
    return tuple(w.home('q')/part/('.connect-'+key) for part in ('spaces','space-state'))


def request(w,c,site,now,task=None,*,page=None,mode="login"):
    host=urlsplit(site).hostname
    if not allowed(host) or site!='https://'+host:return
    owner=w.owner()
    schema(c)
    generation=w.site.generation(w.ROOT,site)
    prior=c.execute("""SELECT id FROM q_handoffs WHERE owner=? AND host=? AND generation=?
        AND closed IS NULL AND expires>? AND (claimed IS NULL OR claimed>?)""",
        (owner,host,generation,now,now-600)).fetchone()
    if prior:
        details=c.execute("select path,mode from q_handoff_pages where id=?",(prior[0],)).fetchone()
        if (tuple(details) if details else (None,'login'))!=(page,mode):
            raise ValueError("Another handoff is pending for this site.")
        return prior[0]
    key=secrets.token_hex(16)
    path,_=paths(w,key)
    if path.parent.is_symlink():raise ValueError('Unexpected Space folder')
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    expires=now+3600
    w.space_links.atomic(path.parent,path,dict(id=key,host=host,expires=expires,kind='mac'))
    text=(f'Sign in to {host} on your Mac. Approve any passkey prompt there. '
          'Keep passwords and codes out of chat.'+
          (' I’ll recheck the task after you connect.' if task else ''))
    if mode=='form':
        text=f'Open the private form on {host} from your Mac. Choose SAVE or RESTORE in Connect Q. Drafts stay on the Mac. Review the form before submitting.'
    elif page:
        text=f'Open {host} on your Mac to take over sign-in. Confirm the address there and handle any passkey yourself. No credentials in chat.'
    if page:c.execute("INSERT INTO q_handoff_pages VALUES(?,?,?)",(key,page,mode))
    notice=w.operations.notice(w,c,'q',text,now,task=task)
    c.execute('INSERT INTO q_handoffs VALUES(?,?,?,?,?,?,?,NULL,NULL)',
              (key,owner,host,generation,now,expires,notice))
    return key


def button(w,d):
    if d['channel']!='telegram' or d['target']!=w.owner():return
    with w.db() as c:
        schema(c)
        row=c.execute('SELECT h.*,p.mode FROM q_handoffs h LEFT JOIN q_handoff_pages p ON p.id=h.id WHERE notice=? AND owner=?',(d['task'],d['target'])).fetchone()
    if not row:return
    if row['closed'] or row['expires']<=time.time():return 'blocked',None
    native=dict(text=d['body'],reply_markup=dict(inline_keyboard=[[dict(
        text='Open private form on Mac' if row['mode']=='form' else 'Sign in on Mac',web_app=dict(url=w.component('spaces').BASE+row['id']))]]))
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
        c.execute("DELETE FROM q_handoff_pages WHERE id NOT IN (SELECT id FROM q_handoffs WHERE closed IS NULL)")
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
                info=c.execute('SELECT path,mode FROM q_handoff_pages WHERE id=?',(r['id'],)).fetchone()
                return dict(host=r['host'],expires=r['expires'],**(dict(info) if info else {}))


def interactive(w,text):
    match=re.fullmatch(r"(?i)\s*(?:(?:please|can you|could you) )?(let me (?:sign|log) in to|take over (?:login|sign-in) (?:at|for)|(?:open|resume|restore) (?:the |my |a )?private form (?:at|on|for)) (https://[a-z0-9.-]+(?:/[a-z0-9_./~-]*)?)(?: on my mac)?[? ]*",text)
    cancel=re.fullmatch(r"(?i)\s*cancel (?:the |my )?(?:private form|sign-in|login) (?:handoff|request) for ([a-z0-9.-]+)[? ]*",text)
    if not match and not cancel:return
    host=cancel[1].lower() if cancel else urlsplit(match[2]).hostname
    if not allowed(host):return 'Use the dedicated account connection for that provider.'
    now=int(time.time())
    with w.db() as c:
        schema(c)
        if cancel:
            count=0
            for r in c.execute("SELECT h.* FROM q_handoffs h JOIN q_handoff_pages p ON p.id=h.id WHERE owner=? AND host=? AND closed IS NULL AND claimed IS NULL",(w.owner(),host)).fetchall():
                c.execute("UPDATE q_handoffs SET closed=? WHERE id=?",(now,r['id']))
                c.execute("UPDATE deliveries SET status='cancelled' WHERE task=? AND status='queued'",(r['notice'],))
                c.execute("DELETE FROM q_handoff_pages WHERE id=?",(r['id'],))
                for p in paths(w,r['id']):p.unlink(missing_ok=True)
                count+=1
            return 'Cancelled the pending Mac request.' if count else 'No unclaimed Mac request found. Close any open window on your Mac.'
        page=urlsplit(match[2]).path or '/'
        if (len(page)>220 or '//' in page or set(page.split('/')) & {'.','..'} or w.SECRET.search(page)
            or re.search(r'(?i)\b(delete|remove|logout|revoke|confirm|pay|token|reset|password|submit|unsubscribe|secret|checkout)\b',page)):
            return 'Use a direct public page address without any private codes or actions.'
        mode='form' if 'form' in match[1].lower() else 'login'
        try:request(w,c,'https://'+host,now,page=page,mode=mode)
        except ValueError:return 'I couldn’t prepare that handoff. Check for a pending request on the same site.'
        if mode=='form':return f'Use the private form button for {host}. You can save or restore selected fields locally on your Mac.'
        return f'Use the sign-in button for {host}. Finish signing in on your Mac and confirm before sharing the session.'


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
