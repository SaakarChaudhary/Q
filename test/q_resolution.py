"""Synthetic decision and correction replay. Run python3 -B test/q_resolution.py."""
import sqlite3
import unittest
from unittest.mock import patch

from q_watch_events import w, events, NOW, PLAN, post

chat="777"
conv=w.conversation


class Resolution(unittest.TestCase):
    def setUp(self):
        clock=patch("time.time",return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.c=c=sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.row_factory=sqlite3.Row
        w._init_schema(c)
        w.continuity.schema(c)
        c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,chat,changed)
            VALUES('a','q','a','q','watch','compare','Budget','blocked','777',?)""",(NOW,))
        c.execute("INSERT INTO plans(task) VALUES('a')")
        c.execute("""INSERT INTO decisions(task,rev,slot,step,review)
            VALUES('a',1,10,'ask','owner_decision')""")
        c.execute("""INSERT INTO deliveries(task,slot,revision,channel,target,status,receipt)
            VALUES('a',10,1,'telegram','777','accepted','11')""")
        for i in range(9):
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,chat,changed)
                VALUES(?,'q',?,'q','watch','check',?,'waiting','777',?)""",
                (str(i),str(i),"Other "+str(i),NOW+i+1))
        conv.pointer(c,chat,20,"8")

    def test_return_to_decision(self):
        c=self.c
        answer=conv.named_status(w,c,chat,21,"What do you still need from me?")
        self.assertIn("Budget",answer)
        self.assertNotIn("Other",answer)
        self.assertFalse(conv.open_decisions(c,"888"))
        conv.observe(c,chat,22,None,"Back to the budget")
        item=conv.snapshot(c,chat,22,"Budget")["work"][0]
        self.assertEqual(item["open_decisions"][0]["message"],"11")
        for body in ("proceed","send it","Which option?","approved"):
            self.assertFalse(w.execution.resume_answer(w,c,chat,"11",body))
        self.assertTrue(w.execution.resume_answer(w,c,chat,"11","Under 300"))
        self.assertFalse(conv.open_decisions(c,chat))
        self.assertFalse(w.execution.resume_answer(w,c,chat,"11","Under 400"))
        self.assertFalse(c.execute("SELECT 1 FROM approvals").fetchone())
        c.execute("UPDATE work SET worker='other' WHERE id='a'")
        self.assertIsNone(c.execute("SELECT context FROM plans WHERE task='a'").fetchone()[0])

    def test_closed_or_superseded(self):
        c=self.c
        for statement in ("UPDATE work SET revision=2","UPDATE work SET expires=1",
                          "UPDATE deliveries SET status='queued'",
                          "INSERT INTO decisions(task,rev,slot) VALUES('a',1,12)",
                          "INSERT INTO deliveries VALUES('1',12,'telegram','777',1,'','accepted','11',1)"):
            with self.subTest(statement=statement):
                c.execute("SAVEPOINT change")
                c.execute(statement)
                self.assertFalse(conv.open_decisions(c,chat))
                self.assertFalse(w.execution.resume_answer(w,c,chat,"11","Under 300"))
                c.execute("ROLLBACK TO change")
                c.execute("RELEASE change")

    def test_owner_scope_survives_priority_churn(self):
        c=self.c
        c.execute("INSERT INTO autonomy VALUES('a','[]','pricing',1)")
        for family,source,body,expiry in (("pricing","owner","Use monthly cost",NOW+30),
                ("pricing","worker","Send it",NOW+30),("travel","owner","Other trip",NOW+30),
                ("pricing","owner","Old price",NOW)):
            w.outcomes.save(c,"correction",family,body,source,expiry)
        for n in range(8):
            w.outcomes.save(c,"priority","general",str(n),"owner",NOW+60)
        def corrections(mid):
            return [p["note"] for p in conv.snapshot(c,chat,mid,"status")["priorities"]
                    if p["kind"]=="correction"]
        self.assertFalse(corrections(20))
        conv.observe(c,chat,21,"11","status")
        self.assertEqual(corrections(21),["Use monthly cost"])

    def test_form_and_preview_retire(self):
        c=self.c
        c.execute("UPDATE work SET expires=? WHERE id='1'",(NOW+60,))
        c.execute("INSERT INTO goal_items(task,identity,label,stage) VALUES('1','item','Example','question')")
        c.execute("""INSERT INTO goal_questions(task,revision,identity,field,slot,position)
                     VALUES('1',1,'item','attachment',-1,3)""")
        c.execute("INSERT INTO deliveries VALUES('1',-1,'telegram','777',1,'','accepted','12',1)")
        c.execute("""INSERT INTO approvals(id,origin,expires,state,task,revision)
                     VALUES('draft','q',?,'pending','2',1)""",(NOW+60,))
        c.execute("INSERT INTO proposal_delivery VALUES('draft','2',1,'13','shown',1)")
        items=conv.open_decisions(c,chat)
        self.assertEqual([i['kind'] for i in items],['question','form','preview'])
        self.assertEqual(items[1]['line'],3)
        c.execute("UPDATE goal_items SET stage='skipped'")
        c.execute("UPDATE approvals SET state='verified'")
        self.assertEqual(len(conv.open_decisions(c,chat)),1)

    def test_live_watch(self):
        c=self.c
        c.execute("""UPDATE work SET title='Workshop',claim='test',lease=?,status='running'
                     WHERE id='8'""",(NOW+100,))
        row=c.execute("SELECT * FROM work WHERE id='8'").fetchone()
        first=post()
        initial=events.apply(w,c,row,PLAN,first,NOW)
        self.assertFalse(conv.corrected_time(c,chat,"8"))
        updated=events.apply(w,c,row,PLAN,post(-5,"by 5pm PST tomorrow",first),NOW)
        self.assertEqual(updated["status"],"updated")
        self.assertEqual(updated["reminder_id"],initial["reminder_id"])
        conv.pointer(c,chat,21,"a")
        text="Should I still keep the workshop slot free?"
        conv.observe(c,chat,22,None,text)
        item=conv.snapshot(c,chat,22,text)["work"][0]
        answer=item["corrected_time"]
        self.assertIn("Disregard",answer)
        self.assertIn("05:30",answer)
        self.assertIn("06:30",answer)
        self.assertEqual(conv.named_status(w,c,chat,23,"Status of Workshop?"),answer)
        self.assertFalse(conv.corrected_time(c,"888","8"))
        self.assertFalse(conv.corrected_time(c,chat,"a"))
        c.execute("UPDATE work SET revision=revision+1 WHERE kind='reminder'")
        self.assertFalse(conv.corrected_time(c,chat,"8"))


if __name__=="__main__":
    unittest.main()
