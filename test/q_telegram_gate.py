"""Offline exercise of the release gate using the production conversation schema."""
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "deploy/telegram_gate.py"
conversation = runpy.run_path(str(ROOT / "hermes/plugins/jarvis-work/conversation.py"))
REV = "a" * 40
PAIRS = [dict(feature="private outcome", anchor=10, receipt=11),
         dict(feature="second outcome", anchor=20, receipt=21)]


class TelegramGate(unittest.TestCase):
    def invoke(self, mode="--verify-live", pairs=PAIRS, cleanup="verified", ok=False):
        result = subprocess.run([sys.executable, "-B", str(GATE), mode, REV],
                                env=dict(os.environ, HOME=str(self.home.parent),
                                         Q_LIVE_FEATURES="private outcome,second outcome", Q_LIVE_PAIRS=json.dumps(pairs), Q_LIVE_CLEANUP=cleanup),
                                capture_output=True, text=True)
        output = result.stdout + result.stderr
        self.assertNotIn("private", output)
        self.assertNotIn("Traceback", output)
        self.assertEqual(result.returncode == 0, ok, output)
        return output

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".hermes"
        self.index = self.home / "profiles/q/state/rich_sent_index.json"
        self.index.parent.mkdir(parents=True)
        self.marker = self.home / ".q-production.json"
        self.marker.write_text(json.dumps(dict(revision=REV)))
        self.receipt = self.home / ".q-telegram-live.json"
        (self.home / ".env").write_text('TELEGRAM_HOME_CHANNEL="777"\n')
        db = self.home / "shared-context/work.sqlite3"
        db.parent.mkdir()
        self.conn = sqlite3.connect(db)
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TABLE deliveries(target,receipt,channel)")
        conversation["schema"](self.conn)
        self.assertIn("PENDING", self.invoke("--pending", ok=True))
        record = json.loads(self.receipt.read_text())
        record["applied"] -= 10
        record["marker_ns"] -= 11_000_000_000
        os.utime(self.marker, ns=(record["marker_ns"],) * 2)
        record["marker_ns"] = self.marker.stat().st_mtime_ns
        self.receipt.write_text(json.dumps(record))
        for p in PAIRS:
            self.conn.execute("INSERT INTO conversation_turns(chat,anchor,stamp) VALUES(?,?,?)",
                              ("777", p["anchor"], int(time.time()) - 2))
            conversation["link_output"](self.conn, "777", p["receipt"], p["anchor"])
        self.conn.commit()
        self.index.write_text(json.dumps({"777:11": dict(t="private reply"),
                                          "777:21": dict(t="private reply", ts=time.time())}))

    def test_offline_release_wrapper(self):
        # Run the remote shell fragment locally. No SSH, Git or deployment.
        folder = self.home.parent / "deploy"
        folder.mkdir()
        (folder / GATE.name).write_bytes(GATE.read_bytes())
        wrapper = folder / "release-q.sh"
        script = GATE.with_name(wrapper.name).read_text()
        script = script.replace('/usr/bin/ssh "${ssh_args[@]}"', '/bin/sh -c')
        script = script.replace("$(git rev-parse HEAD)", REV)
        script = script.replace('$(git show "$revision:deploy/telegram_gate.py")',
                                '$(cat deploy/telegram_gate.py)')
        self.assertNotIn("/usr/bin/ssh", script)
        wrapper.write_text(script)
        result = subprocess.run(["/bin/bash", str(wrapper), "--verify-live"],
                                env=dict(os.environ, HOME=str(self.home.parent), Q_SSH_HOST="offline.invalid",
                                         Q_LIVE_PAIRS=json.dumps(PAIRS, indent=2), Q_LIVE_CLEANUP="verified"),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("private", result.stdout + result.stderr)
        self.assertEqual(json.loads(self.receipt.read_text())["status"], "verified")

    def test_complete_and_redeploy(self):
        self.invoke(ok=True)
        self.assertEqual(json.loads(self.receipt.read_text())["status"], "verified")
        self.assertNotIn("private", self.receipt.read_text())
        self.assertEqual(self.receipt.stat().st_mode & 0o777, 0o600)
        self.invoke("--pending", ok=True)
        self.invoke()
        self.assertEqual(json.loads(self.receipt.read_text())["status"], "pending")
        self.invoke("--pending", ok=True)

    def test_attestations(self):
        self.invoke(cleanup="")
        self.invoke(pairs=PAIRS[:1])
        self.invoke(pairs=[PAIRS[0],dict(PAIRS[1],feature="unrelated")])
        for pairs in ([], None, PAIRS[0], PAIRS * 2, *([dict(PAIRS[0], **change)] for change in
                      (dict(feature=" "), dict(anchor=True), dict(receipt="11"), dict(receipt=10),
                       dict(anchor=0), dict(anchor=9), dict(receipt=21)))):
            self.invoke(pairs=pairs)
        self.assertEqual(json.loads(self.receipt.read_text())["status"], "pending")

    def test_owner_and_turn(self):
        backup = sqlite3.connect(":memory:")
        self.addCleanup(backup.close)
        self.conn.backup(backup)
        for update in ("UPDATE conversation_turns SET stamp=1 WHERE anchor=20",
                       "UPDATE conversation_turns SET partial=1 WHERE anchor=20",
                       "UPDATE conversation_outputs SET chat='888' WHERE mid='21'",
                       "UPDATE conversation_turns SET chat='888' WHERE anchor=20"):
            with self.subTest(update=update):
                self.conn.execute(update)
                self.conn.commit()
                self.invoke()
                backup.backup(self.conn)

    def test_index(self):
        for entry in ({}, dict(t=" "), dict(t=1), dict(t="private", ts=1)):
            self.index.write_text(json.dumps({"777:11": entry, "888:11": dict(t="private"),
                                              "777:21": dict(t="private")}))
            self.invoke()

    def test_marker(self):
        self.marker.write_text(json.dumps(dict(revision=REV)))
        self.invoke()
        self.marker.write_text(json.dumps(dict(revision="b" * 40)))
        self.invoke("--pending")


if __name__ == "__main__":
    unittest.main()
