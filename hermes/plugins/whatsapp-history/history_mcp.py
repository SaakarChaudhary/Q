#!/usr/bin/env python3
"""Read-only MCP tools for the Hermes Baileys WhatsApp history database."""
import hashlib, json, os, sqlite3, sys, time
from datetime import datetime, timezone
from pathlib import Path

DB = Path(os.environ.get("WHATSAPP_HISTORY_DB", str(Path(os.environ.get("HERMES_HOME", str(Path.home()/".hermes"))) / "whatsapp" / "history.sqlite3")))

def db():
    con=sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=3)
    con.row_factory=sqlite3.Row
    return con

def content(obj): return {"content":[{"type":"text","text":json.dumps(obj,ensure_ascii=False)}]}

def status():
    try:
        with db() as c:
            r=c.execute("SELECT COUNT(*) n,MIN(ts) oldest,MAX(ts) newest,SUM(source='backfill') backfill FROM messages").fetchone()
            chats=c.execute("SELECT COUNT(*) FROM chats").fetchone()[0]
        return {"available":True,"messages":r["n"],"chats":chats,"oldest":r["oldest"],"newest":r["newest"],"backfilled":r["backfill"] or 0,"sync_completeness":"unknown","scope":"local history across all chats","retention_days":365,"max_messages":100000}
    except Exception as e:
        return {"available":False,"error":str(e)[:240]}

def clean_row(r):
    fields = set(r.keys())
    group = bool(r["is_group"]) if "is_group" in fields else r["chat_id"].endswith("@g.us")
    mine = bool(r["from_me"])
    speaker = {"role": "owner" if mine else "participant" if group else "contact"}
    if not mine:
        # Group titles identify conversations, never individual speakers. Display
        # names can collide, so use an opaque per-chat reference across messages.
        participant = r["sender_id"] if "sender_id" in fields else None
        if participant and participant != r["chat_id"]:
            ref = (r["chat_id"] + "\0" + participant).encode()
            speaker["ref"] = hashlib.sha256(ref).hexdigest()[:16]
        display = r["push_name"] if "push_name" in fields else None
        if display:
            speaker["display_name"] = " ".join(display.split())[:80]
    return {"chat_id":r["chat_id"], "chat":r["name"] or r["chat_id"],
            "timestamp":r["ts"], "from_me":mine, "is_group":group,
            "speaker":speaker, "kind":r["kind"], "text":r["text"],
            "source":r["source"], "received_at":r["received_at"] if "received_at" in fields else None}


def check_reply(args):
    chat = str(args.get("chat_id") or "").strip()
    if not chat:
        raise ValueError("Choose the exact chat first.")
    since = int(args.get("since", 0))
    terms = list(dict.fromkeys(str(args.get("topic") or "").split()))[:8]
    with db() as c:
        c.execute("BEGIN")
        source = """SELECT m.*, c.name FROM messages m LEFT JOIN chats c USING(chat_id)
                    WHERE m.chat_id=? AND m.from_me=0"""
        order = " ORDER BY m.ts DESC,m.rowid DESC"
        latest = c.execute(source + order + " LIMIT 1", (chat,)).fetchone()
        recent = c.execute(source + " AND m.ts>=?" + order + " LIMIT 8", (chat, since)).fetchall()
        matches = []
        if terms:
            query = " OR ".join('"' + word.replace('"', '""') + '"' for word in terms)
            matches = c.execute(source + """ AND m.ts>=? AND m.message_id IN
                (SELECT message_id FROM messages_fts WHERE chat_id=? AND messages_fts MATCH ?)"""
                + order + " LIMIT 5", (chat, since, chat, query)).fetchall()
    sent = latest["ts"] if latest else None
    return {
        "checked_at": int(time.time()), "scope": "locally stored incoming messages in this chat",
        "latest_incoming_sent_utc": datetime.fromtimestamp(sent, timezone.utc).isoformat() if sent is not None else None,
        "incoming_in_window": bool(recent), "sync_completeness": "unknown",
        "recent_incoming": [clean_row(row) for row in recent],
        "topic_candidates": [clean_row(row) for row in matches],
        "interpretation": "Confirm only what the incoming text establishes. If the reported reply is missing, give the last visible incoming time and say you cannot verify the update. A successful read does not establish complete sync."
    }

def call(name,a):
    if name=="whatsapp_check_reply": return check_reply(a)
    if name=="whatsapp_history_status": return status()
    if name=="whatsapp_recent_chats":
        n=max(1,min(int(a.get("limit",30)),100))
        with db() as c: rows=c.execute("SELECT chat_id,name,is_group,last_ts,last_text FROM chats ORDER BY last_ts DESC LIMIT ?",(n,)).fetchall()
        return [{"chat_id":r[0],"name":r[1] or r[0],"is_group":bool(r[2]),"last_activity":r[3],"latest_text":r[4]} for r in rows]
    if name=="whatsapp_recent_messages":
        n=max(1,min(int(a.get("limit",20)),100)); since=max(0,int(a.get("since",0))); chat=a.get("chat_id","")
        with db() as c:
            if chat: rows=c.execute("SELECT m.*,c.name FROM messages m LEFT JOIN chats c USING(chat_id) WHERE m.chat_id=? AND m.ts>=? ORDER BY m.ts DESC,m.rowid DESC LIMIT ?",(chat,since,n)).fetchall()
            else: rows=c.execute("SELECT m.*,c.name FROM messages m LEFT JOIN chats c USING(chat_id) WHERE m.ts>=? ORDER BY m.ts DESC,m.rowid DESC LIMIT ?",(since,n)).fetchall()
        return [clean_row(r) for r in reversed(rows)]
    if name=="whatsapp_search_messages":
        query=str(a.get("query","")).strip()
        if not query: return {"error":"query is required"}
        terms=[f'"{w.replace(chr(34), chr(34)*2)}"' for w in query.split() if w]
        n=max(1,min(int(a.get("limit",20)),100)); since=max(0,int(a.get("since",0))); chat=a.get("chat_id","")
        sql="SELECT m.*,c.name FROM messages_fts f JOIN messages m ON m.chat_id=f.chat_id AND m.message_id=f.message_id LEFT JOIN chats c USING(chat_id) WHERE messages_fts MATCH ? AND m.ts>=?"
        vals=[" AND ".join(terms),since]
        if chat: sql+=" AND m.chat_id=?"; vals.append(chat)
        sql+=" ORDER BY m.ts DESC,m.rowid DESC LIMIT ?"; vals.append(n)
        with db() as c: rows=c.execute(sql,vals).fetchall()
        return [clean_row(r) for r in rows]
    return {"error":"unknown tool"}

TOOLS=[
 {"name":"whatsapp_check_reply","description":"Check an expected or missed reply, current status or possible stale history in one exact chat. Reads the latest inbound messages and topic candidates in one snapshot. Give dated evidence.","inputSchema":{"type":"object","properties":{"chat_id":{"type":"string","minLength":1},"topic":{"type":"string","description":"A few distinctive subject words; contact already selected by chat_id."},"since":{"type":"integer","minimum":0,"description":"Optional earliest expected send time as Unix seconds."}},"required":["chat_id"],"additionalProperties":False}},
 {"name":"whatsapp_history_status","description":"Show whether local WhatsApp history is available and how much has synced. No message contents are returned.","inputSchema":{"type":"object","properties":{},"additionalProperties":False}},
 {"name":"whatsapp_recent_chats","description":"Chat previews are for discovery only. Read recent messages for direction, participant and context before attributing a statement.","inputSchema":{"type":"object","properties":{"limit":{"type":"integer","minimum":1,"maximum":100}},"additionalProperties":False}},
 {"name":"whatsapp_recent_messages","description":"Read recent WhatsApp messages, optionally limited to an exact chat_id and Unix timestamp lower bound. Oldest first. Each message has a speaker role. Incoming first-person references belong to that speaker. Group names and display names cannot establish kinship. For a disputed status or an expected reply use whatsapp_check_reply on the selected chat.","inputSchema":{"type":"object","properties":{"chat_id":{"type":"string"},"since":{"type":"integer","minimum":0},"limit":{"type":"integer","minimum":1,"maximum":100}},"additionalProperties":False}},
 {"name":"whatsapp_search_messages","description":"Search the locally synced WhatsApp text history. Use exact chat_id from whatsapp_recent_chats to restrict results. For missing replies verify with whatsapp_check_reply.","inputSchema":{"type":"object","properties":{"query":{"type":"string"},"chat_id":{"type":"string"},"since":{"type":"integer","minimum":0},"limit":{"type":"integer","minimum":1,"maximum":100}},"required":["query"],"additionalProperties":False}}
]

def send(obj): sys.stdout.write(json.dumps(obj,ensure_ascii=False)+"\n");sys.stdout.flush()
for line in sys.stdin:
    try:
        req=json.loads(line); method=req.get("method"); ident=req.get("id")
        if method=="notifications/initialized" or ident is None: continue
        if method=="initialize": result={"protocolVersion":req.get("params",{}).get("protocolVersion","2024-11-05"),"capabilities":{"tools":{}},"serverInfo":{"name":"whatsapp-history","version":"1.0.0"}}
        elif method=="ping": result={}
        elif method=="tools/list": result={"tools":TOOLS}
        elif method=="tools/call":
            p=req.get("params",{}); result=content(call(p.get("name"),p.get("arguments") or {}))
        else: send({"jsonrpc":"2.0","id":ident,"error":{"code":-32601,"message":"Method not found"}}); continue
        send({"jsonrpc":"2.0","id":ident,"result":result})
    except Exception as e:
        send({"jsonrpc":"2.0","id":req.get("id") if "req" in locals() else None,"error":{"code":-32000,"message":str(e)[:300]}})
