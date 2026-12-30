"""Persistent outbox fault tests. Nothing leaves the fixture."""
import json,shutil,tempfile
from pathlib import Path
from unittest.mock import Mock,patch
from jarvis_work_audit import PLUGIN,load

def run(root):
    h=root/'.hermes'
    shutil.copytree(PLUGIN,h/'jarvis-work')
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    def restart():
        return load('retry_work',h/'jarvis-work/work.py')
    w=restart()
    now=[1800000000]
    def stage(subject,**extra):
        a=dict(action='email',account='a@example.org',to='b@example.org',subject=subject,body='Hello',**extra)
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
        def mailbox(account,*,fresh=False):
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
        for mode,expected,step,used in (
                ("offline",("expired",None),"review",0),
                ("read-error",("uncertain","sent123"),"uncertain",1),
                ("mismatch",("uncertain",None),"uncertain",1),
                ("interrupted",("uncertain",None),"uncertain",1)):
            task=w.create("q",dict(title=mode,instructions=mode,source_id=mode,target=1,metric="sent"),"777","1")["id"]
            source=f"https://{mode}.example/jobs"
            with w.db() as c:
                w.goals.insert(c,task,dict(label=mode,source=source),"candidate",None,now[0])
            key=stage(mode,task=task,employer=mode)
            tick("read-error" if mode=="read-error" else "offline")
            with w.db() as c:
                assert c.execute("SELECT 1 FROM mail_retries WHERE approval=?",(key,)).fetchone()
                c.execute("INSERT INTO job_cases VALUES(?,?,?,?,'sending',NULL,NULL,?,NULL)",(key,task,mode,source,now[0]))
                c.execute("INSERT INTO job_writes VALUES(?,?,?,?,?,'email')",(key,task,mode,source,now[0]))
                c.execute("UPDATE approvals SET expires=? WHERE id=?",(now[0]+1,key))
                if mode=="interrupted":
                    c.execute("UPDATE approvals SET state='sending' WHERE id=?",(key,))
                if mode=="mismatch":
                    c.execute("UPDATE mail_retries SET payload_hash='different' WHERE approval=?",(key,))
            before=len(sent)
            now[0]+=301
            tick("ok")
            tick("ok")
            assert state()==expected and len(sent)==before,(mode,state(),len(sent))
            with w.db() as c:
                assert not c.execute("SELECT 1 FROM mail_retries WHERE approval=?",(key,)).fetchone()
                assert c.execute("SELECT changed FROM approvals WHERE id=?",(key,)).fetchone()[0]==now[0]-301
                assert w.goals.committed(c,task)==used
                assert c.execute("SELECT count(*) FROM job_writes WHERE id=?",(key,)).fetchone()[0]==used
                assert c.execute("""SELECT t.state,i.stage,j.stage FROM goal_attempts t
                    JOIN goal_items i USING(task,identity) JOIN job_cases j ON j.id=t.approval
                    WHERE t.approval=?""",(key,)).fetchone()[:]==(step,)*3
        print("PASS Expiry releases only proven unsent capacity. Verification and interrupted sends stay reserved without replay")
with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)),patch('socket.socket.connect',side_effect=AssertionError):
    run(Path(tmp))
