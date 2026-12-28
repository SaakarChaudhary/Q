"""Offline delegated outcomes and corrections. Run python3 -B test/q_extend.py."""
from datetime import datetime, timezone
import json
import re
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from jarvis_work_audit import PLUGIN, load

plus = load("extend_plus", PLUGIN / "plus_one.py")
flight = load("extend_flight", PLUGIN / "flight_follow.py")
WHEN = "2030-02-01T10:00:00+00:00"
NOW = int(datetime.fromisoformat(WHEN).timestamp()) - 3600
TRIP = dict(number="ZX42", origin="ABC", destination="DEF", departure=WHEN)


class Extension(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        plus.schema(self.c)
        self.w = SimpleNamespace(owner=lambda: "owner", SECRET=re.compile("SECRET"),
            component=lambda name: flight, db=lambda **kw: self.c, key=lambda *parts: "-".join(parts),
            timestamp=lambda s: int(datetime.fromisoformat(s).timestamp()),
            connected=Mock(), continuity=SimpleNamespace(ZONE=timezone.utc))
        self.row = dict(id="task", revision=1, due=NOW, chat="owner", kind="watch",
            origin="q", worker="q", cadence=None, source="query", approved=False,
            audience=None, goal="Check subscription cost", details={})
        self.result = dict(state="done", _checks=["Verified source"], evidence="Verified quote",
                           summary="The plan costs $10.25/month.")

    def finish(self, **updates):
        result = dict(self.result, **updates)
        return plus.complete(self.w, self.c, self.row, result, result["summary"], NOW)

    def test_inline_only(self):
        self.assertIn("$123", self.finish())
        self.assertEqual(self.finish(summary=self.finish()), self.finish())
        self.row["goal"] = "Compare vendors"
        self.assertEqual(self.finish(summary="A is cheaper and B is faster.").count("?"), 1)
        self.row["goal"] = "Prepare for my meeting"
        self.assertIn("agenda", self.finish(summary="Meeting confirmed."))
        self.row["goal"] = "Check my interview time"
        self.assertIn("Practice question", self.finish(summary="Interview confirmed."))
        self.assertEqual(self.c.total_changes, 0)

    def test_restraint(self):
        for changes in (dict(_checks=[]), dict(_checks=[" "]), dict(state="blocked"), dict(_prepared=True),
                        dict(_gap="missing"), dict(temporary=True), dict(coverage="partial"),
                        dict(draft="draft"), dict(_file=True), dict(follow_up={"kind":"prepared"})):
            self.assertEqual(self.finish(**changes), self.result["summary"])
        for text in ("Which plan costs $9/month?", "It costs $8/month for the first month.",
                     "$12/month or $100 annually.", "No action needed."):
            self.assertEqual(self.finish(summary=text), text)
        for flag in ("partial_sources", "cadence", "approved", "audience"):
            self.row[flag] = True
            self.assertEqual(self.finish(), self.result["summary"])
            self.row[flag] = False
        self.row["goal"] += ", no follow-ups"
        self.assertEqual(self.finish(), self.result["summary"])
        self.row["goal"] = "Check monthly pricing"
        self.c.execute("INSERT INTO plus_policy VALUES('task',1,0,0)")
        self.assertEqual(self.finish(), self.result["summary"])

    def test_flight_requires_review(self):
        self.row.update(goal="Check my flight", details=dict(plus_policy=dict(travel=True)))
        self.result.update(summary="Flight confirmed.", evidence="ZX42 ABC DEF "+WHEN)
        proposal = plus.proposed(self.w, self.row, self.result, NOW)
        self.assertEqual(proposal, dict(kind="flight", flight=TRIP))
        self.finish(follow_up=proposal)
        self.assertEqual(self.c.total_changes, 0)
        self.result["evidence"] += " conflicting records"
        self.assertEqual(plus.proposed(self.w, self.row, self.result, NOW)["kind"], "ask")
        self.assertEqual(self.c.total_changes, 0)

    def test_calendar(self):
        ref = dict(kind="calendar", account="example", id="event")
        self.row.update(goal="Check meeting", details=dict(links=[ref], plus_policy=dict(calendar=True)))
        self.result.update(summary="Meeting confirmed.", evidence="Verified calendar event.")
        event = dict(id="event", status="confirmed", start=dict(dateTime=WHEN),
                     end=dict(dateTime=WHEN.replace("10:", "11:")), updated=WHEN.replace("10:", "08:"))
        plus.calendar_baseline(self.w, self.row, [event], NOW)
        proposal = plus.proposed(self.w, self.row, self.result, NOW)
        self.assertEqual(proposal["kind"], "calendar")
        self.finish(follow_up=proposal, _approved_extra=proposal)
        self.c.execute("CREATE TABLE work(id,revision,status,chat)")
        self.c.execute("INSERT INTO work VALUES('task',1,'completed','owner')")
        self.c.execute("CREATE TABLE plans(task,links)")
        self.c.execute("INSERT INTO plans VALUES('task',?)", (json.dumps([ref]),))
        self.c.execute("UPDATE task_plus SET child='child',state='linked'")
        def check(**changes):
            self.w.connected.google_calendar.return_value = dict(event, **changes)
            return plus.calendar_check(self.w, dict(id="child", source="plus:calendar:example-event"))
        self.assertFalse(check()["plan"]["notify"])
        later = dict(dateTime=WHEN.replace("10:", "12:"))
        with self.assertRaises(ValueError):
            check(end=later)
        correction = check(end=later, updated=WHEN.replace("10:", "09:"))
        self.assertIn("11:00", correction["summary"])
        self.assertIn("12:00", correction["summary"])
        self.assertEqual(correction["state"], "done")

    def test_gate_change(self):
        def poll(gate, prior=None):
            answer = dict(number="ZX42", origin="ABC", destination="DEF", date=WHEN[:10],
                gate=gate, source="https://airport.example/status", status="scheduled",
                evidence="ZX42 ABC DEF 2030-02-01 scheduled "+gate)
            return flight.check(None, dict(expires=NOW+7200, prior=prior), TRIP,
                                Mock(return_value=answer), NOW)
        baseline = poll("A1")
        self.assertFalse(baseline["plan"]["notify"])
        change = poll("B2", baseline["signal"])
        self.assertIn("A1 → B2", change["summary"])
        self.assertFalse(poll("B2", change["signal"])["plan"]["notify"])


if __name__ == "__main__":
    unittest.main()
