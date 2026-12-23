"""Persistent outbox fault tests. Nothing leaves the fixture."""
import json,shutil,tempfile
from pathlib import Path
from unittest.mock import Mock,patch
from jarvis_work_audit import PLUGIN,load

def run(root):
    h=root/'.hermes'
    shutil.copytree(PLUGIN,h/'jarvis-work')
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    def restart():
        return load('retry_work',h/'jarvis-work/work.py')
    w=restart()
    now=[1800000000]
    def stage(subject):
        a=dict(action='email',account='a@example.org',to='b@example.org',subject=subject,body='Hello')
        offer=w.operations.stage(w,'q',a)
        with w.db() as c:
            assert w.operations.confirm(w,c,'q',offer['show_exactly'],'12','approve')
        return offer['id']
    def state():
        with w.db() as c:
            return c.execute("SELECT state,receipt FROM approvals WHERE id=?",(key,)).fetchone()[:]
    def tick(kind):
        nonlocal w
        w=restart()
        def multi(tool,items):
            assert tool=='GOOGLESUPER_SEND_EMAIL'
            sent.append(items)
            if kind=='unknown':raise TimeoutError()
            return dict(results=[dict(response=dict(successful=True,data=dict(id='sent123')))])
        def mailbox(account):
            if kind=='offline':raise TimeoutError()
            return Mock(multi=multi),'a'
        def read(mail,acct,ref,thread):
            assert ref=='sent123'
            if kind=='read-error':raise TimeoutError()
            return [dict(messageId=ref,to='b@example.org',subject=sent[-1][0][1]['subject'],
                         labelIds=['SENT'],messageText='Hello')]
        with patch.object(w.connected,'mailbox',side_effect=mailbox),patch.object(w.connected,'read',side_effect=read):
            w.operations.process(w)
    sent=[]
    with patch('time.time',side_effect=lambda:now[0]):
        key=stage('Recover')
        tick('offline')
        now[0]+=29
        tick('ok')
        assert not sent and state()==('ready',None)
        now[0]+=1
        tick('offline')
        now[0]+=120
        tick('ok')
        tick('ok')
        assert state()==('verified','sent123') and len(sent)==1
        print('PASS Two outages, restarts and eventual recovery produce exactly one submission')
        key=stage('Reconcile')
        tick('read-error')
        assert state()==('ready',None)
        now[0]+=30
        tick('ok')
        assert state()==('verified','sent123') and len(sent)==2
        print('PASS Failed Sent check retries only the receipt read after restart')
        key=stage('Ambiguous')
        tick('unknown')
        now[0]+=600
        tick('ok')
        assert state()==('uncertain',None) and len(sent)==3
        print('PASS Timeout during provider submission cannot trigger a duplicate')
        key=stage('Cancel')
        tick('offline')
        w.operations.stage(w,'q',dict(action='revoke',id=key))
        now[0]+=180
        tick('ok')
        assert state()[0]=='cancelled' and len(sent)==3
        key=stage('Down')
        for delay in (0,30,120,300):
            now[0]+=delay
            tick('offline')
        now[0]+=600
        tick('ok')
        assert state()==('held',None) and len(sent)==3
        print('PASS Cancellation and exhausted retries stop automatically')
with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)),patch('socket.socket.connect',side_effect=AssertionError):
    run(Path(tmp))
