"""Hold deployments outside scheduler dispatch, and group Q's private service notices."""
from contextlib import ExitStack, contextmanager
from datetime import datetime
import re
import fcntl
import json
from pathlib import Path
import sqlite3
import time

REPORTS={"921c6ff81309":"inbox check","99e14b6f8a36":"technology update",
         "67eeab518256":"daily outlook","81c4c2cf4553":"morning brief",
         "b07f575b3599":"training update","754acf9aefbf":"business review",
         "638e1bc57b0d":"opportunity review"}
_host_file=Path(__file__).with_name('.q-host.json')
_host=json.loads(_host_file.read_text()) if _host_file.is_file() else {}
REPORTS=_host.get("report_labels",REPORTS)



def stores(root):
    for path in [root/"cron",root/"profiles/q/cron"]:
        if (path/"jobs.json").exists():
            yield path


def active(root, near=0):
    for folder in stores(root):
        jobs=json.loads((folder/"jobs.json").read_text())["jobs"]
        for j in jobs:
            if j.get("fire_claim") or j.get("run_claim") or j.get("manual_run_at"):
                return True
            if near and j.get("enabled") and j.get("next_run_at"):
                delta=datetime.fromisoformat(j["next_run_at"].replace("Z","+00:00")).timestamp()-time.time()
                if -90<=delta<=near:return True
        if any((folder/"admissions").glob("*.json")):return True
        for filename,table,states in (
            ("executions.db","executions","'claimed','running','admitted','starting'"),
            ("deliveries.db","deliveries","'pending','queued','sending'")):
            db=folder/filename
            if not db.exists():continue
            con=sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=2)
            try:
                if con.execute(f"SELECT 1 FROM {table} WHERE status IN ({states}) LIMIT 1").fetchone():
                    return True
            finally:con.close()
    return False


@contextmanager
def quiet_window(root,timeout=420):
    """Grab Hermes' own tick locks only once idle, then check again under lock."""
    limit=time.monotonic()+timeout
    while True:
        if not active(root,near=75):
            with ExitStack() as stack:
                try:
                    for folder in stores(root):
                        fd=stack.enter_context((folder/".tick.lock").open("a+"))
                        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    if not active(root,near=75):
                        yield
                        return
        if time.monotonic()>=limit:
            raise RuntimeError("No idle cron window. Gateway left running.")
        time.sleep(2)


def drain(root,timeout=210):
    """Bounded pre-stop wait for service-manager restarts outside the installer."""
    limit=time.monotonic()+timeout
    while active(root):
        if time.monotonic()>=limit:
            print("Cron wait ended at the service stop deadline",flush=True)
            return False
        time.sleep(2)
    return True


def silent_reminder(w,folder,job,now):
    """Only rescue an explicit one-off reminder with a recorded empty delivery."""
    key=job.get("id")
    source=job.get("origin") or {}
    if (not isinstance(key,str) or not re.fullmatch(r"[0-9a-f]{12}",key)
            or not isinstance(source,dict) or source.get("platform")!="telegram"
            or str(source.get("chat_id"))!=w.owner() or job.get("deliver")!="origin"
            or str(source.get("user_id") or w.owner())!=w.owner()
            or job.get("enabled") or job.get("state")!="completed" or job.get("last_status")!="ok"
            or job.get("last_delivery_error") or job.get("last_delivery_unverified")
            or not isinstance(job.get("schedule"),dict) or job["schedule"].get("kind")!="once"):return
    prompt=job.get("prompt") or ""
    title=job.get("name") or ""
    if (not isinstance(prompt,str) or not isinstance(title,str)
            or not re.fullmatch(r"(?i)remind [^\s]+ to [^\n]{1,240}",prompt)
            or not 1<=len(title)<=110 or w.SECRET.search(title)
            or re.search(r"(?i)https?://|@|\d{6}|[\n\r]|\b(?:unless|if|only|silent|password|otp|passcode|secret)\b",title+" "+prompt)):return
    try:
        stamp=int(datetime.fromisoformat(job['last_run_at'].replace("Z","+00:00")).timestamp())
        if not 0<=now-stamp<=120:return
        logs=list((folder/'output'/key).glob('*.md'))
        if len(logs)!=1 or logs[0].is_symlink() or logs[0].stat().st_size>16000:return
        body=logs[0].read_text().rpartition("\n## Response\n")[-1].strip()
    except (OSError,ValueError,AttributeError,KeyError):return
    if body=="[SILENT]":return (key,stamp,title)


def notices(w):
    """The event timer is separate from the gateway. Emit one alert per failure episode."""
    folder=w.home("q")/"cron"
    if not (folder/"jobs.json").exists():return
    jobs=json.loads((folder/"jobs.json").read_text())["jobs"]
    now=int(time.time())
    reporting=w.component("reporting")
    retry=[]
    with w.db() as c:
        reporting.flush(w,c,jobs,now)
        c.execute("CREATE TABLE IF NOT EXISTS report_retry(job TEXT PRIMARY KEY, started INTEGER)")
        for j in jobs:
            key=j["id"]
            if key not in REPORTS:continue
            if j.get("last_status")=="ok":
                c.execute("DELETE FROM report_retry WHERE job=?",(key,))
            elif (j.get("failure_deliver")=="local" and j.get("deliver")=="telegram:"+str(w.owner())
                  and reporting.retryable(j,now) and c.execute(
                    "INSERT OR IGNORE INTO report_retry VALUES(?,?)",(key,now)).rowcount):
                retry.append(j)
    for job in retry:
        reporting.recover(w,job)
    rescues=[item for job in jobs if (item:=silent_reminder(w,folder,job,now))]
    with w.db() as c:
        if rescues:
            c.execute("CREATE TABLE IF NOT EXISTS reminder_rescues(job TEXT,stamp INTEGER,PRIMARY KEY(job,stamp))")
            c.execute("DELETE FROM reminder_rescues WHERE stamp<?",(now-86400,))
            for key,stamp,title in rescues:
                if c.execute("INSERT OR IGNORE INTO reminder_rescues VALUES(?,?)",(key,stamp)).rowcount:
                    w.operations.notice(w,c,"q","Reminder — "+title,now)
        c.execute("""CREATE TABLE IF NOT EXISTS q_report_issues(
                     job TEXT PRIMARY KEY, first_seen INTEGER, notified INTEGER)""")
        due=[]
        for j in jobs:
            key=j["id"]
            if key not in REPORTS or j.get("failure_deliver")!="local" or not j.get("enabled"):continue
            if j.get("last_status")=="ok" and not j.get("last_delivery_error"):
                c.execute("DELETE FROM q_report_issues WHERE job=?",(key,))
                continue
            if j.get("last_status")!="error" and not j.get("last_delivery_error"):continue
            c.execute("INSERT OR IGNORE INTO q_report_issues VALUES(?,?,NULL)",(key,now))
            first,sent=c.execute("SELECT first_seen,notified FROM q_report_issues WHERE job=?",(key,)).fetchone()
            tried=c.execute("SELECT started FROM report_retry WHERE job=?",(key,)).fetchone()
            if reporting.quiet(now) or (tried and now-tried[0]<600):continue
            if sent is None and now-first>=180 and not j.get("fire_claim") and not j.get("manual_run_at"):
                due.append(key)
        if not due:return
        names=" and ".join(REPORTS[k] for k in due) if len(due)<=2 else f"{len(due)} scheduled updates"
        w.operations.notice(w,c,"q",f"I couldn’t confirm the {names}. I’ll check again at the usual time.",now)
        c.executemany("UPDATE q_report_issues SET notified=? WHERE job=?",[(now,k) for k in due])


if __name__=="__main__":
    drain(Path.home()/".hermes")
