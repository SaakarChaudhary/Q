"""Offline owner ledger and mocked Telegram document transport."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import Mock,patch
from jarvis_work_audit import PLUGIN,load

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)),patch('time.time',return_value=1896199200):
    home=Path(tmp)/'.hermes'
    shutil.copytree(PLUGIN,home/'jarvis-work')
    profile=home/'profiles/q'
    profile.mkdir(parents=True)
    (profile/'config.yaml').touch()
    (profile/'.env').write_text('TELEGRAM_BOT_TOKEN=fixture')
    (home/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    w=load('fixture',home/'jarvis-work/work.py')
    with patch.dict(sys.modules,{'work':w}):
        runner=load('runner_fixture',home/'jarvis-work/runner.py')
    desk=w.component('computer')
    def owner():return ('q','777','11')
    def other():return ('q','777','12')
    def build(turn,content):
        files={'data.csv':content,'pass.pdf':'Yg=='}
        with patch.object(desk,'execute',return_value=dict(exit=0,output='',truncated=False,files=files)):
            assert desk.dispatch(w,turn,dict(action='run',code='pass'))['saved']
    desk.request('777','11','Send the CSV')
    build(owner,'YQ==')
    args=dict(action='deliver',path='data.csv')
    wake=Mock()
    def send():return json.loads(desk.handle(w,owner,args,wake=wake))
    queued='The CSV is queued for delivery here.'
    def reply(text=queued):return desk.file_reply(w,owner,text)
    with patch.object(desk.time,'sleep') as sleep:
        assert send()['queued'] and send()['duplicate']
        assert sleep.call_count==7
    wake.assert_called_once_with()
    assert reply()=='The file is ready.'
    assert desk.file_reply(w,other,queued)==queued
    assert desk.file_reply(w,lambda:('q','888','11'),queued)==queued
    d=w.delivery()
    assert reply('Sent the file.')=='The file is ready.'
    with w.db() as c:
        doc=w.outcomes.file_record(w,c,d['task'],1,d['slot'])
    name=Path(doc['attachment'][6:]).name
    msg=dict(message_id=42,chat=dict(id=777,type='private'),document=dict(file_name=name,file_size=1))
    with patch.object(w.component('widgets'),'_post') as post:
        for bad in [None,{},dict(ok=1,result=msg),*[dict(ok=True,result=dict(msg,**change)) for change in
                [dict(message_id=True),dict(message_id=0),dict(chat=dict(id=888)),dict(document={}),
                 dict(document=dict(file_name=name,file_size=2)),dict(document=dict(file_name='other',file_size=1))]]]:
            post.return_value=bad
            assert runner.send_document(d,doc)==('uncertain',None)
        post.reset_mock()
        post.return_value=dict(ok=True,result=msg)
        receipt=runner.deliver(d)
        assert receipt==('accepted','42'),receipt
        post.assert_called_once()
    w.record_delivery(d,*receipt)
    assert reply()=='Telegram accepted the file.'
    stale="The CSV has both 2- and 3-minute cases, but I can’t confirm the attachment came through."
    assert reply(stale)=="The CSV has both 2- and 3-minute cases.",reply(stale)
    assert reply('I cannot confirm the file was delivered.')=='Telegram accepted the file.'
    assert reply("Queued the CSV with the 2- and 3-minute cases.")=="The CSV contains the 2- and 3-minute cases."
    assert desk.file_reply(w,other,stale)==stale
    assert reply("I can’t confirm the email was delivered.")=="I can’t confirm the email was delivered."
    assert reply("The totals are ready. I created the CSV, but can’t yet confirm the attachment arrived.")=="The totals are ready. I created the CSV."
    assert reply("I am unsure if the spreadsheet reached you.")=="Telegram accepted the file."
    assert reply("Please confirm the invoice amount.")=="Please confirm the invoice amount."
    assert reply('Both rows total 15. '+queued)=='Both rows total 15.'
    for text in ['The reminder is queued.', 'Was the file sent?', '> '+queued, 'Flight tracking is pending delivery.']:
        assert reply(text)==text
    assert send()['status']=='accepted'
    assert desk.recover(w,owner,'MEDIA:/work/data.csv',wake=wake)==reply()
    wake.assert_called_once_with()
    assert w.delivery() is None
    for invalid in [None,'',' ','0','false']:
        w.record_delivery(d,'accepted',invalid)
        assert send()['status']=='uncertain' and 'couldn’t confirm' in reply()
    w.record_delivery(d,'accepted','42')
    with w.db() as c:
        c.execute("UPDATE deliveries SET slot=slot+1 WHERE task=?",(d['task'],))
    assert send()['status']=='unknown'
    with patch.object(runner.subprocess,'run',side_effect=AssertionError):
        assert runner.deliver(dict(d,slot=d['slot']+1))==('blocked',None)
    build(other,'Yw==')
    build(owner,'Yw==')
    assert 'No new file' in desk.recover(w,owner,'MEDIA:/work/data.csv')
    assert w.delivery() is None
    print('PASS exact receipt, stale prose, scope, no duplicate or caption fallback, intervening write')

    w.plus.remember('777','12','Find my boarding pass')
    trip=dict(number='6E45',origin='DEL',destination='BOM',departure='2030-02-02T01:30:00+05:30')
    def accept():
        item=w.delivery()
        w.record_delivery(item,'accepted','56')
    pdf=dict(action='deliver',path='pass.pdf',flight=trip)
    with patch.object(desk.time,'sleep',side_effect=lambda _:accept()) as sleeper:
        result=json.loads(desk.handle(w,other,pdf,wake=lambda:None))
        assert sleeper.call_count==1
        assert "Telegram confirmed" in result['reply_hint']
    assert result['status']=='accepted' and not result.get('queued') and 'tracking' in result,result
    assert desk.dispatch(w,other,pdf)['duplicate']
    with w.db() as c:
        assert c.execute("SELECT kind,state FROM task_plus").fetchall()[0][:]==('pass','pending')
        assert c.execute("SELECT count(*) FROM task_plus").fetchone()[0]==1
    assert w.delivery() is None
    w.close_db()
    print('PASS post-commit wake, receipt refresh and single pending flight verification')
