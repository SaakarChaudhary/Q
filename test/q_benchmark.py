"""Offline Q timing. Pass a plugin folder to compare a preserved release.
Uses a temporary owner and no network, Telegram, browser or model operations.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter_ns, process_time_ns
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch


def measure(fn, rounds, repetitions):
    for _ in range(3):
        fn()
    wall, cpu = [], []
    for _ in range(rounds):
        a = perf_counter_ns()
        b = process_time_ns()
        for _ in range(repetitions):
            fn()
        cpu.append((process_time_ns() - b) / repetitions / 1000)
        wall.append((perf_counter_ns() - a) / repetitions / 1000)
    return {k: round(v, 1) for k, v in (
        ("wall_us", median(wall)), ("cpu_us", median(cpu)), ("slowest_batch_us", max(wall)))}


def exercise(folder, rounds, reps, history):
    spec = importlib.util.spec_from_file_location("bench_plugin", folder / "__init__.py")
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    w = plugin.work
    now = int(time.time())
    with w.db() as c:
        for i in range(15):
            task = f"job{i}"
            c.execute("""INSERT INTO work(id,origin,worker,source,kind,goal,title,status,chat,revision,changed,due,expires)
                VALUES (?,'q','q',?,'watch',?,?,'waiting','777',1,?,?,?)""",
                (task, task, "Review quotes", f"Supplier {i}", now-i, now+600, now+86400))
            c.execute("""INSERT INTO deliveries(task,slot,channel,target,revision,body,status,receipt,updated)
                VALUES (?,?,'telegram','777',1,'Review','accepted',?,?)""",(task,i,str(i+1),now))
        c.executemany("INSERT INTO conversation_turns(chat,anchor,task,revision,stamp) VALUES ('777',?,'job0',1,?)",
                      ((i+100, now-i) for i in range(history)))
        c.executemany("INSERT INTO conversation_outputs VALUES ('777',?,?)",
                      ((str(i+20000),i+100) for i in range(history)))
        c.executemany("INSERT INTO conversation_words VALUES ('777',?,?)",
                      ((f"tag{j}",i+100) for i in range(history) for j in range(4)))
    src = SimpleNamespace(platform=SimpleNamespace(value="telegram"),chat_type="dm",profile="q",
                          chat_id="777",user_id="777",is_bot=False)
    gateway = SimpleNamespace(_is_user_authorized_for_source=lambda *a,**kw: True)
    event = SimpleNamespace(source=src,internal=False,reply_to_message_id="1",reply_to_is_own_message=True,
                            reply_to_text="Review",text="What did we find?",message_id="50000")
    plugin.identity=lambda: ("q","777",event.message_id)

    def followup():
        event.message_id = str(int(event.message_id)+1)
        plugin.incoming(event,gateway)
        result=plugin.before_turn(platform="telegram",session_id="fixture",turn_id=event.message_id,user_message=event.text)
        assert '"focus": "job0"' in result["context"]

    def status():
        assert w.manage("q","777","1",dict(action="goal_status",id="job0"))["id"]=="job0"

    def overview():
        assert len(w.manage("q","777","1",dict(action="overview")))==15

    def worker():
        assert not w.delivery() and not w.due_work()

    def events():
        w.continuity.reminders(w)
        w.continuity.recover_mail(w)
        w.batches.reconnect(w)
        w.resume.resume_connected(w)
        w.goals.sync_mobile(w)
        w.coord.poll(w)
        w.campaign.tick(w)
        w.operations.process(w)
        w.operations.reconcile(w)
        w.coord.publish(w)
        w.resume.reconcile(w)
        assert not w.delivery()

    results={label:measure(fn,rounds,n) for label,fn,n in (
        ("status",status,reps),("overview",overview,reps),("worker",worker,reps),
        ("events",events,max(2,reps//6)),("followup",followup,reps))}
    if hasattr(w,"close_db"):w.close_db()
    return results


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin",type=Path,nargs="?",default=Path(__file__).resolve().parents[1]/"hermes/plugins/jarvis-work")
    parser.add_argument("--rounds",type=int,default=7)
    parser.add_argument("--reps",type=int,default=30)
    parser.add_argument("--history",type=int,default=1000)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as d,patch.object(Path,"home",return_value=Path(d)), \
            patch.dict(os.environ,{"Q_STANDALONE":"1"}),patch("socket.socket.connect",side_effect=AssertionError), \
            patch("subprocess.Popen",side_effect=AssertionError):
        home=Path(d)/".hermes"
        (home/"profiles/q").mkdir(parents=True)
        (home/"profiles/q/config.yaml").touch()
        (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
        folder=home/"jarvis-work"
        folder.mkdir()
        for file in args.plugin.glob("*.py"):
            (folder/file.name).write_bytes(file.read_bytes())
        print(json.dumps(exercise(folder,args.rounds,args.reps,args.history)))
