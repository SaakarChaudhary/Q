"""Synthetic owner requests, real task claims, review, delivery receipts and restart."""
from datetime import datetime
import json
from pathlib import Path
import shutil,sys,tempfile,time
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load

now=int(datetime.fromisoformat('2030-02-01T18:00:00+00:00').timestamp())
trip=dict(number='6E12',origin='DEL',destination='BOM',departure='2030-02-02T01:30:00+05:30')
with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)),patch('time.time',return_value=now) as clock:
    h=Path(tmp)/'.hermes'
    shutil.copytree(PLUGIN,h/'jarvis-work')
    (h/'profiles/q').mkdir(parents=True)
    (h/'profiles/q/config.yaml').touch()
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    w=load('fixture',h/'jarvis-work/work.py')
    with patch.dict(sys.modules,{'work':w}):runner=load('runner_fixture',h/'jarvis-work/runner.py')
    def run(i,goal,extra,*,verified=True,accept=True,request=None):
        w.plus.remember('777',i,request or goal)
        task=w.create('q',dict(title=goal,instructions=goal,source_id='test'+str(i)),'777',str(i))
        result=dict(state='done',summary='Requested information is available.',signal='ok',evidence='Source confirms 6E12 DEL BOM '+trip['departure'],
                    plan=dict(step='finish'),follow_up=extra)
        report={'pass':True,'checks':['Result independently confirmed'],'follow_up_verified':verified}
        with patch.object(runner,'examine',return_value=result),patch.object(runner,'review',return_value=report):
            runner.run(task['id'])
        msg=w.delivery()
        assert msg and msg['task']==task['id'],msg
        if accept:w.record_delivery(msg,'accepted',str(i))
        return msg
    for n,(goal,kind,text) in enumerate([
        ('Compare quotes','prepared','The annual difference is 120.'),
        ('Find a venue','ask','Should I prepare the booking request?'),
        ('Review the build','prepared','Regression check passed on the second run.')],1):
        extra=dict(kind=kind,text=text)
        assert text in run(n,goal,extra)['body']
    assert text not in run(4,'Review the project',extra,verified=False)['body']
    assert text not in run(5,'Review the sprint',extra,request='Review the sprint, nothing else')['body']
    flight=dict(kind='flight',**trip)
    run(6,'Find a hotel',flight)
    run(7,'Check my flight time',dict(flight,origin='XYZ'))
    run(8,'Check my flight itinerary',flight,request='Check my flight itinerary, no tracking')
    msg=run(9,'Get my flight details',flight,accept=False)
    w.plus.process(w)
    with w.db() as c:
        assert c.execute("SELECT count(*) FROM task_plus").fetchone()[0]==1
        assert not c.execute("SELECT 1 FROM work WHERE source LIKE 'plus:%'").fetchone()
    w.record_delivery(msg,'accepted','99')
    w.close_db()
    w.plus.process(w)
    w.plus.process(w)
    with w.db() as c:
        child=c.execute("SELECT * FROM work WHERE source LIKE 'plus:%'").fetchone()
        assert child and child['status']=='waiting' and child['expires']>now and not child['approved']
    confirm=w.delivery()
    assert '6E12' in confirm['body']
    w.record_delivery(confirm,'accepted','100')
    run(10,'Find my flight itinerary',flight)
    w.plus.process(w)
    assert w.delivery() is None
    with w.db() as c:assert c.execute("SELECT count(*) FROM work WHERE source LIKE 'plus:%'").fetchone()[0]==1
    def cycle(status):
        with w.db() as c:clock.return_value=c.execute('select due from work where id=?',(child['id'],)).fetchone()[0]
        record=dict(number='6E12',origin='DEL',destination='BOM',date='2030-02-02',status=status,
                    source='https://airline.example/status',evidence='6E12 DEL BOM 2030-02-02 '+status)
        with patch.object(runner,'public_review',return_value=record) as read:
            runner.run(child['id'])
        assert read.called and all('Requested information' not in call.args[0] for call in read.call_args_list)
        return w.delivery()
    assert not cycle('scheduled')
    notice=cycle('delayed')
    assert notice and 'Delayed' in notice['body'],notice
    w.record_delivery(notice,'accepted','101')
    assert not cycle('delayed')
    assert w.plus.stop(w,'777','stop tracking 6E12')
    with w.db() as c:assert c.execute('select status from work where id=?',(child['id'],)).fetchone()[0]=='cancelled'
    w.close_db()
    print('PASS next steps across tasks, opt-out, delivery gate, one bounded flight, silent baseline, change and cancellation')

    clock.return_value=now
    w.plus.remember('777','21','Prepare for my meeting')
    link=dict(kind='calendar',id='synthetic',account='example@example.org',baseline='initial')
    meeting=w.create('q',dict(title='Prepare for my meeting',instructions='Prepare for this meeting',
           source_id='meeting',links=[link]),'777','21')
    event=dict(id=link['id'],status='confirmed',start=dict(dateTime=trip['departure']))
    def meeting_result(row):
        w.plus.calendar_baseline(w,row,[event],now)
        return dict(state='done',summary='Agenda ready.',signal='agenda',evidence='Calendar item verified',
                    follow_up={'kind':'calendar'})
    with patch.object(runner,'examine',side_effect=meeting_result),patch.object(runner,'review',
            return_value={'pass':True,'checks':['Event ID matches'],'follow_up_verified':True}):
        runner.run(meeting['id'])
    w.record_delivery(w.delivery(),'accepted','201')
    w.plus.process(w)
    msg=w.delivery()
    assert msg and 'stop tracking event' in msg['body'],msg
    w.record_delivery(msg,'accepted','202')
    with w.db() as c:
        cal=c.execute("select id,due from work where source like 'plus:calendar:%'").fetchone()
    clock.return_value=cal[1]
    with patch.object(w.connected,'google_calendar',return_value=dict(event,status='cancelled')) as api:
        runner.run(cal[0])
        api.assert_called_once_with(link['account'],link['id'])
    assert 'was cancelled' in w.delivery()['body']
    with w.db() as c:
        assert c.execute('select status from work where id=?',(cal[0],)).fetchone()[0]=='completed'
    w.close_db()
    print('PASS one confirmed event, scoped read and stop on cancellation')

    if '--docker' in sys.argv:
        clock.return_value=now
        computer=w.component('computer')
        w.plus.remember('777','33','Find my boarding pass')
        def call(**kw):
            return json.loads(computer.handle(w,lambda:('q','777','33'),kw))
        code="""from reportlab.pdfgen.canvas import Canvas
p=Canvas('fixture.pdf')
p.drawString(40,700,'SYNTHETIC TEST ONLY BOARDING PASS 6E 45 DEL BOM 02 FEB 2030 01:30')
p.save()"""
        created=call(action='run',code=code)
        assert created.get('saved'),created
        send=call(action='deliver',path='fixture.pdf',flight=dict(trip,number='6E45'))
        assert 'tracking' in send,send
        doc=w.delivery()
        w.record_delivery(doc,'accepted','303')
        w.plus.process(w)
        notice=w.delivery()
        assert notice and '6E45' in notice['body'],notice
        print('PASS PDF text checked inside offline container and linked after delivery')
