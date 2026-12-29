"""Offline SQLite watch recovery tests. Run python3 -B test/q_watch_health.py."""
from datetime import datetime
import re
import unittest
from unittest.mock import patch

import q_dispatch


def ist(value):
    return int(datetime.fromisoformat("2026-12-27T"+value+"+05:30").timestamp())


class Health(unittest.TestCase):
    deliver=q_dispatch.Gateway.deliver

    def setUp(self):
        q_dispatch.Gateway.setUp(self)
        self.w=self.work
        self.clock=self.enterContext(patch("time.time",return_value=ist("09:00")))

    def start(self,**options):
        args=dict(title="Transit bulletin",source_id="demo",instructions="Read transit bulletins",
                  minutes=60,until_stopped=True,mode="each")
        self.task=self.w.create("q",dict(args,**options),"777","1")["id"]

    def row(self):
        with self.w.db() as c:
            return c.execute("SELECT * FROM work WHERE id=?",(self.task,)).fetchone()

    def cycle(self,coverage="unavailable",**extra):
        self.clock.return_value=self.row()["due"]
        job=self.w.claim(self.task)
        self.assertTrue(job)
        result=dict(state="watch",coverage=coverage,summary="Synthetic diagnostic",
                    signal="sample",evidence="Fixture bulletin")
        self.w.finish(job,dict(result,**extra))
        return self.row()["due"]

    def episode(self):
        for coverage in ("partial","unavailable","blocked","partial","unavailable"):
            if coverage=="blocked":
                self.cycle(state="blocked",temporary=True)
            else:
                self.cycle(coverage)
            self.w.close_db()

    def test_direct_health(self):
        self.start()
        self.episode()
        with patch.object(self.w.component('computer'),'execute',return_value=dict(exit=0,output='55',truncated=False)):
            answer=self.w.initiative.health(self.w,'777')
            self.assertIn('5 incomplete checks',answer)
            self.assertIn('verified the calculation sandbox',answer)
            with self.assertRaises(ValueError):self.w.initiative.health(self.w,'999')

    def test_sustained_only_and_new_episode(self):
        self.start()
        for i,delay in enumerate((30,90,300,900)):
            due=self.cycle("partial" if i%2 else "unavailable")
            self.assertEqual(due,self.clock.return_value+delay)
            self.assertIsNone(self.w.delivery())
        self.assertEqual(self.cycle(),ist("10:00"))
        message=self.w.delivery()
        self.assertIn("check the source",message["body"])
        self.assertNotIn("Synthetic diagnostic",message["body"])
        self.w.record_delivery(message,"accepted")
        self.cycle("partial")
        self.assertIsNone(self.w.delivery())
        self.cycle("full",summary="New departure")
        self.assertEqual(self.row()["failures"],0)
        self.w.record_delivery(self.w.delivery(),"accepted")
        self.episode()
        self.assertIn("check the source",self.w.delivery()["body"])

    def test_quiet_hours_and_restart(self):
        self.clock.return_value=ist("22:00")
        self.start()
        self.episode()
        self.assertIsNone(self.w.delivery())
        self.clock.return_value=ist("05:59:59")+86400
        self.w.due_work()
        self.assertIsNone(self.w.delivery())
        self.clock.return_value+=1
        self.w.due_work()
        self.w.close_db()
        self.assertIn("check the source",self.w.delivery()["body"])
        self.assertIsNone(self.w.delivery())

    def test_queued_at_dusk_then_recovered(self):
        self.clock.return_value=ist("21:30")
        self.start()
        self.episode()
        self.clock.return_value=ist("22:00")
        self.assertIsNone(self.w.delivery())
        self.cycle("full",summary="Last bus now boarding")
        self.assertEqual(self.w.delivery()["body"],"Last bus now boarding")
        self.clock.return_value=ist("06:00")+86400
        self.assertIsNone(self.w.delivery())

    def test_lost_wake_coalesces_without_replaying_delivery(self):
        self.start(until_stopped=False,stop="End of day",expires="2026-12-27T23:00:00+05:30")
        self.cycle("full",summary="Initial report")
        self.w.record_delivery(self.w.delivery(),"accepted")
        due=self.cycle("partial")
        with self.w.db() as c:
            c.execute("UPDATE work SET due=NULL WHERE id=?",(self.task,))
        self.clock.return_value=due+7200
        self.assertEqual(self.w.due_work(),[self.task])
        job=self.w.claim(self.task)
        self.assertIsNone(self.w.claim(self.task))
        self.w.finish(job,dict(state="watch",summary="Fresh report",signal="fresh",evidence="Source"))
        self.assertEqual(self.row()["due"],ist("13:00"))
        self.assertEqual(self.w.delivery()["body"],"Fresh report")
        self.assertIsNone(self.w.delivery())

    def test_verified_partial_reminder_at_night_is_not_replayed(self):
        self.clock.return_value=ist("22:00")
        args=dict(title="Workshop",source_id="workshop",instructions="Read workshop announcements",
                  minutes=30,until_stopped=True,trigger="Workshop time announced",effect="reminder",
                  timezone="Asia/Kolkata",source_url="https://example.org/news")
        item=self.w.create("q",args,"777","2")
        self.task=item["id"]
        self.w.authoring.activate(self.w,"777",re.search(r"/watch (\w+)",item["show_exactly"])[1])
        observation=dict(url="https://example.org/news/1",post_id="1",author="example.org",
                         text="Workshop 2026-12-28T04:00:00+05:30",when="2026-12-28T04:00:00+05:30",
                         published_at="2026-12-27T21:59:00+05:30")
        for _ in range(2):
            self.cycle("partial",observation=observation,_checks=["Publisher confirmed"])
            self.w.close_db()
        with self.w.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM work WHERE kind='reminder'").fetchone()[0],1)
        self.assertIn("04:00",self.w.delivery()["body"])
        self.assertIsNone(self.w.delivery())

    def test_window_boundary_and_stop(self):
        self.start(timezone="Asia/Kolkata",windows=[dict(start="09:00",end="09:01",minutes=1)])
        self.assertEqual(self.cycle(),ist("09:00:30"))
        self.assertEqual(self.cycle(),ist("09:00")+86400)
        self.w.manage("q","777","2",dict(action="stop",id=self.task,revision=1))
        self.clock.return_value+=86400
        self.assertFalse(self.w.due_work())
        self.assertIsNone(self.w.delivery())


if __name__=="__main__":
    unittest.main()
