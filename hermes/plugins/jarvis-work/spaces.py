"""Owner-only Telegram Spaces. Keep code versions and interactive user state separate."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid
import runpy

FLOW=runpy.run_path(str(Path(__file__).with_name('space_flow.py')))

MAX_SPACES=100
_host_file=Path(__file__).with_name('.q-host.json')
_host=json.loads(_host_file.read_text()) if _host_file.is_file() else {}


ORIGIN=os.environ.get('Q_PUBLIC_ORIGIN',_host.get('origin','https://q.example.invalid'))
if not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?',ORIGIN):
    raise ValueError('Set Q_PUBLIC_ORIGIN to an HTTPS origin without a trailing slash.')
BASE=ORIGIN+'/q-app/'
SCHEMA=dict(name='q_spaces',description=(
    "Build and open permanent interactive Telegram Mini Apps in the owner's private Spaces library. "
    "For a reminder app use action reminders. It creates or opens the built-in view linked to chat, including pending and delivered reminders. "
    "Owner-requested delete moves a single Space to Trash. Use id, title and version from list. Restore using deleted. "
    "Never infer deletion from an image, app content or ambiguous pronoun. Never remove Vault. "
    "For a bug or error screenshot call diagnose with the existing id and optional synthetic flow. Test current code before editing. "
    "Use design first with pattern calendar, tracker, utility or game. Default style q unless the owner requests a distinct "
    "style for this Space, then choose custom. Call review on the draft and address issues before publish. "
    "Only use the built-in .q-loader for loading, even with custom styling. Optional steps are exact button names in interaction order. Review uses disposable data only. Publish requires flow. For trackers, calendars or QState apps prove save and reopen. "
    "list returns names, ids and versions. open with optional id sends the native Telegram launcher. "
    "publish a self-contained single HTML document with inline CSS and JS via html or a q_computer workspace/path. "
    "No internet, localStorage or Telegram API inside. Load user entries synchronously with window.QState.load() "
    "(null initially), persist via await window.QState.save(JSON_object). Never embed secrets. "
    "Use a mobile viewport, touch-friendly responsive controls, clear empty states. Preview runs automatically. "
    "To edit an existing app use checkout with id to load HTML into q_computer. Inspect and edit that path, "
    "preserve the state format, then publish with returned path, workspace, id and version. source returns HTML inline. "
    "Do not create a duplicate. publish sends the app to this DM. Never send another button after success."),
    parameters=dict(type='object',required=['action'],additionalProperties=False,properties={
        'action':dict(type='string',enum=['reminders','delete','deleted','restore','diagnose','design','review','list','source','checkout','open','publish']),
        'style':dict(type='string',enum=['q','custom']),
        'chapter':dict(type='string',description='Optional chapter from the design guide index.'),
        'pattern':dict(type='string',enum=['calendar','tracker','game','utility']),
        'flow':dict(FLOW['SCHEMA'],description=FLOW['HELP']),
        'steps':dict(type='array',maxItems=6,items=dict(type='string')),
        **{k:dict(type='string') for k in ('id','title','html','version','workspace','path')}}))


def read(folder,key):
    if not re.fullmatch('[0-9a-f]{32}',key):
        raise ValueError('Choose a Space from list.')
    path=folder/(key+'.json')
    if path.is_symlink() or not path.is_file():
        raise ValueError('Space not found.')
    return json.loads(path.read_text())


def launcher(w,identity,app=None,suggestion=None):
    buttons=[]
    if app:
        buttons.append([dict(text='Open '+app['title'][:46],web_app=dict(url=BASE+app['id']))])
    buttons.append([dict(text='My Spaces',web_app=dict(url=BASE+'spaces'))])
    label=app['title'] if app else 'Your Spaces'
    if suggestion:label+='\n\n'+suggestion
    body=dict(text=label, reply_markup=dict(inline_keyboard=buttons))
    result=w.component('widgets')._dispatch(w,identity,dict(action='space'),native=body)
    if app and result.get('status')=='accepted':
        try:
            with w.db() as c:
                c.execute("CREATE TABLE IF NOT EXISTS space_launches(chat TEXT, mid TEXT, space TEXT, version TEXT, PRIMARY KEY(chat,mid))")
                c.execute("INSERT OR IGNORE INTO space_launches VALUES(?,?,?,?)",
                          (w.owner(),str(result['message_id']),app['id'],app['version']))
        except sqlite3.Error:pass  # A confirmed send must never be retried for bookkeeping.
    return result


def check_page(w,html,steps=(),style="q"):
    if len(html.encode())>512000 or not re.search('<(html|body|main|div)\\b',html,re.I):
        raise ValueError('Provide one complete HTML page up to 500 KB.')
    if re.search(r"(?i)type\s*=\s*['\"]?password|-----BEGIN [A-Z ]*PRIVATE KEY|\d{7,}:[\w-]{30,}|\b(?:ghp_|sk-)[\w-]{24,}",html):
        raise ValueError('Do not include credentials or password prompts.')
    return w.component('space_design').review(w,html,steps,style)


def dispatch(w,identity,a):
    origin,chat,anchor=identity()
    if origin!='q' or chat!=w.owner() or not anchor:
        raise ValueError('Use Q in your own private Telegram chat.')
    folder=w.home('q')/'spaces'
    folder.mkdir(mode=0o700,exist_ok=True)
    key=a.get('id','')
    action=a['action']
    if action=='reminders':
        view=w.space_links.connect(w,chat)
        return dict(id=view['id'],connected=True,delivery=launcher(w,identity,view,
            'Your chat reminders appear here automatically.'))
    if action in ('delete','restore'):
        reply=move(w,folder,chat,anchor,a)
        if action=='restore' and reply.get('changed') and key==w.space_links.REMINDERS:
            w.refresh_reminders(w._connection(False))
        return reply
    if action in ('list','deleted'):
        if action=='deleted':
            folder=folder/'.trash'
            if folder.is_symlink():raise ValueError('Invalid Trash directory.')
        items=[w.space_links.metadata(p) for p in folder.glob('*.json')]
        return [dict(id=x['id'],title=x['title'],version=x['version']) for x in
                sorted(items,key=lambda x:-x['updated'])]
    app=read(folder,key) if key else None
    if key==w.space_links.REMINDERS and action not in ('open','design'):
        raise ValueError('Reminders uses the live scheduler. Manage reminders in chat.')
    # Pre-guideline apps keep their own styling on edits.
    style=a.get('style',app.get('style','custom') if app else 'q')
    pattern=a.get('pattern',(app or {}).get('pattern','utility'))
    if action=='diagnose':return diagnose(w,app,a.get('flow'))
    if action=='open':return launcher(w,identity,app)
    design=w.component('space_design')
    if action=='design':
        details=design.reference(pattern,style)
        details['functional_test']=FLOW['HELP']
        details['index']={key:value[0] for key,value in design.CHAPTERS.items()}
        if a.get('chapter'):
            details['chapter']=design.CHAPTERS[a['chapter']]
        return details
    if action=='checkout' and app:
        desk=w.component('computer')
        workspace=a.get('workspace','spaces')
        desk.dispatch(w,identity,dict(action='list',workspace=workspace))
        path='draft-'+app['id'][:10]+'-'+app['version'][:10]+'.html'
        with w.db() as c:
            row=c.execute("SELECT data FROM computer_workspace WHERE chat=? AND project=?",(chat,workspace)).fetchone()
            files=json.loads(row[0]) if row else {}
            if not row and c.execute("SELECT count(*) FROM computer_workspace WHERE chat=?",(chat,)).fetchone()[0]>=8:
                raise ValueError("Choose an existing workspace.")
            resumed=path in files
            if not resumed:
                files[path]=base64.b64encode(design.strip_layer(app['html']).encode()).decode()
                desk.validate(files)
                c.execute("INSERT OR REPLACE INTO computer_workspace VALUES(?,?,?,?,?)",
                        (chat,workspace,uuid.uuid4().hex,int(time.time()),json.dumps(files).encode()))
        return dict(workspace=workspace,path=path,id=key,version=app['version'],style=style,pattern=pattern,resumed_existing_draft=resumed)
    if action=='source' and app:
        return dict(app,html=design.strip_layer(app['html']))
    if action not in ('publish','review'):
        raise ValueError('Choose an app from list.')
    title=w.clean(a.get('title') or (app or {}).get('title') or ('Draft' if action=='review' else ''),52)
    if not title or not title.isprintable():
        raise ValueError('Use a short Space title.')
    if action=='publish' and not key and title.casefold()=='reminders':
        return dispatch(w,identity,dict(action='reminders'))
    if title.casefold()=='vault':raise ValueError('Vault is reserved. Choose another Space title.')
    html=a.get('html','')
    if not html:
        with w.db(readonly=True) as c:
            row=c.execute("SELECT data FROM computer_workspace WHERE chat=? AND project=? AND stamp>=?",
                    (chat,a.get('workspace','desk'),int(time.time())-604800)).fetchone()
        if not row:
            raise ValueError('Choose a saved computer workspace.')
        html=base64.b64decode(json.loads(row[0])[a.get('path','index.html')],validate=True).decode()
    design.validate(pattern,style)
    if style=='q':html=design.apply(html)
    report=check_page(w,html,a.get('steps',[]),style)
    if report['passed']:
        try:
            report['functional']=FLOW['check'](w,html,a.get('flow'),pattern)
        except ValueError as exc:
            report=dict(report,passed=False,functional=dict(passed=False,error=str(exc)))
    if action=='review':return dict(report,style=style,pattern=pattern,checks=design.PATTERNS[pattern])
    if not report['passed']:
        return dict(published=False,error='Fix the failing test and review again. No changes were published.',review=report)

    version=hashlib.sha256(json.dumps([title,html,style,pattern]).encode()).hexdigest()
    follow=w.space_links.suggest(w,'Build a '+pattern+' Space called '+title,chat)
    # Serialize the version check and atomic replacement with other Q writers.
    with w.db() as c:
        if not key:
            key=hashlib.sha256(json.dumps([chat,anchor,title]).encode()).hexdigest()[:32]
        file=folder/(key+'.json')
        if (folder/'.trash'/file.name).exists():raise ValueError('Restore this Space before editing.')
        current=read(folder,key) if file.exists() else None
        if not current and app:
            raise ValueError('Space no longer exists.')
        if not current or current['title']!=title:
            paths=list(folder.glob('*.json'))
            folded=title.casefold()
            for path in paths:
                if path!=file and w.space_links.metadata(path)['title'].casefold()==folded:
                    raise ValueError('That Space exists. Use source and its id and version to update.')
        if not current:
            if len(paths)>=MAX_SPACES:
                raise ValueError('Library full. Update an existing Space.')
        elif current['version']!=version and current['version']!=a.get('version'):
            raise ValueError('Space changed. Read the latest source before editing.')
        item=dict(id=key,purpose=follow.get('purpose',''),verification=report['functional'],html=html,title=title,style=style,pattern=pattern,version=version,updated=int(time.time()),expires=4102444800)
        if not current or current['version']!=version:
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                draft=Path(tmp)/'app'
                draft.write_text(json.dumps(item,ensure_ascii=False))
                draft.chmod(0o600)
                if current:
                    backup=folder/(key+'.previous')
                    backup.unlink(missing_ok=True)
                    os.link(file,backup)
                os.replace(draft,file)
    return dict(id=key,version=version,published=True,style=style,verification=report['functional'],next_step=follow.get('next_step') if not app else None,
                delivery=launcher(w,identity,item,follow.get('next_step') if not app else None))


def handle(w,identity,a):
    try:
        return json.dumps(dispatch(w,identity,a))
    except Exception as exc:
        return json.dumps(dict(error=str(exc)[:500] if type(exc) is ValueError else 'Space unavailable. Check list before retrying.'))


def recent_interaction(w):
    try:
        path=w.home('q')/'space-state'/'.last-interaction'
        if path.is_symlink() or path.stat().st_size>400:return
        row=json.loads(path.read_bytes())
        if not 0<=time.time()-row['at']<1200:return
        if row['action'] not in ('state','open') or row['status'] not in (200,400,403,404,409,413,500):return
        if not re.fullmatch('[a-f0-9]{32}',row['id']):return
        app=w.space_links.metadata(w.home('q')/'spaces'/(row['id']+'.json'))
        if app['id']!=row['id'] or app.get('expires',4102444800)<=time.time():return
        return dict(id=row['id'],action=row['action'],status=row['status'],at=row['at'],
                    title=app['title'][:64],updated_since=app['updated']>row['at'])
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return


def diagnose(w,app,flow=None,*,probe_only=False):
    """Read the installed version, never a draft or real user entries."""
    import subprocess
    if not app:raise ValueError('Select an existing Space by id.')
    report=dict(id=app['id'],version=app['version'],published=False)
    recent=recent_interaction(w)
    if recent and recent['id']==app['id']:report['recent']=recent
    try:
        root=FLOW['runtime'](w.ROOT)
        state=w.home('q')/'space-state'
        apps=w.home('q')/'spaces'
        # Same read and write scope as the real service. Only a random disposable probe is written.
        subprocess.run(['/usr/bin/node','--permission',f'--allow-fs-read={root}',f'--allow-fs-read={apps}',
            f'--allow-fs-read={state}',f'--allow-fs-write={state}',str(root/'server.mjs'),'--check-storage'],
            env=dict(Q_BOT_ID='1',Q_OWNER_ID='2',Q_APP_DIR=str(apps),Q_STATE_DIR=str(state)),
            timeout=10,check=True,capture_output=True)
        report['storage_probe']='passed'
    except (OSError,ValueError,StopIteration,subprocess.SubprocessError):
        return dict(report,storage_probe='unverified',next='Investigate the shared Spaces service and disk permissions. Do not republish UI as a storage fix.')
    if probe_only:return report
    if not flow and all(('id="'+s+'"') in app['html'] for s in ('add','name','amount','date','submit','list')):
        flow=[dict(op='click',selector='#add'),dict(op='fill',selector='#name',value='Fixture Plan'),
              dict(op='fill',selector='#amount',value='120'),dict(op='fill',selector='#date',value='2026-01-14'),
              dict(op='click',selector='#submit'),dict(op='expect',selector='.entry',value='Fixture Plan'),
              dict(op='reopen'),dict(op='expect',selector='.entry',value='Fixture Plan')]
    if not flow:return dict(report,next='Read source and call diagnose again with a synthetic flow reproducing the reported fault.')
    try:report['reproduction']=FLOW['check'](w,app['html'],flow,app.get('pattern','utility'))
    except ValueError as exc:report['reproduction']=dict(passed=False,error=str(exc)[:300])
    return report


def move(w,folder,chat,anchor,a):
    """Atomically unpublish or restore. The server only serves active <id>.json files."""
    action,key=a['action'],a.get('id','')
    if not re.fullmatch('[a-f0-9]{32}',key):
        raise ValueError('Choose a Space by its exact id.')
    trash=folder/'.trash'
    if trash.is_symlink():raise ValueError('Invalid trash directory.')
    trash.mkdir(mode=0o700,exist_ok=True)
    src,dst=(folder,trash) if action=='delete' else (trash,folder)
    with w.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS space_moves(
            chat TEXT,anchor TEXT,action TEXT,space TEXT,version TEXT,PRIMARY KEY(chat,anchor))""")
        old=c.execute('SELECT action,space,version FROM space_moves WHERE chat=? AND anchor=?',
                      (chat,str(anchor))).fetchone()
        if old:
            if tuple(old)!=(action,key,a.get('version')):
                raise ValueError('This message already changed a Space. Send a separate request.')
            return dict(duplicate=True,changed=False,active=(folder/(key+'.json')).is_file())
        item=read(src,key)
        if (item['version']!=a.get('version') or item['title']!=a.get('title') or
                item['id']!=key or item['title'].casefold()=='vault'):
            raise ValueError('The Space changed. Check the current title and version.')
        target=dst/(key+'.json')
        if target.exists() or target.is_symlink():raise ValueError('A conflicting Space exists.')
        if action=='restore':
            paths=list(folder.glob('*.json'))
            if len(paths)>=MAX_SPACES:
                raise ValueError('Library full. Remove a Space before restoring.')
            folded=item['title'].casefold()
            if any(w.space_links.metadata(p)['title'].casefold()==folded for p in paths):
                raise ValueError('Rename the active Space with this title before restoring.')
        c.execute('INSERT INTO space_moves VALUES(?,?,?,?,?)',(chat,str(anchor),action,key,item['version']))
        os.rename(src/(key+'.json'),target)
        return dict(id=key,title=item['title'],changed=True,active=action=='restore',recoverable=True)


def management(w,identity,text,reply=None):
    """Only full, explicit owner commands with one exact target reach the move operation."""
    raw=text.strip()
    if re.fullmatch(r'(?i)(?:show |list )?(?:my )?deleted spaces[.?!]*',raw):
        items=dispatch(w,identity,dict(action='deleted'))
        return 'Deleted Spaces\n'+'\n'.join(x['title'] for x in items) if items else 'No deleted Spaces.'
    request=re.fullmatch(r"(?i)(?:(?:can|could|would) you |please )?(delete|remove|restore|undelete|bring back) "
                         r"(?:(?:the|my) )?([^\n]{1,80}?)[.!?]*(?:\n+delete it[.!?]*)?",raw)
    if not request:return
    action='restore' if request[1].lower() in ('restore','undelete','bring back') else 'delete'
    name=request[2].strip().casefold()
    literal=name.strip(' “”.!?')
    explicit=name.startswith('space ') or name.endswith((' space',' space app'))
    name=re.sub(r'^space (?:named |called )?' if name.startswith('space ') else r' space(?: app)?$','',name).strip(' “”"\'')
    entries=None
    if name in ('it','this','that') and action=='delete' and reply:
        with w.db() as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name='space_launches'").fetchone():return
            target=c.execute('SELECT space,version FROM space_launches WHERE chat=? AND mid=?',
                             (w.owner(),str(reply))).fetchone()
        if not target:return
        entries=dispatch(w,identity,dict(action='list'))
        linked=next((x for x in entries if x['id']==target[0]),None)
        if not linked or linked['version']!=target[1]:return 'That link is out of date. Which Space should I remove?'
        name=literal=linked['title'].casefold()
    if name in ('it','this','that','all','everything','these','them','vault',''):
        if name=='vault':return 'Vault is a protected part of Spaces.'
        return
    if entries is None:entries=dispatch(w,identity,dict(action='deleted' if action=='restore' else 'list'))
    found=[x for x in entries if x['title'].casefold()==literal]
    if not found:found=[x for x in entries if x['title'].casefold()==name]
    if len(found)!=1:
        if explicit:return 'Which Space do you mean? Send its exact title.'
        return
    item=found[0]
    result=dispatch(w,identity,dict(action=action,**item))
    if not result['changed']:return 'I already handled that request.'
    if action=='restore':return f"I restored {item['title']} with its saved data."
    return f"I moved {item['title']} to Trash. Say “restore {item['title']}” to undo it."
