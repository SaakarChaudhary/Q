"""Exercise the public browser on synthetic content. No external site or owner data."""
from jarvis_work_audit import PLUGIN,load
from unittest.mock import patch
from pathlib import Path
import tempfile,base64,json,sys,time


def check(root,docker):
    h=root/'.hermes'
    h.mkdir()
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    w=load('reader_fixture',PLUGIN/'work.py')
    browser=w.component('browser_session')
    host='https://catalog.example.org'
    url=host+'/home'
    bodies={url:"""<title>Library</title><h1>Books</h1>
    <a href="/a">Shelf one</a><a href="/b">Shelf two</a>
    <a href="/logout">Logout</a><a href="https://external.example.org">Elsewhere</a>
    <input name=internal value=HIDDEN_DATA>
    <script>sessionStorage.setItem('progress','Blue');document.body.dataset.ready='1'</script>""",
        host+'/a':'''<title>Selected</title><h1 id="result">Loading</h1>
        <script>setTimeout(()=>document.getElementById("result").innerText=sessionStorage.getItem("progress")||"Lost",350)</script>''',
        host+'/b':'<title>Other</title><h1>Green</h1>'}
    calls=[]
    def transport(site,req,body):
        assert req['method']=='GET' and not body and site==host
        assert not {'cookie','authorization'} & {k.lower() for k in req['headers']}
        calls.append(req['url'])
        if req['url'].endswith('/latest'):
            return dict(status=302,headers={'location':'/home'},body='')
        if req['url'].endswith('/other'):
            return dict(status=302,headers={'location':'https://other.example.org/'},body='')
        return dict(status=200,headers={'content-type':'text/html'},
                    body=base64.b64encode(bodies[req['url']].encode()).decode())
    r=browser.Reader(w,transport)
    def do(action,**args):return r.execute('777',dict(action=action,**args),url)
    def denied(fn):
        try:fn()
        except ValueError:return
        raise AssertionError('Unsafe operation accepted')
    denied(lambda:r.execute('999',dict(action='open',url=url),url))
    denied(lambda:do('open',url=host+'/a'))
    if not docker:return
    try:
        first=do('open',url=url)
        assert 'HIDDEN_DATA' not in json.dumps(first)
        links=first['untrusted_page']['links']
        assert len(links)==2
        fresh=do('inspect')
        denied(lambda:do('follow',ref=links[0]['ref']))
        assert calls==[url]
        result=do('follow',ref=fresh['untrusted_page']['links'][0]['ref'])
        assert result['untrusted_page']['text']=='Blue' and calls==[url,host+'/a']
        assert do('find',query='blue')['untrusted_page']['text']=='Blue'
        assert calls==[url,host+'/a']
        assert not do('find',query='violet')['untrusted_page']['found']
        assert b'Shelf' not in r.checkpoint('777')[0].read_bytes()
        r.drop()
        r=browser.Reader(w,transport)
        restored=do('resume')
        assert restored['restored'] and restored['untrusted_page']['text']=='Blue'
        key=result['learned_route']
        assert do('routes')['untrusted_routes'][0]['route']==key
        denied(lambda:do('repeat',route=key))
        assert r.execute('777',dict(action='repeat',route=key),'reopen my saved route')['restored']
        assert do('routes')['untrusted_routes'][0]['visits']==2
        bodies[url]=bodies[url].replace('Shelf one','Changed')
        denied(lambda:r.execute('777',dict(action='repeat',route=key),'repeat that route'))
        assert r.execute('777',dict(action='forget',route=key),'forget this route')['forgotten']
        assert not do('routes')['untrusted_routes']
        before=len(calls)
        denied(lambda:do('resume'))
        assert calls[before:]==[url]
        assert do('back')['depth']==1
        bodies[url]='<main>'+('prefix '*800)+'visible at the end</main>'
        assert do('resume')['untrusted_page']['truncated']
        assert do('find',query='visible at the end')['untrusted_page']['found']
        for markup,kind in [('<input type=password>','login'),('<div data-sitekey="example">Verify</div>','challenge')]:
            bodies[url]=markup
            try:do('resume')
            except w.site.HumanStep as step:assert step.kind==kind
            else:raise AssertionError('Missing owner handoff')
        bodies[url]='<main>Done</main>'
        do('resume')
        r.idle=.1
        do('inspect')
        for _ in range(60):
            if r.stack is None:break
            time.sleep(.1)
        assert r.stack is None
        host='https://docs.example.org'
        url=host+'/book/'
        bodies[url]='<h1>Manual</h1><a href="/book/delete">Delete</a><a href="/book/index">Index</a>'
        assert [l['label'] for l in do('open',url=url)['untrusted_page']['links']]==['Index']
        url=host+'/latest'
        bodies[host+'/home']='<h1>Latest</h1>'
        assert do('open',url=url)['untrusted_page']['url']==host+'/home'
        url=host+'/other'
        denied(lambda:do('open',url=url))
        assert do('close')['closed'] and not r.checkpoint('777')[0].exists()
        denied(lambda:do('resume'))
    finally:r.drop()


for i in range(5 if '--repeat' in sys.argv else 1):
    with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
        check(Path(tmp),'--docker' in sys.argv)
    print('PASS',i+1,'Chromium continuity, stale refs, changed destinations, isolation and cleanup'
          if '--docker' in sys.argv else 'Browser owner and exact URL guards',flush=True)
