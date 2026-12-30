"""Run a candidate Space through Q's real client and state server in an offline computer."""
import base64
import json
from pathlib import Path
import re

_host_file=Path(__file__).with_name('.q-host.json')
_host=json.loads(_host_file.read_text()) if _host_file.is_file() else {}


SCHEMA=dict(type='array',maxItems=30,items=dict(type='object',additionalProperties=False,
    required=['op'],properties=dict(op=dict(type='string',enum=['click','fill','select','press','expect','absent','reopen']),
    selector=dict(type='string'),value=dict(type='string'))))
HELP=('Required flow: actual browser actions using synthetic data. Each item has op, CSS selector in selector, '
      'and value for fill/select/press/expect. Click a control and expect newly visible output (not the edited field). '
      'For saved data include reopen then expect that same result from storage. Test the main task, not navigation. '
      'Example [{"op":"fill","selector":"#name","value":"Fixture"},{"op":"click","selector":"#save"},'
      '{"op":"expect","selector":".entry","value":"Fixture"},{"op":"reopen"},'
      '{"op":"expect","selector":".entry","value":"Fixture"}]. Never use real user data.')


def runtime(root):
    # Use the actual deployed client, including its state bridge, when running on Q.
    source=Path(__file__).resolve().parents[2]/'q-mini'
    if (source/'server.mjs').is_file():return source
    installed=root/'jarvis-work'/'q-mini'
    if (installed/'server.mjs').is_file():return installed
    unit=Path.home()/'.config/systemd/user/q-spaces.service'
    command=next(line for line in unit.read_text().splitlines() if line.startswith('ExecStart='))
    folder=Path(command.split()[-1]).resolve().parent
    if folder.parent!=(root/'q-spaces').resolve() or not re.fullmatch(r'(?:[0-9]+|perf-[0-9a-f]{7,40})',folder.name):
        raise ValueError('Unexpected Spaces installation.')
    return folder


def check(w,html,flow,pattern):
    if not isinstance(flow,list) or not 2<=len(flow)<=30:
        raise ValueError(HELP)
    persistent=pattern in ('calendar','tracker','settings','finance','productivity') or bool(re.search(r'\bQState\b|\.save\s*\(',html))
    acted=observed=reopened=restored=False
    for step in flow:
        if not isinstance(step,dict) or step.get('op') not in SCHEMA['items']['properties']['op']['enum']:
            raise ValueError(HELP)
        op=step['op']
        if any(not isinstance(v,str) or len(v)>240 for v in step.values()) or set(step)-{'op','selector','value'}:
            raise ValueError(HELP)
        if op!='reopen' and not step.get('selector','').strip():raise ValueError(HELP)
        if op in ('fill','press','select','expect') and not step.get('value','').strip():raise ValueError(HELP)
        if op in ('click','press','select'):acted=True
        if op=='expect' and acted:
            if reopened:restored=True
            observed=True
        if op=='reopen':
            if not observed:raise ValueError(HELP)
            reopened=True
    if not observed or (persistent and not restored):raise ValueError(HELP)
    folder=runtime(w.ROOT)
    files={name:(folder/name).read_bytes() for name in ['server.mjs','client.js','index.html','loader.css','reminders.js','reminders.css']}
    # Existing servers may pin their own origin. Route the synthetic browser
    # entirely through the sandbox, including on upgrades from those builds.
    host='q.example.invalid'
    if b'Q_PUBLIC_ORIGIN' not in files['server.mjs'] and 'origin' in _host:
        host=_host['origin'].removeprefix('https://')
        if not re.fullmatch('[A-Za-z0-9.-]+',host):raise ValueError('Invalid origin')
    files.update({'fixture.mjs':FIXTURE.encode(),'flow.json':json.dumps(flow).encode(),
                  'candidate.html':html.encode()})
    result=w.component('computer').execute(dict(
        files={k:base64.b64encode(v).decode() for k,v in files.items()},
        return_files=False,language='python',timeout=50,code=DRIVER.replace('q.example.invalid',host)))
    if result['exit'] or result['truncated']:
        raise ValueError('Functional test did not finish. No release. Check browser actions and service availability.')
    proof=json.loads(result['output'])
    if not proof.get('passed'):raise ValueError('Functional test failed: '+str(proof.get('reason'))[:250])
    if persistent and not proof.get('restored'):raise ValueError('Missing verified state readback.')
    return proof


FIXTURE=r"""
import {miniServer} from './server.mjs';
import {generateKeyPairSync,sign} from 'node:crypto';
const {publicKey:key,privateKey}=generateKeyPairSync('ed25519');
const server=miniServer({bot:'111',owner:'222',key,appDir:'/work/apps',stateDir:'/work/state'});
server.listen(0,'127.0.0.1',()=>{
 const grants=Array.from({length:12},(_,i)=>{
   const data={auth_date:String(Math.floor(Date.now()/1000)),query_id:'run'+i,user:'{"id":222}'};
   const bytes='111:WebAppData\n'+Object.entries(data).map(([k,v])=>k+'='+v).join('\n');
   data.signature=sign(null,Buffer.from(bytes),privateKey).toString('base64url');
   return encodeURIComponent(new URLSearchParams(data));
 });
 console.log(JSON.stringify([server.address().port,grants]));
});
"""

DRIVER=r"""
import json,subprocess,urllib.request,urllib.error,urllib.parse,sys
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
origin='https://q.example.invalid'
app='a'*32
Path('apps').mkdir()
Path('state').mkdir()
Path('apps',app+'.json').write_text(json.dumps(dict(id=app,title='Fixture',
    html=Path('candidate.html').read_text(),expires=4102444800)))
flow=json.loads(Path('flow.json').read_text())
server=subprocess.Popen(['node','--permission','--allow-fs-read=/work','--allow-fs-write=/work/state',
    'fixture.mjs'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
phase='start isolated backend'
try:
    port,grants=json.loads(server.stdout.readline())
    errors=[]
    writes=[]
    opens=[]
    def route(r):
        req=r.request
        u=urllib.parse.urlsplit(req.url)
        if u.scheme=='blob':return r.continue_()
        if u.scheme!='https' or u.netloc!='q.example.invalid' or not u.path.startswith('/q-app/'):
            return r.abort()
        headers={k:v for k,v in req.headers.items() if k in ('origin','authorization','x-q-spaces','content-type')}
        q=urllib.request.Request('http://127.0.0.1:'+str(port)+u.path,data=req.post_data_buffer,
                                 method=req.method,headers=headers)
        try:
            with urllib.request.urlopen(q,timeout=3) as response:
                data=response.read()
                if u.path.endswith('/state/'+app):
                    writes.append((json.loads(data)['revision'],json.loads(req.post_data_buffer)['value']))
                if u.path.endswith('/open/'+app):
                    item=json.loads(data)
                    opens.append((item['revision'],item['value']))
                r.fulfill(status=response.status,headers=dict(response.headers),body=data)
        except urllib.error.HTTPError as e:
            errors.append('server returned '+str(e.code))
            r.fulfill(status=e.code,body='{}')
    with sync_playwright() as p:
        browser=p.chromium.launch(args=['--disable-dev-shm-usage'])
        def launch():
            page=browser.new_page(viewport=dict(width=390,height=720))
            page.set_default_timeout(3400)
            page.route('**/*',route)
            page.on('pageerror',lambda e:errors.append('page script failed'))
            page.goto(origin+'/q-app/'+app+'#tgWebAppData='+grants.pop())
            frame=page.frame_locator('iframe')
            frame.locator('body').wait_for(state='attached')
            return page,frame
        phase='open the Space in a signed test session'
        page,frame=launch()
        page.wait_for_timeout(300)
        before=frame.locator('body').inner_text()
        changed=False
        restored=False
        asserted=set()
        previous=None
        for i,step in enumerate(flow):
            op=step['op']
            phase='step '+str(i+1)+' ('+op+')'
            if op=='reopen':
                phase+=' expected an acknowledged QState save'
                for _ in range(30):
                    if writes and writes[-1]!=previous:break
                    page.wait_for_timeout(100)
                if not writes or writes[-1]==previous:raise ValueError()
                previous=writes[-1]
                page.close()
                page,frame=launch()
                phase='read persisted data in a fresh session'
                if not opens or opens[-1]!=previous:raise ValueError()
                continue
            sel=step['selector']
            if sel.startswith(('xpath=','//','..')) or '>>' in sel:raise ValueError()
            el=frame.locator('css='+sel)
            v=step.get('value','')
            if op=='click':el.click()
            if op=='press':el.press(v)
            if op=='fill':el.fill(v)
            if op=='select':el.select_option(v)
            if op=='absent':expect(el).to_have_count(0,timeout=2500)
            if op=='expect':
                match=el.filter(has_text=v).first
                expect(match).to_be_visible(timeout=2800)
                if v not in before:
                    changed=True
                    if previous and v in asserted:restored=True
                    asserted.add(v)
            if errors:raise ValueError()
        phase='expect a new visible result from the interaction'
        if not changed:raise ValueError()
        phase='verify the saved result after reopening'
        if writes and (writes[-1]!=previous or not restored):raise ValueError()
        if errors:raise ValueError()
        print(json.dumps(dict(passed=True,steps=len(flow),saves=len(writes),restored=restored)))
        browser.close()
except Exception:
    print(json.dumps(dict(passed=False,reason=phase)))
finally:
    server.terminate()
    server.wait(timeout=4)
"""
