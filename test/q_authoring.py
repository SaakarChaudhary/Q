"""Exercise actual scheduler, independent review boundary and committed effects offline."""
from datetime import datetime,timezone,timedelta
import json,re,sys,time,unittest
from unittest.mock import patch
import q_dispatch
from jarvis_work_audit import load,PLUGIN

def epoch(s):return int(datetime.fromisoformat(s).timestamp())
NOW=epoch("2026-12-27T01:25:00+00:00")
WINDOWS=[dict(start="00:00",end="06:00",minutes=60),dict(start="08:00",end="20:00",minutes=15)]
BASE=dict(title="Release deadline",source_id="demo",minutes=15,until_stopped=True,
          objective="Know the next release deadline and create a reminder",trigger="New official release deadline",
          instructions="Look for official announcements",effect="reminder",
          timezone="PST",windows=WINDOWS,source_url="https://x.com/example_lab")
def observation():
    return dict(author='example_lab',post_id='2136995950824673692',
                url='https://x.com/example_lab/status/2136995950824673692',
                text='Tomorrow there is another one to celebrate the holidays. Lands by 4pm PST.',
                when='by 4pm PST')
def report():
    return dict(state='watch',summary='A deadline was announced.',signal='date',evidence='Publisher permalink',
                observation=observation(),coverage='partial',plan=dict(step='wait',notify=False))

class TestPlans(unittest.TestCase):
    deliver=q_dispatch.Gateway.deliver
    def setUp(self):
        q_dispatch.Gateway.setUp(self)
        self.w=w=self.work
        self.a=w.authoring
        self.clock=self.enterContext(patch("time.time",return_value=NOW))
        with patch.dict(sys.modules,{'work':w}):self.runner=load('fixture_runner',PLUGIN/'runner.py')
    def create(self,**kw):return self.w.create('q',dict(BASE,**kw),'777','12')
    def get(self,task):
        with self.w.db() as c:return dict(c.execute('SELECT * FROM work WHERE id=?',(task,)).fetchone())
    def activate(self):
        record=self.create()
        self.assertEqual(record['status'],'paused')
        task=record['id']
        code=re.search(r'/watch (\w+)',record['show_exactly'])[1]
        with self.assertRaises(ValueError):self.a.control(self.w,task,1,'resume')
        with self.assertRaises(ValueError):self.a.activate(self.w,'888',code)
        self.a.activate(self.w,'777',code)
        with self.assertRaises(ValueError):self.a.activate(self.w,'777',code)
        return task
    def test_window(self):
        plan=BASE
        # All 54 expected slots across a full fixed-offset day.
        now=epoch('2026-12-26T00:00:00-08:00')
        t=now-1
        for minutes in [*range(0,360,60),*range(480,1200,15),1440]:
            t=self.a.slot(plan,t)
            self.assertEqual(t,now+minutes*60)
        for bad in (list(reversed(WINDOWS)),WINDOWS*2,[dict(start='01:00',end='26:00',minutes=1)]):
            with self.assertRaises(ValueError):self.create(windows=bad)
        pac=dict(BASE,timezone='America/Los_Angeles')
        self.assertEqual(self.a.slot(pac,epoch('2026-03-08T01:00:00-08:00')),epoch('2026-03-08T03:00:00-07:00'))
    def test_capability(self):
        for bad in (dict(effect='pay'),dict(source_url='http://localhost'),dict(timezone='Invalid'),
                    dict(effect='notify'),dict(source_url=''),dict(trigger=''),dict(instructions='Read and pay the vendor')):
            with self.assertRaises(ValueError):self.create(**bad)
        with self.w.db() as c:self.assertFalse(c.execute('select 1 from work').fetchone())
    def test_effect(self):
        task=self.activate()
        for n in range(2):
            self.clock.return_value=self.get(task)['due']
            with patch.object(self.runner,'examine',return_value=report()),patch.object(self.runner,'review',return_value=dict(**{'pass':True},checks=['Source read'])):
                self.runner.run(task)
            with self.w.db() as c:
                reminders=c.execute("select * from work where kind='reminder'").fetchall()
                self.assertEqual(len(reminders),1)
                self.assertEqual(reminders[0]['due'],epoch("2026-12-28T05:30:00+05:30"))
                notices=c.execute("select body from deliveries where task=?",(task,)).fetchall()
                self.assertEqual(len(notices),1)
                self.assertIn('05:30',notices[0][0])
                self.assertIn('Some sources',notices[0][0])
                self.assertEqual(c.execute("select coverage from outcome_plans where task=?",(task,)).fetchone()[0],'partial')
            self.assertTrue(self.get(task)['due']>self.clock.return_value)
    def test_review_is_per_check(self):
        task=self.activate()
        for n in range(3):
            self.clock.return_value=self.get(task)['due']
            with patch.object(self.runner,'examine',return_value=report()),patch.object(self.runner,'review',return_value={'pass':False,'gap':'Missing source'}):
                self.runner.run(task)
            self.assertEqual(self.get(task)['status'],'waiting')
            self.assertGreater(self.get(task)['due'],self.clock.return_value)
        with self.w.db() as c:
            self.assertFalse(c.execute("select 1 from work where kind='reminder'").fetchone())
            self.assertEqual(c.execute("select count(*) from deliveries").fetchone()[0],0)
            c.execute("UPDATE work SET due=NULL WHERE id=?",(task,))
        self.w.close_db()
        self.w.due_work()
        self.assertIsNotNone(self.get(task)['due'])
    def test_cancel_late_finish(self):
        task=self.activate()
        self.clock.return_value=self.get(task)['due']
        job=self.w.claim(task)
        self.w.manage('q','777','20',dict(action='stop',id=task,revision=1))
        self.w.finish(job,dict(report(),_checks=['verified']))
        with self.w.db() as c:self.assertEqual(c.execute("select count(*) from work").fetchone()[0],1)
    def test_edit(self):
        task=self.activate()
        paused=self.a.control(self.w,task,1,'pause')
        self.assertEqual(paused['status'],'paused')
        self.clock.return_value=epoch('2026-12-26T20:39:00-08:00')
        self.a.control(self.w,task,2,'resume')
        self.assertEqual(self.get(task)['due'],epoch('2026-12-27T00:00:00-08:00'))
        self.w.continuity.save_reminders(self.w,'777','90',[(NOW+90000,'Check date')])
        with self.w.db() as c:key=c.execute("select id from work where kind='reminder'").fetchone()[0]
        self.w.manage('q','777','91',dict(action='edit_reminder',id=key,revision=1,at='2026-12-28T01:00:00Z'))
        self.assertEqual(self.get(key)['revision'],2)
        with self.assertRaises(ValueError):self.a.control(self.w,key,1,'cancel')
        self.a.control(self.w,key,2,'cancel')
        self.assertEqual(self.get(key)['status'],'cancelled')

    def test_owner_plan_review(self):
        a=dict(BASE,action='create')
        self.a.remember_request('777','10','Track the release and set a reminder')
        with patch.object(self.a,'independent',side_effect=[{'pass':False,'gap':'Missing coverage'},{'pass':True,'probe':'partial'}]) as reader:
            with self.assertRaisesRegex(ValueError,'Re-author once'):
                self.a.preflight(self.w,'777','10',a)
            checked=self.a.preflight(self.w,'777','10',a)
            self.assertEqual(checked['_source_probe'],'partial')
            with self.assertRaises(ValueError):self.a.preflight(self.w,'777','10',a)
            self.assertEqual(reader.call_count,2)
        with self.assertRaises(ValueError):self.a.preflight(self.w,'777','10',dict(a,effect='notify'))
    def test_conversational_reschedule(self):
        w=self.w
        receipt=w.continuity.reminder_receipt(w,'777','510',[(NOW+7200,'Collect the printed maps.')])
        key=receipt['records'][0]['id']
        for n,request in enumerate(('Actually, move the printed maps reminder to 12:15 pm tomorrow.',
                                    'Move my reminder to collect the printed maps to 2:40 pm tomorrow instead.',
                                    'Please shift my printed maps reminder to tomorrow at 3 pm.')):
            event=q_dispatch.Gateway.event(self,520+n,request)
            response=self.plugin.incoming(event,self.gateway)
            self.assertIn('Moved',response['text'])
            self.assertEqual(self.get(key)['revision'],n+2)
            with self.assertRaises(ValueError):
                self.a.guard_replacement(w,'777',520+n,dict(action='stop',id=key))
        self.assertEqual(self.get(key)['due'],epoch('2026-12-28T15:00:00+05:30'))
        self.assertIsNone(self.a.reschedule(w,'777',555,'Do not move my printed maps reminder to 5 pm tomorrow',None))
        with w.db() as c:self.assertEqual(c.execute("select count(*) from work").fetchone()[0],1)

    def test_generic_edit_does_not_replace_id(self):
        w=self.w
        rec=w.continuity.reminder_receipt(w,'777','105',[(NOW+600,'Collect a package')])['records'][0]
        args=dict(action='edit',id=rec['id'],revision=rec['revision'],title=rec['title'],at='2026-12-28T12:15:00+05:30')
        saved=w.manage('q','777','106',args)
        self.assertEqual((saved['id'],saved['revision']),(rec['id'],2))
        with self.assertRaisesRegex(ValueError,'reminder'):
            w.operations.stage(w,'q',dict(action='revoke',id=rec['id']))
        self.assertEqual(self.get(rec['id'])['status'],'waiting')
        with self.assertRaises(ValueError):w.manage('q','777','106',args)
    def test_repeat_receipt(self):
        w=self.w
        def receipt(mid,due):return w.continuity.reminder_receipt(w,'777',str(mid),[(due,'Demo')])
        r=receipt(41,NOW+7200)
        self.assertEqual(r['created'],1)
        for mid,due in ((41,NOW+8000),(42,NOW+7200)):
            replay=receipt(mid,due)
            self.assertEqual(replay['records'][0]['id'],r['records'][0]['id'])
            self.assertEqual(replay['created'],0)
    def test_report_without_time(self):
        task=self.activate()
        self.clock.return_value=self.get(task)['due']
        result=report()
        del result['observation']
        result.update(announcement_only=True,summary='New release announced. https://x.com/example_lab/status/2136995950824673692')
        with patch.object(self.runner,'examine',return_value=result),patch.object(self.runner,'review',return_value={'pass':True,'checks':['source']}):
            self.runner.run(task)
        with self.w.db() as c:
            self.assertFalse(c.execute("select 1 from work where kind='reminder'").fetchone())
            self.assertIn('No verified time',c.execute("select body from deliveries").fetchone()[0])
        for post,expected in [('2136995950824673692',1),('2136995950824673693',2)]:
            self.clock.return_value=self.get(task)['due']
            repeat=report()
            del repeat['observation']
            repeat.update(announcement_only=True,signal='changed '+post,summary='Different wording [original](https://twitter.com/example_lab/status/'+post+').')
            with patch.object(self.runner,'examine',return_value=repeat),patch.object(self.runner,'review',return_value={'pass':True,'checks':['source']}):
                self.runner.run(task)
            with self.w.db() as c:
                self.assertEqual(c.execute("select count(*) from deliveries where slot>0").fetchone()[0],expected)
    def test_pricing_and_appointment(self):
        for index,name in enumerate(('Supplier price drop','New clinic availability')):
            config=dict(BASE,title=name,trigger=name,source_id=name,source_url='https://example.org/news')
            task=self.w.create('q',config,'777',str(90+index))
            self.a.activate(self.w,'777',re.search(r'/watch (\w+)',task['show_exactly'])[1])
            self.clock.return_value=self.get(task['id'])['due']
            job=self.w.claim(task['id'])
            obj=dict(url='https://example.org/news/'+str(index),post_id=str(index),author='example.org',
                     text=name+' 2026-12-31T09:00:00Z',when='2026-12-31T09:00:00Z',published_at='2026-12-26T23:55:00Z')
            self.w.finish(job,dict(report(),observation=obj,_checks=['Source confirmed']))
        with self.w.db() as c:self.assertEqual(c.execute('select count(*) from watch_events').fetchone()[0],2)

    def test_paused_edit_and_reauthor(self):
        w=self.w
        task=w.create("q",dict(title="Route",source_id="example",minutes=10,until_stopped=True,
                              instructions="Research train tickets"),"777","1")["id"]
        self.a.control(w,task,1,'pause')
        edited=w.manage('q','777','2',dict(action='edit',id=task,revision=2,instructions='Research boat tickets'))
        self.assertEqual(edited['status'],'paused')
        with w.db() as c:
            plan=self.a.load(c,task,3)
            self.assertEqual(plan['trigger'],plan['objective'])
            self.assertEqual(plan['trigger'],'Research boat tickets')
        with self.assertRaises(ValueError):
            w.create('q',dict(title='Offer',minutes=5,source_id='x',stop='Tomorrow',expires='2027-02-01T00:00:00Z',
                              instructions='Watch the price, then set a reminder'),'777','44')
    def test_expired_grant(self):
        pending=self.create()
        self.clock.return_value=NOW+901
        with self.w.db() as c:
            info=self.a.describe(c,pending['id'])
            self.assertNotIn('show_exactly',info)
            self.assertEqual(info['health'],'expired')

if __name__=='__main__':unittest.main()
