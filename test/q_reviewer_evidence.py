"""Offline reviewer evidence tests. Run python3 -B test/q_reviewer_evidence.py."""
from contextlib import nullcontext
import json
import sys
import unittest
from unittest.mock import patch
import q_watch_events as fixtures
from jarvis_work_audit import load, PLUGIN

w = fixtures.w
with patch.dict(sys.modules, {"work": w}):
    runner = load("fixture_runner", PLUGIN / "runner.py")


class History(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.Events()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.c = c = fixture.c
        self.now = now = fixtures.NOW
        self.receipt = receipt = fixture.apply(fixtures.post())
        self.assertEqual(receipt["status"], "created")
        c.execute("UPDATE work SET due=?,cadence=30,mode='change' WHERE id='m'", (now,))
        w.authoring.save(c, "m", 1, fixtures.PLAN, "scheduled")
        self.row = dict(c.execute("SELECT * FROM work WHERE id='m'").fetchone())
        self.row["details"] = dict(authored=fixtures.PLAN, outcome=dict(contract={}, actions=[]))
        for i in range(1, 10):
            c.execute("INSERT INTO results VALUES('m',?,1,'PRIVATE','PRIVATE',?)", (now-i, now-i))
        c.execute("INSERT INTO validations VALUES('m',1,?,1,'PRIVATE')", (now-9,))
        c.execute("INSERT INTO outcome_runs VALUES('m',1,?,?,'ok','full',?)",
                  (now-9, now-9, json.dumps(receipt)))
        c.execute("""INSERT INTO deliveries VALUES('m',?,'telegram','777',1,'PRIVATE',
                     'accepted','PRIVATE',?)""", (now-1, now))
        db = patch.object(w, "db", side_effect=lambda *, readonly: nullcontext(c) if readonly else self.fail())
        db.start()
        self.addCleanup(db.stop)

    def history(self):
        return runner.host_history(self.row)

    def test_bounded_reopened_history(self):
        history = self.history()
        self.assertEqual(history["schedule"]["mode"], "change")
        self.assertEqual(len(history["results"]), 6)
        latest = history["results"][0]
        self.assertFalse(latest["review_passed"])
        self.assertTrue(latest["notification_accepted"])
        self.assertEqual(history["observations"][0]["status"], "waiting")
        for private in ("PRIVATE", self.receipt["url"], self.receipt["reminder_id"], "token", "777"):
            self.assertNotIn(private, json.dumps(history))
        self.c.execute("INSERT INTO validations VALUES('m',1,?,1,'PRIVATE')", (self.now-1,))
        self.c.execute("UPDATE deliveries SET target='other'")
        latest = self.history()["results"][0]
        self.assertTrue(latest["review_passed"])
        self.assertFalse(latest["notification_accepted"])

    def test_replay_keeps_original_notification(self):
        self.c.execute("UPDATE deliveries SET slot=?", (self.now-9,))
        self.c.execute("INSERT INTO validations VALUES('m',1,?,1,'PRIVATE')", (self.now-2,))
        self.c.execute("INSERT INTO outcome_runs VALUES('m',1,?,?,'ok','full',?)",
                       (self.now-2, self.now-2, json.dumps(dict(self.receipt, status="unchanged"))))
        observations = self.history()["observations"]
        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["effect"], "unchanged")
        self.assertEqual(observations[0]["notification_accepted_at_slot"], self.now-9)

    def test_scope(self):
        for change in (dict(chat="other"), dict(claim="old"), dict(revision=2), dict(id="other"),
                       dict(due=1), dict(cadence=None)):
            self.assertEqual(runner.host_history(dict(self.row, **change)), {})
        for sql in ("UPDATE validations SET rev=2", "UPDATE validations SET ok=0",
                    "UPDATE watch_observations SET monitor='other'", "UPDATE watch_events SET chat='other'",
                    "UPDATE work SET revision=2 WHERE kind='reminder'",
                    "UPDATE outcome_runs SET receipt='malformed'"):
            self.c.execute("SAVEPOINT mismatch")
            self.c.execute(sql)
            self.assertEqual(self.history()["observations"], [], sql)
            self.c.execute("ROLLBACK TO mismatch")
            self.c.execute("RELEASE mismatch")

    def test_reminder_transport(self):
        self.c.execute("UPDATE work SET due=NULL,status='completed' WHERE kind='reminder'")
        self.c.execute("""INSERT INTO deliveries VALUES(?,?,'telegram','777',1,'PRIVATE',
                        'accepted','PRIVATE',?)""", (self.receipt["reminder_id"],self.receipt["due"],self.now))
        self.assertTrue(self.history()["observations"][0]["reminder_accepted"])
        for sql in ("UPDATE deliveries SET status='uncertain'", "UPDATE deliveries SET status='accepted',receipt=''"):
            self.c.execute(sql)
            self.assertFalse(self.history()["observations"][0]["reminder_accepted"])

    def test_both_prompts(self):
        self.row.update(prior="PRIVATE", summary="PRIVATE", evidence="PRIVATE")
        self.row["details"]["outcome"]["prior_check"] = "PRIVATE"
        result = dict(state="watch", signal="quiet", evidence="limited read", summary="Checked.")
        with patch.object(w.coord, "linked_context", return_value=[]), \
             patch.object(w.adaptive, "worker_options", return_value=[]), \
             patch.object(runner.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = json.dumps(result)
            runner.examine(self.row)
            run.return_value.stdout = '{"pass":false}'
            self.assertFalse(runner.review(self.row, result)["pass"])
            self.assertEqual(run.call_count, 2)
            for call in run.call_args_list:
                prompt = call.kwargs["input"]
                self.assertIn(json.dumps(self.history()), prompt)
                self.assertIn("no proof that no updates", prompt)
                self.assertNotIn("PRIVATE", prompt)


if __name__ == "__main__":
    unittest.main()
