"""Synthetic consent checks. No login, network access or real delivery."""
from pathlib import Path
from unittest.mock import patch
import json,shutil,tempfile,time
from jarvis_work_audit import PLUGIN,load

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)):
    root=Path(tmp)/'.hermes'
    home=root/'profiles/q'
    (home/'space-state').mkdir(parents=True)
    (home/'config.yaml').touch()
    (root/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    shutil.copytree(PLUGIN,root/'jarvis-work')
    w=load('fixture',root/'jarvis-work/work.py')
    h=w.component('handoff')
    a=w.component('app_connections')
    assert a.command('Connect X')==('connect','twitter')
    assert a.command('log in to Google')==('connect','googlesuper')
    for host in ('accounts.google.com','google.com','x.com','example.org:80','localhost',
                 'a.local','evil.example/?code=something','one.example\nother.example'):
        assert not h.allowed(host)
    site='https://portal.example'
    url=site+'/reports'
    stamp=int(time.time())
    task=h.defer_read(w,'777','91',url,'Summarize portal.example reports',w.site.HumanStep(site,'challenge'))
    with w.db() as c:
        row=c.execute("select * from work where id=?",(task,)).fetchone()
        assert row and row['status']=='blocked' and not row['approved']
        row=c.execute('select * from q_handoffs').fetchone()
        key=row['id']
        assert h.request(w,c,site,stamp)==key
    button=w.delivery()
    assert button['task']==row['notice'] and button['target']=='777'
    assert not w.delivery()
    widgets=w.component('widgets')
    (home/'.env').write_text('TELEGRAM_BOT_TOKEN=123:dummy')
    def send(token,method,data):
        payload=json.loads(data)
        url=payload['reply_markup']['inline_keyboard'][0][0]['web_app']['url']
        assert url.endswith('/q-app/'+key) and 'portal.example' not in url
        return {'ok':True,'result':dict(payload,message_id=5,chat=dict(type='private',id=777),
                                      **{'from':dict(id=123,is_bot=True)})}
    with patch.object(widgets,'_post',side_effect=send) as post:
        assert h.button(w,button)==('accepted','5')
        assert h.button(w,button)==('accepted','5')
        post.assert_called_once()
    path,signal=h.paths(w,key)
    assert json.loads(path.read_text())==dict(host='portal.example',kind='mac',expires=row['expires'],id=key)
    assert h.sweep(w,True) is None
    signal.write_text(json.dumps(dict(id='wrong',requested=stamp)))
    assert h.sweep(w,True) is None
    signal.write_text(json.dumps(dict(id=key,requested=row['created'])))
    assert h.sweep(w,True)['host']=='portal.example'
    assert not h.sweep(w,True)
    w.close_db()
    assert not h.sweep(w,True)
    with patch.object(w.site,'generation',return_value=1),patch.object(w.site,'prune'):
        w.resume.resume_connected(w)
        w.resume.resume_connected(w)
    assert not path.exists() and not signal.exists()
    with w.db() as c:
        assert c.execute("select status from work where id=?",(task,)).fetchone()[0]=='waiting'
        assert c.execute("select count(*) from journal where event='site_resume'").fetchone()[0]==1
        new=h.request(w,c,'https://second.example',stamp)
    path,signal=h.paths(w,new)
    with patch.object(h.time,'time',return_value=stamp+3601):
        assert not h.sweep(w,True) and not path.exists()
    task=h.defer_read(w,'777','92','https://third.example/items','Summarize https://third.example/items',
                      w.site.HumanStep('https://third.example','login'))
    with w.db() as c:
        key=c.execute("SELECT id FROM q_handoffs WHERE host='third.example'").fetchone()[0]
        c.execute("UPDATE work SET status='cancelled' WHERE id=?",(task,))
    path,signal=h.paths(w,key)
    signal.write_text(json.dumps(dict(id=key,requested=int(time.time()))))
    assert not h.sweep(w,True) and not path.exists()
    assert 'private form button' in h.interactive(w,'open my private form at https://portal.example/application on my Mac')
    with w.db() as c:
        ref=c.execute('SELECT id FROM q_handoff_pages WHERE mode="form"').fetchone()[0]
    _,signal=h.paths(w,ref)
    signal.write_text(json.dumps(dict(id=ref,requested=int(time.time()))))
    message=h.sweep(w,True)
    assert message['path']=='/application' and message['mode']=='form'
    assert h.sweep(w,True) is None
    assert 'sign-in button' in h.interactive(w,'let me sign in to https://sample.example/login')
    assert 'Cancelled' in h.interactive(w,'cancel the login request for sample.example')
    w.close_db()
    print('PASS private handoff, scope, consent, expiry, restart, replay and one-time resume')
