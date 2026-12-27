"""Offline fixtures only. Run python3 -B test/q_watch_events.py."""
import sqlite3
import unittest
from datetime import datetime
from jarvis_work_audit import load, PLUGIN

events = load("watch_events", PLUGIN / "watch_events.py")
w = load("fixture", PLUGIN / "work.py")
w.owner = lambda: "777"


def epoch(value):
    return int(datetime.fromisoformat(value).timestamp())


NOW = epoch("2026-12-27T01:25:00+00:00")
PLAN = dict(source_url="https://x.com/example_lab", timezone="PST", display_zone="Asia/Kolkata",
            effect="reminder", granted=True, trigger="Workshop announced", title="Workshop", objective="Track workshop")


def post(seconds=-60, when="by 4pm PST tomorrow", prior=None):
    key = str((((NOW + seconds) * 1000 - 1288834974657) << 22) + 1)
    item = dict(author="@Example_lab", post_id=key, url=PLAN["source_url"]+"/status/"+key,
                text="Workshop "+when+".", when=when)
    if prior:
        item.update(corrects_url=prior["url"], text="Correction to "+prior["url"]+" Workshop "+when)
    return item


class Events(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        w._init_schema(self.c)
        self.c.execute("BEGIN IMMEDIATE")
        events.schema(self.c)
        self.c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,status,chat,claim,lease)
            VALUES('m','q','sample','q','watch','test','test','running','777','token',?)""", (NOW+300,))
        self.row = self.c.execute("SELECT * FROM work").fetchone()

    def apply(self, item, plan=PLAN):
        return events.apply(w, self.c, self.row, plan, item, NOW)

    def test_calendar_and_replay(self):
        first = post()
        r = self.apply(first)
        self.assertEqual(r["status"], "created")
        self.assertEqual(r["due"], epoch("2026-12-28T05:30:00+05:30"))
        self.assertIn("05:30", r["summary"])
        self.assertIn("deadline", r["summary"].lower())
        self.c.commit()
        self.c.execute("BEGIN IMMEDIATE")
        self.assertEqual(self.apply(first)["status"], "unchanged")
        corrected = post(-10, "tomorrow at 5 PM PST", first)
        second = self.apply(corrected)
        self.assertEqual(second["status"], "updated")
        self.assertEqual(second["reminder_id"], r["reminder_id"])
        self.apply(first)
        self.apply(post(-30, "tomorrow at 6 PM", first))
        row = self.c.execute("SELECT * FROM work WHERE kind='reminder'").fetchone()
        self.assertEqual((row["revision"], row["due"]), (2, r["due"]+3600))
        self.assertNotEqual(self.apply(post(-5))["reminder_id"], r["reminder_id"])

    def test_adjacent_day(self):
        item = post(when="by 4pm PST")
        item["text"] = "Tomorrow there is another one to celebrate the holidays. Lands by 4pm PST."
        result = self.apply(item)
        self.assertEqual(result["status"], "created")
        self.assertIn("by 4pm PST", events.prompt(PLAN))
        self.assertEqual(result["published_ms"], (NOW-60)*1000)
        self.assertEqual(result["url"], item["url"])
        self.assertEqual(result["qualifier"], "deadline")
        self.assertEqual(result["due"], epoch("2026-12-28T05:30:00+05:30"))
        for before in ("Today or tomorrow.", "Tomorrow at 3pm.", "Tomorrow. Another day.",
                       "Tomorrow. Today.", "On Sunday.", "Tomorrow or Wednesday.", "Tomorrow at noon.",
                       "Tomorrow. Another event starts", "Tomorrow or Saturday."):
            self.assertEqual(self.apply(dict(item, text=before+" Lands by 4pm PST."))["status"], "skipped")
        for after in (" Or 5pm.", " Or today.", " Or Monday."):
            self.assertEqual(self.apply(dict(item, text=item["text"]+after))["status"], "skipped")

    def test_rollback(self):
        self.c.execute("""CREATE TRIGGER bad_readback AFTER INSERT ON work WHEN NEW.kind='reminder'
                          BEGIN UPDATE work SET due=due+1 WHERE id=NEW.id; END""")
        self.assertEqual(self.apply(post())["status"], "skipped")
        self.assertTrue(self.c.in_transaction)
        self.assertEqual(self.c.execute("SELECT count(*) FROM work").fetchone()[0], 1)
        for table in ("watch_events", "watch_observations"):
            self.assertFalse(self.c.execute("SELECT 1 FROM "+table).fetchone())

    def test_authority(self):
        self.assertEqual(self.apply(post(), dict(PLAN,effect="notify"))["status"], "skipped")
        self.assertEqual(self.apply(post(), dict(PLAN,granted=False))["status"], "skipped")
        for change in ("claim='replacement'", "revision=2", "status='paused'", "chat='888'", "expires=1"):
            self.c.execute("SAVEPOINT authority")
            self.c.execute("UPDATE work SET "+change+" WHERE id='m'")
            self.assertEqual(self.apply(post())["status"], "skipped")
            self.c.execute("ROLLBACK TO authority")
            self.c.execute("RELEASE authority")

    def test_cross_monitor(self):
        first = post()
        result = self.apply(first)
        correction = post(-5,"tomorrow at 17:00",first)
        self.apply(correction)
        self.c.execute("UPDATE work SET id='m2' WHERE id='m'")
        self.row = self.c.execute("SELECT * FROM work WHERE id='m2'").fetchone()
        self.assertEqual(self.apply(correction)["reminder_id"], result["reminder_id"])
        del correction["corrects_url"]
        self.assertEqual(self.apply(correction)["status"], "skipped")
        self.assertEqual(self.c.execute("SELECT count(*) FROM work WHERE kind='reminder'").fetchone()[0], 1)

    def test_bad_evidence(self):
        p = post()
        for item in (None, [], dict(p, author="other"), dict(p, post_id=12), dict(p, url=p["url"]+"0"),
                     dict(p, published_at="2020-01-01T00:00:00Z"), dict(p, when="4pm"),
                     dict(p, url=p["url"].replace("x.com","x.com.evil")), post(5), post(-259200),
                     post(-4,"tomorrow at 4 PM EST"), post(-3,"today at 1 PM"), post(-2,"tomorrow"),
                     post(-1,prior=p)):
            self.assertEqual(self.apply(item)["status"], "skipped", item)
        self.assertFalse(self.c.execute("SELECT 1 FROM work WHERE kind='reminder'").fetchone())

    def test_closed_or_edited(self):
        for change in ("status='cancelled'", "status='running'", "claim='other'", "revision=2", "status='completed'"):
            first = post()
            self.apply(first)
            self.c.execute("UPDATE work SET "+change+" WHERE kind='reminder'")
            self.assertEqual(self.apply(post(-10, "tomorrow at 7 PM", first))["status"], "skipped")
            self.c.execute("UPDATE work SET revision=1,status='waiting',claim=NULL WHERE kind='reminder'")
        self.c.execute("UPDATE work SET status='cancelled' WHERE id='m'")
        self.assertEqual(self.apply(post(-2))["status"], "skipped")

    def test_generic(self):
        plan = dict(PLAN, source_url="https://example.org/events", timezone="America/Los_Angeles")
        def check(when, **extra):
            item = dict(post_id="summer", url="https://example.org/events/summer",
                        published_at="2027-06-01T01:00:00Z", text="Workshop "+when, when=when)
            item.update(extra)
            return events.apply(w,self.c,self.row,plan,item,epoch("2027-06-01T02:00:00+00:00"))
        self.c.execute("UPDATE work SET lease=NULL WHERE id='m'")
        for extra in (dict(published_at=None), dict(url="https://example.org/events-other/summer"),
                      dict(url="https://example.org/events/../other")):
            self.assertEqual(check("tomorrow at 16:00", **extra)["status"], "skipped")
        for bad in ("2027-11-07T01:30", "2028-03-12T02:30"):
            self.assertEqual(check(bad)["status"], "skipped")
        self.assertEqual(check("tomorrow at 16:00")["due"], epoch("2027-06-01T23:00:00+00:00"))
        self.assertEqual(check("2027-07-01T09:00:00+02:00", post_id="july",
                               url="https://example.org/events/july")["due"], epoch("2027-07-01T07:00:00+00:00"))


if __name__ == "__main__":
    unittest.main()
