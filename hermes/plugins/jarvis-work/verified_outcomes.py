"""Opt in with Q_BRAIN_OUTCOMES=1 on the work runner.

Call record after outcomes.record in the finish transaction and flush(work)
outside it. Only stage private review drafts in the Q profile's outcome-review
directory. A human must inspect each selected draft, assign the project, attest
owner_approved and non-sensitivity, then copy it to the protected approved
directory for q_brain_project. Never point refresh at the review directory.
"""
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
import sqlite3
import tempfile

LOG = logging.getLogger("q.verified_outcomes")


def record(w, c, row, result, now):
    """Enqueue metadata only. Never commit or retain free text from the worker."""
    if os.getenv("Q_BRAIN_OUTCOMES") != "1":
        return
    checks = result.get("_checks")
    state = result.get("state")
    if (state not in ("done", "watch") or result.get("_gap") or result.get("temporary")
            or not isinstance(checks, list) or not 1 <= len(checks) <= 12
            or not all(isinstance(item, str) and item.strip() for item in checks)
            or row["origin"] != "q" or row["worker"] != "q" or row["kind"] != "watch"
            or (row["expires"] and now >= row["expires"])
            or (state == "watch" and not row["cadence"])):
        return
    try:
        if row["chat"] != w.owner():
            return
        key = (row["id"], row["revision"], row["due"])
        if not c.execute("SELECT 1 FROM validations WHERE task=? AND rev=? AND slot=? AND ok=1",
                         key).fetchone():
            return
        digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()
        c.execute("""CREATE TABLE IF NOT EXISTS verified_outbox(
            id TEXT PRIMARY KEY, stamp INTEGER NOT NULL, recurring INTEGER NOT NULL,
            checks INTEGER NOT NULL, staged INTEGER NOT NULL DEFAULT 0)""")
        c.execute("""CREATE INDEX IF NOT EXISTS verified_pending ON verified_outbox(staged)
                     WHERE staged=0""")
        c.execute("""INSERT OR IGNORE INTO verified_outbox(id,stamp,recurring,checks)
                     VALUES(?,?,?,?)""", (digest, now, state == "watch", len(checks)))
    except (OSError, ValueError, sqlite3.Error):
        LOG.warning("Could not queue a verified outcome for review")


def _stage(folder, digest, stamp, recurring, count):
    if not re.fullmatch("[0-9a-f]{64}", digest) or not 1 <= count <= 12:
        raise ValueError("Invalid outcome metadata")
    day = datetime.fromtimestamp(stamp, timezone.utc).date()
    subject = "Recurring report" if recurring else "Task report"
    body = (f"---\nproject: unassigned\nid: {digest}\nrevision: 1\n"
            "owner_approved: false\nsensitive: true\n---\n"
            f"{subject} passed pre-delivery review on {day} UTC. "
            f"Verified checks: {count}.\n").encode()
    target = folder / (digest + ".md")
    # Publish complete files without replacing a draft under human review.
    with tempfile.NamedTemporaryFile(dir=folder) as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
        try:
            os.link(stream.name, target)
        except FileExistsError:
            # A crash between publication and acknowledgement is replayable.
            if target.is_symlink() or not target.is_file() or target.read_bytes() != body:
                raise


def flush(w):
    """Stage a bounded batch outside the work transaction. Return the acknowledged count."""
    if os.getenv("Q_BRAIN_OUTCOMES") != "1":
        return 0
    try:
        with w.db(readonly=True) as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='verified_outbox'").fetchone():
                return 0
            rows = c.execute("""SELECT id,stamp,recurring,checks FROM verified_outbox
                                WHERE staged=0 ORDER BY rowid LIMIT 16""").fetchall()
        if not rows:
            return 0
        folder = w.home("q") / "outcome-review"
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or folder.stat().st_mode & 0o077:
            return 0
        ready = []
        for row in rows:
            try:
                _stage(folder, *row)
                ready.append((row[0],))
            except (OSError, ValueError, OverflowError):
                LOG.warning("Could not stage a verified outcome for review")
        if ready:
            with w.db() as c:
                return c.executemany("UPDATE verified_outbox SET staged=1 WHERE id=? AND staged=0",
                                     ready).rowcount
    except (OSError, sqlite3.Error):
        LOG.warning("Verified outcome review queue unavailable")
    return 0
