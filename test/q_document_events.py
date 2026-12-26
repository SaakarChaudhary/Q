"""Synthetic WhatsApp history, private operator feed and actual Q ledger."""
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from unittest.mock import patch

from jarvis_work_audit import PLUGIN, load

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/q_document_events.py"
worker = load("document_events", SCRIPT)


def write(path, data):
    path.write_text(json.dumps(data))
    path.chmod(0o600)


def check(home):
    root = home / ".hermes"
    private = root / "document-events"
    config = private / "config.json"
    feed = private / "feed.json"
    assert worker.poll() == {"status": "disabled"} and not root.exists()
    private.mkdir(mode=0o700, parents=True)
    account = "15550000001@s.whatsapp.net"
    peer = "15550000002@s.whatsapp.net"
    opt = dict(owner="777", account=account, enabled=True)
    write(config, dict(opt, enabled=1))
    assert worker.poll() == {"status": "disabled"}
    write(config, opt)
    (root / ".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    history = root / "whatsapp/history.sqlite3"
    history.parent.mkdir()
    now = 1800000000
    match = dict(source="whatsapp:" + account, sender=peer, conversation=peer,
                 document_type="application/pdf")
    entry = dict(match, message_id="ABC123", occurred_at=now, owner="777", direction="inbound",
                 forwarded=False, operator_verified=True, document_id="sha256:" + "a"*64)
    w = load("fixture", PLUGIN / "work.py")
    assert w.STATE.is_relative_to(home)
    tool = w.component("follow_through")
    task = json.loads(tool.handle(w, lambda: ("q", "777", "1"),
                                  dict(match, expires_at=now+600, draft="Synthetic draft")))["task"]

    def rejected():
        buf = io.StringIO()
        with redirect_stdout(buf):
            assert worker.main(["--once"]) == 1
        assert peer not in buf.getvalue() and "Synthetic draft" not in buf.getvalue()
        with w.db(readonly=True) as con:
            assert not con.execute("SELECT 1 FROM follow_events").fetchone()

    write(feed, [entry])
    rejected()
    assert not history.exists()
    db = sqlite3.connect(history)
    db.execute("""CREATE TABLE messages(chat_id TEXT, message_id TEXT, sender_id TEXT,
        ts INTEGER, from_me INTEGER, is_group INTEGER, kind TEXT, source TEXT,
        PRIMARY KEY(chat_id,message_id))""")
    db.commit()
    rejected()
    db.execute("ALTER TABLE messages ADD COLUMN received_at INTEGER")
    valid = dict(chat_id=peer, message_id="ABC123", sender_id=peer, ts=now, from_me=0,
                 is_group=0, kind="document", source="live", received_at=now)

    def seed(**updates):
        with db:
            db.execute("DELETE FROM messages")
            db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)",
                       tuple(dict(valid, **updates).values()))

    for bad in [dict(sender_id=account), dict(from_me=1), dict(is_group=1), dict(ts=now-1),
                dict(kind="text"), dict(source="backfill"), dict(received_at=None),
                dict(received_at=now+1), dict(chat_id=account), dict(message_id="abc123")]:
        seed(**bad)
        rejected()
    seed()
    db.close()
    snapshot = history.read_bytes()
    write(config, dict(opt, owner="888"))
    rejected()
    write(config, opt)
    for bad in [dict(owner="888"), dict(direction="outbound"), dict(operator_verified=1),
                dict(forwarded=True), dict(occurred_at=now+1), dict(sender=account),
                dict(document_type="PDF"), dict(document_id="invoice.pdf"), dict(verified=True),
                dict(source="whatsapp:other"), dict(conversation="group@g.us")]:
        write(feed, [dict(entry, **bad)])
        rejected()
    write(feed, [entry, dict(entry, message_id="missing")])
    rejected()
    write(feed, [entry, entry])
    rejected()
    feed.write_text('[{"owner":"777","owner":"777"}]')
    rejected()
    write(feed, [entry])
    feed.chmod(0o644)
    rejected()
    feed.rename(private / "other.json")
    feed.symlink_to(private / "other.json")
    rejected()
    feed.unlink()
    write(feed, [entry])
    assert worker.poll() == dict(status="ok", pending_draft=1, duplicate=0, unmatched=0)
    assert worker.poll()["duplicate"] == 1
    assert history.read_bytes() == snapshot
    with w.db(readonly=True) as con:
        assert con.execute("SELECT status FROM work WHERE id=?", (task,)).fetchone()[0] == "pending_draft"
        for table in ("deliveries", "approvals", "proposal_delivery"):
            assert not con.execute(f"SELECT 1 FROM {table}").fetchone()
    w.close_db()
    write(feed, [])
    run = subprocess.run([sys.executable, "-B", str(SCRIPT), "--once"], check=True,
                         env={"HOME": str(home)}, capture_output=True, text=True)
    assert json.loads(run.stdout)["status"] == "ok"


with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)), \
        patch("time.time", return_value=1800000000), patch("socket.socket.connect", side_effect=AssertionError):
    check(Path(tmp))
print("Q document worker opt-in, operator verification, history checks, replay and draft isolation passed")
