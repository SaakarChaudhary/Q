"""Server-local evidence for the latest Q deployment. Never print chat data."""
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time


def require(condition, message):
    if not condition:
        raise SystemExit("Telegram live check incomplete. " + message)


def request():
    pairs = json.loads(os.environ.get("Q_LIVE_PAIRS", "null"))
    require(isinstance(pairs, list) and pairs, "Supply Q_LIVE_PAIRS for every requested feature.")
    require(os.environ.get("Q_LIVE_CLEANUP") == "verified", "Verify cleanup first.")
    used = set()
    features = set()
    for pair in pairs:
        require(isinstance(pair, dict) and set(pair) == {"feature", "anchor", "receipt"},
                "Each check needs feature, anchor and receipt.")
        feature = pair["feature"]
        require(isinstance(feature, str) and feature.strip() and feature.strip().casefold() not in features,
                "Attest a distinct verified feature outcome for each check.")
        features.add(feature.strip().casefold())
        anchor, receipt = pair["anchor"], pair["receipt"]
        require(type(anchor) is int and type(receipt) is int and 0 < anchor < receipt < 2**63
                and not used.intersection((anchor, receipt)), "Use distinct ordered integer message IDs.")
        used.update((anchor, receipt))
    return pairs


def evidence(home, after, pairs):
    match = re.search(r"""(?m)^TELEGRAM_HOME_CHANNEL=["']?([1-9]\d+)["']?\s*$""",
                      (home / ".env").read_text())
    require(match, "Owner unavailable.")
    owner = match[1]
    sent = json.loads((home / "profiles/q/state/rich_sent_index.json").read_text())
    db = home / "shared-context/work.sqlite3"
    now = time.time()
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        for i, pair in enumerate(pairs, 1):
            mid = str(pair["receipt"])
            row = conn.execute("""
                SELECT 1 FROM conversation_outputs o
                JOIN conversation_turns t USING(chat,anchor)
                WHERE o.chat=? AND o.anchor=? AND o.mid=? AND t.partial=0
                  AND t.stamp>? AND t.stamp<=?
            """, (owner, pair["anchor"], mid, after, now)).fetchone()
            entry = sent.get(f"{owner}:{mid}", {})
            body = entry.get("t")
            stamp = entry.get("ts", now)
            require(row and isinstance(body, str) and body.strip()
                    and type(stamp) in (int, float) and after < stamp <= now,
                    f"Missing fresh owner DM evidence for check {i}.")


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(json.dumps(data).encode())
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def coverage(features):
    return sorted(hashlib.sha256(item.strip().casefold().encode()).hexdigest() for item in features)


def gate(home, mode, revision):
    require(re.fullmatch("[0-9a-f]{40}", revision), "Invalid revision.")
    with (home / ".q-production.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        marker = home / ".q-production.json"
        require(json.loads(marker.read_text())["revision"] == revision, "Production revision mismatch.")
        generation = marker.stat().st_mtime_ns
        path = home / ".q-telegram-live.json"
        if mode == "--pending":
            features=os.environ.get("Q_LIVE_FEATURES","").split(",")
            require(all(f.strip() for f in features) and len(set(coverage(features)))==len(features),
                    "Declare each live outcome before applying.")
            save(path, dict(required=coverage(features),status="pending", revision=revision, marker_ns=generation, applied=time.time()))
            print("PENDING Telegram live checks for every requested feature. Run --verify-live after cleanup.")
            return
        require(mode == "--verify-live", "Unknown operation.")
        pairs = request()
        record = json.loads(path.read_text())
        require(record["revision"] == revision and record["marker_ns"] == generation
                and record["status"] == "pending" and generation / 1e9 <= record["applied"] <= time.time(),
                "No matching pending deployment.")
        require(record["required"]==coverage(p["feature"] for p in pairs),
                "Live evidence must cover exactly the declared release outcomes.")
        evidence(home, record["applied"], pairs)
        # Keep only IDs. Feature descriptions and message text stay out of the receipt.
        record.update(status="verified", verified=time.time(), cleanup="verified",
                      pairs=[dict(anchor=p["anchor"], receipt=p["receipt"]) for p in pairs])
        save(path, record)
        print(f"Telegram live evidence verified for {revision} ({len(pairs)} checks).")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--request"]:
            print(json.dumps(request()))
        else:
            gate(Path.home() / ".hermes", *sys.argv[1:])
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        sys.exit("Telegram live check incomplete. Check input, production receipt and owner evidence.")
