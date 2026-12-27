"""Synthetic flight observations only. Run with python3 -B test/q_flight_follow.py."""
import importlib.util
import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

path = Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work/flight_follow.py"
spec = importlib.util.spec_from_file_location("flight_follow", path)
flight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(flight)

NOW = datetime.fromisoformat("2030-02-01T18:00:00+00:00").timestamp()
DATA = dict(number="6E12", origin="DEL", destination="BOM", departure="2030-02-02T00:30:00+05:30")
IDENTITY = dict(number="6E12", origin="DEL", destination="BOM", date="2030-02-02")


def observation(status="scheduled", **fields):
    facts = dict(**IDENTITY, source="https://airline.example/status", status=status, **fields)
    facts["evidence"] = " ".join([*IDENTITY.values(), status] +
                                 [facts[k] for k in ("gate", "terminal", "departure", "arrival") if k in fields])
    return facts


class FlightWatch(unittest.TestCase):
    def setUp(self):
        self.row = dict(prior=None, expires=NOW + 18000, details={"ignored": "PARENT_MARKER"})

    def poll(self, *answers, now=NOW, data=DATA):
        self.reader = Mock(side_effect=answers)
        before = self.row.copy()
        result = flight.check(None, self.row, data, self.reader, now)
        self.assertEqual(before, self.row)
        self.assertLessEqual(len(result["signal"]), 300)
        for call in self.reader.call_args_list:
            prompt = call.args[0]
            self.assertEqual(json.loads(prompt.splitlines()[-1]), IDENTITY)
            for marker in ("PARENT_MARKER", "00:30", "airline.example", "PRIOR_MARKER"):
                self.assertNotIn(marker, prompt)
        return result

    def test_normalize(self):
        raw = dict(DATA, number="6e 12", origin="del", destination="bom", departure="2030-02-02T00:30+05:30")
        self.assertEqual(flight.normalize(raw, NOW), DATA)
        self.assertEqual(flight.normalize(DATA, NOW - 35 * 3600), DATA)
        for bad in (None, {}, dict(DATA, extra="unused"), dict(DATA, number="1234"),
                    dict(DATA, number="AB000"), dict(DATA, origin="D3L"), dict(DATA, origin="BOM"),
                    dict(DATA, number="AB12345"), dict(DATA, departure="2030-02-02T00:30"),
                    dict(DATA, departure="2030-02-02T00:30+05:60"), dict(DATA, destination=None)):
            with self.assertRaises(ValueError):
                flight.normalize(bad, NOW)
        for now in (NOW + 3600, NOW - 35 * 3600 - 1):
            with self.assertRaises(ValueError):
                flight.normalize(DATA, now)

    def test_baseline_and_changes(self):
        self.row["prior"] = "PRIOR_MARKER"
        result = self.poll(observation(gate="A1", departure=DATA["departure"]))
        self.assertEqual(result["state"], "watch")
        self.assertFalse(result["plan"]["notify"])
        self.row["prior"] = result["signal"]
        self.assertEqual(self.poll(observation("on time"))["signal"], result["signal"])
        for update in (observation(gate="B2"), observation(departure="2030-02-02T01:10+05:30"),
                       observation("boarding"), observation("departed")):
            result = self.poll(update, update)
            self.assertTrue(result["plan"]["notify"])
            self.assertNotEqual(*self.reader.call_args_list)
            self.row["prior"] = result["signal"]
            repeat = self.poll(update)
            self.assertFalse(repeat["plan"]["notify"])
            self.assertEqual(result["signal"], repeat["signal"])
            self.assertEqual(self.reader.call_count, 1)

    def test_first_meaningful_and_final(self):
        for update, state in [(observation("delayed"), "watch"),
                              (observation(departure="2030-02-02T02:00+05:30"), "watch"),
                              (observation("cancelled"), "done"), (observation("landed"), "done")]:
            result = self.poll(update, update, now=NOW + 3700 if state == "done" else NOW)
            self.assertEqual(result["state"], state)
            self.assertTrue(result["plan"]["notify"])
            self.assertEqual(self.reader.call_count, 2)

    def test_fail_closed(self):
        alert = observation("cancelled")
        for answers in [({},), (TimeoutError("PARENT_MARKER"),), (dict(alert, date="2030-02-01"),),
                        (dict(alert, destination="BLR"),), (dict(alert, evidence="unrelated"),),
                        (dict(alert, source="file:///status"),), (observation(gate="bad gate"),),
                        (alert, observation()), (alert, dict(alert, origin="BLR")), (alert, RuntimeError())]:
            result = self.poll(*answers)
            self.assertEqual(result["state"], "blocked")
            self.assertTrue(result["temporary"])
            self.assertFalse(result["plan"]["notify"])
            self.assertNotIn("PARENT_MARKER", str(result))

    def test_expiry_and_invalid_input(self):
        self.poll(data=dict(DATA, private="PARENT_MARKER"))
        self.reader.assert_not_called()
        result = self.poll(now=self.row["expires"])
        self.reader.assert_not_called()
        self.assertFalse(result["temporary"])
        with patch.object(flight.time, "monotonic", side_effect=[0, 18001]):
            result = self.poll(observation("delayed"))
        self.assertEqual(self.reader.call_count, 1)
        self.assertEqual(result["state"], "blocked")


if __name__ == "__main__":
    unittest.main()
