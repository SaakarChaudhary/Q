"""One-shot owner document watches. Only handle is a model tool.

The worker must re-read the source under the current owner's account and verify
an inbound, unforwarded document, a unique sender and a single reply target
before calling ingest. Supply canonical IDs, including the account in source.
No provider content, attachment or executable action belongs in the event.
"""
import json
import time


_MATCH = ("source", "sender", "conversation", "document_type")
_FIELDS = {
    "source": "Account-qualified provider ID",
    "sender": "Exact verified sender ID, never a display name",
    "conversation": "Exact source conversation ID",
    "document_type": "Canonical document type from the source",
}
SCHEMA = {
    "name": "q_follow_through",
    "description": ("Register a one-time document watch at the owner's request. "
                    "Use exact source IDs. Ask if ambiguous. A match only prepares a "
                    "local reply draft for review. Never promise automatic delivery."),
    "parameters": {
        "type": "object", "additionalProperties": False,
        "required": [*_MATCH, "expires_at"],
        "properties": {
            **{key: {"type": "string", "description": label, "maxLength": 256}
               for key, label in _FIELDS.items()},
            "expires_at": {"type": "integer", "description": "Exclusive deadline in Unix seconds"},
            "draft": {"type": "string", "maxLength": 1200,
                      "description": "Optional plain text reply for owner review"},
        },
    },
}


def _prepare(c, owner, now):
    # db() holds BEGIN IMMEDIATE. Never use executescript here (implicit commit).
    c.execute("""CREATE TABLE IF NOT EXISTS follow_through(
        task TEXT PRIMARY KEY REFERENCES work(id), scope TEXT NOT NULL,
        opened INTEGER NOT NULL, draft TEXT NOT NULL, document_id TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS follow_scope ON follow_through(scope)")
    c.execute("""CREATE INDEX IF NOT EXISTS follow_expiry ON work(chat, expires)
        WHERE kind='action' AND status='waiting'""")
    c.execute("""CREATE TABLE IF NOT EXISTS follow_events(
        event TEXT PRIMARY KEY, task TEXT REFERENCES work(id))""")
    c.execute("""UPDATE work SET status='expired',changed=?,revision=revision+1
        WHERE chat=? AND kind='action' AND status='waiting' AND expires<=?
        AND id IN (SELECT task FROM follow_through)""", (now, owner, now))


def _identifier(w, data, key):
    value = w.clean(data.get(key), 256)
    if value != data[key] or not value.isprintable() or "*" in value:
        raise ValueError("Expected a single exact source identifier.")
    return value


def _scope(w, owner, data):
    return w.key(owner, *(_identifier(w, data, key) for key in _MATCH))


def handle(w, identity, args):
    """Owner-only registration. Identical retries return the original task."""
    try:
        origin, chat, anchor = identity()
        if origin != "q" or chat != w.owner() or not anchor:
            raise ValueError("Private owner request required.")
        if not isinstance(args, dict) or args.keys() - SCHEMA["parameters"]["properties"].keys():
            raise ValueError("Unknown watch fields.")
        scope = _scope(w, chat, args)
        expires = args.get("expires_at")
        draft = w.clean(args.get("draft", "Thanks, I received the document."), 1200)
        if type(expires) is not int or not 0 < expires < 253402214400:
            raise ValueError("Invalid deadline.")
        task = w.key("follow_through", scope, expires, draft)
        with w.db() as c:
            now = int(time.time())
            _prepare(c, chat, now)
            prior = c.execute("SELECT status FROM work WHERE id=? AND chat=?", (task, chat)).fetchone()
            if prior:
                return json.dumps(dict(task=task, status=prior[0], duplicate=True))
            if expires <= now:
                return json.dumps(dict(error="Choose a future expiry in Unix seconds."))
            if c.execute("""SELECT 1 FROM follow_through f JOIN work w ON w.id=f.task
                    WHERE f.scope=? AND w.status='waiting'""", (scope,)).fetchone():
                return json.dumps(dict(error="Stop the existing watch before changing its terms."))
            title = f"Watch for {args['document_type']} from {args['sender']}"
            goal = f"{title} in {args['source']} / {args['conversation']}. Draft only."
            # action supports Q list/get/stop, without scheduled execution or a claim.
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,chat,anchor,expires,changed)
                VALUES(?,'q',?,'q','action',?,?,?,?,?,?)""",
                (task, "follow:" + task, goal, title, chat, anchor, expires, now))
            c.execute("INSERT INTO follow_through(task,scope,opened,draft) VALUES(?,?,?,?)",
                      (task, scope, now, draft))
        return json.dumps(dict(task=task, status="waiting", duplicate=False))
    except ValueError:
        return json.dumps(dict(error="Use the owner DM, exact source IDs and a Unix expiry."))
    except Exception:
        return json.dumps(dict(error="Document watch unavailable."))


def ingest(w, event):
    """Trusted worker only. event_id must be stable and unique within source.

    Return a draft only on the first match. Propagate database failures for
    worker retry. The persisted draft remains available through Q task get.
    """
    allowed = {*_MATCH, "verified", "event_id", "document_id", "occurred_at", "owner"}
    owner = w.owner()
    if (not isinstance(event, dict) or event.keys() - allowed or event.get("verified") is not True
            or event.get("owner", owner) != owner or type(event.get("occurred_at")) is not int):
        return dict(matched=False, status="invalid")
    try:
        scope = _scope(w, owner, event)
        key = w.key(owner, event["source"], _identifier(w, event, "event_id"))
        document = _identifier(w, event, "document_id")
    except ValueError:
        return dict(matched=False, status="invalid")
    with w.db() as c:
        now = int(time.time())
        occurred = event["occurred_at"]
        if not 0 < occurred <= now:
            return dict(matched=False, status="invalid")
        _prepare(c, owner, now)
        if not c.execute("INSERT INTO follow_events(event) VALUES(?) ON CONFLICT DO NOTHING",
                         (key,)).rowcount:
            return dict(matched=False, status="duplicate")
        rows = c.execute("""SELECT f.task,f.draft FROM follow_through f JOIN work w ON w.id=f.task
            WHERE f.scope=? AND f.opened<=? AND w.chat=? AND w.origin='q' AND w.worker='q'
            AND w.kind='action' AND w.status='waiting' AND w.expires>? LIMIT 2""",
            (scope, occurred, owner, now)).fetchall()
        if len(rows) != 1:
            return dict(matched=False, status="unmatched")
        task, draft = rows[0]
        c.execute("UPDATE follow_events SET task=? WHERE event=?", (task, key))
        c.execute("UPDATE follow_through SET document_id=? WHERE task=?", (document, task))
        c.execute("""UPDATE work SET status='pending_draft',summary=?,evidence=?,
                     changed=?,revision=revision+1 WHERE id=?""",
                  ("Draft for review only. Nothing sent.\n" + draft, document, now, task))
        return dict(matched=True, status="pending_draft", task=task, draft=draft)
