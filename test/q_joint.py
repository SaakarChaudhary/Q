"""Offline joint Telegram decisions using synthetic tasks and receipts."""
import unittest
import q_decision_lines as fixtures
from q_decision_lines import b,w


class Joint(unittest.TestCase):
    setUp=fixtures.Decisions.setUp
    answers=fixtures.Decisions.answers
    reply=fixtures.Decisions.reply
    deliver=fixtures.Decisions.deliver

    def add(self,task,field="contract_duration",chat="owner",origin="q"):
        c=self.c
        if task!="task":
            c.execute("INSERT INTO work VALUES(?,1,?,?,'waiting',900,500)",(task,chat,origin))
            c.execute("INSERT INTO goals(task,target,metric,unit,automatic) VALUES(?,20,'applications','roles',1)",(task,))
        row=c.execute("SELECT * FROM work WHERE id=?",(task,)).fetchone()
        item=dict(label="Firm "+task,source=f"https://{task}.example/job",needs=field,detail="Contract duration policy")
        b.hold(c,w,row,item,1)
        self.assertEqual(b.ask(c,row,2),origin=="q")
        return row

    def test_exact_scope(self):
        self.add("task")
        self.add("second","preference")
        body=self.deliver()
        self.assertEqual(body.count("contract lengths"),1)
        self.assertIn("Firm task",body)
        self.assertIn("Firm second",body)
        self.add("third","contract_type")
        self.add("later")
        self.add("other",chat="other")
        self.add("foreign",origin="other")
        self.assertEqual(self.c.execute("SELECT count(*) FROM deliveries").fetchone()[0],4)
        self.assertFalse(b.open_receipt(self.c,"other","sent",4))
        self.assertIn("No answer",self.reply("approve"))
        self.assertIn("No answer",self.reply("Six months only for Firm second"))
        self.assertEqual(self.reply("Six months"),b.RECORDED)
        self.assertEqual(self.answers(),["Six months"]*2+[None]*4)
        self.assertEqual([r[0] for r in self.c.execute("SELECT id FROM work WHERE due=4")],["task","second"])
        self.assertIn("closed",self.reply("Seven months"))

    def test_rebuild(self):
        for task in ("task","second","third"):
            self.add(task)
        self.c.execute("UPDATE work SET revision=2 WHERE id='task'")
        self.c.execute("UPDATE work SET expires=3 WHERE id='third'")
        b.reconcile(self.c,3)
        self.assertEqual(self.c.execute("SELECT count(*) FROM deliveries").fetchone()[0],1)
        body=self.deliver()
        self.assertIn("Firm second",body)
        self.assertNotIn("Firm task",body)
        self.assertNotIn("Firm third",body)
        self.reply("12 months")
        self.assertEqual(self.answers(),[None,"12 months",None])

    def test_retire_in_flight(self):
        self.add("task")
        self.add("second")
        self.deliver()
        self.c.execute("UPDATE work SET status='running' WHERE id='task'")
        self.assertTrue(b.retire(self.c,self.row,"firmtask",3))
        self.assertFalse(b.retire(self.c,self.row,"firmtask",4))
        self.assertEqual(b.wake(self.c,self.row,4,2,500,0),4)
        b.plan(self.c,self.row,dict(items=[],remaining=2),5)
        self.assertGreater(b.wake(self.c,self.row,6,2,500,0),6)
        self.c.execute("UPDATE work SET status='completed' WHERE id='task'")
        self.assertTrue(b.open_receipt(self.c,"owner","sent",7))
        self.assertEqual(self.reply("Six months"),b.RECORDED)
        self.assertEqual(self.answers(),["Six months"])
        self.assertEqual(self.c.execute("SELECT count(*) FROM deliveries").fetchone()[0],1)

    def test_mixed_lines(self):
        b.hold(self.c,w,self.row,dict(label="Local",source="https://local.example/role",
                                      needs="contract_type"),1)
        self.add("task")
        second=self.add("second")
        body=self.deliver()
        self.assertIn("1. Local",body)
        self.assertIn("2. Firm task",body)
        self.assertIn("Line 1",self.reply("1. What does this mean? 2. Six months"))
        self.assertEqual(self.answers(),[None,"Six months","Six months"])
        self.assertEqual(self.reply("1. Permanent"),b.RECORDED)
        quantity=dict(items=[],remaining=2)
        self.assertEqual([a["answer"] for a in b.plan(self.c,second,quantity,5)["answers"]],["Six months"])
        self.c.execute("UPDATE goal_items SET source='https://new.example/job' WHERE task='second'")
        self.assertFalse(b.plan(self.c,second,quantity,6)["answers"])

    def test_changed_member(self):
        self.add("task")
        self.add("second")
        self.add("third")
        self.deliver()
        self.c.execute("UPDATE goal_items SET source='https://new.example' WHERE task='second'")
        self.c.execute("UPDATE work SET revision=2 WHERE id='third'")
        self.reply("Six months")
        self.assertEqual(self.answers(),["Six months",None,None])


if __name__=="__main__":
    unittest.main()
