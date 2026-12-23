"""Q's private message style and receipt-backed hourly alert history."""
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import re
import sqlite3

INBOX = "q-inbox"
VOICE = (
    "Write like you're texting someone you know. Use plain words and contractions. "
    "Start with the answer or the one thing that changed. Say why it matters to the owner, "
    "then give your take or the next step. If a real choice is open, ask one short, specific "
    "question he can answer in a few words. If it's settled, stop there. "
    "Skip checklists of what you inspected, routine caveats, generic offers and bot instructions. "
    "Keep necessary warnings, material uncertainty, exact approvals and requested detail."
)
SCHEDULED = ("## How to message the owner\n\n" + VOICE +
    " Keep a routine update to one or two short sentences. For a scheduled briefing, keep the "
    "requested coverage and group related stories into short paragraphs. Lead with the most "
    "useful news. Don't repeat an unchanged warning, an unanswered question or a reminder "
    "he dismissed. Only bring it back if the facts, deadline or consequences materially change "
    "or he asked for another reminder. Preserve the job's silence rule.")


def archive_checks(folder):
    """Keep the scheduler's 128 KiB prompt budget free of superseded per-run logs."""
    path = folder / 'notepad.db'
    if not path.is_file():
        return
    with closing(sqlite3.connect(path, timeout=3)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("""CREATE TABLE IF NOT EXISTS q_check_archive(
            job_id TEXT, key TEXT, value TEXT, updated_at TEXT,
            PRIMARY KEY(job_id,key,updated_at))""")
        # Keep even an old checkpoint if it's the most recent one for that mailbox.
        keys = db.execute("""SELECT key,updated_at,julianday(updated_at)<julianday('now','-3 days')
            FROM cron_notepad WHERE job_id=? AND key LIKE 'gmail:%:check:%'
            ORDER BY updated_at DESC""", (INBOX,)).fetchall()
        seen = set()
        for key, stamp, old in keys:
            account, _, suffix = key.partition(':check:')
            if old and account in seen and re.match(r'^\d{4}-\d{2}-\d{2}', suffix):
                row = (INBOX, key, stamp)
                db.execute("""INSERT INTO q_check_archive SELECT job_id,key,value,updated_at
                    FROM cron_notepad WHERE job_id=? AND key=? AND updated_at=?""", row)
                db.execute("DELETE FROM cron_notepad WHERE job_id=? AND key=? AND updated_at=?", row)
            seen.add(account)


def _receipts(db, folder):
    for alias in ('deliveries','executions'):
        db.execute(f'ATTACH DATABASE ? AS {alias}_log',
                   ((folder/(alias+'.db')).as_uri()+'?mode=ro',))
    db.execute(f"""CREATE TEMP VIEW received AS
        SELECT d.execution_id,d.created_at FROM deliveries_log.deliveries d
        JOIN executions_log.executions e ON e.id=d.execution_id
        WHERE d.for_failure=0 AND d.status='delivered' AND e.status='completed'
        AND e.delivery_outcome='delivered' AND e.job_id='{INBOX}'""")


def recent(folder):
    """Recover only final replies, never prompts, failed sends or raw tools."""
    results = []
    with closing(sqlite3.connect(':memory:',uri=True,timeout=2)) as db:
        _receipts(db,folder)
        times = db.execute("""SELECT created_at FROM received
            WHERE julianday(created_at)>=julianday('now','-3 days')
            ORDER BY created_at DESC LIMIT 6""").fetchall()
    for (stamp,) in times:
        when = datetime.fromisoformat(stamp.replace('Z','+00:00'))
        for offset in (0,1,2):
            name = (when-timedelta(seconds=offset)).strftime('%Y-%m-%d_%H-%M-%S.md')
            path = folder/'output'/INBOX/name
            if not path.is_file():
                continue
            doc = path.read_text()
            frame = re.search(r'(?m)^\*\*Prompt Characters:\*\* (\d+)\n## Prompt\n\n',doc)
            if not frame:
                break
            tail = doc[frame.end()+int(frame[1])+2:]
            answer = re.fullmatch(r'\*\*Response Characters:\*\* (\d+)\n## Response\n\n(.*)\n',tail,re.S)
            if answer and len(answer[2])==int(answer[1]):
                results.append({'at':stamp,'text':answer[2][:650]})
            break
    return results


def filter_alerts(folder, run, body):
    """Each paragraph corresponds to one private event key from this same run."""
    if not run.started_at or not body.strip() or body.strip()=='[SILENT]':
        return body
    parts = re.split(r'\n\s*\n',body.strip())
    with closing(sqlite3.connect((folder/'notepad.db').as_uri()+'?mode=rw',uri=True,timeout=2)) as db, db:
        entry = db.execute("""SELECT value FROM cron_notepad WHERE job_id=? AND key='q_alerts'
            AND julianday(updated_at)>=julianday(?)""",(INBOX,run.started_at)).fetchone()
        if not entry:
            # Without event IDs suppress only exact, substantial repeats in confirmed
            # replies. A changed number, deadline or link must survive.
            delivered={t.strip() for r in recent(folder) for t in re.split(r'\n\s*\n',r['text'])
                       if len(t.strip())>=40}
            keep=[item for item in parts if item.strip() not in delivered]
            return '\n\n'.join(keep) or '[SILENT]'
        keys = entry[0].split()
        if (len(keys)!=len(parts) or len(set(keys))!=len(keys)
                or any(not re.fullmatch(r'[A-Za-z0-9_-]{5,100}',k) for k in keys)):
            return body
        _receipts(db,folder)
        db.execute("""CREATE TABLE IF NOT EXISTS q_alert_history(
            event TEXT, execution_id TEXT, stamp TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(event,execution_id))""")
        db.execute("DELETE FROM q_alert_history WHERE stamp < datetime('now','-45 days')")
        keep = []
        for key, part in zip(keys,parts):
            digest = hashlib.sha256(key.encode()).hexdigest()
            if db.execute("""SELECT 1 FROM q_alert_history JOIN received USING(execution_id)
                           WHERE event=? LIMIT 1""",(digest,)).fetchone():
                continue
            db.execute("INSERT OR IGNORE INTO q_alert_history(event,execution_id) VALUES(?,?)",
                       (digest,run.execution_id))
            keep.append(part)
        return '\n\n'.join(keep) or '[SILENT]'


def transform(*, response_text, platform='', **kwargs):
    if platform!='cron' or not isinstance(response_text,str):
        return
    from cron.execution_identity import current_cron_execution
    from hermes_constants import get_hermes_home
    run = current_cron_execution()
    home = get_hermes_home()
    if run and run.job_id==INBOX and home.name=='q' and home.parent.name=='profiles':
        try:
            filtered = filter_alerts(home/'cron',run,response_text)
        except (sqlite3.Error,OSError,ValueError):
            return  # A missing receipt must never hide a new alert.
        if filtered!=response_text:
            return filtered


def schedule(job, prompt):
    """Apply to existing private reports idempotently, keeping each job's own scope."""
    prompt=re.split(r"(?m)^## How to message [^\n]+$",prompt,maxsplit=1)[0].rstrip()
    return prompt+"\n\n"+SCHEDULED
