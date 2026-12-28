"""Isolated Telegram interaction replay. No credentials, network or real delivery."""
import time, shutil, tempfile,sys,socket
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as Obj
import asyncio
from unittest.mock import AsyncMock
from jarvis_work_audit import load, PLUGIN
if "--hermes" in sys.argv:
 from gateway.platforms.event import MessageEvent
 from gateway.platforms.base import BasePlatformAdapter
 from gateway.session import SessionSource
 from gateway.config import Platform
 from gateway.session_ingress_burst import dispatch_busy_burst
 import gateway.session_ingress as ingress

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)),patch('socket.socket.connect',side_effect=AssertionError),patch('subprocess.Popen',side_effect=AssertionError):
 h=Path(tmp)/".hermes";(h/'profiles/q').mkdir(parents=True);(h/'profiles/q/config.yaml').touch()
 (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n');shutil.copytree(PLUGIN,h/'jarvis-work')
 plugin=load('study',PLUGIN/'__init__.py');w=plugin.work;now=int(time.time())
 src=Obj(platform=Obj(value="telegram"),chat_type="dm",chat_id="777",user_id="777",profile="q",is_bot=False)
 def receive(mid,reply,body,quote=""):
  ev=Obj(source=src,internal=False,message_id=str(mid),reply_to_message_id=str(reply) if reply else None,reply_to_text=quote,reply_to_is_own_message=bool(reply),text=body)
  return plugin.incoming(ev,Obj(_is_user_authorized_for_source=lambda *a,**kw:True))
 def view(mid):
  with w.db() as c:
   v=w.conversation.snapshot(c,"777",str(mid),"any update?")
   return v['focus'],[r['task'] for r in v['work']]
 with w.db() as c:
  for i in range(1,16):
   c.execute("""insert into work (id,origin,worker,source,title,goal,status,kind,chat,revision,changed,expires)
       values (?,'q','q',?,?,?,'waiting','watch','777',1,?,?)""",(str(i),"t"+str(i),"Task "+str(i),"Sample",now-16+i,now+86400))
   c.execute("""insert into deliveries(task,slot,channel,target,revision,body,status,receipt,updated)
       values (?,?,'telegram','777',1,?,'accepted',?,?)""",(str(i),i,'Task '+str(i),str(100+i),now))

 if "--hermes" in sys.argv:
  async def busy_native():
   class Adapter:
    name="fixture"
    _busy_text_mode="queue"
    _busy_text_debounce_seconds=.35
    _busy_text_hard_cap_seconds=1
    _is_queue_text_debounce_candidate=BasePlatformAdapter._is_queue_text_debounce_candidate
    _can_merge_text_debounce_events=BasePlatformAdapter._can_merge_text_debounce_events
    def _shared_runtime_owns_input(self,event):return True
   adapter=Adapter()
   adapter._background_tasks=set()
   transport=adapter.send=AsyncMock(side_effect=[Obj(success=True,message_id="197"),Obj(success=True,message_id="198")])
   source=SessionSource(platform=Platform.TELEGRAM,chat_id="777",user_id="777",chat_type="dm",profile="q")
   gw=Obj(_delivery_adapter_for=lambda _:adapter,session_authority=object(),_is_user_authorized_for_source=lambda *a,**kw:True)
   plugin.install_dialogue(gw,source)
   async def admit(adapter,event,key,**kwargs):
    result=await plugin.dispatch_turn(event,gw)
    assert result["action"]=="skip"
    event._gateway_accepted=True
   def quoted(mid,quote):
    return MessageEvent(source=source,text="Any update?",message_id=mid,reply_to_message_id=quote,reply_to_is_own_message=True)
   with patch.object(ingress,"dispatch_shared_busy",side_effect=admit):
    await asyncio.gather(dispatch_busy_burst(adapter,quoted("195","101"),"fixture"),
                         dispatch_busy_burst(adapter,quoted("196","115"),"fixture"))
   replies={call.kwargs["reply_to"]:call.args[1] for call in transport.await_args_list}
   assert len(replies)==2 and "Task 1”" in replies["195"] and "Task 15”" in replies["196"],replies
   assert view(195)[0]=="1" and view(196)[0]=="15"
  asyncio.run(busy_native())
  print("PASS Hermes shared burst handler retains both original reply anchors during an active session")
 receive(201,101,'any update?')
 receive(202,115,'how is it going with that one?')
 assert view(201)==('1',['1']) and view(202)==('15',['15'])
 plugin=load('reloaded',PLUGIN/'__init__.py');w=plugin.work
 assert view(201)==('1',['1']) and view(202)==('15',['15'])
 with w.db() as c:
  w.conversation.pointer(c,'777','201','7')
 assert view(201)==('1',['1']) and view(202)==('15',['15'])
 print("PASS Overlapping replies to first and last of 15 survive reload and tool lookups")
 receive(203,101,'any update?')
 receive(204,None,'make the second one shorter')
 assert view(204)[0]=='1'
 sent={'777:170':{'t':'Subject: Tuesday. Caption: A longer idea.'}}
 plugin.sent=lambda origin:sent
 receive(205,170,'make the second one shorter',sent['777:170']['t'])
 def context(mid,text):
  plugin.identity=lambda:('q','777',str(mid))
  return plugin.before_turn(platform="telegram",user_message=text,session_id="session",turn_id=str(mid))["context"]
 assert view(205)==(None,[])
 assert "A longer idea" in context(205,"make the second one shorter")
 assert "A longer idea" not in context(205,"hi")
 assert "A longer idea" not in context(201,"any update?")
 with w.db() as c:
  c.execute("update work set revision=2 where id='1'")
 receive(206,101,'any update?')
 assert view(206)==(None,[]) and view(201)==(None,[])
 assert 'stale' in context(206,'any update?')
 assert 'Task 15' not in context(206,'any update?')
 print("PASS Short follow-ups, quoted copy, greetings and stale revisions stay isolated")


 async def native():
  send=AsyncMock(return_value=Obj(success=True,message_id="211"))
  adapter=Obj(send=send,_set_reaction=AsyncMock(return_value=True))
  gateway=Obj(_delivery_adapter_for=lambda source:adapter,_is_user_authorized_for_source=lambda *a,**kw:True,
              _busy_input_modes_by_profile={"other":"interrupt"},_busy_text_modes_by_profile={})
  async def turn(mid,quote,text,**kw):
   event=Obj(source=src,internal=False,message_id=str(mid),reply_to_message_id=str(quote) if quote else None,
             reply_to_text="",reply_to_is_own_message=bool(quote),text=text,**kw)
   return await plugin.dispatch_turn(event,gateway)
  assert (await turn(210,102,'any update?'))["action"]=="skip"
  assert send.await_count==1 and send.await_args.kwargs['reply_to']=="210"
  assert "Task 2" in send.await_args.args[1]
  assert gateway._busy_input_modes_by_profile=={"other":"interrupt","q":"queue"}
  assert gateway._busy_text_modes_by_profile=={"q":"queue"}
  assert not await turn(212,211,"please expand the first part")
  assert view(212)==("2",["2"])
  assert (await turn(213,211,"thanks"))["action"]=="skip"
  adapter._set_reaction.assert_not_awaited()
  assert send.await_count==1
  adapter._set_reaction.side_effect=TimeoutError
  assert (await turn(214,None,'thanks bro'))["action"]=="skip" and send.await_count==1
  assert not await turn(215,None,"thanks, can you check on that too?")
  assert not await turn(216,211,"thanks",raw_message=Obj(forward_origin=True))
  assert not await turn(217,211,"thanks",edit_revision=2)
  adapter._set_reaction.assert_not_awaited()
  print("PASS Native reply-to-reply, direct status, profile queue and silent thanks")
  with w.db() as c:
   w.operations.notice(w,c,"q","The report is ready",now,task="8")
  d=w.delivery()
  w.record_delivery(d,"accepted","218")
  assert not await turn(219,218,"explain the last bit")
  assert view(219)==("8",["8"])
  print("PASS A receipt points back to its task instead of an unrelated notification")
  t=w.create("q",dict(title="Choose a day",instructions="Compare two options",source_id="question"),"777","220")["id"]
  with patch.dict(sys.modules,{"work":w}):
   runner=load("runner",PLUGIN/"runner.py")
  ask=dict(state="blocked",summary="Which day works?",evidence="Choice needed",signal="missing",
           plan=dict(step="ask",blocker="owner_decision",strategy="Check options"))
  with patch.object(runner,"examine",return_value=ask):runner.run(t)
  d=w.delivery()
  assert d["task"]==t
  w.record_delivery(d,"accepted","221")
  with patch.object(plugin,"wake_work") as wake:
   assert not await turn(222,221,"what were the options?")
   assert not wake.called
   assert (await turn(223,221,"Friday"))["action"]=="skip"
   assert wake.call_count==1
   adapter._set_reaction.assert_awaited_with("777","223","👍")
   await turn(223,221,"Friday")
   assert wake.call_count==1
  with w.db() as c:
   assert c.execute("SELECT status FROM work WHERE id=?",(t,)).fetchone()[0]=="waiting"
   assert c.execute("SELECT count(*) FROM journal WHERE task=? AND event='owner_answer'",(t,)).fetchone()[0]==1
   assert "Friday" in c.execute("SELECT context FROM plans WHERE task=?",(t,)).fetchone()[0]
   assert not c.execute("SELECT 1 FROM approvals").fetchone()
  print("PASS A question about a question saves nothing. A real answer wakes one job once without granting authority")
 asyncio.run(native())

 async def switches():
  api=AsyncMock(side_effect=[Obj(success=True,message_id="301"),Obj(success=True,message_id="303")])
  adapter=Obj(send=api)
  gateway=Obj(_delivery_adapter_for=lambda source:adapter,_is_user_authorized_for_source=lambda *a,**kw:True)
  async def ask(mid,text,reply=None,raw=None):
   e=Obj(source=src,internal=False,message_id=mid,reply_to_message_id=reply,reply_to_is_own_message=bool(reply),
         reply_to_text="",text=text,raw_message=raw)
   return await plugin.dispatch_turn(e,gateway)
  assert not await ask("300","name a playlist for a rainy drive")
  sent["777:301"]={"t":"Window Seat"}
  await adapter.send("777","Window Seat",reply_to="300")
  assert not await ask("302","write a subject and caption")
  sent["777:303"]={"t":"Subject: A new chapter. Caption: A longer line to revise."}
  await adapter.send("777",sent["777:303"]["t"],reply_to="302")
  question="what song would you open that playlist with?"
  assert not await ask("304",question)
  assert "Window Seat" in context(304,question) and "new chapter" not in context(304,question)
  edit="keep the first one and shorten the second"
  assert not await ask("305",edit,"303")
  assert "new chapter" in context(305,edit) and "Window Seat" not in context(305,edit)
  assert not await ask("306","just this bit","303",Obj(quote=True))
  assert "new chapter" not in context(306,"just this bit")
  assert "reference_only" not in plugin.recall("q","777","306",{})
  assert not await ask("307","make this shorter","999")
  assert "new chapter" not in context(307,"make this shorter") and view(307)==(None,[])
  print("PASS Named topic returns to playlist, ordinal edit selects older pair, partial or missing quotes stay narrow")
 asyncio.run(switches())

 # Fast answers are only for direct local questions, never quoted tasks.
 with patch("time.time",return_value=1800000000):
  assert receive(310,None,"What time is it?")["text"]=="It’s 1:30 PM IST."
  assert "2027" in receive(311,None,"What's today's date?")["text"]
  for other in ("What time is it in London?", "What time is it and what meetings do I have?", "What time is it there?"):
   assert w.continuity.clock_reply(other) is None
  assert not receive(312,115,"What time is it?")
 print("PASS Direct local clock questions skip the model. Quotes, mixed requests and other zones stay contextual")

 # Exercise the provider payload, since the last unrelated answer can distract
 # the model even when a correct quote has reached the context hook.
 request=dict(input=[dict(role="developer",content="Keep confirmations private."),
                     dict(role="assistant",content="Window Seat"),
                     dict(role="user",content=context(305,"make the second shorter")+"\nmake the second shorter")],
              tools=[{"type":"function","name":"lookup"}],tool_choice="auto")
 params=dict(platform="telegram",provider="openai-codex",model="fixture",
             api_mode="codex_responses",session_id="session",turn_id="305",api_call_count=1)
 payload=plugin.adaptive.adapt(request=request,**params)["request"]
 assert len(request["input"])==3 and payload["input"]==[request["input"][0],request["input"][2]]
 assert payload["tool_choice"]=="none" and request["tool_choice"]=="auto"
 assert not plugin.adaptive.adapt(request=dict(request,previous_response_id="bound"),**params)
 assert not plugin.adaptive.adapt(request=request,**dict(params,turn_id="elsewhere"))
 assert not plugin.adaptive.selected_edit("session","305","shorten and send it","Draft")
 print("PASS Selected edit preserves instructions and the quoted pair, excludes the newer topic and disables tools")

 # Route the same way through the actual owner plugin registration.
 (h/'profiles/q/codex-routing.enabled').touch()
 context(306,"Audit this implementation")
 routed=dict(params,turn_id="306",model="gpt-6-luna")
 incoming=dict(model="gpt-6-luna",reasoning=dict(effort="xhigh"),input=[])
 payload=plugin.route_request(request=incoming,**routed)["request"]
 assert payload["model"]=="gpt-6.1-terra" and payload["reasoning"]["effort"]=="high"
 with patch.object(plugin,'identity',return_value=('jarvis','777','306')):
  assert not plugin.route_request(request=incoming,**routed)
 (h/'profiles/q/codex-routing.enabled').unlink()
 print("PASS Owner Codex routing is confined to the opted-in Q profile")

 # A local agenda should never wait for a tool loop or mistake missing sources for a free day.
 from datetime import datetime,timedelta
 stamp=1800000000
 local=datetime.fromtimestamp(stamp,w.continuity.ZONE)
 ask="Whats on my plate"
 with patch("time.time",return_value=stamp):
  with w.db() as c:
   c.execute("UPDATE work SET status='completed'")
  assert "recent" in receive(410,None,ask)["text"]
  event=dict(summary="Supplier call",start={"dateTime":(local+timedelta(minutes=10)).isoformat()},
             end={"dateTime":(local+timedelta(hours=1)).isoformat()})
  tasks=[dict(title="Send notes",due=local.date().isoformat()),
         dict(title="Finished",completed=True,due=local.date().isoformat()),
         dict(title="password: fake",due=local.date().isoformat())]
  ok=dict(calendar0="ok",tasks="ok")
  w.continuity.save_agenda(w,local,ok,[[event],[event,dict(event,status="cancelled")]],tasks)
  for i,query in enumerate([ask,"What's on my plate?", "what’s on my plate today","my agenda","What do I have today?"]):
   ans=receive(411+i,None,query)
   assert ans["_quick"]=="status" and ans["text"].count("Supplier call")==1
   assert "Send notes" in ans["text"] and "fake" not in ans["text"] and "Finished" not in ans["text"]
  assert not receive(416,115,ask)
  for request in ["Whats on my plate and email me the list", "what's on my plate next Friday?"]:
   assert not w.continuity.agenda_reply(w,"777",request)
  assert "Supplier call" not in w.continuity.agenda_reply(w,"other",ask)
  with patch("time.time",return_value=stamp+5401):
   assert "Supplier call" not in receive(417,None,ask)["text"]
  w.continuity.save_agenda(w,local,dict(tasks="ok",calendar0="unavailable"),[],[])
  assert "Incomplete" in receive(418,None,ask)["text"]
  assert "Send notes" not in receive(419,None,ask)["text"]
  print("PASS Agenda checks handle plain and curly apostrophes, freshness, coverage, source isolation and superseded tasks")

 async def latency():
  # Timing uses the original turn even if another question arrives first.
  reply_mock=AsyncMock(return_value=Obj(success=True,message_id="811"))
  adapter=Obj(send=reply_mock)
  gateway=Obj(_delivery_adapter_for=lambda source:adapter,
              _is_user_authorized_for_source=lambda *a,**kw:True)
  def event(mid,body):
   return Obj(source=src,internal=False,message_id=str(mid),reply_to_message_id=None,
              reply_to_text="",reply_to_is_own_message=False,text=body)
  with patch.object(plugin.memory.LOG,'info') as log:
   for mid in [810,812]:
    await plugin.dispatch_turn(event(mid,'Compare the two venues and give me your take'),gateway)
   await adapter.send('777','Working',reply_to='810',metadata={'_interim_send':True})
   await adapter.send('999','other chat',reply_to='810')
   await adapter.send('777','second',reply_to='812')
   await adapter.send('777','first',reply_to='810')
   await adapter.send('777','extra',reply_to='810')
   results=[x for x in log.call_args_list if x.args[0].startswith('Q reply timing')]
   assert len(results)==2 and all(x.args[1]=='agent' for x in results), results
   assert not any(x in str(results) for x in ('venues','Working','first','second'))
  print('PASS Reply timing ignores interim, unrelated and duplicate sends across overlapping turns')
 asyncio.run(latency())
 with patch('time.time',return_value=stamp):
  def slot(label,days,start,hours):
   instant=local.replace(hour=start,minute=0,second=0)+timedelta(days=days)
   return dict(summary=label,start=dict(dateTime=instant.isoformat()),end=dict(dateTime=(instant+timedelta(hours=hours)).isoformat()))
  days=[slot('Morning standup',1,10,1),slot('After lunch',1,14,1),
        slot('Late meeting',0,23,2),slot('Outside',2,0,2),slot('Later in week',5,11,1)]
  deadlines=[dict(title='Ticket due',due=(local+timedelta(days=1)).date().isoformat())]
  until=(local+timedelta(days=8)).replace(hour=0,minute=0,second=0)
  w.continuity.save_agenda(w,local,ok,[days],deadlines,until=until)
  for phrase in ('Anything coming up tomorrow?', 'Show my agenda for tomorrow','What have I got on tomorrow?', 'What does tomorrow look like?'):
   result=w.continuity.agenda_reply(w,'777',phrase)
   assert result and all(k in result for k in ('Morning standup','After lunch','Late meeting','Ticket due')), (phrase,result)
   assert 'Outside' not in result and 'Later in week' not in result
  morning=w.continuity.agenda_reply(w,'777','What do I have tomorrow morning?')
  assert morning and 'Morning standup' in morning and 'After lunch' not in morning
  assert 'Later in week' in w.continuity.agenda_reply(w,'777','What’s on my calendar for the next 7 days?')
  assert 'Ticket due' not in w.continuity.agenda_reply(w,'777','Any meetings tomorrow?')
  for phrase in ('Anything coming up tomorrow?','What do I have tomorrow?'):
   assert not w.continuity.agenda_reply(w,'888',phrase)
   with patch('time.time',return_value=stamp+5500):
    assert not w.continuity.agenda_reply(w,'777',phrase)
  assert not w.continuity.agenda_reply(w,'777','Anything coming up tomorrow and move my call?')
  w.continuity.save_agenda(w,local,ok,[],[],until=local+timedelta(hours=24))
  assert not w.continuity.agenda_reply(w,'777','Anything tomorrow?')
  print('PASS Day and range answers require full coverage, respect boundaries and retain overnight events')
  index=h/'profiles/q/state/rich_sent_index.json'
  index.parent.mkdir(exist_ok=True)
  import json
  notice_day=(local+timedelta(days=1)).strftime('%d %B')
  notices={'777:800':dict(ts=stamp-100,t=f'Juniper needs your form by {notice_day}.'),
           '888:801':dict(ts=stamp-95,t=f'Aspen needs your form by {notice_day}.'),
           '777:802':dict(ts=stamp-90,t=f'Pine needs your form by {notice_day}.'),
           '777:803':dict(ts=stamp-70,t='Pine deadline cancelled.')}
  index.write_text(json.dumps(notices))
  w.continuity.save_agenda(w,local,ok,[days],deadlines,until=until)
  reply=receive(820,None,'Anything coming up tomorrow?')['text']
  assert 'Juniper' in reply and 'Aspen' not in reply and 'Pine' not in reply,reply
  assert 'Juniper' not in receive(821,None,'Any meetings tomorrow?')['text']
  print('PASS A future agenda can include prior deadline notices separately from calendar entries')
  notices.update({'777:804':dict(ts=stamp-60,t=f"Juniper’s deadline was {notice_day}."),
                  '777:805':dict(ts=stamp-50,t=f"The deadline was {notice_day}.")})
  index.write_text(json.dumps(notices))
  result=receive(822,None,'What does tomorrow look like?')['text']
  assert result.count('Earlier notice')==1 and 'Juniper needs your form' in result,result
  print('PASS Unnamed date echoes and repeated recaps never crowd out the actionable notice')

 with patch("time.time",return_value=stamp):
  folder=h/'profiles/q/cron'
  folder.mkdir(parents=True,exist_ok=True)
  file=folder/'jobs.json'
  def native(name,**extra):
   item=dict(name=name,enabled=True,state='scheduled',schedule=dict(kind='cron'),deliver='telegram:777',
             last_status='ok',next_run_at=(local+timedelta(hours=4)).isoformat())
   return dict(item,**extra)
  jobs=[native('Quarterly digest'),native('Background scan',deliver='local'),
        native('Other chat',deliver='telegram:999'),native('Paused',enabled=False),
        native('Origin only',deliver='origin',origin=dict(platform='telegram',chat_id='777'),last_delivery_error='SECRET TRACE'),
        native('Foreign',deliver='origin',origin=dict(platform='telegram',chat_id='888')),
        native('Private task',deliver='local',origin=dict(platform='telegram',chat_id='888')),
        native('One-time',schedule=dict(kind='once'),next_run_at=(local+timedelta(minutes=5)).isoformat())]
  file.write_text(json.dumps(dict(jobs=jobs)))
  with w.db() as c:
   for id_,title,status,minutes in [('r1','Design review','waiting',60),('r2','Old schedule','cancelled',60),('g1','Supplier comparison','running',0)]:
    c.execute("""INSERT INTO work(id,title,goal,source,origin,worker,kind,chat,status,cadence,changed,due)
                 VALUES(?,?,?,?,'q','q','watch','777',?,?,?,?)""",(id_,title,title,id_,status,minutes,stamp,stamp+3600))
  msg=receive(910,None,'What are you working on right now?')
  assert msg and msg['_quick']=='status' and 'Supplier comparison' in msg['text'] and '4 routines' in msg['text'],msg
  answer=receive(911,None,'Show my active routines')['text']
  assert all(x in answer for x in ('Design review','Quarterly digest','Background scan','Origin only','delivery'))
  assert not any(x in answer for x in ('SECRET TRACE','Foreign','Private task','Other chat','Old schedule','One-time','Paused','Supplier comparison'))
  assert not w.continuity.work_reply(w,'999','Show my active routines')
  assert not w.continuity.work_reply(w,'777','Show my active routines and stop the first one')
  assert '4 routines' in receive(912,None,'How many scheduled routines do I have?')['text']
  assert 'One-time' in receive(913,None,'What reminders are active?')['text']
  assert not receive(914,115,'Show my active routines')
  file.write_text('broken')
  assert 'couldn’t check' in receive(915,None,'Show my routines')['text']
  print('PASS Live activity combines owner schedules and current tasks, separates one-offs and reports missed delivery')

 with patch("time.time",return_value=stamp):
  with w.db() as c:
   c.execute("UPDATE work SET title='Apply to Juniper in City',status='blocked',expires=? WHERE id='3'",(stamp+86400,))
   c.execute("INSERT INTO site_pauses VALUES('3',1,'https://careers.example.org','challenge',0,?,NULL)",(stamp,))
  assert 'verification' in receive(920,103,'any update?')['text']
  assert 'verification' in receive(921,None,'Did you apply to Juniper?')['text']
  assert view(921)[0]=='3'
  assert 'verification' in receive(922,None,'Any update on my Juniper application?')['text']
  assert 'Supplier comparison' in receive(923,None,'How is the supplier comparison going?')['text']
  assert not receive(924,None,'Any update on Juniper and please email them?')
  assert not receive(925,None,'Any update on Juniper Analytics?')
  assert not receive(926,None,'Did you apply to City?')
  with w.db() as c:
   c.execute("UPDATE work SET title='Apply to Juniper in Paris' WHERE id='4'")
  assert not receive(927,None,'Did you apply to Juniper?')
  assert not receive(928,None,'Did you apply to Juniper in Paris and how about City?')
  assert not receive(929,104,'Did you apply to Juniper?')
  print("PASS Named and quoted task checks reuse live evidence without crossing subjects or swallowing instructions")

  vacancy="https://orchard.wd3.myworkdayjobs.com/en-US/External/job/City/Data-Engineer_AP-67890"
  with patch.object(plugin,"sent",return_value={}):
   assert not receive(930,None,"Don't apply here "+vacancy)
   assert not receive(931,None,"Apply here and remind me tomorrow "+vacancy)
   assert not receive(932,None,"Apply here "+vacancy+" "+vacancy.replace("67890","67891"))
   assert not receive(933,None,"Apply here "+vacancy+"?secret=value")
   response=receive(934,None,"Please apply to this role with my CV. "+vacancy)
   assert response and response["_quick"]=="resume",response
   task=view(934)[0]
   assert task
   with w.db() as c:
    row=c.execute("SELECT id,revision,goal FROM work WHERE id=?",(task,)).fetchone()
    assert vacancy in row["goal"] and "my CV" in row["goal"]
    assert w.outcomes.contract(c,task)["steps"]==["web_form"]
    assert w.resume.pause(w,c,task,row["revision"],w.site.HumanStep(w.site.origin(vacancy),"challenge"),stamp)
   response=receive(935,None,"Apply here "+vacancy+"/apply")
   assert "verification" in response["text"] and view(935)[0]==task
   with w.db() as c:
    assert c.execute("SELECT count(*) FROM work WHERE kind='watch' AND goal LIKE '%AP-67890%'").fetchone()[0]==1
    assert not c.execute("SELECT 1 FROM approvals WHERE task=?",(task,)).fetchone()
    assert not c.execute("SELECT 1 FROM job_registrations WHERE task=?",(task,)).fetchone()
   print("PASS A single linked request persists before the reaction and repeats bind to its hold with no new authority")

  def counted(label,count):
   return w.create("q",dict(source_id=label,title=label,instructions="Find relevant openings",
                    target=count,metric="applications",unit="verified submissions to distinct employers"),"777","850")["id"]
  active=counted("Career opportunities",5)
  with w.db() as c:
   c.execute("UPDATE work SET due=? WHERE id=?",(stamp+600,active))
   for i,stage in enumerate(("confirmed","uncertain","submitted","candidate")):
    c.execute("INSERT INTO goal_items VALUES(?,?,?,?,?,?,?,?)",
              (active,str(i),"Org "+str(i),"https://example.org/"+str(i),stage,"receipt" if i==0 else None,"",stamp))
  reply=receive(940,None,"How many jobs have you applied to so far?")
  assert reply and "1 of 5" in reply["text"] and "2" in reply["text"] and view(940)[0]==active,reply
  assert not receive(941,None,"How many jobs have you applied to and email the list")
  file.write_text(json.dumps(dict(jobs=jobs)))
  def how_many():
   return receive(945,None,"How many active routines do I have?")["text"]
  # Automatic work gets a retry interval. Only user-scheduled cadence is a routine.
  assert '4 routines' in how_many(),how_many()
  assert 'Career opportunities' not in receive(946,None,"Show my routines")["text"]
  activity=receive(947,None,"What are you tracking right now?")["text"]
  assert "1 of 5" in activity and "verification" in activity and "Supplier comparison" in activity,activity
  assert "Career opportunities" in activity and "4 routines" in activity
  assert "1 of 5" in receive(948,None,"What's still open?")["text"]
  assert not receive(949,None,"What's still open and cancel it")
  assert not w.continuity.work_reply(w,"999","What are you tracking right now?")
  print("PASS Retrying one-off goals stay distinct from recurring schedules, with confirmed progress and separate verification holds")
  other=counted("Another search",7)
  assert not receive(942,None,"How are my job applications going?")
  assert "1 of 5" in receive(943,None,"Any update on my 5 applications?")["text"]
  assert not receive(944,None,"Any update on my 4 applications?")
  assert view(943)[0]==active
  print("PASS A unique job goal reports only verified receipts, keeps unresolved sends separate and respects the requested count")

 # The shared Hermes runtime merges same-sender text before the plugin sees it.
 # Keep normal fragment and legacy adapter behavior, including other profiles.
 adapter=Obj(send=AsyncMock(),_is_queue_text_debounce_candidate=lambda x:True,_text_batch_delay_for=lambda x:.18,
             _shared_runtime_owns_input=lambda x:True)
 gateway=Obj(_delivery_adapter_for=lambda _:adapter)
 def busy(text,reply=None,**extra):
  return Obj(text=text,source=src,message_id="949",reply_to_message_id=reply,
             message_type=Obj(value='text'),internal=False,**extra)
 plugin.install_dialogue(gateway,src)
 classify=adapter._is_queue_text_debounce_candidate
 assert not classify(busy("First reply","101"))
 assert not classify(busy("Second reply","115"))
 assert not classify(busy("How many jobs have you applied to so far?"))
 assert classify(busy("and include the dates"))
 assert classify(busy("only these clients"))
 assert classify(busy("please apply to 5 jobs"))
 assert classify(busy("forwarded?",raw_message=Obj(forward_date="x")))
 assert classify(busy("Other content?",media_urls=["file"]))
 other=busy("Different chat?","101")
 other.source=Obj(**dict(vars(src),chat_id='888'))
 assert classify(other)
 delay=adapter._text_batch_delay_for
 assert delay(busy("How many active routines do I have?"))==.08
 assert delay(busy("What was the deadline again?","111"))==.08
 assert delay(other)==.18 and delay(None)==.18
 for event in (busy("Add a reminder?"),busy("How many active routines do I have?",media_urls=["x"]),
               busy("How many active routines do I have?",_photo_claim=object()),busy("and this?"),
               busy("How many active routines do I have?",edit_revision=1),
               busy("How many active routines do I have?",_last_chunk_len=4096)):
  assert delay(event)==.18,event
 plugin.install_dialogue(gateway,src)
 assert adapter._text_batch_delay_for is delay
 assert adapter._is_queue_text_debounce_candidate is classify
 adapter._shared_runtime_owns_input=lambda x:False
 assert classify(busy("First reply","101"))
 assert delay(busy("How many active routines do I have?"))==.18
 print("PASS Owner lookups shorten Telegram batching without changing fragments, media, other chats or legacy routing")
 print("PASS Busy owner questions and replies reach separate admissions, while fragments and other chats retain native behavior")

 with w.db() as c:
  c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,chat,expires,due)
       VALUES('multi','q','multi','q','watch','review','review','777',?,?)""",(now+3600,now+120))
  c.execute("INSERT INTO goals(task,target,metric,unit,automatic) VALUES('multi',3,'applications','roles',1)")
  row=c.execute("SELECT * FROM work WHERE id='multi'").fetchone()
  for n,field in enumerate(('experience','location','contract_duration')):
   w.batches.hold(c,w,row,dict(label=f'Firm {n}',source=f'https://firm{n}.example/role',needs=field,detail='role'),now)
  assert w.batches.ask(c,row,now)
  c.execute("UPDATE deliveries SET status='accepted',receipt='99001' WHERE task='multi'")
  quote=c.execute("SELECT body FROM deliveries WHERE task='multi'").fetchone()[0]
 answer=receive(99002,99001,'1. 2.5 2. Mumbai 3. What does that mean?',quote)
 assert answer and 'still open' in answer['text'],answer
 with w.db() as c:
  assert [x[0] for x in c.execute("SELECT answer FROM goal_questions WHERE task='multi' ORDER BY id")]==['2.5','Mumbai',None]
  assert not c.execute("SELECT 1 FROM approvals WHERE task='multi'").fetchone()
 w.journey.sweep(w)
 print('PASS Mixed numbered Telegram question reaches the authenticated parser with no approval')
