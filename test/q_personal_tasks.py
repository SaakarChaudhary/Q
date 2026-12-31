"""Offline shared task and Space regression tests."""
from pathlib import Path
import sys, tempfile, json, datetime as dt, hashlib
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"hermes/plugins/jarvis-work"))
import work, task_mcp
tmp=tempfile.TemporaryDirectory()
work.ROOT=Path(tmp.name)
work.STATE=work.ROOT/"private.db"
work.owner=lambda:"1234"
p,upcoming,space_links=work.personal_tasks,work.component("upcoming"),work.space_links
work.home("q").mkdir(parents=True)
with work.db() as c:
    pass
space_links.sync(work,c,requested=True)
assert task_mcp.handle("tools/list",{})["tools"][0]["name"]=="q_tasks"
assert p.telegram(work,42,"Add reviewing a prototype as a task for today")
assert p.telegram(work,42,"Add reviewing a prototype as a task for today").startswith("Already")
t=p.execute(work,{"action":"add","title":"Example","at":(dt.datetime.now(p.IST)+dt.timedelta(hours=3)).isoformat(),"repeat":"daily"},"Codex")
assert len(p.execute(work,{"action":"list"})["tasks"])==2
with work.db() as c:
    c.execute("update work set due=1 where id=?",(t["reminder_id"],))
work.continuity.reminders(work)
with work.db() as c:
    c.execute("update deliveries set status='accepted',receipt='test' where task=?",(t["reminder_id"],))
    assert c.execute("select status from work where id=?",(t["reminder_id"],)).fetchone()[0]=='waiting'
assert len(json.loads((work.home('q')/'spaces/.reminders').read_text())['tasks'])==2
record=dict(owner=work.owner(),at=int(p.time.time()),task=t['id'],revision=1,action='complete',fields={})
key=hashlib.sha256((t['id']+':1').encode()).hexdigest()
upcoming.apply(work,key,record)
assert not p.execute(work,{"action":"list"})["reminders"]
print('Task, deduplication, recurring delivery, Space and completion passed')

with work.db() as c:
    c.executemany("INSERT INTO personal_tasks VALUES(?,?,?,NULL,'open',1,?,?,NULL)",
                  [(str(i),"1234","Task "+str(i),i,"test:"+str(i)) for i in range(20)])
    c.execute("INSERT INTO personal_tasks VALUES('other','99','Private',NULL,'open',1,1,'test',NULL)")
    for resource,rows in p.listing(c,"1234").items():
        assert p.page(c,"1234",resource,False)==(len(rows),rows[:10])
        assert p.page(c,"1234",resource,True)==(len(rows),[])
work.close_db()
tmp.cleanup()
