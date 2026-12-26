"""Q's private message style and receipt-backed hourly alert history."""
from contextlib import closing
from datetime import datetime, timedelta
import hashlib
import re
import sqlite3
import json
from pathlib import Path

INBOX = "921c6ff81309"
_host_file=Path(__file__).with_name('.q-host.json')
_host=json.loads(_host_file.read_text()) if _host_file.is_file() else {}
INBOX=_host.get("inbox_job",INBOX)
if not re.fullmatch("[a-f0-9]{12}",INBOX):raise ValueError("Invalid inbox job")

VOICE = (
    "Use Q’s Quartermaster voice. Text like a teammate. Match his English or Hinglish. Use contractions and short sentences. "
    "Avoid em dashes, canned praise, process logs and closing offers. Lead with what changed. "
    "Add advice only when useful. Ask one specific question only for a real decision. "
    "Keep requested detail, uncertainty, warnings, quotes and exact approvals."
)
SCHEDULED = ("## How to message the owner\n\n" + VOICE +
    " One or two short sentences for routine news. Group related briefing items without losing coverage. "
    "Attribute sensitive reports to the speaker. Never infer kinship from a group, greeting or reply. "
    "Repeat a warning, open question or dismissed reminder only on request or a material change "
    "in facts, deadline or impact. Preserve the job's silence rule.")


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


_KINSHIP = re.compile(
    r"(?i)\b(?P<source>(?:a|your) family member)(?= (?:says|reports|said|reported|wrote|shared)\b)|"
    r"(?P<family>(?<=\bwith )your family)\b|"
    r"(?<!\bnot )(?<!\bisn't )(?<!\bisn’t )\b(?P<whose>your|aap(?:ka|ki|ke)|tumhar[aei]|ter[aei]) +"
    r"(?P<role>grandfather|grandmother|grandpa|grandma|father|mother|dad|mom|mum|"
    r"brother|sister|uncle|aunt(?:y|ie)?|cousin|son|daughter|husband|wife|partner|"
    r"parents?|grandparents?|papa|mummy|maa|bhai|behen|didi|dadaji|dadiji|nanaji|naniji)\b"
)
_HEALTH = re.compile(
    r"(?i)\b(?:hospitals?|hospitali[sz]\w*|illness|surgery|medical|diagnosis|bleed\w*|dementia|"
    r"injur\w*|unwell|emergency|died|passed away|intensive care|icu|stroke|heart attack|"
    r"cancer|critical condition|funeral|death|fell ill|is sick|was admitted|tabiyat|bimaar|beemar)\b")
# Leave source language intact, including inner apostrophes and quoted punctuation.
_VERBATIM = re.compile(
    r"""(?m)^[ \t]*>.*$|https?://\S+|`[^`]*`|"[^"]*"|“[^”]*”|"""
    r"""(?<!\w)'(?:[^']|(?<=\w)'(?=\w))*'(?!\w)|‘[\s\S]*?’(?!\w)""")


def cautious_attribution(body):
    """Neutralize inferred kinship without changing who said what or whom to contact."""
    if not _HEALTH.search(body) or not _KINSHIP.search(body):
        return body
    # Match only the narrator's words. Equal-length masks keep the original
    # offsets even when a quotation spans paragraphs. A blank line resets
    # the follow-up check before the next independent alert.
    visible = _VERBATIM.sub(lambda m: "_" * len(m[0]), body)
    out = []
    start = last = 0
    previous_guarded = False
    for sentence in re.split(r"""(?<=[.!?])(?=[ \t])|(?<=[.!?]["'”’])(?=[ \t])|(?<=\n)""", body):
        end = start + len(sentence)
        sensitive = _HEALTH.search(sentence)
        guarded = False
        if sensitive or previous_guarded:
            first = end - len(sentence.lstrip(" \t\n-*•"))
            for match in _KINSHIP.finditer(visible, start, end):
                initial = match.start() == first
                if match["family"]:
                    # Never silently redirect a check to the sender.
                    replacement = "the family"
                elif not sensitive:
                    continue
                elif match["source"]:
                    if not initial:
                        continue  # A named speaker may be reporting someone else's words.
                    replacement = "The sender"
                elif match["whose"].lower() == "your":
                    replacement = ("According to the message, " if initial else "") + "the " + match["role"]
                else:
                    replacement = ("Message ke mutabik, " if initial else "") + match["role"]
                out.extend((body[last:match.start()], replacement))
                last = match.end()
                guarded = True
        previous_guarded = guarded and sensitive
        start = end
    out.append(body[last:])
    return "".join(out)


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
            filtered = response_text  # Missing receipts must never hide new alerts.
        filtered = cautious_attribution(filtered)
        if filtered!=response_text:
            return filtered


def schedule(job, prompt):
    """Apply to existing private reports idempotently, keeping each job's own scope."""
    prompt=re.split(r"(?m)^## How to message [^\n]+$",prompt,maxsplit=1)[0].rstrip()
    if job=="67eeab518256":
        prompt=prompt.replace("Aim for two or three distinct stories per publication. Put the headline on one line, what happened on the next, and why it matters on the next.",
                              "Give each publication one short sentence on its strongest story and why it matters. Combine overlaps.")
    if job=="81c4c2cf4553":
        prompt=prompt.replace("Then short emoji-led sections for:", "Use a few short lines in ordinary language for:")
    return prompt+"\n\n"+SCHEDULED


# Acknowledge delegated work without echoing sensitive material or promising a result.
_REQUEST = re.compile(
    r"^(?:(?:hey\s+)?q[ ,]+)?(?:(?:please|pls|plz|just|now|also|go ahead and|"
    r"(?:can|could|would|will) you|i (?:need|want)(?: you)? to|let['’]?s)\s+)*"
    r"(?P<verb>look (?:up|into|for)|check|search|research|compare|find|verify|review|read|"
    r"analyse|analyze|summari[sz]e|pull|fetch|get|investigate|show|scan|"
    r"build|make|create|write|draft|prepare|design|redesign|edit|rewrite|convert|generate|"
    r"send|reply|forward|email|schedule|book|organize|plan|run|test|update|fix|deploy|"
    r"connect|set up|install|change|add|move|cancel|delete|export|upload|download)\b", re.I)
_QUIET = re.compile(
    r"\b(?:silently|quietly|without (?:any )?(?:updates?|acknowledg\w*)|no (?:updates?|preamble|acknowledg\w*)|"
    r"(?:just|only) (?:the )?(?:answer|result|output|code|final|text)|(?:json|answer|code|output) only|"
    r"don['’]?t (?:reply|respond|message|acknowledge|send updates?)|do not (?:reply|respond|message|acknowledge))\b", re.I)


def acknowledgement(text):
    if not isinstance(text,str) or _QUIET.search(text):
        return
    msg=text.strip()
    match=_REQUEST.match(msg)
    if not match and re.search(r"(?i)\b(?:check|search|compare|find|build|bana|dhundh|dekh|draft) (?:kar|karo|do|de|lo|karna)\b",msg):
        return "Haan, dekh raha hoon."
    if not match or not msg[match.end():].strip(' .?!') or re.match(
            r"(?i)^(?:me )?(?:a )?(?:joke|fun fact|high five|break|second|minute)[ .!?]*$",
            msg[match.end():].strip()):
        return
    verb=match['verb'].lower()
    if verb in ('get','show') and not re.search(r'\b(my|me|the latest|today|all)\b',msg,re.I):
        return
    if re.search(r"(?i)\b(?:bhai|yaar|karo|kar do|kar de|karke|mujhe|mera|meri)\b",msg):
        return "Haan, dekh raha hoon."
    if verb in ('build','create','make','design','redesign','prepare','generate'):
        return "Okay, I’m working on it."
    if verb in ('write','draft','rewrite','edit'):
        return "I’m drafting that now."
    if verb=='compare':
        return "I’m comparing them now."
    if verb in ('check','verify','find','research','search','review','scan','look into','look up','look for','fetch','investigate'):
        return "I’m checking that now."
    return "Okay, I’m on it."


def natural_reply(text):
    """Clean conversational separators only. Preserve literal data and verbatim previews."""
    if not isinstance(text,str) or not re.search(r'—|\s–\s',text):
        return text
    if re.search(r'(?im)^(?:\s*[{\[>]|.*\b(?:approve|approval|preview|verbatim|exact text|subject:|MEDIA:))',text):
        return text
    parts=re.split(r'(```[\s\S]*?(?:```|\Z)|`[^`\n]*`|“[^”]*”|"[^"\n]*"|https?://\S+|\[[^\]]*\]\([^)]*\))',text)
    for i in range(0,len(parts),2):
        parts[i]=re.sub(r'(?<=[^\s\d])(?:[ \t]*—[ \t]*|[ \t]+–[ \t]+)(?=[^\s\d])',
            lambda m: ' ' if m.string[m.start()-1] in '.!?,:' else
                ('. ' if m.string[m.end()].isupper() else ', '),parts[i])
    return ''.join(parts)
