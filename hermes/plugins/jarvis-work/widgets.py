"""Native Telegram widgets for Q's owner DM. One attempt per anchored request."""
import hashlib
import http.client
import socket
import json
import re
from urllib.parse import urlsplit
import uuid


SCHEMA = {
    "name": "q_widget",
    "description": ("Send a native Telegram poll or interactive card in the Q owner DM. "
                    "Use poll with question, options and optional multiple. Use card with text "
                    "and buttons, each with text and exactly one public HTTPS url or copy_text. "
                    "Use edit with a returned card ref and full replacement text and buttons. "
                    "Never include secrets or retry uncertain sends."),
    "parameters": {"type": "object", "required": ["action"], "additionalProperties": False,
        "properties": {
            "action": {"type": "string", "enum": ["poll", "card", "edit"]},
            "question": {"type": "string", "maxLength": 300},
            "options": {"type": "array", "minItems": 2, "maxItems": 12,
                        "items": {"type": "string", "maxLength": 100}},
            "multiple": {"type": "boolean"},
            "text": {"type": "string", "maxLength": 4096},
            "buttons": {"type": "array", "minItems": 1, "maxItems": 8,
                        "items": {"type": "object", "required": ["text"],
                                  "additionalProperties": False, "properties": {
                            "text": {"type": "string", "maxLength": 64},
                            "url": {"type": "string", "maxLength": 2048},
                            "copy_text": {"type": "string", "maxLength": 256}}}},
            "ref": {"type": "string", "description": "Reference returned by card."},
        }},
}


class Invalid(ValueError):
    """Only fixed, safe messages may be returned to the caller."""


def _url(value):
    # Restrict authorities to ordinary DNS names. Never resolve or fetch a link.
    if (not value.isascii() or not value.isprintable() or re.search(r'[\\\s<>"\x7f]', value)
            or re.search(r'%(?![0-9a-fA-F]{2})|%(?:0[0-9a-f]|1[0-9a-f]|7f|5c)', value, re.I)):
        raise Invalid("Use a public HTTPS URL.")
    parts = urlsplit(value)
    host = parts.hostname or ""
    if (parts.scheme != "https" or parts.netloc.lower() not in (host, host + ":443")
            or len(host) > 253 or not re.fullmatch(
                r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
            or host.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".onion",
                              ".test", ".invalid", ".example", ".arpa"))):
        raise Invalid("Use a public HTTPS URL.")
    return value


def _payload(w, a):
    action = a["action"]
    if action == "poll":
        opts = a["options"]
        multiple = a.get("multiple", False)
        if (a.keys() - {"action", "question", "options", "multiple"}
                or type(multiple) is not bool or not isinstance(opts, list) or not 2 <= len(opts) <= 12):
            raise Invalid("Use 2–12 poll options and a boolean multiple flag.")
        options = [w.clean(option, 100) for option in opts]
        if len(set(options)) != len(options):
            raise Invalid("Use distinct poll options.")
        return "sendPoll", dict(question=w.clean(a["question"], 300), type="regular",
                                options=[dict(text=x) for x in options], allows_multiple_answers=multiple)

    fields = {"action", "text", "buttons"}
    if action == "edit":
        fields.add("ref")
    if action not in ("card", "edit") or a.keys() != fields:
        raise Invalid("Use card or edit with text and buttons. Only edit takes a ref.")
    if not isinstance(a["buttons"], list) or not 1 <= len(a["buttons"]) <= 8:
        raise Invalid("Use 1–8 buttons.")
    rows = []
    for b in a["buttons"]:
        button = dict(text=w.clean(b["text"], 64))
        if b.keys() == {"text", "url"}:
            button["url"] = _url(w.clean(b["url"], 2048))
        elif b.keys() == {"text", "copy_text"}:
            w.clean(b["copy_text"], 256)
            button["copy_text"] = dict(text=b["copy_text"])
        else:
            raise Invalid("Use exactly one URL or copy action per button.")
        rows.append([button])
    return ("editMessageText" if action == "edit" else "sendMessage",
            dict(text=w.clean(a["text"], 4096), link_preview_options=dict(is_disabled=True),
                 reply_markup=dict(inline_keyboard=rows)))


def _connect(address, timeout, source_address=None):
    # Some hosts advertise IPv6 without a working route. Bound connection
    # attempts before TLS. Never retry a request once any data may have left.
    host,port=address
    addresses=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    last=OSError("Telegram address unavailable")
    for family,_,_,_,addr in sorted(addresses,key=lambda a:a[0]!=socket.AF_INET):
        try:
            sock=socket.create_connection((addr[0],port),min(timeout,4),source_address)
        except OSError as exc:
            last=exc
            continue
        sock.settimeout(timeout)
        return sock
    raise last


def _post(token, method, data, content_type="application/json", timeout=20):
    # Direct HTTPS avoids redirects and transport retries on the token-bearing path.
    conn = http.client.HTTPSConnection("api.telegram.org", timeout=timeout)
    conn._create_connection = _connect
    try:
        conn.set_debuglevel(0)
        conn.request("POST", "/bot" + token + "/" + method, data, {"Content-Type": content_type})
        response = conn.getresponse()
        if response.status == 200:
            return json.load(response)
    finally:
        conn.close()


def _receipt(response, body, bot):
    msg = response["result"]
    mid = msg["message_id"]
    if (response["ok"] is not True or type(mid) is not int or mid <= 0
            or mid != body.get("message_id", mid) or msg["chat"]["type"] != "private"
            or str(msg["chat"]["id"]) != body["chat_id"] or msg["from"]["is_bot"] is not True
            or str(msg["from"]["id"]) != bot):
        return None
    if "question" in body:
        poll = msg["poll"]
        if (not isinstance(poll["id"], str) or not poll["id"]
                or poll["question"] != body["question"] or poll["type"] != "regular"
                or poll["allows_multiple_answers"] is not body["allows_multiple_answers"]
                or [dict(text=o["text"]) for o in poll["options"]] != body["options"]):
            return None
    elif msg["text"] != body["text"] or msg["reply_markup"] != body["reply_markup"]:
        return None
    return mid


def _dispatch(w, identity, a, *, native=None):
    origin, chat, anchor = identity()
    if origin != "q" or chat != w.owner() or not anchor:
        raise Invalid("Use Q in the owner DM.")
    method, body = _payload(w, a) if native is None else ("sendMessage",native)
    body["chat_id"] = chat
    token = re.search(r"""(?m)^TELEGRAM_BOT_TOKEN=["']?([0-9]+:[\w-]+)["']?[ \t]*$""",
                      (w.home("q") / ".env").read_text())
    if not token:
        raise Invalid("Q Telegram token unavailable.")
    bot = token[1].split(":")[0]
    action = a["action"]
    ref = a.get("ref")
    with w.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS q_widgets(
            digest TEXT PRIMARY KEY, chat TEXT, bot TEXT, action TEXT, ref TEXT, message_id INTEGER)""")
        if action == "edit":
            row = c.execute("""SELECT message_id FROM q_widgets WHERE ref=? AND chat=? AND bot=?
                               AND action='card' AND message_id IS NOT NULL""", (ref, chat, bot)).fetchone()
            if not row:
                raise Invalid("Use a confirmed card reference from this Q DM.")
            body["message_id"] = row[0]
        data = json.dumps(body, sort_keys=True).encode()
        if token[1].encode() in data:
            raise Invalid("Sensitive widget content.")
        key = hashlib.sha256(json.dumps([bot, str(anchor), method, ref]).encode() + data).hexdigest()
        row = c.execute("SELECT ref,message_id FROM q_widgets WHERE digest=?", (key,)).fetchone()
        if row:
            if row[1] is None:
                return dict(status="uncertain", duplicate=True, error="Already attempted. Do not resend.")
            return dict(status="accepted", duplicate=True, ref=row[0], message_id=row[1])
        if action == "card":
            ref = uuid.uuid4().hex
        c.execute("INSERT INTO q_widgets VALUES(?,?,?,?,?,NULL)", (key, chat, bot, action, ref))

    # A crash, bad receipt or failed final commit leaves the reservation in place.
    try:
        mid = _receipt(_post(token[1], method, data), body, bot)
        if mid:
            with w.db() as c:
                c.execute("UPDATE q_widgets SET message_id=? WHERE digest=?", (mid, key))
            return dict(status="accepted", message_id=mid, ref=ref)
    except Exception:
        # Transport exceptions may contain the bot token or private response data.
        pass
    return dict(status="uncertain", error="No verified Telegram receipt. Do not resend.")


def handle(w, identity, a):
    try:
        return json.dumps(_dispatch(w, identity, a))
    except Invalid as exc:
        return json.dumps(dict(error=str(exc)))
    except Exception:
        return json.dumps(dict(error="Widget unavailable or invalid input."))
