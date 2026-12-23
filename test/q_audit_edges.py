"""Regression audit. Synthetic private owner and fake clock. No network, provider, or delivery."""
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace as Obj
import asyncio
import json
import shutil
import sys
import tempfile
from jarvis_work_audit import PLUGIN, load

findings=[]
def check(name,condition,actual):
    print("PASS" if condition else "GAP ",name,"|",actual)
    if not condition:findings.append(name)

def run(folder,clock):
    root=folder/'.hermes'
    profile=root/'profiles/q'
    profile.mkdir(parents=True)
    (profile/'config.yaml').touch()
    (root/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    shutil.copytree(PLUGIN,root/'jarvis-work')
    p=load('offline',PLUGIN/'__init__.py')
    p.wake_work=lambda:None
    w=p.work
    anchor=['1']
    p.identity=lambda:('q','777',anchor[0])
    def call(action,**kw):
        return json.loads(p.handle(dict(action=action,**kw)))
    def make(title,**kw):
        return call('start_goal',title=title,instructions=title,**kw)['id']
    def status(key):return call('get',id=key)
    def date(n):return datetime.fromtimestamp(clock[0]+n,timezone.utc).isoformat()
    done=dict(state='done',summary='Original report',evidence='Verified record',signal='first')
    a=make('Draft a one-page outline')
    job=w.claim(a)
    correction=call('edit',id=a,revision=1,instructions='Review only the outline',at=date(3*86400))
    w.finish(job,done.copy())
    state=status(a)
    check('Reschedule beyond default window fences the old worker',
          state['revision']==2 and state['summary']!='Original report',
          [correction.get('error'),state['status'],state['summary']])
    b=make('Compare rail schedules')
    clock[0]+=12
    anchor[0]='2'
    again=make('Compare rail schedules')
    check('Open one-off restated on next turn is reused',b==again, 'same task' if b==again else 'two task IDs')
    weekly=dict(minutes=10080,until_stopped=True,mode='each')
    d=make('Review the studio schedule',**weekly)
    anchor[0]='3'
    check('Recurring request deduplicates',d==make('Review the studio schedule',**weekly),'second turn')
    site='https://studio.example'
    job=w.claim(d)
    with w.db() as c:
        assert w.resume.pause(w,c,d,1,w.site.HumanStep(site,'login'),clock[0],job['claim'])
    generation=[0]
    def connect(*a,**kw):generation[0]=1
    with patch.object(w.site,'prune'),patch.object(w.site,'generation',side_effect=lambda *a:generation[0]),patch.object(w.site,'connect',side_effect=connect) as provider:
        w.resume.resume_connected(w)
        check('Ongoing routine discovers newly available login',d in w.due_work(),[provider.call_count,status(d)['status']])
        generation[0]=1
        w.resume.resume_connected(w)
        check('Session refresh resumes the same task',d in w.due_work(),status(d)['status'])
    test=make('Weekly price report',**weekly)
    job=w.claim(test)
    fail=dict(state='blocked',temporary=True,summary='Temporary outage',signal='outage',evidence='Read timed out')
    w.finish(job,fail)
    clock[0]+=40
    w.finish(w.claim(test),done.copy())
    check('Routine recovers without phase drift',w.timestamp(status(test)['due'])==job['due']+604800,status(test)['due'])
    k=make('Compare archives')
    for i in range(2):
        job=w.claim(k)
        w.finish(job,dict(state='blocked',summary='Source offline',signal='blocked',evidence='Partial',
                          plan=dict(step='ask',blocker='missing_source',failed_route='web')))
        clock[0]+=100
    check('Repeated missing-source blocker stays scheduled when alternatives remain',
          status(k)['status']=='waiting',status(k)['status'])
    docs=[dict(source='previous Telegram reply',text='Orion listed the role in Mumbai. Vega requested 9 years.')]
    with patch.dict(sys.modules,{'hermes_constants':None}):
        try:ans=p.memory.answer(w,'How many years did Orion want?',docs)
        except ImportError:ans=None
        check('One company cannot inherit another company’s number',ans is None,ans)
    probe='What was the meeting time and then call Sam?'
    check('Mixed task cannot enter history-only reply route',not p.memory.can_answer(w,probe),p.memory.can_answer(w,probe))
    p.memory.remember('777','650','orchard',[])
    p.memory.associate(w,'777','650','past answer','A warm day.')
    clock[0]+=3600
    with patch('time.monotonic',return_value=100000000000):
        p.memory.refresh(w)
        rows=p.memory.records(w,'777','700')
        check('Expired short-term answer is excluded from recall',not any('A warm day.' in d[2] for d in rows),'aged by one hour')
        check('Expired short-term answer removed from process memory',('777','650') not in p.memory._related,('777','650') in p.memory._related)
    # A negative adapter outcome must not be classified as a handled answer.
    src=Obj(platform=Obj(value='telegram'),chat_type='dm',chat_id='777',user_id='777',profile='q',is_bot=False)
    event=Obj(source=src,internal=False,message_id='715',reply_to_message_id=None,
              reply_to_is_own_message=False,text='What time is it?')
    transport=Obj(send=AsyncMock(side_effect=ConnectionRefusedError('no connection established')))
    gw=Obj(_delivery_adapter_for=lambda src:transport,_is_user_authorized_for_source=lambda *a,**kw:True)
    decision=asyncio.run(p.dispatch_turn(event,gw))
    check('A failed Telegram connection does not swallow the answer',
          (decision or {}).get('action')!='skip',decision)
    # A fast answer should not take precedence over a distinct pending request.
    text='How many boxes did Orion need and then call Sam?'
    p.memory.remember('777','719','Orion boxes',[])
    p.memory.associate(w,'777','719','past answer','Orion needed 10 boxes and Sam was the person to call.')
    event=Obj(source=src,internal=False,message_id='720',reply_to_message_id=None,
              reply_to_is_own_message=False,text=text)
    transport.send=AsyncMock(return_value=Obj(success=True,message_id='721'))
    decision=asyncio.run(p.dispatch_turn(event,gw))
    check('The historical fact does not consume a second instruction',
          (decision or {}).get('action')!='skip',[decision,transport.send.await_count])
    # Distinct criteria and explicit deadlines must survive deduplication.
    a=make('Find suppliers',criteria=['Include lead times'])
    b=make('Find suppliers',criteria=['Include warranty terms'])
    check('Different acceptance criteria remain independent',a!=b,'two sets of criteria')
    bounded=make('Check departure time',expires=date(1200))
    err=call('edit',id=bounded,revision=1,at=date(86400))
    check('Reschedule preserves an explicit deadline','error' in err and status(bounded)['revision']==1,'deadline conflict')
    # A changed effective deadline must be tied to the edited occurrence.
    later=make('Read shipping dates')
    edit=call('edit',id=later,revision=1,at=date(3*86400))
    check('Default deadline follows new occurrence',edit.get('expires')==date(4*86400),edit.get('expires'))
    docs=[dict(source='previous Telegram reply',text='Orion listed a role while Vega requested 9 years.')]
    check('Contrast does not transfer numbers between two subjects',
          p.memory.answer(w,'How many years did Orion want?',docs) is None,'two subjects')
    exact=make('Match openings',target=5,metric='applications',unit='employers',parallel=True,
               allow_proposals=['web_form'],criteria=['First check'],expires=date(1800))
    before=status(exact)
    corrected=call('edit',id=exact,revision=1,criteria=['Employer pay evidence','Hold uploads'],
                   instructions='Verify employer evidence first',at=date(2),target=5,unit='employers',metric='applications')
    after=status(exact)
    check('Updating eligibility on an existing goal retains its deadline, count and exact action scope',
          corrected.get("revision")==2 and after["expires"]==before["expires"] and
          after["quantity"]["target"]==5 and after["outcome"]["contract"]["criteria"]==['Employer pay evidence','Hold uploads']
          and after["planning"]["allowed_previews"]==["web_form"],corrected.get("error","updated"))
    for changes in (dict(allow_proposals=["email"]),dict(criteria=[""]),dict(metric="sent"),dict(unit="messages")):
        denied=call("edit",id=exact,revision=2,**changes)
        assert "error" in denied and status(exact)["revision"]==2
    w.close_db()

if __name__=='__main__':
    clock=[1800000000]
    with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)),patch('time.time',side_effect=lambda:clock[0]),patch('socket.socket.connect',side_effect=AssertionError),patch('subprocess.Popen',side_effect=AssertionError):
        run(Path(tmp),clock)
    print(len(findings),'open checks')
    sys.exit(bool(findings))
