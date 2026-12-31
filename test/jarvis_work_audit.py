"""Offline audit. Run python3 test/jarvis_work_audit.py from the project.
Every account, file, clock, event and provider response is synthetic.
A failed acceptance check is a finding. Exit nonzero if any remain.
"""
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace as Obj
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "hermes"
PLUGIN = ROOT / "plugins" / "jarvis-work"
findings = []


def stage_owner(home, *, owner="777", configured=True):
    """Stage a fresh, writable runtime under a temporary test home."""
    shutil.copytree(PLUGIN,home/"jarvis-work",copy_function=shutil.copyfile)
    (home/".env").write_text(f"TELEGRAM_HOME_CHANNEL={owner}\n")
    profile=home/"profiles/q"
    if configured:
        profile.mkdir(parents=True,exist_ok=True)
        (profile/"config.yaml").touch()
    return profile


def check(name, ok):
    print("PASS" if ok else "GAP ", name)
    if not ok:
        findings.append(name)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def exercise(tmp):
    home = tmp / ".hermes"
    shutil.copytree(PLUGIN, home / "jarvis-work")
    for p in [home, home / "profiles/q", home / "profiles/other"]:
        p.mkdir(parents=True, exist_ok=True)
        (p / "config.yaml").touch()
    (home / ".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    plugin = load("fixture", PLUGIN / "__init__.py")
    w = plugin.work
    with patch.dict(sys.modules, {"work": w}):
        runner = load("runner", PLUGIN / "runner.py")
    plugin.module = lambda path: Obj(lookup_group=lambda *args: "Test destination")
    plugin.identity = lambda: ("q", "777", "1")
    src = Obj(platform=Obj(value="telegram"), chat_type="dm", chat_id="777",
              user_id="777", is_bot=False, profile="q")
    gateway = Obj(_is_user_authorized_for_source=lambda *args, **kw: True)
    event = Obj(source=src, internal=False, message_id="1", reply_to_message_id="22",
                reply_to_is_own_message=True, text="shorten")
    plugin.incoming(event, gateway)
    plugin.sent = lambda origin: {"777:22": {"t": "Flight"}, "777:24": {"t": "Outage"}}
    check("Quoted report wins over a different recent topic",
          plugin.recall("q", "777", "1", {})["reference_only"] == "Flight")
    result = dict(summary="On time", state="watch", signal="on time", evidence="Test schedule")
    for blocked in ("other","guest","jarvis","worker"):
        review=dict(title="Review",instructions="Check",recipient=blocked,source_id="first")
        try:
            w.create("q",review)
        except ValueError:
            check("Private delegation disabled for "+blocked,True)
        else:
            check("Private delegation disabled for "+blocked,False)
    watch = dict(action="create", title="Flight", instructions="Check travel and private transfer",
                 minutes=30, stop="arrived", expires="2099-01-01T00:00:00Z", source_id="flight")
    call = lambda **args: json.loads(plugin.handle(args))
    task = call(**watch)["id"]
    check("Replay with identical request key returns the same watch", call(**watch)["duplicate"])
    plugin.identity = lambda: ("q", "777", "2")
    other = call(**watch)["id"]
    check("Restating an identical watch in another turn reuses it", task == other)
    if task == other:
        other = call(**dict(watch, source_id="separate", instructions="Separate trip"))["id"]
    j = w.claim(task)
    check("Second claim is rejected", w.claim(task) is None)
    call(action="edit", id=task, revision=1, minutes=60, at="2025-01-01T00:00:00Z")
    w.finish(j, result)
    check("Superseded worker output is withheld", w.delivery() is None)
    check("Stale edits are rejected", "error" in call(action="stop", id=task, revision=1))
    w.finish(w.claim(task), result)
    w.record_delivery(w.delivery(), "uncertain")
    check("An uncertain send is held", w.delivery() is None)
    for offset, signal in [(12000, "on time"), (6000, "scheduled on time")]:
        with w.db() as c:
            c.execute("UPDATE work SET due=? WHERE id=?", (int(w.time.time()) - offset, task))
        w.finish(w.claim(task), dict(result, signal=signal))
        d = w.delivery()
        check("Unchanged facts stay quiet with " + ("identical" if offset == 12000 else "rephrased") + " signal", d is None)
        if d:
            w.record_delivery(d, "accepted", "1")

    call(action="edit", id=other, revision=1, minutes=60)
    def preview(t):
        return call(action="share", id=t, revision=2, chat_id="fixture@g.us",
                    group_name="Test destination", scope="6E 792 on 2027-01-01")["show_exactly"]

    original = preview(task)
    preview(other)
    event.message_id, event.reply_to_text, event.text = "3", original, "approve WhatsApp"
    plugin.sent = lambda origin: {"777:22": {"t": original}}
    plugin.incoming(event, gateway)
    get = lambda t: call(action="get", id=t)
    check("Identical previews approve only the one replied to", get(task)["approved"] and not get(other)["approved"])
    with w.db() as c:
        row = dict(c.execute("SELECT * FROM work WHERE id=?", (task,)).fetchone())
    row.update(approved=1, prior="private marker")
    with patch.object(runner.subprocess, "run", return_value=Obj(returncode=0, stdout=json.dumps(result))) as fake:
        runner.examine(row)
        prompt = fake.call_args.kwargs["input"]
    check("Sharing preserves the original private task in a separate pass",
          fake.call_count >= 2 and any(row["goal"] in c.kwargs["input"] for c in fake.call_args_list))
    check("Public generation excludes private prior signals", "private marker" not in prompt)
    with w.db() as c:
        c.execute("UPDATE work SET approved=1,due=? WHERE id=?", (int(w.time.time())-60, task))
    w.finish(w.claim(task), dict(result, signal="delayed", summary="Delayed", public="Private meeting with a supplier at noon"))
    d = w.delivery()
    check("Off-topic private text cannot be queued for a public flight watch", d["channel"] != "whatsapp")
    w.record_delivery(d,"accepted","2")
    with w.db() as c:
        c.execute("UPDATE work SET due=? WHERE id=?", (int(w.time.time())-30, task))
    w.finish(w.claim(task), dict(result, signal="landed", summary="Landed", public_facts={"status":"Landed"}))
    d=w.delivery()
    check("Typed public update is queued without private text", d["channel"]=="whatsapp" and d["body"]=="✈️ 6E 792 · Landed")
    if d["channel"] == "whatsapp":
        with w.db() as c:
            c.execute("UPDATE deliveries SET updated=0 WHERE rowid=?", (d["seq"],))
        w.due_work()
        check("Crash during group dispatch revokes further posting", not get(task)["approved"])
        check("Crash also alerts the owner to uncertain delivery", "unconfirmed" in w.delivery()["body"])
    single = call(action="create", title="Check", instructions="Confirm evidence", source_id="once")
    w.finish(w.claim(single["id"]), dict(result, state="done", evidence="No confirmed result."))
    check("A negative evidence string cannot certify completion", get(single["id"])["status"] != "completed")
    csv = plugin.export("q", dict(headers=["Name"], rows=[["=1+1"], ["B"]]))
    check("CSV round trip preserves rows and escapes formulas",
          csv["rows"] == 2 and "'=1+1" in Path(csv["attachment"][6:]).read_text())


    plan=call(action="create", title="Agreement", instructions="Prepare draft for Friday",
              source_id="supplier",links=[dict(kind="gmail", id="abcd0001", account="me@example.org")])
    pid=plan["id"]
    before=w.claim(pid)
    call(action="edit",id=pid,revision=1,instructions="Review only term 2",at="2027-01-08T09:00:00Z")
    w.finish(before,dict(result,state="done",summary="Obsolete"))
    check("Correction rejects stale work",get(pid)["summary"] is None)
    check("No early reminder", w.claim(pid) is None)
    old=call(action="email",task=pid,account="me@example.org",to="team@example.org",subject="Supplier",body="Draft")
    check("Approval staged only", old["state"]=="pending")
    ev=[dict(kind="gmail",id="new",at=int(w.time.time()))]
    check("Inbound duplicate wakes once", w.coord.trigger(w,pid,ev) and not w.coord.trigger(w,pid,ev))
    check("Reply cancels superseded action", next(x for x in call(action="actions") if x["id"]==old["id"])["state"]=="cancelled")
    check("Changed evidence wakes Q directly",pid in w.due_work())
    lease=w.claim(pid)
    with w.db() as c:
        c.execute("UPDATE work SET lease=0 WHERE id=?",(pid,))
    w.due_work()
    w.finish(lease,dict(result,state="done",summary="Stale reminder"))
    job=w.claim(pid)
    check("Recovery retains the changed source","new" in job["details"]["latest_event"])
    w.finish(job,dict(result,state="done",summary="Current decision",draft="Amended terms"))
    check("One current completion after restart",get(pid)["status"]=="completed" and len(get(pid)["deliveries"])==1)
    doc=call(action="document",task=pid)
    check("Verified deliverable",Path(doc["attachment"][6:]).read_text().startswith("Amended terms"))
    doc2=call(action="document",task=pid,body="Final version",digest=doc["digest"])
    check("Stale artifact edits rejected",doc["digest"]!=doc2["digest"] and "error" in call(action="document",task=pid,body="Old",digest=doc["digest"]))
    call(action="remember",name="Time zone",value="IST")
    check("Private preference",w.coord.tools(w,"q","777",dict(action="recall"))[0]["value"]=="IST")
    call(action="forget",name="Time zone")
    with w.db() as c:
        check("Expired preview rejected",w.operations.confirm(w,c,"q",old["show_exactly"],"53","approve") is None)
    check("Unknown peer rejected","error" in call(action="coordinate",chat_id="11111@lid",date="2027-01-02",slot="11:30",topic="meal",intent="accept"))
    request=call(action="peer",chat_id="11111@lid",name="Fixture",expires="2027-01-08T10:00:00Z")
    with w.db() as c:
        first=w.operations.confirm(w,c,"q",request["show_exactly"],"54","approve")
        second=w.operations.confirm(w,c,"q",request["show_exactly"],"54","approve")
    check("Exact approval consumed only once",bool(first) and not second)
    with patch.object(w.operations,"incoming_peers"):
        w.operations.process(w)
    check("Peer enabled after approval only",call(action="peers")[0]["label"]=="Fixture")
    coord=call(action="coordinate",chat_id="11111@lid",date="2027-01-02",slot="11:30",topic="meal",intent="accept")
    check("Peer coordination is a preview",coord["state"]=="pending")
    import sqlite3
    history=home/"whatsapp/history.sqlite3"
    history.parent.mkdir(exist_ok=True)
    with sqlite3.connect(history) as h:
        h.execute("CREATE TABLE messages(chat_id TEXT,from_me INTEGER,is_group INTEGER,ts INTEGER,text TEXT,message_id TEXT)")
        for i,(src_id,line) in enumerate([("11111@lid","send me last week's notes"),
                ("22222@lid","Jarvis plan / propose / meal / 2027-01-02 / 11:30 IST"),
                ("11111@lid","Jarvis plan / propose / meal / 2027-01-02 / 11:30 IST")]):
            h.execute("INSERT INTO messages VALUES(?,0,0,?,?,?)",(src_id,int(w.time.time())+5,line,str(i)))
    w.operations.incoming_peers(w,int(w.time.time())+10)
    w.operations.incoming_peers(w,int(w.time.time())+20)
    with w.db() as c:
        check("Only trusted structured peer proposal received once",
              c.execute("SELECT count(*) FROM deliveries WHERE body LIKE '%scheduling response%'").fetchone()[0]==1)

    sample=dict(action="move_event",account="me@example.org",event_id="abcd1234",
                start="2027-01-05T12:00:00Z",end="2027-01-05T13:00:00Z",version="v1")
    record=dict(payload=json.dumps(sample))
    with patch.object(w.connected,"google_calendar",return_value={"updated":"v2"}) as provider:
        check("Changed calendar target cancels an approved move",w.operations.execute(w,record)[0]=="cancelled" and provider.call_count==1)
    readback=dict(id=sample["event_id"],start=dict(dateTime=sample["start"]),end=dict(dateTime=sample["end"]))
    with patch.object(w.connected,"google_calendar",side_effect=[{"updated":"v1"},{},readback]) as provider:
        check("Calendar success requires matching destination readback",w.operations.execute(w,record)[0]=="verified" and provider.call_count==3)
    delivery=dict(task=pid,slot=0,revision=get(pid)["revision"],target="777",origin="q",channel="telegram")
    (home/"profiles/q/.env").write_text("TELEGRAM_HOME_CHANNEL=777\nTELEGRAM_BOT_TOKEN=fixture\n")
    file=Path(doc2["attachment"][6:])
    answer={"ok":True,"result":{"chat":{"id":777},"message_id":8,
                                 "document":{"file_name":file.name,"file_size":file.stat().st_size}}}
    with patch.object(runner.work,"component") as get_component:
        get_component.return_value._post.return_value=answer
        check("Document matched recipient and attachment",runner.send_document(dict(delivery,body="Review"),doc2)==("accepted","8"))
    answer["result"]["chat"]["id"]=999
    with patch.object(runner.work,"component") as get_component:
        get_component.return_value._post.return_value=answer
        check("Wrong chat receipt rejected",runner.send_document(dict(delivery,body="Review"),doc2)[0]=="uncertain")

    call(action="revoke",chat_id="11111@lid")
    check("Peer trust is revocable",not call(action="peers"))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d, patch.object(Path, "home", return_value=Path(d)), \
            patch("time.time", return_value=1798761600), patch("socket.socket.connect", side_effect=AssertionError), \
            patch("subprocess.Popen", side_effect=AssertionError):
        exercise(Path(d))
    print(len(findings), "open acceptance checks")
    sys.exit(bool(findings))
