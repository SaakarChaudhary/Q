"""Offline travel fixtures. Run python3 -B test/q_travel_gaps.py."""
from datetime import datetime
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from jarvis_work_audit import PLUGIN, load

plus = load("travel_plus", PLUGIN / "plus_one.py")
flight = load("travel_flight", PLUGIN / "flight_follow.py")
TRIP = dict(number="ZX42", origin="SIN", destination="JFK", departure="2030-02-02T00:30:00+08:00")
DEPART = datetime.fromisoformat(TRIP["departure"]).timestamp()
NOW = DEPART - 3600
PASS = "BOARDING PASS ZX 42 SIN JFK 02 FEB 2030 00:30"
LEG = "ZX42 SIN JFK " + TRIP["departure"]


def report(status, **fields):
    identity = dict(number="ZX42", origin="SIN", destination="JFK", date="2030-02-02")
    return dict(identity, status=status, source="https://airport.example/status",
                evidence=" ".join([*identity.values(), status, *fields.values()]), **fields)


class Travel(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        plus.schema(self.db)
        self.w = SimpleNamespace(component=lambda name: flight, db=lambda **kw: self.db,
                                 key=lambda *args: "-".join(args), operations=Mock(),
                                 create=Mock(return_value=dict(id="child", duplicate=False, status="waiting")))
        self.parent = dict(id="test", chat="owner", revision=1, kind="watch", origin="q", worker="q",
                           source="lookup", cadence=None, approved=False, audience=None,
                           goal="Check my flight", details=dict(plus_policy=dict(travel=True)))

    def test_one_readable_pass(self):
        compile(plus.PDF_CHECK, "isolated_reader", "exec")
        for text in (PASS, PASS.replace("00:30", "BOARDING 23:55 DEPARTURE 00:30"),
                     "SYNTHETIC TEST ONLY " + PASS):
            self.assertTrue(plus.pass_matches([text], TRIP))
        for pages in ([], [None], [""], [PASS, PASS], [PASS + " " + PASS],
                      [PASS + " PASSENGER A PASSENGER B"], [PASS + " PAX 2"],
                      [PASS + " SEAT 5A SEAT 5B"], [PASS + " ZX43 JFK BOS 06:30"],
                      [PASS.replace("SIN JFK", "SIN LHR JFK")], [PASS + " ZX42"],
                      [PASS.replace("SIN JFK", "JFK SIN")], [PASS.replace("2030", "2029")],
                      [PASS.replace("00:30", "BOARDING 00:30 DEPARTURE 01:00")],
                      ["NOT A " + PASS], [PASS.replace("BOARDING PASS", "BOOKING")]):
            with self.subTest(pages=pages):
                self.assertFalse(plus.pass_matches(pages, TRIP))

    def test_clarify_instead_of_selecting_one(self):
        def proposal(text):
            return plus.proposed(self.w, self.parent, dict(evidence=text, summary="Found the itinerary.",
                                 follow_up=dict(TRIP, kind="flight")), NOW)
        self.assertEqual(proposal(LEG), dict(kind="flight", flight=TRIP))
        for text in ("two passengers", "multiple legs", "image-only boarding pass", "conflicting sources"):
            plus.remember("owner", "turn", "Find my flight for " + text)
            self.assertFalse(plus.scope("owner", "turn")[1])
            self.assertTrue(plus.travel_question("owner", "turn").endswith("?"))
            self.assertEqual(proposal(LEG + " " + text)["kind"], "ask")
        connection = "ZX11 BOM SIN 2030-02-01T18:00:00+05:30 then " + LEG
        self.assertEqual(proposal(connection)["kind"], "ask")
        self.assertEqual(proposal(LEG.replace("SIN JFK", "JFK SIN"))["kind"], "ask")

    def test_unclear_document_only_consumes_its_slot(self):
        self.w.outcomes = SimpleNamespace(file_record=lambda *args: None)
        for slot in (1, 2):
            plus.stage(self.db, self.parent, slot, TRIP, NOW, "pass")
        pending = self.db.execute("SELECT * FROM task_plus WHERE slot=1").fetchone()
        plus.start(self.w, pending, NOW)
        plus.start(self.w, pending, NOW)
        self.w.create.assert_not_called()
        self.w.operations.notice.assert_called_once()
        rows = self.db.execute("SELECT state,payload FROM task_plus ORDER BY slot").fetchall()
        self.assertEqual(tuple(rows[0]), ("unclear", ""))
        self.assertEqual(rows[1]["state"], "pending")

    def test_long_haul_and_deadline(self):
        plus.stage(self.db, self.parent, 1, TRIP, NOW)
        plus.start(self.w, self.db.execute("SELECT * FROM task_plus").fetchone(), NOW)
        args = self.w.create.call_args.args[1]
        end = datetime.fromisoformat(args["expires"]).timestamp()
        self.assertEqual(end, DEPART + 24 * 3600)
        row = dict(expires=end, prior=None)
        landed = report("landed", arrival="2030-02-02T05:30:00-05:00")
        reader = Mock(side_effect=[landed, dict(landed, source="https://airline.example/status")])
        result = flight.check(None, row, TRIP, reader, DEPART + 18 * 3600)
        self.assertEqual(result["state"], "done")
        self.assertTrue(result["plan"]["notify"])
        for call in reader.call_args_list:
            self.assertEqual(json.loads(call.args[0].splitlines()[-1]),
                             dict(number="ZX42", origin="SIN", destination="JFK", date="2030-02-02"))
        reader.reset_mock()
        result = flight.check(None, dict(row, expires=end+3600), TRIP, reader, end)
        self.assertFalse(result["temporary"])
        reader.assert_not_called()

    def test_unconfirmed_terminal_state(self):
        landed = report("landed")
        for first, second in ((landed, report("departed")), (landed, dict(landed, date="2030-02-01")),
                              (dict(landed, source="https://status.local/"),)*2,
                              (dict(landed, conflicting=True),)*2,
                              (report("landed", arrival="2030-02-02T06:00:00-05:00"),)*2):
            result = flight.check(None, dict(prior=None, expires=DEPART+86400), TRIP,
                                  Mock(side_effect=[first, second]), DEPART + 12 * 3600)
            self.assertEqual(result["state"], "blocked")
            self.assertTrue(result["temporary"])
            self.assertFalse(result["plan"]["notify"])


if __name__ == "__main__":
    unittest.main()
