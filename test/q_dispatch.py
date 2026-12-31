"""Network-free integration tests through the private Telegram gateway entry point."""
import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch

from jarvis_work_audit import stage_owner, load, PLUGIN


class Gateway(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.enterContext(patch.object(Path, 'home', return_value=root))
        self.enterContext(patch('socket.socket.connect', side_effect=AssertionError("network")))
        self.enterContext(patch('subprocess.Popen', side_effect=AssertionError("external process")))
        self.home = root / '.hermes'
        self.profile = stage_owner(self.home)
        (self.profile / 'state').mkdir(parents=True,exist_ok=True)
        self.plugin = load('gateway_fixture', PLUGIN / '__init__.py')
        self.work = self.plugin.work
        self.addCleanup(self.work.close_db)
        self.apps = self.plugin.app_connections()
        self.apps.DIRECTORY.write_text(json.dumps({'github':'github', 'linear':'linear'}))
        self.telegram = Obj(send=AsyncMock(side_effect=self.deliver),_set_reaction=AsyncMock())
        self.gateway = Obj(_delivery_adapter_for=lambda source:self.telegram,
                           _is_user_authorized_for_source=lambda *a,**k:True)
        self.answers = []
        self.reads = []

    def deliver(self,chat,content,reply_to=None,**kwargs):
        self.assertEqual(chat,'777')
        self.answers.append((reply_to,content))
        return Obj(success=True,message_id=str(int(reply_to)+1))

    def event(self,mid,text,reply=None,**extra):
        source=Obj(platform=Obj(value='telegram'),chat_type='dm',chat_id='777',user_id='777',
                   profile='q',is_bot=False)
        return Obj(source=source,internal=False,message_id=str(mid),text=text,
                   reply_to_message_id=str(reply) if reply else None,reply_to_text="",
                   reply_to_is_own_message=bool(reply),**extra)

    async def ask(self,*a,**k):
        return await self.plugin.dispatch_turn(self.event(*a,**k),self.gateway)

    async def test_gateway_samples_and_quoted_receipts(self):
        with self.work.db() as c:
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,chat,changed)
                         VALUES('unrelated','q','x','q','reminder','x','Return calls','waiting','777',?)""",(time.time(),))
        await self.ask(91, "how fast are you running?")
        self.assertIn("Gateway RAM", self.answers[-1][1])
        await self.ask(93, "60 calls a day, 22 days, 3 mins each at ₹3.68 per min, what should i charge for a 35% margin?")
        with self.work.db() as c:
            self.assertIsNone(self.work.conversation.binding(c, "777", "94"))
        quote = self.answers[-1][1]
        follow = self.event(95, "how much is left after call costs on that quote?", 94)
        follow.reply_to_text = quote
        with patch.object(self.plugin,"sent",return_value={"777:94":{"t":quote}}):
            await self.plugin.dispatch_turn(follow,self.gateway)
            self.assertIn("₹7,846.90", self.answers[-1][1])
            follow.message_id = "97"
            follow.reply_to_text = quote[:-3]
            self.assertFalse((self.plugin.incoming(follow,self.gateway) or {}).get("quoted"))
        with self.work.db() as c:
            self.assertEqual(3,c.execute("select count(*) from conversation_turns join conversation_outputs using(chat,anchor) where partial=0").fetchone()[0])

    async def test_current_quote_and_pending_schedule(self):
        await self.ask(101,"60 calls a day, 22 days, 3 mins each at ₹3.68 per min, 35% margin")
        await self.ask(103,"20 calls a day, 20 days, 6 mins each at ₹4 per min, 40% margin")
        await self.ask(105,"what’s the difference between margin and markup on that quote?")
        self.assertIn("₹16,000",self.answers[-1][1])
        self.assertIn("66.67%",self.answers[-1][1])
        await self.ask(107,"what should i charge for 20 calls a day, 20 days, 4 mins each at ₹3 per min, 30% margin?")
        self.assertIn("₹6,857.15",self.answers[-1][1])
        await self.ask(109,"what if it’s 30 calls a day instead? keep the rest the same")
        self.assertIn("₹10,285.72",self.answers[-1][1])
        await self.ask(111,"what’s the most recent price we calculated at 30 calls per day, and how much was left after costs?")
        self.assertIn("₹3,085.72",self.answers[-1][1])
        self.assertIn("₹3,100.00",self.answers[-1][1])
        await self.ask(113,"what does 15 minutes at ₹2.40 per minute cost me?")
        self.assertIn("₹36",self.answers[-1][1])
        self.plugin.incoming(self.event(115,"remind me next Thursday to check the samples"),self.gateway)
        await self.ask(117,"show my upcoming reminders")
        self.assertIn("processing",self.answers[-1][1])
        self.plugin.turn_guard.settle("777",115)
        await self.ask(119,"remind me on 7 january 2097 at 4 pm to check the samples")
        await self.ask(121,"show my upcoming reminders")
        self.assertIn("check the samples",self.answers[-1][1].lower())

    async def test_primary_sources_and_empty_browser(self):
        source=self.work.source_checks
        docs={source.TELEGRAM:'<h4 name="sendvoice">.OGG OPUS .MP3 .M4A voice messages of up to 50 MB in size<h4>100 MB',
              source.README:'30–38 MiB gzipped, 120 MiB in RAM. x86_64 AVX',
              source.CARD+'/raw/main/README.md':'100 MiB in RAM'}
        with patch.object(source,'fetch',side_effect=docs.get):
            await self.ask(125,"can you check the telegram bot api docs and tell me the size cap and formats for sendVoice?")
            self.assertIn("50 MB",self.answers[-1][1])
            await self.ask(127,"can you recheck the tinyasr readme for the ram figure?")
            self.assertIn("120 MiB",self.answers[-1][1])
            self.assertIn("100 MiB",self.answers[-1][1])
            self.assertIsNone(source.match("check tinyasr memory and send it to my team"))
        self.plugin._browser=Obj(reader=Obj(lock=threading.RLock(),load=lambda chat:[]))
        await self.ask(129,"what page is open in your browser?")
        self.assertIn("No public page",self.answers[-1][1])

    async def test_task_receipts(self):
        for mid in (91,93):
            await self.ask(mid,'add comparing the samples as a task for tomorrow')
        self.assertIn('Already on your list',self.answers[-1][1])
        with self.work.db(readonly=True) as c:
            self.assertEqual(1,c.execute('select count(*) from personal_tasks').fetchone()[0])
            self.assertEqual(2,c.execute('select count(*) from conversation_turns join conversation_outputs using(chat,anchor) where partial=0').fetchone()[0])

    async def test_calendar_hour(self):
        question = "can you check both my google calendars and see if i have a meeting in the next hour?"
        connection = self.work.connected
        with patch.object(connection,"google",return_value=Obj(accounts=["a","b"])), \
             patch.object(connection,"primary_calendar_window",return_value=dict(events=[],partial=False)) as read:
            await self.ask(91,question)
            self.assertIn("No events on both Google calendars",self.answers[-1][1])
            self.assertEqual(read.call_count,2)
            read.side_effect = [dict(events=[],partial=False),TimeoutError()]
            await self.ask(93,question)
            self.assertIn("unavailable",self.answers[-1][1])
            self.assertIsNone(self.plugin.incoming(self.event(95,question.rstrip("?")+" and email me"),self.gateway))

    async def test_local_skills_and_corrections(self):
        for phrase in ("how many open tasks do i have?", "how many tasks are left?", "how many pending tasks do i have?"):
            self.assertEqual(self.work.rapid.classify(phrase),"task_count")
        self.assertTrue(self.work.rapid.can_compose("give me 3 ways to reduce noise in a workshop"))
        self.assertFalse(self.work.rapid.can_compose("give me 3 ways to check my account"))
        q = "how many tasks are open in my tasks space right now?"
        for mid in (81,83,85):
            await self.ask(mid,q)
            self.assertIn("0 open tasks",self.answers[-1][1])
        with self.work.db() as c:
            self.assertEqual(c.execute("select successes from q_skill_routes").fetchone()[0],3)
        self.assertEqual(self.work.rapid.lookup(self.work,"777",q)["route"],"learned_task_count")
        self.assertIsNone(self.work.rapid.lookup(self.work,"777",q[:-1]+" and email them"))
        with self.work.db() as c:
            self.work.rapid.feedback(c,"777","86","wrong count")
        self.assertEqual(self.work.rapid.lookup(self.work,"777",q)["route"],"task_count")
        await self.ask(87,"can you check your recent action history and see if anything is still waiting for my approval to send?")
        self.assertIn("0 pending approvals",self.answers[-1][1])
        rapid=self.work.rapid
        for query in ("anything waiting for approval?", "how many pending approvals do I have?", "what is waiting on my approval?"):
            self.assertEqual(rapid.classify(query),"approval_list")
            self.assertIsNone(rapid.classify(query[:-1]+" and send them"))
        rapid.begin(self.work,"777",89)
        await self.ask(90,"mark it with -Q at the end")
        self.assertIn("-Q",self.answers[-1][1])
        result=rapid.stage(self.work,"777",89,dict(action="send",chat_id="12345@s.whatsapp.net",message="Hello"))
        self.assertIn("Hello\n-Q",result["show_exactly"])
        with self.work.db() as c:
            self.work.conversation.link_output(c,"777","92","89")
        event=self.event(93,"add -Team at the end",reply=92)
        event.reply_to_text=result["show_exactly"]
        with patch.object(self.plugin,"sent",return_value={"777:92":{"t":event.reply_to_text}}):
            await self.plugin.dispatch_turn(event,self.gateway)
        revised=self.answers[-1][1]
        self.assertIn("-Team",revised)
        with self.work.db() as c:
            self.assertIsNone(self.work.operations.confirm(self.work,c,"q",result["show_exactly"],"92","approve"))
            self.assertEqual(c.execute("select state from approvals").fetchone()[0],"pending")

    async def test_busy_read_and_draft(self):
        self.gateway._compose_busy_ack_message=lambda *a:None
        self.gateway._send_busy_ack_reply=AsyncMock()
        self.gateway._route_plaintext_approval_while_busy=AsyncMock(return_value=False)
        self.plugin.install_busy_reactions(self.gateway,"777")
        with patch.object(self.work.rapid,"draft",return_value=dict(action="send",chat_id="12345@s.whatsapp.net",message="The project is ready.")), \
             patch.object(self.plugin,"module",return_value=Obj()):
            await self.ask(101,"send Alice a summary of my messages i just sent on the project group")
        self.assertIn("The project is ready.",self.answers[-1][1])
        self.assertTrue(await self.gateway._route_plaintext_approval_while_busy(self.event(103,"how many tasks are open?"),"test"))
        self.assertIn("0 open tasks",self.answers[-1][1])
        with self.work.db() as c:
            self.assertEqual(c.execute("select state from approvals").fetchone()[0],"pending")

    async def test_natural_draft_decisions(self):
        consent=self.work.draft_consent
        def preview(mid, message="The team is ready."):
            result=self.work.rapid.stage(self.work,"777",mid,dict(
                action="send",chat_id="12345@s.whatsapp.net",message=message))
            with self.work.db() as c:
                self.work.conversation.link_output(c,"777",str(mid+1),mid)
            return result["show_exactly"]
        def decide(mid,text,receipt,body,reply=""):
            choice=consent.decide(self.work,"777",mid,reply,body if reply else "",
                                  {"777:"+str(receipt):{"t":body}},text)
            return choice[0] if choice else None
        for i,text in enumerate(("yes","send it","sure, go ahead","go ahead and send it",
                                 "please send this as written","go for it","haan bhej do","looks good")):
            mid=100+4*i
            body=preview(mid,"Message "+str(i))
            answer=decide(mid+2,text,mid+1,body)
            self.assertEqual(answer,"I’ll send the message as shown.",text)
            self.assertIsNone(decide(mid+3,"send it",mid+1,body))
        body=preview(200)
        for text in ("send it?","not yet","send it after lunch","send it and add a signature",
                     "send it without the last line","approve all","send it to somebody else"):
            self.assertNotEqual(decide(202,text,201,body),"I’ll send the message as shown.",text)
        self.assertIsNone(decide(202,"yes",201,body+" edited","201"))
        self.assertIsNone(decide(202,"yes",201,body,"230"))
        with self.work.db() as c:
            self.assertEqual(c.execute("select count(*) from approvals where state='ready'").fetchone()[0],8)
        self.assertEqual(decide(202,"don't send it",201,body),"Cancelled. I’ll keep it unsent.")
        old=preview(210,"A new draft.")
        revised=self.work.rapid.amend(self.work,"777",212,"211","-Q")
        with self.work.db() as c:
            self.work.conversation.link_output(c,"777","213",212)
        self.assertIsNone(decide(214,"yes",211,old,"211"))
        self.assertIn("-Q",revised)
        self.assertTrue(decide(214,"go ahead",213,revised,"213").startswith("I’ll send"))
        first=preview(220,"First")
        second=preview(222,"Second")
        self.assertIsNone(decide(224,"send it",223,second))
        self.assertTrue(decide(224,"send it",221,first,"221").startswith("I’ll send"))
        with self.work.db() as c:
            c.execute("UPDATE approvals SET expires=? WHERE state='pending'",(time.time()-1,))
        self.assertIsNone(decide(226,"send it",223,second,"223"))

    async def test_draft_gateway_confirmation(self):
        result=self.work.rapid.stage(self.work,"777",301,dict(
            action="send",chat_id="12345@s.whatsapp.net",message="The project is ready."))
        with self.work.db() as c:
            self.work.conversation.link_output(c,"777","302",301)
        with patch.object(self.plugin,"sent",return_value={"777:302":{"t":result["show_exactly"]}}), \
             patch.object(self.plugin,"wake_events") as wake:
            await self.ask(303,"yep, send it")
            wake.assert_called_once()
            self.assertIn("as shown",self.answers[-1][1])
        with self.work.db() as c:
            self.assertEqual(c.execute("select state from approvals").fetchone()[0],"ready")

    async def test_draft_cannot_borrow_context(self):
        result=self.work.rapid.stage(self.work,"777",401,dict(
            action="send",chat_id="12345@s.whatsapp.net",message="Ready for launch."))
        body=result["show_exactly"]
        with self.work.db() as c:
            self.work.conversation.link_output(c,"777","402",401)
        index={"777:402":{"t":body}}
        decide=self.work.draft_consent.decide
        self.assertIsNone(decide(self.work,"777",405,"","",dict(index,**{"777:404":{"t":"a new question"}}),"yes"))
        self.assertIsNone(decide(self.work,"777",405,"402",body+" modified",index,"go ahead"))
        self.assertIsNone(decide(self.work,"777",405,"402",body,{}, "send it"))
        with self.work.db() as c:
            c.execute("INSERT INTO anchors VALUES('q','403','',?)",(time.time(),))
        self.assertIsNone(decide(self.work,"777",405,"","",index,"yes"))
        self.assertIn("hold",decide(self.work,"777",405,"402",body,index,"send it tomorrow")[0])
        with self.work.db() as c:
            self.assertEqual(c.execute("select state from approvals").fetchone()[0],"pending")
        self.assertTrue(decide(self.work,"777",406,"402",body,index,"please go ahead and send it")[1])

    async def test_direct_controls(self):
        browser=Obj(execute=lambda chat,args:dict(untrusted_routes=[]))
        self.plugin._browser=Obj(reader=browser)
        await self.ask(91,'show my saved browser routes')
        self.assertIn('No saved browser routes',self.answers[-1][1])
        await self.ask(93,'60 calls a day, 22 days, 3 mins each at ₹3.68 per min, what should i charge for a 35% margin?')
        self.assertIn('22,419.7',self.answers[-1][1])
        self.assertIsNone(self.plugin._owner_lookup('777','95','close the browser and then email me'))
        with self.work.db(readonly=True) as c:
            self.assertEqual(2,c.execute('select count(*) from conversation_turns join conversation_outputs using(chat,anchor) where partial=0').fetchone()[0])

    async def test_owner_diagnostic_receipts(self):
        with patch.object(self.work.component("computer"),"execute",return_value=dict(exit=0,output="55",truncated=False)):
            await self.ask(71,"whats stuck right now?")
            self.assertIn("verified the calculation sandbox",self.answers[-1][1])
            await self.ask(73,"why did i get the same alert twice?")
            self.assertIn("no repeated",self.answers[-1][1])
        with self.work.db(readonly=True) as c:
            self.assertEqual(2,c.execute("select count(*) from conversation_turns join conversation_outputs using(chat,anchor) where partial=0").fetchone()[0])

    async def test_project_shadow_routing(self):
        root=self.profile/'brain'
        root.mkdir()
        p=self.plugin
        m=p.project_memory
        text="What did Orbit decide about materials?"
        row=dict(project="orbit",revision="1",id="approved",text="Cedar",expires=None)
        raw=json.dumps({"notes/sample":row}).encode()
        (root/'manifest.json').write_bytes(raw)
        config=root/'config.json'
        digest=m.hashlib.sha256(raw).hexdigest()
        def mode(value):
            config.write_text(json.dumps(dict(project="orbit",mode=value,index=digest,
                                              reviewed_index=digest,aliases=["Orbit"])))
            config.chmod(0o600)
        mode("shadow")
        with patch.object(m,"search",return_value=[row]) as search, patch.object(p.memory,"retrieve",return_value=[]), patch.object(p.memory,"source_summary",return_value=None):
            for idx,prompt in enumerate(("yo", "Approve Orbit", "What did Orbit decide about passwords?", "What did Atlas decide?"),1200):
                await self.ask(idx,prompt)
            await self.ask(1210,text,reply=1100)
            await asyncio.sleep(.01)
            self.assertEqual(search.call_count,0)
            await self.ask(1211,text)
            await asyncio.sleep(.03)
            self.assertEqual(search.call_count,1)
            self.assertFalse(m.context(root,"777","1211",text))
            mode("assist")
            await self.ask(1212,text)
            with patch.object(p,"identity",return_value=("q","777","1212")):
                ctx=p.before_turn(platform="telegram",session_id="s",turn_id="t",user_message=text)
            self.assertIn("Cedar",ctx["context"])
            mode("off")
            self.assertFalse(m.context(root,"777","1212",text))

    async def test_proactive_delivery_precedes_stale_chat(self):
        recent="One invitation needs a time.\n\nA second request needs clarification."
        path=self.profile / 'state/rich_sent_index.json'
        data={'777:40':dict(t="Older release window",ts=time.time()-600),
              '777:41':dict(t=recent,ts=time.time()),'888:41':dict(t='Other chat',ts=time.time())}
        path.write_text(json.dumps(data))
        await self.ask(42,"Got it for both")
        self.telegram._set_reaction.assert_not_awaited()
        self.assertFalse(self.answers)
        event=self.event(43,"What about the second one?")
        self.plugin.incoming(event,self.gateway)
        self.assertFalse(getattr(event,'_q_recall',False))
        with patch.object(self.plugin,'identity',return_value=('q','777','43')):
            context=self.plugin.before_turn(platform='telegram',user_message=event.text,session_id='s',turn_id='t')['context']
        self.assertIn('second request needs clarification',context)
        self.assertNotIn('Older release window',context)
        self.assertNotIn('Other chat',context)

    async def test_interrupted_two_part_notification(self):
        data={'777:80':dict(t='First alert.\n\nSecond alert.',ts=time.time()-200),
              '777:83':dict(t='Other discussion.',ts=time.time())}
        with patch.object(self.plugin,'sent',return_value=data):
            lookup=lambda:self.plugin.delivery_reference('777',84,'the 2 reminders you sent me')
            self.assertEqual(lookup()[0],'80')
            data['777:82']=dict(t='Another one.\n\nAnother two.',ts=time.time())
            self.assertIsNone(lookup())

    async def test_two_concurrent_threads(self):
        path=self.profile / 'state/rich_sent_index.json'
        question="I couldn't find the contact in WhatsApp. Which chat did he send it in?"
        data={'777:71':dict(t=question,ts=time.time()-5),
              '777:73':dict(t='Understood, the reminders.',ts=time.time())}
        path.write_text(json.dumps(data))
        for mid,text in [(72,'personal'),(74,'personally')]:
            if mid==74:
                data["777:72"]=data.pop("777:71")
                path.write_text(json.dumps(data))
            event=self.event(mid,text)
            self.assertIsNone(self.plugin.incoming(event,self.gateway))
            self.assertFalse(getattr(event,'_q_recall',False))
            with patch.object(self.plugin,'identity',return_value=('q','777',str(mid))):
                context=self.plugin.before_turn(platform='telegram',user_message=text,session_id='s',turn_id=str(mid))['context']
            self.assertIn('Which chat did he send it in?',context)
            self.assertNotIn('the reminders.',context)
            self.assertIn('one-to-one',context)
            self.plugin._delivery_refs.clear()  # alternate ordering, independent run
        self.assertFalse(self.plugin.delivery_reference('777',70,'personal'))
        self.assertFalse(self.plugin.delivery_reference('777',74,'yes'))
        self.assertFalse(self.plugin.delivery_reference('777',74,'personal reminders'))

    async def test_general_interleaving(self):
        for question,answer in [
            ('Which export format, CSV or PDF?', 'PDF'),
            ('Which colour, ochre or indigo?', 'Indigo please'),
            ('When should the session start?', '7:30 pm'),
            ('Which exhibition should I look up?', 'The history of textiles in South Asia'),
            ('Which city?', 'São Paulo'),
            ('Which environment?', 'staging'),
            ('What title should I use?', 'हिंदी साहित्य'),
        ]:
            with self.subTest(answer=answer):
                data={'777:90':dict(t=question,ts=time.time()),
                      '777:91':dict(t='Another task finished.',ts=time.time()),
                      '777:93':dict(t='Later reply?',ts=time.time())}
                with patch.object(self.plugin,'sent',return_value=data):
                    match=self.plugin.delivery_reference('777',92,answer)
                    self.assertTrue(match)
                    self.assertEqual(match[0],'90')

    async def test_competing_questions_and_queued_turns(self):
        data={'777:201':dict(t='Which export format, PDF or SVG?',ts=time.time()),
              '777:203':dict(t='Which city for the forecast?',ts=time.time())}
        with patch.object(self.plugin,'sent',return_value=data):
            self.plugin.incoming(self.event(202,'Find a forecast'),self.gateway)
            def route(mid,text):
                self.plugin.incoming(self.event(mid,text),self.gateway)
                with patch.object(self.plugin,'identity',return_value=('q','777',str(mid))):
                    return self.plugin.before_turn(platform='telegram',user_message=text,session_id='s',turn_id=str(mid))['context']
            answer=route(204,'SVG')
            self.assertIn('export format',answer)
            self.assertNotIn('city for',answer)
            answer=route(205,'Tokyo')
            self.assertIn('city for',answer)
            self.assertNotIn('export format',answer)
            data['777:206']=dict(t='Which version of the brochure?',ts=time.time())
            data['777:207']=dict(t='Which version of the poster?',ts=time.time())
            answer=route(208,'the blue one')
            self.assertIn('brochure',answer)
            self.assertIn('poster',answer)
            self.assertIn('ask',answer)
            self.assertIsNone(self.plugin.delivery_reference('777',208,'delete it'))

    async def test_three_threads_in_every_order(self):
        from itertools import permutations
        pairs=[("Export as PDF or CSV?", "CSV"),("Meet in Lisbon or Paris?", "Paris"),("Use cedar or oak?", "oak")]
        for asks in permutations(pairs):
            for answers in permutations(pairs):
                self.plugin._delivery_refs.clear()
                data={f'777:{i}':dict(t=q,ts=time.time()) for i,(q,_) in enumerate(asks,1)}
                with patch.object(self.plugin,'sent',return_value=data):
                    for i,(q,a) in enumerate(answers,4):
                        self.plugin.incoming(self.event(i,a),self.gateway)
                        with patch.object(self.plugin,'identity',return_value=('q','777',str(i))):
                            ctx=self.plugin.before_turn(platform='telegram',user_message=a,session_id='s',turn_id=str(i))['context']
                        self.assertIn(q,ctx)
                        for other,_ in pairs:
                            if other!=q:self.assertNotIn(other,ctx)

    async def test_lists_with_different_lengths(self):
        data={'777:300':dict(t='Options:\n1. North\n2. South\n3. West',ts=time.time()),
              '777:301':dict(t='Finished a different job.',ts=time.time())}
        with patch.object(self.plugin,'sent',return_value=data):
            self.assertEqual(self.plugin.delivery_reference('777',302,'the three options you sent me')[0],'300')

    async def test_delivery_reference_boundaries(self):
        for body,age in [('An old update',4000),('Password: example',1),('Approve or cancel',1)]:
            with patch.object(self.plugin,'sent',return_value={'777:50':dict(t=body,ts=time.time()-age)}):
                self.assertFalse(self.plugin.delivery_reference('777',51,'What about both?'))
        with patch.object(self.plugin,'sent',return_value={'777:50':dict(t='Two updates',ts=time.time())}):
            self.assertFalse(self.plugin.delivery_reference('777',53,'What about both?'))
            self.assertFalse(self.plugin.delivery_reference('777',51,'Compare both engines'))
            self.plugin.incoming(self.event(51,'What about both?',reply=48),self.gateway)
            self.assertNotIn(('777','51'),self.plugin._delivery_refs)

    async def test_private_spaces(self):
        for name in ('spaces','Open my Spaces','Show me my spaces!'):
            decision=self.plugin.incoming(self.event(911,name),self.gateway)
            self.assertEqual(decision.get('_quick'),'spaces')
        self.assertNotEqual((self.plugin.incoming(self.event(912,'Build a space for gym tracking'),self.gateway) or {}).get('_quick'),'spaces')
        event=self.event(913,'Open Spaces')
        event.source.chat_type='group'
        self.assertEqual(self.plugin.incoming(event,self.gateway)['action'],'skip')

    async def test_slow_task_ack_is_interim_only(self):
        self.telegram._set_reaction.return_value=False
        self.plugin.ACK_DELAY=.01
        original_send=self.telegram.send
        request="Build me a space to track my reading"
        await self.ask(801,request)
        await asyncio.sleep(.06)
        self.assertEqual(self.answers,[('801','I’m building it now. I’ll check that the main actions work before I hand it over.')])
        self.assertTrue(original_send.await_args.kwargs['metadata']['_interim_send'])
        self.assertIn('801',self.telegram._q_reply_clocks)
        await self.telegram.send('777','Ready',reply_to='801')
        self.assertNotIn('801',self.telegram._q_reply_clocks)
        self.assertFalse(self.telegram._q_ack_tasks)

    async def test_fast_task_and_progress_cancel_ack(self):
        self.plugin.ACK_DELAY=.04
        for mid in (803,805):
            await self.ask(mid,'Find current laptop prices online')
            await self.telegram.send('777','Existing reply',reply_to=str(mid),
                                     metadata={'_interim_send':mid==805})
        await asyncio.sleep(.07)
        self.assertEqual(len(self.answers),2)
        self.telegram._set_reaction.assert_not_awaited()
        self.assertFalse(self.telegram._q_ack_tasks)

    async def test_working_reactions_follow_out_of_order_replies(self):
        self.plugin.ACK_DELAY=.01
        react=self.telegram._set_reaction
        react.return_value=True
        for mid,text in [(8001,'A reset was announced. Check his X'),(8002,'Draft my summary')]:
            await self.ask(mid,text)
        await asyncio.sleep(.05)
        self.assertEqual(self.answers,[])
        self.assertEqual([c.args for c in react.await_args_list],
                         [('777','8001','👍'),('777','8002','👍')])
        first=self.telegram._q_reactions['8001']['task']
        second=self.telegram._q_reactions['8002']['task']
        await self.telegram.send('777','Checking',reply_to='8001',metadata={'_interim_send':True})
        await self.telegram.send('777','Other',reply_to='8099')
        await self.telegram.send('777','Draft ready',reply_to='8002')
        await asyncio.wait_for(second,.5)
        self.assertFalse(first.done())
        await self.telegram.send('777','Here it is',reply_to='8001')
        await asyncio.wait_for(first,.5)
        self.assertEqual([c.args for c in react.await_args_list[2:]],
                         [('777','8002',[]),('777','8001',[])])
        self.assertFalse(self.telegram._q_reactions)

    async def test_quick_messages_no_reaction(self):
        self.assertEqual(self.plugin.ACK_DELAY,3)
        self.plugin.ACK_DELAY=.05
        await self.ask(8004,'hi')
        for i,text in enumerate(('Okayh','okay','ok','thanks','got it'),8010):
            self.assertEqual((await self.ask(i,text))['action'],'skip')
        self.assertEqual(len(self.answers),1)
        await self.ask(8020,'Find current laptop prices online')
        await asyncio.sleep(.005)
        await self.telegram.send('777','Found them',reply_to='8020')
        await asyncio.sleep(.08)
        self.assertEqual(len(self.answers),2)
        self.telegram._set_reaction.assert_not_awaited()
        self.assertFalse(self.telegram._q_reactions)

    async def test_late_reaction_and_cancel(self):
        self.plugin.ACK_DELAY=.01
        self.telegram.on_processing_complete=original=AsyncMock()
        started=asyncio.Event()
        finish=asyncio.Event()
        async def slow(chat,mid,emoji):
            if emoji:
                started.set()
                await finish.wait()
            return True
        self.telegram._set_reaction.side_effect=slow
        ev=self.event(8051,'Compare these two itineraries')
        await self.plugin.dispatch_turn(ev,self.gateway)
        await asyncio.wait_for(started.wait(),.5)
        job=self.telegram._q_reactions['8051']['task']
        await self.telegram.on_processing_complete(ev,'cancelled')
        finish.set()
        await asyncio.wait_for(job,.5)
        self.assertEqual([c.args[2] for c in self.telegram._set_reaction.await_args_list],['👍',[]])
        original.assert_not_awaited()
        ev.source.chat_id='888'
        await self.telegram.on_processing_complete(ev,'success')
        original.assert_awaited_once()
        self.assertFalse(self.telegram._q_ack_tasks)

    async def test_private_reaction_boundaries(self):
        for mid,text,raw in [(8061,'Check this quietly',None),(8062,'/stop',None),
                             (8063,'Check a message',Obj(forward_origin=True))]:
            await self.ask(mid,text,raw_message=raw)
        self.assertFalse(self.telegram._q_reactions)
        self.assertEqual(self.plugin.working_emoji('Build me a calendar'),'👍')
        self.assertEqual(self.plugin.working_emoji('Hi Q can you summerise the outlook'),'👍')

    async def test_voice_and_quiet_requests(self):
        voice=self.work.voice
        for msg in ('Hey','Okay', 'Can you check this silently?', 'Do not send anything',
                    'Write a draft, no updates', 'What is a compiler?', '/stop'):
            self.assertFalse(voice.acknowledgement(msg))
        self.assertEqual(voice.acknowledgement('Could you please check my calendar?'),'I’m checking that now.')
        self.assertEqual(voice.acknowledgement('Meri calendar check kar do'),'Haan, dekh raha hoon.')
        self.assertEqual(voice.natural_reply('Yes—I found it.'),'Yes. I found it.')
        for msg in ('3–5 PM','“Yes—I found it.”','`a—b`','https://example.org/a—b','Preview: hello—world'):
            self.assertEqual(voice.natural_reply(msg),msg)
        with patch.object(self.plugin,'identity',return_value=('q','777','808')):
            self.assertEqual(self.plugin.reply_voice(platform='telegram',response_text='Done — I checked.'),'Done. I checked.')
            self.plugin._literal_turns['777','808']=True
            self.assertIsNone(self.plugin.reply_voice(platform='telegram',response_text='Done — I checked.'))

    def space_fixture(self,status=500):
        folder=self.profile/'spaces'
        folder.mkdir(exist_ok=True)
        key='c'*32
        (folder/(key+'.json')).write_text(json.dumps(dict(id=key,title='Example Space',updated=1,
                                                   version='v1',html='<main>Test</main>')))
        meta=self.profile/'space-state'
        meta.mkdir(exist_ok=True)
        (meta/'.last-interaction').write_text(json.dumps(dict(id=key,action='state',at=int(time.time()),status=status)))
        return key

    async def test_space_screenshot_and_retry(self):
        key=self.space_fixture()
        for mid,text,extra in [(1101,'',dict(media_types=['image/png'])),(1102,'This didnt work',{}),
                                (1103,'Fix it...',{}),(1104,'',dict(media_urls=['local.png']))]:
            self.assertIsNone(await self.ask(mid,text,**extra))
            self.plugin.identity=lambda:('q','777',str(mid))
            content=text or [dict(type='image',data='synthetic')]
            result=self.plugin.before_turn(platform='telegram',user_message=content,session_id='s',turn_id=str(mid))
            self.assertIn('q_spaces diagnose',result['context'])
            self.assertIn(key,result['context'])
            self.assertNotIn('synthetic.png',result['context'])
        await self.ask(1105,'Describe this picture',media_types=['image/png'])
        self.assertFalse(self.plugin.space_context('777','1105'))
        self.assertFalse(self.plugin.space_context('999','1104'))
        await self.ask(1106,'My email failed')
        self.assertFalse(self.plugin.space_context('777','1106'))
        await self.ask(1107,'',media_types=['image/png'],raw_message=Obj(forward_origin=True))
        self.assertFalse(self.plugin.space_context('777','1107'))
        with patch('time.time',return_value=time.time()+1300):
            self.assertIsNone(self.work.component('spaces').recent_interaction(self.work))

    async def test_local_space_followup(self):
        self.space_fixture(200)
        self.assertIn('Example Space',self.plugin.last_space_answer('Did my Space changes save?'))
        self.assertIn('Example Space',self.plugin.last_space_answer('Which Space was I just using?'))
        for other in ('Did it save?', 'Did my Space save and share it?', 'What changed in GitHub?', 'Which Space did I just open?'):
            self.assertIsNone(self.plugin.last_space_answer(other))
        self.space_fixture(500)
        self.assertIsNone(self.plugin.last_space_answer('Did my Space save?'))
        with patch('time.time',return_value=time.time()+1300):
            self.assertIsNone(self.plugin.last_space_answer('Which Space was I just using?'))

    async def test_space_removal(self):
        key=self.space_fixture(200)
        state=self.profile/'space-state'/(key+'.json')
        state.write_text('{"value":{"demo":1}}')
        item=self.profile/'spaces'/(key+'.json')
        await self.ask(1161,'remove Example Space',media_types=['image/png'])
        self.assertTrue(item.exists())
        await self.ask(1162,'remove Example Space')
        self.assertFalse(item.exists())
        self.assertIn('Trash',self.answers[-1][1])
        await self.ask(1163,'list deleted spaces')
        self.assertIn('Example Space',self.answers[-1][1])
        await self.ask(1164,'restore Example Space')
        self.assertTrue(item.exists())
        self.assertEqual(json.loads(state.read_text())['value'],{'demo':1})
        await self.ask(1162,'remove Example Space')
        self.assertTrue(item.exists())
        with self.work.db() as c:
            c.execute('CREATE TABLE space_launches(chat TEXT,mid TEXT,space TEXT,version TEXT)')
            c.execute('INSERT INTO space_launches VALUES(?,?,?,?)',('777','1000',key,'v1'))
        await self.ask(1166,'delete it',reply='1000')
        self.assertFalse(item.exists())
        await self.ask(1167,'restore the space called Example Space')
        self.assertTrue(item.exists())
        await self.ask(1165,'remove Vault')
        self.assertIn('protected',self.answers[-1][1])

    async def test_live_reminder_link(self):
        w=self.work
        folder=self.profile/'spaces'
        key=w.space_links.REMINDERS
        snapshot=lambda:json.loads((folder/'.reminders').read_text())['items']
        now=int(time.time())
        with patch('time.time',return_value=now):
            for _ in range(2):
                self.assertTrue(w.continuity.direct(w,'777','801','Remind me in five minutes to check the itinerary'))
        self.assertEqual(len(snapshot()),1)
        first=snapshot()[0]
        self.assertEqual(first['status'],'waiting')
        self.assertEqual(first['title'],'check the itinerary')
        self.assertTrue((folder/(key+'.json')).exists())
        self.assertEqual(w.space_links.connect(w,'777')['id'],key)
        with w.db() as c:
            c.execute("INSERT INTO work(id,origin,source,worker,kind,goal,title,due,status,chat,changed) VALUES('foreign','q','x','q','reminder','x','other',?,'waiting','888',?)",(now+600,now))
        self.assertEqual(len(snapshot()),1)
        with patch('time.time',return_value=now+301):
            for _ in range(2):w.continuity.reminders(w)
        self.assertEqual(snapshot()[0]['status'],'queued')
        with w.db() as c:
            rows=c.execute('SELECT rowid FROM deliveries WHERE task=?',(first['id'],)).fetchall()
        self.assertEqual(len(rows),1)
        w.record_delivery(dict(seq=rows[0][0],channel='telegram'),'accepted','test')
        self.assertEqual(snapshot()[0]['status'],'delivered')
        self.assertEqual(snapshot()[0]['due'],first['due'])
        w.continuity.save_reminders(w,'777','901',[(now+900,'call home')])
        self.assertTrue(w.continuity.direct(w,'777','902','Cancel my last reminder'))
        self.assertIn('cancelled',[x['status'] for x in snapshot()])
        await self.ask(903,'delete Reminders')
        self.assertFalse((folder/(key+'.json')).exists())
        w.continuity.save_reminders(w,'777','904',[(now+1500,'check calendar')])
        self.assertFalse((folder/(key+'.json')).exists())
        await self.ask(905,'restore Reminders')
        self.assertIn('check calendar',[x['title'] for x in snapshot()])

    async def test_next_step_context(self):
        self.plugin.identity=lambda:('q','777','800')
        ctx=self.plugin.before_turn(platform='telegram',user_message='Build a subscription tracker',session_id='s',turn_id='t')
        self.assertIn('plus one',ctx['context'])
        self.assertIn('next_step',ctx['context'])
        self.assertEqual(self.plugin.incoming(self.event(814,'Create a reminders app'),self.gateway),dict(_quick='spaces',linked=True))

    async def test_dated_and_model_reminders(self):
        w=self.work
        for text in ('Remind me tomorrow at 4 pm to call Dad','Remind me to call Dad tomorrow at 4 pm'):
            stamp,body=w.continuity.dated_reminder(w,text,None,int(time.time()))
            self.assertEqual(body,'call Dad')
            self.assertEqual(datetime.fromtimestamp(stamp,w.continuity.ZONE).hour,16)
        self.assertIsNone(w.continuity.dated_reminder(w,'Remind me tomorrow at 4 to call Dad',None,time.time()))
        await self.ask(1301,'Remind me tomorrow at 4 pm to call Dad')
        self.assertIn('Spaces',self.answers[-1][1])
        self.plugin.identity=lambda:('q','777','1302')
        args=dict(action='set_reminders',reminders=[dict(title='other',at=w.continuity.instant(stamp+3600))])
        self.assertEqual(json.loads(self.plugin.handle(args))['created'],1)
        self.assertTrue(json.loads(self.plugin.handle(args))['duplicate'])
        self.assertEqual(len(json.loads((self.profile/'spaces/.reminders').read_text())['items']),2)

    def test_search_config_and_cli_preflight(self):
        cfg=self.profile/'config.yaml'
        cfg.write_text("web:\n  search_backend: searxng\nterminal:\n  backend: local\n")
        hint=self.plugin.public_lookup_hint
        with patch("shutil.which",return_value=None):
            self.assertIn("site:x.com",hint(self.profile,'Check X for public launch updates'))
            self.assertFalse(hint(self.profile,'Search X for my private messages'))
            self.assertFalse(hint(self.profile,'What is X plus Y?'))
            with patch.object(Path,'read_text',side_effect=AssertionError('repeated config parse')):
                self.assertTrue(self.plugin.uses_local_search(self.profile))
            cfg.write_text("web:\n  search_backend: plainxx\nterminal:\n  backend: local\n")
            self.assertFalse(hint(self.profile,'Check X for public launch updates'))
            self.assertFalse(self.plugin.uses_local_search(self.profile))
        cfg.write_text("web:\n  search_backend: searxng\nterminal:\n  backend: local\n")
        with patch("shutil.which",return_value="/bin/xurl"):
            self.assertFalse(hint(self.profile,'Check X for public launch updates'))

    def provider(self,path,method,body):
        self.assertEqual(method,"POST")
        slug=body["tool_slug"]
        self.reads.append(slug)
        if slug=="GITHUB_GET_THE_AUTHENTICATED_USER":
            return {"data":{"login":"studio"}}
        self.assertEqual(slug,"GITHUB_LIST_COMMITS")
        repo=body['arguments']['repo']
        self.assertEqual(body['arguments']['owner'],'studio')
        return {"data":{"commits":[{"sha":("a" if repo=="Q" else "b")*40,
                    "author":{"login":repo+"Editor"},"commit":{"message":"Launch",
                    "committer":{"date":"2026-12-20T00:00:00Z"}}}]}}

    async def test_anchored_resource(self):
        router=Obj(path='mock',request=self.provider)
        with patch.object(self.apps,'Router',return_value=router):
            await self.ask(501,"what’s the latest commit on the Q repo and who made it?")
            self.assertIn("@QEditor",self.answers[-1][1])
            self.assertEqual(len(self.reads),2)
            await self.ask(503,"who made it?")
            self.assertEqual(len(self.reads),2)
            self.assertIn("@QEditor", self.answers[-1][1])
            await self.ask(505,"What's the latest commit on studio/Other?")
            self.assertIn("@OtherEditor",self.answers[-1][1])
            self.work.close_db()
            await self.ask(507,"who wrote this?",502)
            self.assertIn("@QEditor",self.answers[-1][1])
            self.assertEqual(len(self.reads),3)
            await self.ask(509,"What's the latest commit on it?",506)
            self.assertIn("@OtherEditor",self.answers[-1][1])
            self.assertEqual(len(self.reads),4)
            await self.ask(511,"link?",502)
            self.assertIn("studio/Q/commit/",self.answers[-1][1])
            self.assertEqual(len(self.reads),4)
            self.assertFalse(self.apps.command("last commit on the Q repo and publish it"))
            self.assertFalse(self.apps.command("who pushed it to production?"))
            self.assertFalse(self.apps.command("latest commit on https://github.com.evil.example/acme/Q"))
            with self.work.db(readonly=True) as c:
                self.assertIsNone(self.work.conversation.referenced_read(c,"778",513,502))
                self.assertIsNone(self.work.conversation.referenced_read(c,"777",501,502))
                self.assertIsNone(self.work.conversation.referenced_read(c,"777",513,500))
                self.assertEqual(c.execute("SELECT count(*) FROM approvals").fetchone()[0],0)

    async def test_bounded_profile_and_catalog(self):
        with patch.object(self.apps,'Router',return_value=Obj(path="stub",request=self.provider)):
            await self.ask(501,"What can you do with GitHub?")
            self.assertIn('repositories',self.answers[-1][1])
            self.assertEqual(self.reads,[])
            await self.ask(503,"Which GitHub account is connected?")
            self.assertIn('studio',self.answers[-1][1])
            self.assertEqual(self.reads,["GITHUB_GET_THE_AUTHENTICATED_USER"])
            await self.ask(505,"kya haal hai bhai?")
            self.assertIn("badhiya",self.answers[-1][1])
            self.assertIsNone(self.apps.command("what can you do with github and create a repo"))

    async def test_owner_dispute(self):
        stamp=time.time()
        notice="Your interview has moved to Tuesday and the office will send a link."
        (self.profile/"state/rich_sent_index.json").write_text(json.dumps({
            '777:412':{'t':notice,'ts':stamp-3120}}))
        with self.work.db() as c:
            c.execute("""INSERT INTO work(id,origin,worker,chat,kind,status,title,changed,source,goal)
              VALUES('x','q','q','777','watch','waiting','Unrelated quote',?,'fixture','check')""",(stamp,))
            self.work.conversation.pointer(c,"777",398,"x")
        text="its his interview and not mine"
        self.assertIsNone(await self.ask(420,text))
        self.plugin.identity=lambda:("q","777","420")
        context=self.plugin.before_turn(platform="telegram",user_message=text,session_id="s",turn_id="t")["context"]
        self.assertNotIn("Unrelated quote",context)
        self.assertIn("corrects an attribution",context)
        self.assertIn(notice,context)

    async def test_shared_agenda_refresh(self):
        begin=threading.Event()
        release=threading.Event()
        def refresh(chat):
            begin.set()
            release.wait(2)
            here=datetime.now(self.work.continuity.ZONE)
            self.work.continuity.save_agenda(self.work,here,dict(tasks="ok",calendar0="ok"),
                                             [[]],[],until=here+timedelta(days=8))
            self.work.close_db()
        with patch.object(self.plugin,"refresh_agenda",side_effect=refresh) as fetch:
            first=asyncio.create_task(self.ask(701,"What do I have today?"))
            self.assertTrue(await asyncio.to_thread(begin.wait,1))
            other=asyncio.create_task(self.ask(703,"Show my agenda for tomorrow"))
            await asyncio.sleep(0)
            release.set()
            await asyncio.gather(first,other)
            self.assertEqual(len(self.answers),2)
            self.assertTrue(all("checked" in body for _,body in self.answers))
            await self.ask(705,"What's on my plate?")
            self.assertEqual(fetch.call_count,1)
            self.assertIsNone(self.plugin.agenda_request("What's on my plate and email me the list"))
            self.assertIsNone(self.plugin.agenda_request("Show my reminders for tomorrow"))
            self.assertFalse(self.plugin.agenda_request("What time is it?"))

if __name__=="__main__":
    unittest.main()
