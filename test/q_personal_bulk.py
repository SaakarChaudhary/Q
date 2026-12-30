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
folder=work.home('q')/'spaces'
(folder/(space_links.TASKS+'.json')).write_text('{}')
def apply(a,b,kind,op,changes):
    fields=dict(kind=kind,records=[[i['id'],i['revision']] for i in (a,b)],operation=op,changes=changes)
    record=dict(owner=work.owner(),at=int(p.time.time()),task=a['id'],revision=a['revision'],action='bulk',fields=fields)
    key=hashlib.sha256((a['id']+':'+str(a['revision'])).encode()).hexdigest()
    upcoming.apply(work,key,record)
def listing():return p.execute(work,{'action':'list'})
t=[p.execute(work,{'action':'add','title':name}) for name in ('A','B')]
apply(*t,'tasks','edit',{'due':'2027-01-03'})
assert all(r['due']=='2027-01-03' for r in listing()['tasks'])
a,b=listing()['tasks']
try:apply(a,dict(b,revision=1),'tasks','complete',{})
except ValueError:pass
else:raise AssertionError()
assert len(listing()['tasks'])==2
apply(a,b,'tasks','complete',{})
assert not listing()['tasks']
for name in ('A','B'):
 p.execute(work,{'action':'remind','title':name,'at':(dt.datetime.now(p.IST)+dt.timedelta(hours=3)).isoformat()})
apply(*listing()['reminders'],'reminders','edit',{'at':(dt.datetime.now(p.IST)+dt.timedelta(hours=4)).isoformat()})
apply(*listing()['reminders'],'reminders','cancel',{})
assert not listing()['reminders']
snapshot=json.loads((folder/'.reminders').read_text())
assert 'work' not in snapshot and len(snapshot['items'])==2 and len(snapshot['tasks'])==2
print('Bulk task and reminder changes, rollback, history, internal job exclusion passed')

work.close_db()
tmp.cleanup()
