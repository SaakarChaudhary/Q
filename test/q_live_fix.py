"""Regression checks through the Telegram plugin with no provider calls."""
import sys
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch, Mock
import q_dispatch

class Followups(unittest.IsolatedAsyncioTestCase):
    setUp=q_dispatch.Gateway.setUp
    ask=q_dispatch.Gateway.ask
    event=q_dispatch.Gateway.event
    deliver=q_dispatch.Gateway.deliver

    async def test_fast(self):
        for mid,text,word in [(10,"whats tomorrow’s date","Tomorrow"),(12,"how long would 12km take at 16kmph","45"),
                              (14,"also remind me in 50 mins to find my pump","pump"),(16,"what should i do first?","pump")]:
            decision=await self.ask(mid,text)
            self.assertEqual((decision or {}).get('action'),'skip',text)
            self.assertIn(word,self.answers[-1][1])
        self.assertNotIn("still processing",self.answers[-1][1])
        self.assertEqual(self.plugin.policy('browser_exec',{'code':'import datetime'})['action'],'block')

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
