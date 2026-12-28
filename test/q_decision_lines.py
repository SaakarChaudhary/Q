"""Offline direct-reply and question lifecycle checks with synthetic SQLite ledgers."""
import re
import sqlite3
import unittest
from types import SimpleNamespace
from jarvis_work_audit import PLUGIN,load

b=load("decision_batches",PLUGIN/"batches.py")
goals=load("decision_goals",PLUGIN/"goals.py")
shortlist=load("decision_shortlist",PLUGIN/"shortlist.py")
w=SimpleNamespace(goals=goals,SECRET=re.compile("synthetic-secret"))


class Decisions(unittest.TestCase):
    def setUp(self):
        self.c=c=sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.row_factory=sqlite3.Row
        for module in (goals,shortlist,b):
            module.schema(c)
        c.executescript("""
            CREATE TABLE work(id,revision,chat,origin,status,expires,due);
            INSERT INTO work VALUES('task',1,'owner','q','waiting',900,500);
            INSERT INTO goals(task,target,metric,unit,automatic) VALUES('task',20,'applications','roles',1);
            CREATE TABLE deliveries(task,slot,channel,target,revision,body,updated,status DEFAULT 'queued',
                receipt,PRIMARY KEY(task,slot,channel,target));
        """)
        self.row=c.execute("SELECT * FROM work").fetchone()

    def prepare(self,*fields):
        for i,field in enumerate(fields):
            needs,detail=field if isinstance(field,tuple) else (field,"Example role")
            item=dict(label=f"Firm {i}",source=f"https://firm{i}.example/role",needs=needs,detail=detail)
            self.assertTrue(b.hold(self.c,w,self.row,item,1))
        self.assertTrue(b.ask(self.c,self.row,2))
        self.assertFalse(b.ask(self.c,self.row,3))

    def deliver(self):
        self.c.execute("UPDATE deliveries SET status='accepted',receipt='sent' WHERE status='queued'")
        return self.c.execute("SELECT body FROM deliveries WHERE receipt='sent'").fetchone()[0]

    def reply(self,text):
        return b.reply(self.c,w,"owner","sent",text,4)

    def answers(self):
        return [r[0] for r in self.c.execute("SELECT answer FROM goal_questions ORDER BY id")]

    def test_mixed_and_followup(self):
        self.prepare("location","experience","preference")
        self.deliver()
        msg=self.reply("1. Central 2. 5.5 3. What does that mean?")
        self.assertIn("Line 3",msg)
        self.assertIn("recorded",msg)
        self.assertEqual(self.answers(),["Central","5.5",None])
        self.assertEqual(self.reply("Remote"),b.RECORDED)
        self.assertEqual(self.answers(),["Central","5.5","Remote"])
        self.assertIn("closed",self.reply("3. Hybrid"))

    def test_protected(self):
        self.prepare("location","experience","private_field","attachment")
        self.deliver()
        msg=self.reply("1. Central\n2. 5\n3. synthetic-secret\n4. Where do I submit it?")
        self.assertIn("secure site",msg)
        self.assertNotIn("synthetic-secret",msg)
        self.assertEqual(self.answers(),["Central","5",None,None])
        self.assertEqual(self.reply("3) done 4) skip"),b.RECORDED)
        self.assertEqual(self.answers(),["Central","5","done","skip"])

    def test_pasted_duplicates_and_partial(self):
        self.prepare("location","experience","work_mode")
        self.deliver()
        self.reply("• 1) North\n• 2: 3.25 years; 1. South 9. unknown")
        self.assertEqual(self.answers(),[None,"3.25 years",None])
        self.reply("(3) Remote, (1) West")
        self.assertEqual(self.answers(),["West","3.25 years","Remote"])

    def test_numeric_ranges_and_single_decimal(self):
        self.prepare("experience","contract_duration","work_mode")
        self.deliver()
        self.reply("2. 3 - 5 months 3. Remote")
        self.assertEqual(self.answers(),[None,"3 - 5 months","Remote"])
        self.assertEqual(self.reply("2.5"),b.RECORDED)
        self.assertEqual(self.answers(),["2.5","3 - 5 months","Remote"])

    def test_no_wake_or_authority(self):
        self.prepare("location","experience")
        self.deliver()
        for body in ("1. West 2. approve","1. please clarify","2. synthetic-secret","1. East 1. West"):
            self.assertIn("No answer",self.reply(body))
        self.assertEqual(self.answers(),[None,None])
        self.assertEqual(self.c.execute("SELECT due FROM work").fetchone()[0],500)
        self.c.execute("UPDATE work SET revision=2")
        self.assertIsNone(self.reply("1. West"))
        self.assertEqual(self.answers(),[None,None])

    def test_scope(self):
        self.prepare("contract_duration",("preference","Contract duration policy"),
                     "contract_type","contract_type","preference","preference")
        body=self.deliver()
        self.assertEqual(body.count("contract lengths"),1)
        self.assertEqual(body.count("types of employment"),1)
        self.assertEqual(body.count("Which option"),2)
        self.assertTrue(all(f"Firm {i}" in body for i in range(6)))
        self.assertEqual(self.reply("1. Six months 2. Permanent"),b.RECORDED)
        self.assertEqual(self.answers(),["Six months"]*2+["Permanent"]*2+[None,None])
        self.assertEqual(self.c.execute("SELECT count(*) FROM deliveries").fetchone()[0],1)

    def test_retire_queued_and_sent(self):
        self.prepare("location","experience","preference")
        self.c.execute("INSERT INTO shortlist(task,identity,stage) VALUES('task','firm0','held')")
        self.assertTrue(b.retire(self.c,self.row,"firm0",3))
        self.assertFalse(b.retire(self.c,self.row,"firm0",3))
        self.assertEqual(shortlist.counts(self.c,"task"),{"skipped":1})
        self.assertNotIn("Firm 0",self.deliver())
        self.c.execute("UPDATE goal_items SET stage='confirmed' WHERE identity='firm1'")
        self.assertFalse(b.ask(self.c,self.row,4))
        self.reply("1. 7 2. Remote")
        self.assertEqual(self.answers(),["Remote"])
        self.assertEqual(self.c.execute("SELECT stage FROM goal_items WHERE identity='firm1'").fetchone()[0],"confirmed")
        self.assertEqual(self.c.execute("SELECT count(*) FROM deliveries").fetchone()[0],1)


if __name__=="__main__":
    unittest.main()
