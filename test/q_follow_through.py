"""Offline only. Run python3 test/q_follow_through.py from the project root."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch

from jarvis_work_audit import PLUGIN, load


def check(root):
    home = root / ".hermes"
    home.mkdir()
    (home / ".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    w = load("fixture", PLUGIN / "work.py")
    assert w.STATE.is_relative_to(root)
    tool = w.component("follow_through")
    assert tool.SCHEMA["name"] == "q_follow_through"
    now = 1800000000
    match = dict(source="mail:account-1", sender="user-1", conversation="thread-1",
                 document_type="invoice")
    args = dict(match, expires_at=now + 60, draft="Thank you for the invoice.")
    event = dict(match, verified=True, occurred_at=now, event_id="msg-1", document_id="doc-1")

    def register(data=args, identity=("q", "777", "1")):
        return json.loads(tool.handle(w, lambda: identity, data))

    def receive(**changes):
        return tool.ingest(w, dict(event, **changes))

    def get(task):
        return w.manage("q", "777", "2", dict(action="get", id=task))

    for identity in [("other", "777", "1"), ("q", "888", "1"), ("q", "777", "")]:
        assert "error" in register(identity=identity)
    for bad in [event, dict(expires_at=True), dict(sender="*"), dict(conversation=""),
                dict(action="ingest"), dict(recipient="another"), dict(expires_at=now)]:
        assert "error" in register(dict(args, **bad))

    first = register()
    task = first["task"]
    assert first["status"] == "waiting" and register()["duplicate"]
    assert "error" in register(dict(args, draft="Different reply"))
    assert not w.due_work() and not w.claim(task)
    for bad in [dict(verified=False), dict(verified=1), dict(owner="888"), dict(forwarded=True),
                dict(ambiguous=True), dict(document_id=""), dict(event_id=""), dict(occurred_at=now+1)]:
        assert receive(**bad)["status"] == "invalid"
    for field in match:
        assert receive(event_id=field, **{field: match[field].upper()})["status"] == "unmatched"
    assert receive(event_id="old", occurred_at=now-1)["status"] == "unmatched"
    assert get(task)["status"] == "waiting"

    # A failed draft write must roll back the event claim as well.
    with w.db() as c:
        c.execute("""CREATE TEMP TRIGGER fail_draft BEFORE UPDATE OF status ON work
            WHEN NEW.status='pending_draft' BEGIN SELECT RAISE(ABORT,'simulated failure'); END""")
    try:
        receive()
        raise AssertionError("Expected simulated failure")
    except sqlite3.IntegrityError:
        pass
    w.close_db()

    def concurrent_receive(_):
        try:
            return receive()
        finally:
            w.close_db()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(concurrent_receive, range(4)))
    assert sorted(r["status"] for r in results) == ["duplicate"]*3 + ["pending_draft"]
    assert [r["draft"] for r in results if r["matched"]] == [args["draft"]]
    w.close_db()
    assert receive()["status"] == "duplicate"
    assert receive(event_id="another")["status"] == "unmatched"
    assert register()["status"] == "pending_draft"
    row = get(task)
    assert row["evidence"] == "doc-1" and args["draft"] in row["summary"] and not row["approved"]

    second = register(dict(args, expires_at=now+61))["task"]
    assert receive()["status"] == "duplicate"
    w.manage("q", "777", "3", dict(action="stop", id=second, revision=1))
    assert receive(event_id="cancelled")["status"] == "unmatched"
    assert get(second)["status"] == "cancelled"
    third = register(dict(args, expires_at=now+62))["task"]
    with patch("time.time", return_value=now+62):
        assert receive(event_id="late")["status"] == "unmatched"
        assert get(third)["status"] == "expired"
    # Source-local event IDs may coincide across accounts.
    other = "mail:account-2"
    fourth = register(dict(args, source=other))["task"]
    assert receive(source=other)["task"] == fourth
    assert receive(source=other)["status"] == "duplicate"
    with w.db() as c:
        for table in ("approvals", "deliveries", "proposal_delivery"):
            assert not c.execute(f"SELECT 1 FROM {table}").fetchone()
        assert c.execute("SELECT count(*) FROM work").fetchone()[0] == 4
    w.close_db()


with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)), \
        patch("time.time", return_value=1800000000):
    check(Path(tmp))
print("Q document watches, exact matching, atomic replay and draft-only handling passed")
