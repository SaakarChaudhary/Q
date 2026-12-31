"""Regression checks through the Telegram plugin with no provider calls."""
import sys
import asyncio
import threading
import json
import time
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch, Mock
import q_dispatch

class Followups(unittest.IsolatedAsyncioTestCase):
    setUp=q_dispatch.Gateway.setUp
    ask=q_dispatch.Gateway.ask
    event=q_dispatch.Gateway.event
    deliver=q_dispatch.Gateway.deliver

    async def test_quiet_policy_and_observed_progress(self):
        await self.ask(100,"what are your quiet hours for routine scheduled reports in IST?")
        self.assertIn("22:00 to 06:00 IST",self.answers[-1][1])
        self.assertFalse(self.plugin.reporting.asks_policy("what are your quiet hours and change them"))
        await self.ask(102,"prepare a comparison table with sources",_busy_observed=True)
        self.assertIn("building",self.answers[-1][1])
        await self.telegram.send('777','Ready',reply_to='102')
        self.assertFalse(self.telegram._q_ack_tasks)

    async def test_recent_public_question_and_freshness_boundary(self):
        w=self.work
        f=w.followups
        f.request(w,"777",700,"whats happening with chip financing?")
        prepared=(*f.plan("The chip financing deal was reported on Monday."),[["https://example.org/news","Supplier not named."]])
        with w.db() as c:
            f.record(c,"777",700,701,prepared)
            c.execute("UPDATE q_research_jobs SET state='done' WHERE receipt=701")
            c.execute("UPDATE q_followups SET answers=? WHERE receipt=701",(json.dumps({"What about chip financing?":"The filing did not identify a supplier."}),))
        text="which parts of the chip financing story are just reporting?"
        plan=f.select(w,"777",702,text)
        self.assertTrue(f.can_reuse(text,plan))
        for bad in ("what is the latest chip financing update?", "what does my chip financing email say?", "can you send it?"):
            self.assertFalse(f.can_reuse(bad,plan))
        with patch.object(w.quick_reads,"summarize",return_value=("The filing leaves the supplier unnamed.",{})) as gen:
            await self.ask(702,text)
            gen.assert_called_once()
        self.assertIn("unnamed",self.answers[-1][1])
        self.assertIsNone(f.select(w,"777",708,text)["research"])

    async def test_fast(self):
        for mid,text,word in [(10,"whats tomorrow’s date","Tomorrow"),(12,"how long would 12km take at 16kmph","45"),
                              (14,"also remind me in 50 mins to find my pump","pump"),(16,"what should i do first?","pump")]:
            decision=await self.ask(mid,text)
            self.assertEqual((decision or {}).get('action'),'skip',text)
            self.assertIn(word,self.answers[-1][1])
        self.assertNotIn("still processing",self.answers[-1][1])
        self.assertEqual(self.plugin.policy('browser_exec',{'code':'import datetime'})['action'],'block')

    async def test_research_correction_and_prepared_answer(self):
        read=self.work.quick_reads
        started=threading.Event()
        release=threading.Event()
        self.addCleanup(release.set)
        def sources(topic):
            if topic=="north":
                started.set()
                release.wait(3)
            return [("example.org","https://example.org/report","Public report","New trains run to "+topic)]
        def model(**kw):
            answer="1 The new trains run to south.\nwhy 1 Commuters now have a new train route."
            return Obj(choices=[Obj(message=Obj(content=answer),finish_reason="stop")])
        with patch.object(read,"sources",side_effect=sources) as search, \
             patch.object(self.plugin.memory,"model_settings",return_value=dict(provider="openai-codex",default="test")), \
             patch.dict(sys.modules,{"agent.auxiliary_client":Obj(call_llm=model)}):
            task=asyncio.create_task(self.ask(301,"whats up in north"))
            self.assertTrue(await asyncio.to_thread(started.wait,1))
            await self.ask(302,"sorry south")
            self.assertEqual((await asyncio.wait_for(task,.5))["action"],"skip")
            self.assertEqual([a for a,_ in self.answers],["302"])
            self.assertIn("south",self.answers[-1][1])
            self.assertNotIn("Commuters",self.answers[-1][1])
            await self.ask(304,"why does that matter?")
            self.assertIn("Commuters",self.answers[-1][1])
            self.assertEqual(search.call_count,2)
            self.assertIsNone(read.start("888",306,"who's involved?"))
            self.assertIsNone(read.start("777",307,"who's involved?"))
            release.set()
        self.assertIsNone(read.topic("whats happening in my inbox"))
        self.assertIsNone(read.topic("what's up in Paris and send this to Alex"))
        self.assertIsNone(read.correction("sorry send it to Alex"))

    def test_search_uses_configured_engine_first(self):
        from json import dumps
        tool=Mock(return_value=dumps(dict(data=dict(web=[dict(title="Report",description="Details",url="https://example.org/item")]))))
        with patch.dict(sys.modules,{"tools.web_tools":Obj(web_search_tool=tool,_get_search_backend=lambda:"searxng")}):
            self.assertEqual(len(self.work.quick_reads.sources("London")),1)
            self.assertTrue(tool.call_args.args[0].startswith("!yh London"))
            tool.assert_called_once()

    async def test_native_read_redirect_and_named_cancel(self):
        agent=Obj(_supports_active_turn_redirect=True)
        active=self.event(400,"find the exchange rate for yen")
        self.gateway._session_key_for_source=lambda src:"q"
        self.gateway._peek_session_state=lambda _:Obj(turn=Obj(agent=agent,running_event=lambda:active))
        self.gateway._redirect_active_turn=Mock(return_value=True)
        self.assertEqual((await self.ask(402,"i meant euros"))["action"],"skip")
        self.gateway._redirect_active_turn.assert_called_once()
        active.text="send an email to Alex"
        await self.ask(404,"sorry Thomas")
        self.gateway._redirect_active_turn.assert_called_once()
        await self.ask(406,"remind me in 50 minutes to check the samples")
        await self.ask(408,"cancel the reminder to check the samples")
        self.assertIn("Cancelled",self.answers[-1][1])
        with self.work.db() as c:
            self.assertFalse(self.work.personal_tasks.listing(c,"777")["reminders"])

    async def test_preloaded_list_and_historical_topics(self):
        await self.ask(651,"add a task to check the cables")
        await self.ask(653,"how many tasks are open?")
        self.assertEqual(self.answers[-1][1],"1 open task.")
        await self.ask(655,"which ones?")
        self.assertIn("check the cables",self.answers[-1][1])
        await self.ask(657,"how many tasks are open?")
        self.assertIsNone(self.work.rapid.next_list(self.work,"888",659,"which ones?"))
        self.assertIsNone(self.work.rapid.next_list(self.work,"777",661,"which ones?"))
        history=[(1,(1,"what's up in France","An update.")),(2,(2,"who's involved?","A reply.")),
                 (3,(3,"what's up in Spain","An update.")),(4,(4,"why does that matter?","A reply."))]
        self.assertEqual(self.plugin.memory.followup_types(self.work,history,"Spain"),["why","who"])

    async def test_progress_with_reaction_and_silence(self):
        self.plugin.ACK_DELAY=.01
        self.telegram._set_reaction.return_value=True
        await self.ask(701,"build me a comparison table with sources")
        await asyncio.sleep(.05)
        self.assertIn("building",self.answers[-1][1])
        self.plugin.progress("777","701","web_search",{"data":{"web":[]}},"success")
        await asyncio.sleep(0)
        self.assertFalse(self.plugin._PROGRESS["777","701"]["stages"])
        self.plugin.progress("777","701","web_search",{"data":{"web":[{}]}},"success")
        await asyncio.sleep(0)
        self.assertEqual(self.plugin._PROGRESS["777","701"]["stages"],{"web_search"})
        await self.telegram.send("777","Done",reply_to="701")
        await asyncio.sleep(0)
        self.assertFalse(self.plugin._PROGRESS)
        await self.ask(703,"build me a comparison table with sources, no updates")
        self.assertFalse(self.plugin._PROGRESS)

    async def test_unbounded_fact_preparation_and_revisions(self):
        w=self.work
        f=w.followups
        self.plugin.install_dialogue(self.gateway,self.event(810,"hi").source)
        with w.db() as c:
            w.conversation.pointer(c,"777",810,None)
        f.capture(w,"777",810,"web_search",{"data":{"web":[{"title":"Public report","description":"The interest rate is fixed.","url":"https://example.org/report"}]}},"ok")
        await self.telegram.send("777","The loan has a fixed interest rate, a $15.7 billion ceiling, 20% collateral, a June 12 deadline, a 4-year term and a guarantee.",reply_to="810")
        with w.db() as c:
            import json
            rows=json.loads(c.execute("SELECT branches FROM q_followups WHERE receipt=811").fetchone()[0])
            self.assertGreater(len(rows),5)
        q=f.select(w,"777",816,"what is collateral?")
        self.assertTrue(q["matched"])
        self.assertEqual(q["sources"][0][0],"https://example.org/report")
        self.assertIsNone(f.select(w,"888",817,"what is collateral?"))
        self.assertIsNone(f.select(w,"777",817,"what is collateral and send an email?"))
        self.assertIsNone(f.select(w,"777",817,"what is the password?"))
        self.assertIsNone(f.select(w,"777",817,"what is collateral?",reply="809"))
        with w.db() as c:
            c.execute("UPDATE q_followups SET stamp=0 WHERE receipt=811")
        self.assertIsNone(f.select(w,"777",818,"what is collateral?"))

    async def test_persistent_research_job_resumes_once(self):
        w=self.work
        f=w.followups
        f.request(w,"777",900,"whats happening in albania")
        prepared=({"albania","latest"},[["detail",None,"Albania has a public event."]],
                  [["https://example.org/report","Albania public event source"]])
        with w.db() as c:
            w.conversation.pointer(c,"777",900,None)
            f.record(c,"777",900,901,prepared)
            row=c.execute("select * from q_research_jobs where chat='777' and anchor=900").fetchone()
            self.assertEqual(row["state"],"queued")
            self.assertEqual(row["subject"],"albania")
        with patch.object(f,"search",return_value=[]), patch.object(f,"synthesize",return_value={"why?":"The reason is sourced."}):
            self.assertEqual(await f.resume(w,self.plugin.memory,"777"),1)
            for _ in range(30):
                await asyncio.sleep(.01)
                with w.db(readonly=True) as c:
                    row=c.execute("select state,checkpoint from q_research_jobs where chat='777' and anchor=900").fetchone()
                if row["state"]=="done":break
            self.assertEqual(row["state"],"done")
            self.assertTrue(json.loads(row["checkpoint"])["answers"])
            self.assertEqual(await f.resume(w,self.plugin.memory,"777"),0)
            with w.db() as c:
                row=c.execute("select id,receipt from q_research_jobs where chat='777' and anchor=900").fetchone()
                checkpoint=dict(prepared=[sorted(prepared[0]),prepared[1],prepared[2]],
                                queries=[["evidence","albania evidence"],["term","albania term"]],
                                rows=prepared[2],completed=[0])
                c.execute("update q_research_jobs set state='running',lease_until=?,checkpoint=? where id=?",
                          (int(time.time())-10,json.dumps(checkpoint),row["id"]))
            f._jobs.clear()  # Simulate a process restart after the first source checkpoint.
            with patch.object(f,"search",return_value=[["https://example.org/term","Albania term source"]]) as second, \
                 patch.object(f,"synthesize",return_value={"why?":"The reason is sourced."}):
                resumed=await f.resume(w,self.plugin.memory,"777")
                self.assertEqual(resumed,1)
                for _ in range(30):
                    await asyncio.sleep(.01)
                    with w.db(readonly=True) as c:
                        state=c.execute("select state from q_research_jobs where chat='777' and anchor=900").fetchone()[0]
                    if state=="done":break
                self.assertEqual(state,"done")
                self.assertEqual(second.call_count,1)
        with w.db() as c:
            for n,category in enumerate(("amount","amount","amount")):
                c.execute("INSERT OR IGNORE INTO q_followup_history VALUES(?,?,?,?,?,?)",
                          ("777",901,910+n,category,1,int(time.time())))
        self.assertIn("amount",f.learning_context(w,"777"))
        self.assertFalse(f.learning_context(w,"888"))
        self.assertTrue(f._READ.match("has oracle drawn any money?"))
        self.assertIsNone(f.request(w,"888",902,"whats happening in albania"))

    async def test_research_before_followup(self):
        w=self.work
        f=w.followups
        self.plugin.install_dialogue(self.gateway,self.event(820,"hi").source)
        with w.db() as c:w.conversation.pointer(c,"777",820,None)
        f.request(w,"777",820,"why did the government close the railway")
        f.capture(w,"777",820,"web_extract",
                  '<untrusted_tool_result source="web_extract">\nDATA\n\n{"results":[{"url":"https://example.org/train","content":"The bypass is a new line around the city."}]}\n</untrusted_tool_result>',"success")
        with patch.object(f,"search",return_value=[["https://example.org/route","The bypass is a new line around the city."]]) as search, \
             patch.object(f,"synthesize",return_value={"What is the bypass?":"The bypass is a new line around the city."}):
            await self.telegram.send("777","The new bypass is part of the project.",reply_to="820")
            await asyncio.gather(*list(f._jobs.values()))
            self.assertTrue(search.called)
            await self.ask(822,"what is the bypass?")
            self.assertIn("new line",self.answers[-1][1])
        self.assertIsNone(f.public_topic(w,"why did my manager call?"))
        self.assertFalse(f.match_answer("what is the loan?",{"what is the bypass?":"wrong"}))

    async def test_exact_prepared_question_beats_older_topic_overlap(self):
        w=self.work
        f=w.followups
        with w.db() as c:
            for anchor,body in ((840,"The report covered the train, its route and the original route plan."),
                                (842,"The train follows the revised route in the route plan."),
                                (844,"The train runs north.")):
                w.conversation.pointer(c,"777",anchor,None)
                f.record(c,"777",anchor,anchor+1,f.prepare(w,"777",anchor,body))
            c.execute("UPDATE q_followups SET answers=? WHERE receipt=845",
                      ('{"What did the original route plan say about the train?":"The route runs north."}',))
        await self.ask(846,"what did the original route plan say about the train?")
        self.assertEqual(self.answers[-1][1],"The route runs north.")
        self.assertEqual(f.select(w,"777",850,"what did the original route plan say about the train?",reply="841")["receipt"],841)

    async def test_prepared_context_enters_llm_before_question(self):
        w=self.work
        f=w.followups
        body="Oracle disclosed no borrowings outstanding as of November 30 under its $15.7 billion supplier facility."
        with w.db() as c:
            w.conversation.pointer(c,"777",900,None)
            f.record(c,"777",900,901,f.prepare(w,"777",900,body))
            w.conversation.pointer(c,"777",902,None)
        with w.db() as c:
            c.execute("update q_followups set answers=? where receipt=901",
                      ('{"Has Oracle drawn any of the money?":"No borrowings were outstanding on November 30, according to Oracle’s filing."}',))
        with patch.object(self.plugin,"identity",return_value=("q","777","902")):
            result=self.plugin.before_turn(platform="telegram",session_id="owner",turn_id="prepared-context",
                user_message="has oracle drawn any money?")
        self.assertIn("No borrowings were outstanding",result["context"])
        self.assertIn("Oracle’s filing",result["context"])

    async def test_prepared_parent_without_word_overlap(self):
        w=self.work
        f=w.followups
        with w.db() as c:
            w.conversation.pointer(c,"777",910,None)
            f.record(c,"777",910,911,f.prepare(w,"777",910,"The company arranged financing."))
            c.execute("update q_followups set answers=? where receipt=911",
                      (json.dumps({"Has the company borrowed yet?":"No funds drawn.",
                                   "What are the reported loan terms?":"Five years at a fixed rate."}),))
        await self.ask(912,"has the company borrowed yet?")
        self.assertEqual(self.answers[-1][1],"No funds drawn.")
        await self.ask(914,"what are the reported loan terms?")
        self.assertEqual(self.answers[-1][1],"Five years at a fixed rate.")
        with w.db() as c:
            f.record(c,"777",916,917,f.prepare(w,"777",916,"The museum opens Friday."))
        other=f.select(w,"777",918,"what are the reported loan terms?")
        self.assertFalse(other and other["answer"])
        self.assertIsNone(f.select(w,"777",919,"send the reported loan terms"))

    async def test_missing_bot_flag(self):
        await self.ask(40,"remind me in 50 mins to find the camera charger")
        ev=self.event(42,"found it, cancel this one",41)
        ev.reply_to_is_own_message=False
        self.plugin.incoming(ev,self.gateway)
        await self.ask(43,"whats my next priority?")
        self.assertIn("still processing",self.answers[-1][1])
        self.plugin.turn_guard.settle("777",42)
        await self.ask(45,"what am i still being reminded about?")
        self.assertNotIn("still processing",self.answers[-1][1])

    async def test_refusal(self):
        p=self.plugin
        card=Obj(chat_id='777',choices=['once','deny'],command='<browser_exec> (plugin approval rule)',
                 description='Can I check the current page?',session_key='qsession',request_id='id1')
        p.turn_guard.card(card,Obj(message_id='90',success=True),'777',card.description)
        resolve=Mock(return_value=1)
        fake=Obj(resolve_gateway_approval_card=resolve,list_gateway_approvals=lambda _: [dict(request_id='id1')])
        with patch.dict(sys.modules,{'tools.approval':fake}):
            self.assertIsNone(p.turn_guard.refuse('777','88','no, why?'))
            self.assertIsNone(p.turn_guard.refuse('777','90','yes, why?'))
            self.assertIsNone(p.turn_guard.refuse('888','90','no, why?'))
            ev=self.event(92,'no, what for?',90)
            ev.reply_to_is_own_message=False
            await self.plugin.dispatch_turn(ev,self.gateway)
            resolve.assert_called_once_with('qsession','deny','id1',actor_id='777',admitted=True)
            self.assertIn('declined',self.answers[-1][1])
            self.assertIsNone(p.turn_guard.refuse('777','90','no, why?'))

    async def test_scope(self):
        p=self.plugin
        p.incoming(self.event(96,'draft a whatsapp pitch for the owner'),self.gateway)
        with patch.object(p,'identity',return_value=('q','777','96')):
            msg='Hi, this leaves us a 32% gross margin.'
            self.assertNotIn('32%',p.reply_voice(platform='telegram',response_text=msg))
            self.assertIn('held',p.handle({'action':'send','message':msg}))
            with p.work.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM approvals').fetchone()[0],0)

    def test_stale(self):
        t=self.plugin.turn_guard
        t.remember('777',1,'80 calls a day at 2 minutes each')
        t.remember('777',2,'what should i charge for this?')
        t.remember('777',3,'actually average call length is 3 minutes')
        estimate='At 2 minutes per call the price would be too low.'
        self.assertNotIn('2 minutes',t.revised('777',2,estimate))
        self.assertNotIn('4800',t.revised('777',1,'That’s 1,600 minutes/month, costing ₹4800.'))
        self.assertEqual(t.revised('777',3,estimate),estimate)
        self.assertEqual(t.revised('other',2,estimate),estimate)
        t.remember('777',4,'remind me later to collect my coat')
        t.remember('777',5,'what should I tackle first?')
        self.assertTrue(t.pending('777',5))
        t.settle('777',4)
        self.assertFalse(t.pending('777',5))

if __name__=='__main__':unittest.main()
