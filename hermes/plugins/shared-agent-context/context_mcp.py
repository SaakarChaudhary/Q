#!/usr/bin/env python3
"""Append-only shared context MCP server for Hermes agent profiles."""

import json
import os
import re
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path


DB_PATH = Path(os.environ.get(
    "SHARED_AGENT_CONTEXT_DB",
    str(Path.home()/".hermes/shared-context/context.sqlite3"),
))
AGENT = sys.argv[1] if len(sys.argv) > 1 else "unknown"
CATEGORIES = {"action", "decision", "finding", "handoff", "open_loop", "preference", "status"}
SECRET_PATTERNS = (
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{25,}\b"),
    re.compile(r"\b(?:sk-|rk-|ghp_|gho_|github_pat_)[A-Za-z0-9_-]{20,}\b", re.I),
    re.compile(r"\bya29\.[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:password|passwd|access[_ -]?token|refresh[_ -]?token|api[_ -]?key)\s*[:=]\s*\S+", re.I),
)
import importlib.util
lib=Path(__file__).resolve().parent.parent/"jarvis-work"/"work.py"
spec=importlib.util.spec_from_file_location("jarvis_work",lib)
work=importlib.util.module_from_spec(spec)
spec.loader.exec_module(work)
ORIGIN=work.profile(AGENT)
RUNNER=lib.with_name("runner.py")

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        DB_PATH.parent.chmod(0o700)
    except OSError:
        pass
    con = sqlite3.connect(DB_PATH, timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS entries (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            agent TEXT NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            related_id TEXT,
            state TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS entries_created ON entries(created_at DESC);
        CREATE INDEX IF NOT EXISTS entries_category_state ON entries(category, state, created_at DESC);
        CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
            id UNINDEXED, title, summary, tokenize='unicode61'
        );
        CREATE TABLE IF NOT EXISTS telegram_handoffs (
            source_id TEXT NOT NULL,
            recipient TEXT NOT NULL,
            message_id TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            PRIMARY KEY (source_id, recipient)
        );
        CREATE TABLE IF NOT EXISTS telegram_handoff_details (
            source_id TEXT NOT NULL,
            recipient TEXT NOT NULL,
            title TEXT NOT NULL,
            public_message TEXT NOT NULL,
            instructions TEXT NOT NULL,
            claimed_at TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (source_id, recipient)
        );
        CREATE TABLE IF NOT EXISTS telegram_handoff_dispatches (
            source_id TEXT NOT NULL,
            recipient TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            error TEXT,
            response_message_id TEXT,
            PRIMARY KEY (source_id, recipient)
        );
        CREATE TRIGGER IF NOT EXISTS entries_fts_insert AFTER INSERT ON entries BEGIN
            INSERT INTO entries_fts(id, title, summary) VALUES (new.id, new.title, new.summary);
        END;
    """)
    columns = {row[1] for row in con.execute("PRAGMA table_info(telegram_handoff_details)")}
    for name, definition in (
        ("parent_source_id", "TEXT"),
        ("depth", "INTEGER NOT NULL DEFAULT 0"),
        ("chain_profiles", "TEXT NOT NULL DEFAULT '[]'"),
    ):
        if name not in columns:
            con.execute(f"ALTER TABLE telegram_handoff_details ADD COLUMN {name} {definition}")
    try:
        DB_PATH.chmod(0o600)
    except OSError:
        pass
    return con


def as_entry(row):
    return {key: row[key] for key in (
        "id", "created_at", "agent", "category", "title", "summary", "related_id", "state"
    )}


def insert(con, category, title, summary, state="active", related_id=None):
    entry_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    con.execute(
        "INSERT INTO entries(id, created_at, agent, category, title, summary, related_id, state) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (entry_id, created_at, AGENT, category, title, summary, related_id, state),
    )
    con.commit()
    return as_entry(con.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone())


def check_text(title, summary):
    title = " ".join(str(title or "").split())
    summary = " ".join(str(summary or "").split())
    if not title or not summary:
        return None, None, "title and summary are required"
    if len(title) > 200 or len(summary) > 4000:
        return None, None, "title is limited to 200 characters and summary to 4000"
    content = title + "\n" + summary
    if any(pattern.search(content) for pattern in SECRET_PATTERNS):
        return None, None, "This looks like a credential, so it was not saved"
    return title, summary, None


def tool_recent(args):
    limit = max(1, min(int(args.get("limit", 20)), 50))
    category = str(args.get("category", "")).strip()
    with connect() as con:
        if category in CATEGORIES:
            rows = con.execute(
                "SELECT * FROM entries WHERE category=? ORDER BY created_at DESC LIMIT ?",
                (category, limit),
            ).fetchall()
        else:
            rows = con.execute("SELECT * FROM entries ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [as_entry(row) for row in rows]


def tool_search(args):
    query = str(args.get("query", "")).strip()
    terms = re.findall(r"[\w]+", query, flags=re.UNICODE)
    if not terms:
        return {"error": "query is required"}
    match = " AND ".join('"' + term.replace('"', '""') + '"' for term in terms[:12])
    limit = max(1, min(int(args.get("limit", 20)), 50))
    category = str(args.get("category", "")).strip()
    with connect() as con:
        sql = "SELECT e.* FROM entries_fts f JOIN entries e ON e.id=f.id WHERE entries_fts MATCH ?"
        values = [match]
        if category in CATEGORIES:
            sql += " AND e.category=?"
            values.append(category)
        sql += " ORDER BY e.created_at DESC,e.id LIMIT ? OFFSET ?"
        values.append(limit)
        rows = con.execute(sql, values).fetchall()
    return [as_entry(row) for row in rows]


def tool_open_loops(args):
    limit = max(1, min(int(args.get("limit", 20)), 50))
    with connect() as con:
        rows = con.execute("""
            SELECT e.* FROM entries e
            WHERE e.category='open_loop' AND e.state='open'
              AND NOT EXISTS (
                SELECT 1 FROM entries r
                WHERE r.category='status' AND r.state='closed' AND r.related_id=e.id
              )
            ORDER BY e.created_at DESC,e.id LIMIT ? OFFSET ?
        """, (limit,max(0,int(args.get("offset",0))))).fetchall()
    return [as_entry(row) for row in rows]


def tool_record(args):
    category = str(args.get("category", "")).strip().lower()
    if category not in CATEGORIES:
        return {"error": "category must be one of: " + ", ".join(sorted(CATEGORIES))}
    title, summary, error = check_text(args.get("title"), args.get("summary"))
    if error:
        return {"error": error}
    state = "open" if category == "open_loop" else "active"
    with connect() as con:
        return insert(con, category, title, summary, state)


def tool_resolve(args):
    entry_id = str(args.get("entry_id", "")).strip()
    if not entry_id:
        return {"error": "entry_id is required"}
    with connect() as con:
        source = con.execute(
            "SELECT * FROM entries WHERE id=? AND category='open_loop' AND state='open'",
            (entry_id,),
        ).fetchone()
        if not source:
            return {"error": "open loop not found"}
        already = con.execute(
            "SELECT 1 FROM entries WHERE category='status' AND state='closed' AND related_id=? LIMIT 1",
            (entry_id,),
        ).fetchone()
        if already:
            return {"error": "open loop is already resolved"}
        summary = str(args.get("summary", "Resolved" )).strip() or "Resolved"
        title, summary, error = check_text(source["title"], summary)
        if error:
            return {"error": error}
        return insert(con, "status", title, summary, "closed", entry_id)


def call(name, args):
    if name == "shared_context_recent":
        return tool_recent(args)
    if name == "shared_context_search":
        return tool_search(args)
    if name == "shared_context_open_loops":
        return tool_open_loops(args)
    if name == "shared_context_record":
        return tool_record(args)
    if name == "shared_context_resolve":
        return tool_resolve(args)
    return {"error": "unknown tool"}


TOOLS = [
    {"name": "shared_context_recent", "description": "Read the latest shared agent updates. Use before starting work that may overlap another agent. This store is additive to each profile's private memory.", "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}, "category": {"type": "string"}}, "additionalProperties": False}},
    {"name": "shared_context_search", "description": "Search shared decisions, completed actions, findings, handoffs, preferences, statuses, and open loops across all agents.", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}, "category": {"type": "string"}}, "required": ["query"], "additionalProperties": False}},
    {"name": "shared_context_open_loops", "description": "List unresolved open loops recorded by any agent.", "inputSchema": {"type": "object", "properties": {"offset":{"type":"integer","minimum":0},"limit": {"type": "integer", "minimum": 1, "maximum": 50}}, "additionalProperties": False}},
    {"name": "shared_context_record", "description": "Append a concise durable decision, action, finding, handoff, preference, status, or open loop for all agents. Do not store secrets, raw private messages, or sensitive personal details.", "inputSchema": {"type": "object", "properties": {"category": {"type": "string", "enum": sorted(CATEGORIES)}, "title": {"type": "string", "maxLength": 200}, "summary": {"type": "string", "maxLength": 4000}}, "required": ["category", "title", "summary"], "additionalProperties": False}},
    {"name": "shared_context_resolve", "description": "Append a resolution for an open loop, visible to all agents. The original entry remains in the history.", "inputSchema": {"type": "object", "properties": {"entry_id": {"type": "string"}, "summary": {"type": "string", "maxLength": 4000}}, "required": ["entry_id"], "additionalProperties": False}},

]


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    request = {}
    try:
        request = json.loads(line)
        method = request.get("method")
        ident = request.get("id")
        if method == "notifications/initialized" or ident is None:
            continue
        if method == "initialize":
            result = {"protocolVersion": request.get("params", {}).get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}}, "serverInfo": {"name": "shared-agent-context", "version": "1.0.0"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            params = request.get("params", {})
            result = {"content": [{"type": "text", "text": json.dumps(call(params.get("name"), params.get("arguments") or {}), ensure_ascii=False)}]}
        else:
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Method not found"}})
            continue
        send({"jsonrpc": "2.0", "id": ident, "result": result})
    except ValueError as exc:
        send({"jsonrpc":"2.0","id":request.get("id"),"error":{"code":-32602,"message":str(exc)[:120]}})
    except Exception:
        send({"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32000, "message": "Shared context operation failed"}})
