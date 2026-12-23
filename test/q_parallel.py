"""Offline coordinator, concurrency, stale worker and retry checks."""
from pathlib import Path
from unittest.mock import patch
import json, shutil, sys, tempfile, threading
from jarvis_work_audit import PLUGIN, load

now=[1800000000]
def exercise(base):
    h=base/".hermes"
    p=h/"profiles/q"
    p.mkdir(parents=True)
    (p/"config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    shutil.copytree(PLUGIN,h/"jarvis-work")
    w=load("work",h/"jarvis-work/work.py")
    with patch.dict(sys.modules,{"work":w}):
        runner=load("runner",PLUGIN/"runner.py")
    def create(name,n=100,metric="research"):
        return w.create("q",dict(source_id=name,title=name,instructions="Find matches for the fixture",
                   target=n,metric=metric,parallel=True),"777","11")["id"]
    def state(t):
        return w.manage("q","777","a",dict(id=t,action="get"))
    def seed(t,n=100):
        seed_items=[dict(label=f"Firm {i}",source=f"https://firm{i}.example/jobs",detail="fixture") for i in range(n)]
        seed_items.insert(1,dict(seed_items[0],label="Firm 0 LLC"))
        seed_items.insert(2,dict(seed_items[0],label="Duplicate"))
        w.finish(w.claim(t),dict(state="watch",summary="fixture",evidence="fixture",signal="s",items=seed_items))
        assert state(t)["quantity"]["queue"]=={"waiting":n}
        assert state(t)["quantity"]["confirmed"]==0
        now[0]+=2
    def assigned(prompt):
        return json.loads(prompt.splitlines()[-1])["assigned"]
    def good(prompt):
        return {"reviews":[dict(identity=x["identity"],state="eligible",detail="source checked")
                           for x in assigned(prompt)]}
    t=create("Review")
    seed(t)
    seen=[]
    gate=threading.Barrier(3,timeout=6)
    def worker(prompt):
        chunk=assigned(prompt)
        assert 1<=len(chunk)<=5
        seen.extend(x["identity"] for x in chunk)
        if len(seen)<=15:
            gate.wait()
        return good(prompt)
    with patch.object(runner,"public_review",side_effect=worker):
        for i in range(7):
            runner.run(t)
            assert state(t)["quantity"]["confirmed"]==min((i+1)*15,100),state(t)["quantity"]["queue"]
            now[0]+=2
    assert len(seen)==len(set(seen))==100 and state(t)["status"]=="completed"
    print("PASS Three simultaneous workers split 100 items with zero overlap and one completion")
    t=create("Recovery",9)
    seed(t,9)
    old=w.claim(t)
    w.shortlist.review(w,old,old["details"]["reviews"][:3],good)
    now[0]+=841
    assert t in w.due_work()
    job=w.claim(t)
    assert len(job["details"]["reviews"])==6
    w.shortlist.review(w,old,old["details"]["reviews"][3:],lambda _: (_ for _ in ()).throw(AssertionError()))
    result=w.shortlist.run(w,job,3,good)
    w.finish(job,result)
    assert state(t)["status"]=="completed"
    print("PASS Restart keeps returned work and reclaims only six unfinished items")
    t=create("Answers",3,"applications")
    seed(t,3)
    job=w.claim(t)
    def partial(prompt):
        key=assigned(prompt)[0]["identity"]
        if key=="firm1":raise TimeoutError
        if key=="firm0":return dict(reviews=[dict(identity=key,state="question",needs="location",detail="Choose city")])
        return good(prompt)
    w.finish(job,w.shortlist.run(w,job,3,partial))
    assert state(t)["quantity"]["queue"]==dict(held=1,waiting=1,done=1)
    with w.db() as c:
        d=c.execute("SELECT rowid FROM deliveries WHERE task=? AND slot<0",(t,)).fetchone()
        c.execute("UPDATE deliveries SET receipt='48',status='accepted' WHERE rowid=?",(d[0],))
        w.batches.reply(c,w,"777","48","Paris",now[0])
    job=w.claim(t)
    assert [i["identity"] for i in job["details"]["reviews"]]==["firm0"]
    answers=[]
    def resume(prompt):
        answers.extend(json.loads(prompt.splitlines()[-1])["answers"])
        return good(prompt)
    w.finish(job,w.shortlist.run(w,job,3,resume))
    assert answers[0]["answer"]=="Paris" and len(state(t)["quantity"]["items"])==2
    now[0]+=121
    job=w.claim(t)
    assert [i["identity"] for i in job["details"]["reviews"]]==["firm1"]
    w.finish(job,w.shortlist.run(w,job,3,good))
    assert state(t)["quantity"]["confirmed"]==0 and len(state(t)["quantity"]["items"])==3
    print("PASS Input and failures isolated, no application credited for research")
    t=create("Last slot temporarily unavailable",1)
    seed(t,1)
    job=w.claim(t)
    w.finish(job,w.shortlist.run(w,job,3,lambda _: {"reviews":[]}))
    now[0]=w.timestamp(state(t)["due"])
    next_job=w.claim(t)
    assert next_job["details"]["batch"]["size"]==1 and "reviews" not in next_job["details"], (
        next_job["details"]["batch"],state(t)["quantity"]["queue"])
    replacement=dict(label="Alternative",source="https://second.example/role",detail="active")
    w.finish(next_job,dict(state="watch",summary="alternative",signal="2",evidence="fixture",items=[replacement]))
    now[0]+=2
    job=w.claim(t)
    assert [x["label"] for x in job["details"]["reviews"]]==["Alternative"]
    w.finish(job,w.shortlist.run(w,job,3,good))
    assert state(t)["status"]=="completed" and len(state(t)["quantity"]["items"])==1
    print("PASS Last unavailable source allows a replacement before its retry")
    t=create("Missing answers",15,"applications")
    seed(t,15)
    job=w.claim(t)
    def questions(prompt):
        return dict(reviews=[dict(identity=x["identity"],state="question",needs="skills",detail="skills")
                             for x in assigned(prompt)])
    w.finish(job,w.shortlist.run(w,job,3,questions))
    assert len(state(t)["quantity"]["items"])==15
    with w.db() as c:
        slot=c.execute("SELECT slot FROM deliveries WHERE task=? AND slot<0",(t,)).fetchone()[0]
        c.execute("UPDATE deliveries SET receipt='101',status='accepted' WHERE task=? AND slot=?",(t,slot))
        w.batches.reply(c,w,"777","101","Python",now[0])
    job=w.claim(t)
    assert len(job["details"]["batch"]["answers"])>=1
    w.finish(job,w.shortlist.run(w,job,3,questions))
    assert len(state(t)["quantity"]["items"])==15
    print("PASS A repeated question and a large batch never silently lose an item")
    t=create("Cancel",2)
    seed(t,2)
    job=w.claim(t)
    def stop(prompt):
        w.manage("q","777","a",dict(action="stop",id=t,revision=1))
        return good(prompt)
    w.finish(job,w.shortlist.run(w,job,1,stop))
    assert state(t)["status"]=="cancelled" and not state(t)["quantity"]["items"]
    print("PASS Cancellation prevents a stale write")
with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)),patch("time.time",side_effect=lambda:now[0]),patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    exercise(Path(tmp))
