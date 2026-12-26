#!/usr/bin/env python3
"""Narrow text-only sender for the authenticated Hermes Baileys bridge."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent if __name__!="__main__" else Path(os.environ.get("HERMES_HOME", str(Path.home() / ".hermes")))
SESSION = Path(os.environ.get("WHATSAPP_SEND_SESSION", str(HOME / "whatsapp" / "session")))
HISTORY_DB = Path(os.environ.get("WHATSAPP_HISTORY_DB", str(HOME / "whatsapp" / "history.sqlite3")))
LEDGER = Path(os.environ.get("WHATSAPP_SEND_LEDGER", str(HOME / "whatsapp" / "send-ledger.sqlite3")))
BRIDGE_URL = "http://127.0.0.1:3000"
DEDUP_SECONDS = 24 * 60 * 60
MAX_MESSAGE = 4000
CHAT_ID_RE = re.compile(r"^[0-9A-Za-z._-]+@(g\.us|s\.whatsapp\.net|lid)$")


def result_text(value):
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}


def request_json(path, payload=None, token=None, timeout=6, extra_headers=None):
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if extra_headers:
        headers.update(extra_headers)
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(BRIDGE_URL + path, data=data, headers=headers, method="GET" if payload is None else "POST")
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def verify_bridge(token):
    challenge = secrets.token_urlsafe(24)
    proof = request_json("/auth-proof", token=None, extra_headers={"X-Hermes-Bridge-Challenge": challenge})
    expected = hmac.new(token.encode(), challenge.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(str(proof.get("authProof", "")), expected):
        raise RuntimeError("Bridge identity check failed; nothing was sent.")
    health = request_json("/health", token=token)
    if health.get("session") != str(SESSION):
        raise RuntimeError("The bridge is serving another WhatsApp session; nothing was sent.")
    if health.get("status") != "connected":
        raise RuntimeError("WhatsApp is not connected; nothing was sent.")


def known_chat(chat_id):
    if not CHAT_ID_RE.fullmatch(chat_id):
        return False
    try:
        with sqlite3.connect(f"file:{HISTORY_DB}?mode=ro", uri=True, timeout=3) as con:
            return con.execute("SELECT 1 FROM chats WHERE chat_id=? LIMIT 1", (chat_id,)).fetchone() is not None
    except sqlite3.Error:
        return False


def ledger():
    LEDGER.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    con=sqlite3.connect(LEDGER,timeout=8)
    os.chmod(LEDGER,0o600)
    con.row_factory=sqlite3.Row
    con.execute("CREATE TABLE IF NOT EXISTS sends(fingerprint TEXT PRIMARY KEY,created INTEGER NOT NULL,state TEXT NOT NULL)")
    con.execute("""CREATE TABLE IF NOT EXISTS attempts(
      operation TEXT PRIMARY KEY, fingerprint TEXT, created INTEGER, state TEXT, receipt TEXT, scheduled INTEGER)""")
    con.execute("CREATE TABLE IF NOT EXISTS destinations(operation TEXT PRIMARY KEY,recipient TEXT)")
    return con


def lookup_group(chat_id, expected_name):
    if not chat_id.endswith("@g.us") or not known_chat(chat_id):
        raise ValueError("Group missing from synced history")
    token=(SESSION/".bridge-token").read_text().strip()
    verify_bridge(token)
    data=request_json("/chat/"+urllib.parse.quote(chat_id,safe=""),token=token)
    normalize=lambda s: " ".join(re.findall(r"\w+",s.casefold()))
    if not data.get("isGroup") or not data.get("participants") or not normalize(expected_name) or normalize(data["name"])!=normalize(expected_name):
        raise ValueError("Live group identity unavailable or changed")
    return data["name"]


def find_group(name):
    import concurrent.futures
    token=(SESSION/".bridge-token").read_text().strip()
    verify_bridge(token)
    with sqlite3.connect(f"file:{HISTORY_DB}?mode=ro",uri=True,timeout=3) as c:
        groups=[r[0] for r in c.execute("SELECT chat_id FROM chats WHERE is_group=1") if CHAT_ID_RE.fullmatch(r[0]) and r[0].endswith("@g.us")]
    def fetch(jid):
        try:
            data=request_json("/chat/"+urllib.parse.quote(jid,safe=""),token=token,timeout=3)
            return (jid,data["name"]) if data.get("isGroup") and data.get("participants") else None
        except (OSError,ValueError,KeyError):
            return None
    normalize=lambda s: " ".join(re.findall(r"\w+",s.casefold()))
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(fetch,groups))
    matches=[r for r in rows if r and normalize(name) and normalize(r[1])==normalize(name)]
    if len(matches)!=1 or None in rows:
        return {"matches":len(matches),"unresolved":rows.count(None),"error":"Group name is missing, ambiguous or incompletely checked. Confirm the exact chat from history."}
    return {"chat_id":matches[0][0],"name":matches[0][1]}


def check_receipt(chat_id,operation):
    with ledger() as c:
        row=c.execute("SELECT * FROM attempts WHERE operation=?",(operation_key(chat_id,operation),)).fetchone()
        if not row:
            return {"found":False}
        with sqlite3.connect(f"file:{HISTORY_DB}?mode=ro",uri=True,timeout=3) as history:
            for mid,body in history.execute("SELECT message_id,text FROM messages WHERE chat_id=? AND from_me=1 AND ts BETWEEN ? AND ?",
                                            (chat_id,row["created"]-5,row["created"]+180)):
                if mid and operation_key(chat_id,body or "")==row["fingerprint"]:
                    c.execute("UPDATE attempts SET state='observed',receipt=? WHERE operation=? AND state IN ('attempting','uncertain')",(mid,row["operation"]))
                    return {"found":True,"outgoing_history_match":True,"message_id":mid,"delivery":"outgoing copy found, recipient delivery unknown"}
        return dict(outcome(row),found=True,outgoing_history_match=False)


def outcome(row):
    state=row["state"]
    return {"sent":state=="accepted" and bool(row["receipt"]), "delivery":state,
            "message_id":row["receipt"], "duplicate_suppressed":True}


def reserve(operation, fingerprint, tick, recipient):
    now=int(time.time())
    with ledger() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT * FROM attempts WHERE operation=?",(operation,)).fetchone()
        if row:
            if row["fingerprint"]!=fingerprint:
                return {"sent":False,"duplicate_suppressed":True,"error":"A different version was already attempted for this action."}
            return outcome(row)
        hold=c.execute("""SELECT 1 FROM attempts JOIN destinations USING(operation)
            WHERE recipient=? AND state IN ('attempting','uncertain')""",(recipient,)).fetchone()
        if hold:
            return {"sent":False,"duplicate_suppressed":True,"error":"A prior send to this chat is unresolved. Check the original receipt before continuing."}
        if not tick:
            blocked=c.execute("SELECT 1 FROM sends WHERE fingerprint=? AND created>=?",(fingerprint,now-DEDUP_SECONDS)).fetchone()
            recent=c.execute("SELECT 1 FROM attempts WHERE fingerprint=? AND created>=?",(fingerprint,now-DEDUP_SECONDS)).fetchone()
            if blocked or recent:
                return {"sent":False,"duplicate_suppressed":True,"error":"This text was already attempted for this chat within 24 hours."}
        c.execute("INSERT INTO destinations VALUES (?,?)",(operation,recipient))
        c.execute("INSERT INTO attempts VALUES (?,?,?,'attempting',NULL,?)",(operation,fingerprint,now,int(tick)))


def finish(operation,state,receipt=None):
    with ledger() as c:
        c.execute("UPDATE attempts SET state=?,receipt=? WHERE operation=?",(state,receipt,operation))
    return {"sent":state=="accepted","delivery":state,"message_id":receipt}


def operation_key(chat_id,action):
    return hashlib.sha256((chat_id+"\0"+action).encode()).hexdigest()


def call_send(args, *, authorized_tick=False, before_dispatch=None):
    chat_id = str(args.get("chat_id", "")).strip()
    message = args.get("message")
    action = args.get("operation_id")
    if not isinstance(message,str) or not isinstance(action,str) or not 1<=len(action.strip())<=220:
        return {"sent":False,"error":"Supply the stable operation ID and plain text."}
    operation = operation_key(chat_id,action.strip())
    if not chat_id or not message.strip():
        return {"sent": False, "error": "chat_id and message are required."}
    if len(message) > MAX_MESSAGE:
        return {"sent": False, "error": f"Messages must be {MAX_MESSAGE} characters or shorter."}
    if not known_chat(chat_id):
        return {"sent": False, "error": "That chat is not in synced WhatsApp history. Find its exact chat_id with the read-only history tool first; nothing was sent."}
    token_path = SESSION / ".bridge-token"
    try:
        token = token_path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if len(token) < 32:
        return {"sent": False, "error": "The Baileys bridge credential is unavailable; nothing was sent."}
    try:
        verify_bridge(token)
    except (OSError, ValueError, urllib.error.URLError, TimeoutError, RuntimeError):
        return {"sent": False, "error": "The WhatsApp bridge could not be verified"}

    fingerprint = operation_key(chat_id,message)
    prior=reserve(operation,fingerprint,authorized_tick,operation_key(chat_id,"recipient"))
    if prior is not None:
        return prior
    if before_dispatch and not before_dispatch():
        return finish(operation,"cancelled")
    try:
        response=request_json("/send",{"chatId":chat_id,"message":message},token=token,timeout=35)
        if isinstance(response,dict) and response.get("success") is True and response.get("messageId"):
            return finish(operation,"accepted",str(response["messageId"]))
    except (OSError,ValueError,TimeoutError):
        pass
    return dict(finish(operation,"uncertain"),error="No receipt. Hold this action and check the destination.")


TOOLS = [{
    "name": "whatsapp_send_message",
    "description": "Send one plain-text WhatsApp message through the authenticated Baileys account. Call only when the owner directly asks you to send a message and specifies the recipient and content. Use an exact chat_id from the read-only WhatsApp history tools. Never send a reply merely because a new WhatsApp message appeared. No automatic retries; identical sends to the same chat are suppressed for 24 hours.",
    "inputSchema": {"type": "object", "properties": {
        "operation_id": {"type":"string","description":"Stable inbound Telegram message ID and action number. Reuse across retries and rewording."},
        "chat_id": {"type": "string", "description": "Exact chat_id returned by whatsapp_recent_chats or another WhatsApp history tool."},
        "message": {"type": "string", "maxLength": MAX_MESSAGE, "description": "Exact plain-text message to send."}
    }, "required": ["chat_id", "message", "operation_id"], "additionalProperties": False}
}]


def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


for line in (sys.stdin if __name__=="__main__" else ()):
    try:
        req = json.loads(line)
        method, ident = req.get("method"), req.get("id")
        if method == "notifications/initialized" or ident is None:
            continue
        if method == "initialize":
            value = {"protocolVersion": req.get("params", {}).get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}}, "serverInfo": {"name": "whatsapp-send", "version": "1.0.0"}}
        elif method == "ping":
            value = {}
        elif method == "tools/list":
            value = {"tools": TOOLS}
        elif method == "tools/call":
            params = req.get("params", {})
            if params.get("name") != "whatsapp_send_message":
                value = result_text({"error": "Unknown tool."})
            else:
                value = result_text(call_send(params.get("arguments") or {}))
        else:
            send({"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": "Method not found"}})
            continue
        send({"jsonrpc": "2.0", "id": ident, "result": value})
    except Exception:
        send({"jsonrpc": "2.0", "id": req.get("id") if "req" in locals() else None, "error": {"code": -32000, "message": "The WhatsApp bridge could not be verified"}})
