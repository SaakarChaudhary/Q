"""Offline Q widget checks with a real temporary ledger and fake HTTPS transport."""
import io
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from jarvis_work_audit import PLUGIN, load


def check(root, https):
    home = root / ".hermes"
    q = home / "profiles/q"
    (q / "state").mkdir(parents=True)
    (q / "config.yaml").touch()
    (home / ".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    token = "12345678:" + "X" * 32
    env = q / ".env"
    env.write_text(f'TELEGRAM_BOT_TOKEN="{token}"\n')
    w = load("fixture", PLUGIN / "work.py")
    tool = w.component("widgets")
    assert tool.SCHEMA["name"] == "q_widget"
    conn = https.return_value
    calls = []

    def reply():
        verb, path, data, headers = conn.request.call_args.args
        assert verb == "POST" and path.startswith("/bot" + token + "/")
        assert headers["Content-Type"] == "application/json"
        method = path.split("/")[-1]
        body = json.loads(data)
        calls.append((method, body))
        assert body["chat_id"] == "777"
        msg = {"message_id": body.get("message_id", 100 + len(calls)),
               "chat": {"id": 777, "type": "private"},
               "from": {"id": 12345678, "is_bot": True}}
        if method == "sendPoll":
            msg["poll"] = dict(id="p123", question=body["question"], type="regular",
                               allows_multiple_answers=body["allows_multiple_answers"],
                               options=[dict(x, voter_count=0) for x in body["options"]])
        else:
            msg.update(text=body["text"], reply_markup=body["reply_markup"])
        return dict(ok=True, result=msg)

    def response():
        data = reply()
        alter(data)
        result = io.BytesIO(json.dumps(data).encode())
        result.status = 200
        return result

    def call(args, anchor="11", origin="q", chat="777"):
        raw = tool.handle(w, lambda: (origin, chat, anchor), args)
        assert token not in raw
        return json.loads(raw)

    alter = lambda data: None
    conn.getresponse.side_effect = response
    poll = dict(action="poll", question="Which?", options=["A", "B"])
    card = dict(action="card", text="Review", buttons=[
        dict(text="Visit", url="https://example.com/review"),
        dict(text="Copy", copy_text="sample")])
    for identity in [dict(origin="jarvis"), dict(chat="888"), dict(anchor="")]:
        assert "error" in call(card, **identity)
    bad = [dict(card, chat_id=888), dict(card, text=token), dict(card, buttons=[]),
           dict(card, action="edit", ref="101"), dict(card, message_id=101),
           dict(poll, options=["A"]), dict(poll, options=["A", " A "]),
           dict(poll, multiple=1), dict(poll, question="?" * 301),
           dict(poll, options=["A", "B" * 101]), dict(poll, options=list("abcdefghijklm"))]
    for fields in [dict(callback_data="go"), dict(copy_text="x" * 257),
                   dict(copy_text="x", url="https://example.com")]:
        bad.append(dict(card, buttons=[dict(text="X", **fields)]))
    for url in ["javascript:alert(1)", "http://example.com", "tg://user", "https://localhost",
                "https://127.0.0.1", "https://[::1]", "https://foo.local", "https://a.com@b.com",
                "https://a.com\\@b.com", "https://a.com/%0d", "https://a.com:foo"]:
        bad.append(dict(card, buttons=[dict(text="X", url=url)]))
    for args in bad:
        assert "error" in call(args)
    https.assert_not_called()

    assert call(poll)["status"] == "accepted"
    assert calls[0] == ("sendPoll", dict(chat_id="777", question="Which?", type="regular",
                                         options=[{"text": "A"}, {"text": "B"}],
                                         allows_multiple_answers=False))
    w.close_db()
    assert call(dict(poll, multiple=False))["duplicate"]
    assert call(dict(poll, multiple=True))["status"] == "accepted"
    assert calls[-1][1]["allows_multiple_answers"] is True
    assert len(calls) == 2

    def during_send(data):
        # The first reservation must already be committed before the provider call.
        assert call(card)["status"] == "uncertain"

    alter = during_send
    first = call(card)
    alter = lambda data: None
    assert first["status"] == "accepted" and first["ref"]
    assert call(card)["ref"] == first["ref"] and len(calls) == 3
    assert calls[-1][0] == "sendMessage"
    assert calls[-1][1]["reply_markup"] == {"inline_keyboard": [
        [{"text": "Visit", "url": "https://example.com/review"}],
        [{"text": "Copy", "copy_text": {"text": "sample"}}]]}
    assert call(card, "12")["ref"] != first["ref"]
    edit = dict(card, action="edit", text="Revised", ref=first["ref"])
    w.close_db()
    assert call(edit)["message_id"] == first["message_id"]
    assert calls[-1][0] == "editMessageText" and calls[-1][1]["message_id"] == first["message_id"]
    assert call(edit)["duplicate"] and len(calls) == 5
    env.write_text("TELEGRAM_BOT_TOKEN=98765432:fake\n")
    assert "error" in call(edit, "13") and len(calls) == 5
    env.write_text("TELEGRAM_BOT_TOKEN=" + token + "\n")

    for i, (args, change) in enumerate([
        (card, lambda d: d.update(ok=False)),
        (card, lambda d: d["result"]["chat"].update(id=888)),
        (card, lambda d: d["result"]["from"].update(id=888)),
        (card, lambda d: d["result"].update(message_id=0)),
        (card, lambda d: d["result"].update(reply_markup={})),
        (poll, lambda d: d["result"]["poll"].update(options=[])),
        (edit, lambda d: d["result"].update(message_id=999)),
        (edit, lambda d: d.update(result=True)),
    ], 20):
        alter = change
        result = call(args, str(i))
        assert result["status"] == "uncertain" and not result.get("ref")
        assert call(args, str(i))["duplicate"]
    conn.getresponse.side_effect = TimeoutError(token)
    assert call(card, "50")["status"] == "uncertain"
    w.close_db()
    assert call(card, "50")["duplicate"]
    assert conn.request.call_count == 14
    with w.db() as c:
        rows = c.execute("SELECT * FROM q_widgets").fetchall()
        assert len(rows) == 14 and token not in str(rows) and "sample" not in str(rows)
    w.close_db()


with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)), \
        patch("http.client.HTTPSConnection") as mock_https:
    check(Path(tmp), mock_https)
print("Q widget owner, validation, native payloads, references, receipts and deduplication passed")

# Simulate a broken family without touching a socket. Only a pre-send
# connection failure may select another address.
import socket
from runpy import run_path
from unittest.mock import Mock
network=run_path(str(PLUGIN/'widgets.py'))
v4=(socket.AF_INET,1,6,'',('192.0.2.1',443))
v6=(socket.AF_INET6,1,6,'',('2001:db8::1',443,0,0))
with patch('socket.getaddrinfo',return_value=[v6,v4]),patch('socket.create_connection') as dial:
    sock=Mock()
    dial.side_effect=[TimeoutError(),sock]
    assert network['_connect'](('api.telegram.org',443),35) is sock
    assert [x.args[0][0] for x in dial.call_args_list]==['192.0.2.1','2001:db8::1']
    sock.settimeout.assert_called_once_with(35)
with patch('http.client.HTTPSConnection') as connection:
    connection.return_value.getresponse.side_effect=TimeoutError()
    try:network['_post']('fixture','sendDocument',b'fixture')
    except TimeoutError:pass
    else:raise AssertionError('Missing failure')
    assert connection.return_value.request.call_count==1
print('PASS Telegram uses bounded connection fallback and no ambiguous write retries')
