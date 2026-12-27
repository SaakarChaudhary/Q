"""Real SQLite, dispatch and scheduler with synthetic provider evidence, simulated time and no network."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import random,json,re,sys,time,shutil,tempfile,os
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load

CASES=['Train fare below the budget','Hotel cancellation window','Clinic appointment availability',
       'Product restock','Conference registration','Contract renewal deadline',
       'Workshop registration opens','Package pickup slot','Flight schedule changes','University admissions',
       'Venue availability','Supplier quote validity']
def run(seed):
    rng=random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)), \
          patch('socket.socket.connect',side_effect=AssertionError('network')), \
          patch('subprocess.Popen',side_effect=AssertionError('provider')),patch('time.time') as clock:
        start=1798420000
        clock.return_value=start
        h=Path(tmp)/'.hermes'
        profile=h/'profiles/q'
        profile.mkdir(parents=True)
        (profile/'config.yaml').touch()
        (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
        shutil.copytree(PLUGIN,h/'jarvis-work')
        w=load('workflow_fixture',h/'jarvis-work/work.py')
        with patch.dict(sys.modules,{'work':w}):runner=load('work_runner',PLUGIN/'runner.py')
        def get(task):
            with w.db() as c:return dict(c.execute('SELECT * FROM work WHERE id=?',(task,)).fetchone())
        try:
            pool=list(CASES)
            rng.shuffle(pool)
            for i,title in enumerate(pool):
                anchor=str(i+1)
                source='https://example.org/topic/'+anchor
                tz=rng.choice(['PST','Europe/Berlin','Asia/Kolkata','Asia/Tokyo','America/New_York'])
                begin=rng.randrange(1,18)
                interval=rng.choice([5,10,15,20,30])
                windows=[dict(start=f'{begin:02}:00',end=f'{begin+5:02}:00',minutes=interval)]
                args=dict(title=title,source_id='watch'+anchor,instructions='Read the publisher for '+title,
                          minutes=interval,until_stopped=True,source_url=source,trigger=title,
                          effect='reminder',timezone=tz,windows=windows)
                record=w.create('q',args,'777',anchor)
                task=record['id']
                assert not w.claim(task)
                w.authoring.activate(w,'777',re.search(r'/watch (\w+)',record['show_exactly'])[1])
                for attempt in range(rng.randint(2,4)):
                    clock.return_value=get(task)['due']
                    assert w.authoring.allowed(args,clock.return_value)
                    job=w.claim(task)
                    assert job
                    w.finish(job,w.outcomes.hold(job,'Cannot verify event yet'))
                    assert get(task)['status']=='waiting' and get(task)['due']>clock.return_value
                clock.return_value=get(task)['due']
                due=clock.return_value+rng.randint(4,8)*86400
                posted=datetime.fromtimestamp(clock.return_value-120,timezone.utc).isoformat()
                when=datetime.fromtimestamp(due,timezone.utc).isoformat()
                obs=dict(author='publisher',post_id=anchor,url=source+'/announce',published_at=posted,
                         text=title+' by '+when,when='by '+when)
                result=dict(state='done',summary='New announcement',signal='new',evidence=source,
                            observation=obs,coverage=rng.choice(['partial','full']))
                with patch.object(runner,'examine',return_value=result),patch.object(runner,'review',return_value={'pass':True,'checks':['source']}):
                    runner.run(task)
                with w.db() as c:
                    found=c.execute('select * from watch_events where due=? and purpose=?',(due,title.casefold())).fetchone()
                    assert found and found['revision']==1
                    rid=found['reminder_id']
                w.close_db()
                assert get(rid)['status']=='waiting'
                repeat=get(task)['due']
                clock.return_value=repeat
                w.finish(w.claim(task),dict(result,_checks=['source']))
                with w.db() as c:
                    assert c.execute("select count(*) from deliveries where task=? and status='queued' and body like '%Private reminder%'",(task,)).fetchone()[0]==1
                w.authoring.control(w,rid,1,'edit',due=due+60)
                assert get(rid)['due']==due+60
                w.authoring.control(w,rid,2,'cancel')
                w.manage('q','777',anchor,dict(action='stop',id=task,revision=1))
                assert get(task)['status']==get(rid)['status']=='cancelled'
                other=w.create('q',dict(title='Research '+title,instructions='Compare alternatives for '+title,
                              source_id='research'+anchor),'777',str(100+i))['id']
                w.finish(w.claim(other),dict(state='done',summary='Comparison ready',signal='ok',evidence='Two fixture sources',_checks=['read']))
                assert get(other)['status']=='completed'
            with w.db() as c:
                assert c.execute("select count(*) from work where status in ('waiting','running','paused')").fetchone()[0]==0
                assert c.execute("select count(*) from work").fetchone()[0]==3*len(CASES)
        finally:w.close_db()

if __name__=='__main__':
    seeds=[int(x) for x in sys.argv[1:]] or [37,73]
    for seed in seeds:run(seed)
    print('PASS',len(CASES)*len(seeds),'randomized workflows and',len(CASES)*len(seeds)*3,'durable records')
