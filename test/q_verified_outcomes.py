"""Offline outcome and planning tests. All paths and receipts are synthetic."""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "hermes/plugins/jarvis-work"), str(ROOT / "deploy")]
import next_step
import outcomes as review
import q_brain_project
import verified_outcomes as outcomes


class Outcomes(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.review = self.root / "outcome-review"
        env = patch.dict(os.environ, Q_BRAIN_OUTCOMES="1")
        env.start()
        self.addCleanup(env.stop)
        self.c = sqlite3.connect(self.root / "test.db")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        review.schema(self.c)
        self.row = dict(origin="q", worker="q", kind="watch", chat="99123456", id="private-task",
                        revision=2, due=100, cadence=0, expires=None, goal="private instructions")
        self.result = dict(state="done", summary="private transcript", evidence="token=synthetic",
                           _checks=["private criterion", "private evidence"])
        review.record(self.c, self.row, self.result, "completed", 1700000000)
        self.c.commit()

    def home(self, profile):
        self.assertEqual(profile, "q")
        return self.root

    def owner(self):
        return "99123456"

    def db(self, *, readonly=False):
        return self.c

    def enqueue(self, **changes):
        outcomes.record(self, self.c, self.row, dict(self.result, **changes), 1700000000)

    def test_off_and_rejected(self):
        del os.environ["Q_BRAIN_OUTCOMES"]
        self.enqueue()
        self.assertEqual(outcomes.flush(self), 0)
        self.assertIsNone(self.c.execute("SELECT 1 FROM sqlite_master WHERE name='verified_outbox'").fetchone())
        os.environ["Q_BRAIN_OUTCOMES"] = "1"
        for changes in (dict(state="blocked"), dict(state="watch"), dict(_gap="failed"),
                        dict(_checks=[]), dict(_checks=[False]), dict(temporary=True)):
            self.enqueue(**changes)
        for changes in (dict(chat="other"), dict(origin="other"), dict(kind="review"),
                        dict(revision=1), dict(due=101), dict(expires=100)):
            with patch.dict(self.row, changes):
                self.enqueue()
        self.c.execute("UPDATE validations SET ok=0")
        self.enqueue()
        self.c.commit()
        self.assertEqual(outcomes.flush(self), 0)
        self.assertFalse(self.review.exists())

    def test_transaction_and_review(self):
        self.c.execute("BEGIN")
        self.enqueue()
        self.c.rollback()
        self.assertEqual(outcomes.flush(self), 0)
        with self.c:
            self.enqueue()
            self.enqueue()
        self.assertFalse(self.review.exists())
        self.assertEqual(outcomes.flush(self), 1)
        self.assertEqual(outcomes.flush(self), 0)
        note, = self.review.iterdir()
        self.assertEqual(note.stat().st_mode & 0o777, 0o600)
        draft = note.read_text()
        for raw in ("private", "99123456", "synthetic", "transcript"):
            self.assertNotIn(raw, draft + note.name)
        self.assertEqual(q_brain_project.build(self.review, self.root / "before"), {})
        approved = self.root / "approved"
        approved.mkdir()
        (approved / note.name).write_text(draft.replace("owner_approved: false", "owner_approved: true")
                                         .replace("sensitive: true", "sensitive: false"))
        manifest = q_brain_project.build(approved, self.root / "after")
        self.assertEqual(len(manifest), 1)
        note.unlink()
        with self.c:
            self.enqueue()
        self.assertEqual(outcomes.flush(self), 0)
        self.assertFalse(note.exists())

    def test_interrupted_acknowledgement(self):
        with self.c:
            self.enqueue()
        with patch.object(self, "db", side_effect=[self.c, sqlite3.OperationalError("busy")]):
            with self.assertLogs("q.verified_outcomes", "WARNING"):
                self.assertEqual(outcomes.flush(self), 0)
        note, = self.review.iterdir()
        inode = note.stat().st_ino
        self.assertEqual(outcomes.flush(self), 1)
        self.assertEqual(note.stat().st_ino, inode)
        self.assertEqual(list(self.review.iterdir()), [note])

    def test_retry_and_distinct_slots(self):
        self.row["cadence"] = 15
        with self.c:
            self.enqueue(state="watch")
            self.row["due"] += 900
            self.c.execute("INSERT INTO validations VALUES('private-task',2,1000,1,'private')")
            self.enqueue(state="watch")
        self.review.symlink_to(self.root)
        self.assertEqual(outcomes.flush(self), 0)
        self.assertFalse(list(self.root.glob("*.md")))
        self.review.unlink()
        with patch.dict(os.environ, Q_BRAIN_OUTCOMES="0"):
            self.assertEqual(outcomes.flush(self), 0)
        self.assertEqual(outcomes.flush(self), 2)
        self.assertEqual(len(list(self.review.glob("*.md"))), 2)


class Planning(unittest.TestCase):
    def test_hints(self):
        for prompt, term in [
            ("Research companies and rank prospects", "decision-makers"),
            ("Monitor prices and alert me below 20", "fees"),
            ("Track appointment changes and remind me", "calendar"),
            ("Review my calendar and find a meeting slot", "overlap"),
            ("Watch announcements and remind me before the event", "time zone"),
            ("Build a subscription tracker", "receipt"),
            ("Build a Space for inventory", "persistence"),
            ("Fix a bug and verify the patch", "regression"),
        ]:
            hint = next_step.suggest(prompt, ["calendar", "web"])
            self.assertIn(term, hint.lower())
            self.assertLess(len(hint), 240)
        request = "Track appointment changes and remind me"
        self.assertIn("entry for review", next_step.suggest(request, {"calendar": False}))
        self.assertIn("conflicts", next_step.suggest(request, {"calendar": True}))
        for prompt in ("Thanks!", "What is a calendar?", "Remind me in ten minutes",
                       "Research companies, no suggestions", "Don't monitor prices"):
            self.assertEqual(next_step.suggest(prompt, ["web"]), "")


if __name__ == "__main__":
    unittest.main()
