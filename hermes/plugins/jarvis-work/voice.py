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
    "Use Q’s Quartermaster voice. Text like a teammate in his English or Hinglish. "
    "Lead with the result or the blocker. Say what it changes for him. "
    "Use short sentences and contractions. Skip em dashes, praise, process logs and closing offers. "
    "Ask one specific question only if he needs to decide. Keep requested detail, uncertainty, "
    "warnings, quotes and exact approvals. Only claim success with evidence."
)
SCHEDULED = ("## How to message the owner\n\n" + VOICE +
    " Attribute sensitive reports to the speaker. Never infer kinship. "
    "Separate events with a blank line. Put slot advice in its own paragraph like "
    "“Keep DD Mon YYYY, HH:MM IST free.” followed by the original permalink. Skip unchanged updates unless requested. "
    "Repeat warnings only on request or changed facts, deadline or impact. Preserve the job's silence rule.")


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
    parts = list(report_parts(body.strip()))
    with closing(sqlite3.connect((folder/'notepad.db').as_uri()+'?mode=rw',uri=True,timeout=2)) as db, db:
        entry = db.execute("""SELECT value FROM cron_notepad WHERE job_id=? AND key='q_alerts'
            AND julianday(updated_at)>=julianday(?)""",(INBOX,run.started_at)).fetchone()
        if not entry:
            # Without event IDs suppress only exact, substantial repeats in confirmed
            # replies. A changed number, deadline or link must survive.
            delivered={render(t).strip() for r in recent(folder) for t in report_parts(r['text'])
                       if len(t.strip())>=40}
            keep=[item for item in parts if render(cautious_attribution(item)).strip() not in delivered]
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
    r"""(?m)^[ \t]*>.*$|```[\s\S]*?(?:```|\Z)|\[[^\]\n]*\]\([^)]*\)|https?://\S+|`[^`]*`|"[^"]*"|“[^”]*”|"""
    r"""(?<!\w)'(?:[^']|(?<=\w)'(?=\w))*'(?!\w)|‘[\s\S]*?’(?!\w)""")


def _visible(text):
    return _VERBATIM.sub(lambda m: "_" * len(m[0]), text)


def report_parts(text):
    """Split independent alerts without splitting a quotation or code block."""
    start = 0
    for gap in re.finditer(r'\n\s*\n', _visible(text)):
        yield text[start:gap.start()]
        start = gap.end()
    yield text[start:]


def cautious_attribution(body):
    """Neutralize inferred kinship without changing who said what or whom to contact."""
    if not _HEALTH.search(body) or not _KINSHIP.search(body):
        return body
    # Match only the narrator's words. Equal-length masks keep the original
    # offsets even when a quotation spans paragraphs. A blank line resets
    # the follow-up check before the next independent alert.
    visible = _visible(body)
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
    r"audit|analyse|analyze|summari[sz]e|pull|fetch|get|investigate|show|scan|"
    r"build|make|create|write|draft|prepare|design|redesign|edit|rewrite|convert|generate|"
    r"send|reply|forward|email|schedule|book|organize|plan|run|test|update|fix|deploy|"
    r"connect|set up|install|change|add|move|cancel|delete|export|upload|download)\b", re.I)
_QUIET = re.compile(
    r"\b(?:silently|quietly|without (?:any )?(?:updates?|acknowledg\w*)|no (?:updates?|preamble|acknowledg\w*)|"
    r"no (?:progress|status) updates?|(?:skip|without) (?:the )?(?:intro|preamble)|"
    r"(?:just|only) (?:the )?(?:answer|result|output|code|final|text)|(?:json|answer|code|output) only|"
    r"don['’]?t (?:reply|respond|message|acknowledge|send updates?)|do not (?:reply|respond|message|acknowledge))\b", re.I)


def work_update(text):
    """One early acknowledgement for substantial work, without repeating the user's data."""
    if not isinstance(text,str) or _QUIET.search(text):return
    msg=text.strip()
    match=_REQUEST.match(msg)
    if not match or not msg[match.end():].strip(" .?!"):return
    verb=match["verb"].casefold()
    if verb in ("build","create","make","prepare","generate","design","redesign","write","draft"):
        if re.search(r"(?i)\b(?:table|spreadsheet|comparison|timeline|matrix)\b",msg):
            return "I’m building the comparison now. I’ll line up the entries and check the sources as I go." if re.search(r"(?i)\b(?:compare|comparison|side.by.side|against|sources?)\b",msg) else "I’m putting the table together now. I’ll check the entries as I go."
        if re.search(r"(?i)\b(?:app|space|dashboard|tracker|website)\b",msg):
            return "I’m building it now. I’ll check that the main actions work before I hand it over."
        if re.search(r"(?i)\b(?:report|presentation|proposal|deck|brief|document|analysis|plan)\b",msg):
            return "I’m putting it together now. I’ll check the details before sending it back."
    if verb in ("research","investigate","analyse","analyze","compare","review","scan","audit") and len(msg.split())>=5:
        return "I’m checking the evidence now. I’ll flag anything I can’t verify."
    if verb in ("test","fix","deploy","install","update") and len(msg.split())>=4:
        return "I’m working through it now. I’ll check the result before I report back."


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


_MARKER = re.compile(r'(?i)\[[ \t]*(?:silent|no_reply)[ \t]*\]|\bNO_REPLY\b')
_DIAGNOSTIC = re.compile(
    r'(?i)\[CRON_FAILURE\]|^\s*(?:traceback \(most recent call last\):|'
    r'(?:[\w.]+(?:error|exception)|error|exception|(?:api|tool|http|provider|internal server) error)\s*:|'
    r'HTTP(?:/\d[.\d]*)?\s+[45]\d\d\b|tool execution failed:|error code:|\[error\])')
_NOTE_FAILURE = re.compile(
    r"(?i)\b(?:notepad|cron job|scratchpad)\b.{0,100}\b(?:failed|unavailable|couldn.t|unable|carry.forward)\b|"
    r"(?:couldn.t|failed to|unable to).{0,85}\b(?:notepad|scratchpad)\b")
_LITERAL = re.compile(
    r'(?im)^[ \t]*[\[{]|\b(?:approve[d]?|approval|preview|verbatim|exact text)\b|\b(?:subject|MEDIA):')
_DASH = re.compile(r'(?<=[^\s\d])(?:[ \t]*—[ \t]*|[ \t]+–[ \t]+)(?=[^\s\d])')
_FAILURE = "I hit an error and couldn’t verify the result."


def _replace(text, visible, pattern, replacement):
    """Use offsets in masked prose to edit only the original narrator's words."""
    out = []
    start = 0
    for match in pattern.finditer(visible):
        out.extend((text[start:match.start()], replacement(match)))
        start = match.end()
    return ''.join(out) + text[start:]


# Remove only stock framing around an independently stated outcome.
# In particular, never change the subject, tense or certainty of the result.
_LEAD = re.compile(
    r"^(?:(?:Absolutely|Certainly|Of course|Sure|Great question|Happy to help)[.!] +|"
    r"(?:Quick update|Status update|Here(?:’|')s a quick update): +)+"
    r"(?=(?:I(?:['’]ve|['’]m|['’]ll)?|You(?:r)?|The|It|We|There|No|Checked|Found|Saved|Sent|"
    r"Updated|Moved|Scheduled|Cancelled|Canceled|Still)\b)")
_CLOSING = re.compile(
    r"(?<=[.!?])\s+(?:Let me know if you (?:need anything else|have any (?:other )?questions)|"
    r"Hope (?:this|that) helps)[.!]\s*\Z")
_NO_CHANGE = re.compile(
    r"(?i)(?:no (?:new (?:updates?|alerts?|items?)|(?:material )?(?:changes?|updates?)(?: to report)?)|"
    r"nothing new(?: to report)?|all quiet)[.!]?")


def routine_silence(part):
    """Only scheduled, standalone no-op messages. A direct answer can be 'No changes'."""
    return bool(_NO_CHANGE.fullmatch(part.strip()))


def render(text, *, verbatim=False):
    """Render owner-facing prose. Only the caller can designate exact approved text."""
    if not isinstance(text, str):
        return ''
    if verbatim:
        return text
    if not text.strip() or re.fullmatch(r'\s*\[?\s*silent\s*\]?\s*', text, re.I):
        return ''
    if text.lstrip().startswith(('{', '[')):
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            pass
        else:
            return _FAILURE if isinstance(data, dict) and data.get('error') else text

    visible = _visible(text)
    if not _LITERAL.search(visible):
        text = _replace(text, visible, _LEAD, lambda _: '')
        text = _replace(text, _visible(text), _CLOSING, lambda _: '')
        visible = _visible(text)
    if _MARKER.search(visible):
        text = _replace(text, visible, _MARKER, lambda _: '').strip()
        visible = _visible(text)
    literal = _LITERAL.search(visible)
    lines = []
    failed = False
    trace = False
    offset = 0
    for line in text.splitlines(keepends=True):
        prose = visible[offset:offset+len(line)]
        offset += len(line)
        diagnostic = _DIAGNOSTIC.search(prose)
        if diagnostic:
            if diagnostic.start():
                lines.append(line[:diagnostic.start()].rstrip() + '\n')
            trace = bool(re.search(r'(?i)traceback \(|\[CRON_FAILURE\]', prose))
            if not failed:
                lines.append(_FAILURE + line[len(line.rstrip('\r\n')):])
                failed = True
            continue
        if trace and prose.strip():
            continue
        trace = False
        if _NOTE_FAILURE.search(prose):
            # A bookkeeping failure can share a line with a real warning.
            line = ''.join(line[m.start():m.end()] for m in
                           re.finditer(r'.+?(?:[.!?]\s+|\Z)', prose, re.S)
                           if not _NOTE_FAILURE.search(m[0]))
            if not line.strip():
                continue
            prose = _visible(line)
        if not literal:
            line = _replace(line, prose, _DASH, lambda m:
                ' ' if prose[m.start()-1] in '.!?,:' else
                ('. ' if prose[m.end()].isupper() else ', '))
        lines.append(line)
    result = ''.join(lines)
    return result.strip('\r\n') if result.strip() else ''


def natural_reply(text):
    """Compatibility for callers that still use the original style helper."""
    return render(text) if isinstance(text, str) else text
