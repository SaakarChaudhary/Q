"""Poll operator-verified WhatsApp document metadata once. No network or sends.

    python3 deploy/q_document_events.py --once

Under ~/.hermes/document-events/ (0700), use owner-only regular files (0600).
config.json:
    {"enabled":true,"owner":"777","account":"15550000001@s.whatsapp.net"}
feed.json (bounded JSON array, replace atomically after human verification):
    [{"owner":"777","source":"whatsapp:15550000001@s.whatsapp.net",
      "sender":"15550000002@s.whatsapp.net","conversation":"15550000002@s.whatsapp.net",
      "message_id":"ABC123","occurred_at":1800000000,"direction":"inbound",
      "forwarded":false,"operator_verified":true,"document_type":"application/pdf",
      "document_id":"sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}]

The operator must independently verify the linked account, direct peer, direction,
original Unix timestamp, absence of forwarding, actual file digest and MIME type
against the original message. Never generate attestations from history or model
output. history_store.mjs loses forwarding, account and file metadata, substitutes
missing timestamps and records captioned documents as text. Only corroborated
live, uncaptioned direct documents qualify. No aliases, groups or backfills.
Register watches with the same source/sender/conversation/document_type strings.
Q deduplicates by source and (conversation, message_id) across polls. Remove
processed entries from the feed manually. Only counts are printed.
"""
import argparse
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import time


_JID = re.compile(r"[1-9][0-9]{4,14}@s\.whatsapp\.net")
_FIELDS = {"owner", "source", "sender", "conversation", "message_id", "occurred_at",
           "direction", "forwarded", "operator_verified", "document_type", "document_id"}


def _require(condition):
    if not condition:
        raise ValueError("Unverified document input")


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _private(info):
    _require(info.st_uid == os.geteuid() and not info.st_mode & 0o077)


def _read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _private(info)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        data = stream.read(262145)
        _require(len(data) <= 262144)
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique)


def _event(entry, owner, account, now):
    _require(isinstance(entry, dict) and entry.keys() == _FIELDS)
    _require(all(isinstance(entry[k], str) for k in _FIELDS - {
        "operator_verified", "forwarded", "occurred_at"}))
    peer = entry["sender"]
    stamp = entry["occurred_at"]
    _require(entry["operator_verified"] is True and entry["forwarded"] is False
             and entry["direction"] == "inbound" and entry["owner"] == owner
             and entry["source"] == "whatsapp:" + account
             and _JID.fullmatch(peer) and peer == entry["conversation"] and peer != account
             and type(stamp) is int and 0 < stamp <= now
             and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", entry["message_id"])
             and re.fullmatch(r"sha256:[0-9a-f]{64}", entry["document_id"])
             and re.fullmatch(r"[a-z][a-z0-9.-]{0,31}/[a-z0-9][a-z0-9.+_-]{0,127}",
                              entry["document_type"]))
    return dict(owner=owner, source=entry["source"], sender=peer, conversation=peer,
                occurred_at=stamp, event_id=peer + ":" + entry["message_id"],
                document_type=entry["document_type"], document_id=entry["document_id"])


def _corroborate(root, entries, owner, account):
    _require(isinstance(entries, list) and len(entries) <= 256)
    now = int(time.time())
    events = [_event(row, owner, account, now) for row in entries]
    _require(len({event["event_id"] for event in events}) == len(events))
    if not events:
        return []
    path = root / "whatsapp/history.sqlite3"
    _require(not path.parent.is_symlink() and stat.S_ISREG(path.lstat().st_mode))
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        _require(db.execute("SELECT type FROM sqlite_master WHERE name='messages'").fetchone()
                 == ("table",))
        for row, event in zip(entries, events):
            records = db.execute("""SELECT sender_id,ts,from_me,is_group,kind,source,received_at
                FROM messages WHERE chat_id COLLATE BINARY=? AND message_id COLLATE BINARY=?
                LIMIT 2""", (event["conversation"], row["message_id"])).fetchall()
            _require(len(records) == 1)
            sender, ts, outgoing, group, kind, source, received = records[0]
            _require(sender == event["sender"] and type(ts) is int and ts == event["occurred_at"]
                     and outgoing == group == 0 and kind == "document" and source == "live"
                     and type(received) is int and ts <= received <= now)
            event["verified"] = True
    return sorted(events, key=lambda item: (item["occurred_at"], item["event_id"]))


def _work():
    path = Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work/work.py"
    spec = importlib.util.spec_from_file_location("q_document_work", path)
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    return w


def poll():
    root = Path.home() / ".hermes"
    directory = root / "document-events"
    try:
        info = directory.lstat()
        _require(stat.S_ISDIR(info.st_mode))
        _private(info)
        config = _read(directory / "config.json")
    except FileNotFoundError:
        return {"status": "disabled"}
    _require(isinstance(config, dict))
    if config.get("enabled") is not True:
        return {"status": "disabled"}
    _require(config.keys() == {"enabled", "owner", "account"}
             and isinstance(config["account"], str) and _JID.fullmatch(config["account"]))
    w = _work()
    try:
        _require(w.ROOT == root and w.owner() == config["owner"])
        events = _corroborate(root, _read(directory / "feed.json"), config["owner"], config["account"])
        matcher = w.component("follow_through")
        counts = {"pending_draft": 0, "duplicate": 0, "unmatched": 0}
        for event in events:
            result = matcher.ingest(w, event)
            counts[result["status"]] += 1
        return dict(status="ok", **counts)
    finally:
        w.close_db()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Poll verified local WhatsApp documents once")
    parser.add_argument("--once", action="store_true", required=True)
    parser.parse_args(argv)
    try:
        print(json.dumps(poll()))
        return 0
    except Exception:
        print(json.dumps({"status": "error", "error": "Check private config, feed and local history."}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
