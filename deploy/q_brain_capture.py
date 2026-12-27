"""Disposable local evidence from the owner's Q Telegram history.

Replace the previous snapshot in full, including on empty results. On read
failure disable the projection. Never append, restore missing rows from cache,
or treat a statement as permission, a verified outcome or an instruction.

Accepted examples:
    I reviewed the Q dashboard.
    Decision: use SQLite for Q.
    Q: design team owns the prototype.
    Correction: use PostgreSQL for Q.
    Forget the database decision for Q.
    Forget Formula Works.

Only known projects and work vocabulary can reach the summary.
No person names, free-form tails or reasons are copied.
"""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import re
import sqlite3


_WINDOW = 30 * 86400
# Match the local notes projection. Unknown labels could be people, secrets,
# or a sender prefix on a pasted message.
_PROJECTS = {
    "q": "quartermaster", "quartermaster": "quartermaster",
    "jarvis": "quartermaster", "jarvis personal agent": "quartermaster",
    "formula works": "formula-works", "formula-works": "formula-works",
}
_PROJECT = r"(?:project )?(" + "|".join(_PROJECTS) + ")"
_TOPICS = (
    "api|app|backend|brief|build|capture|checkout|dashboard|database|design|docs|"
    "documentation|frontend|index|integration|landing page|launch|logo|memory|"
    "migration|onboarding|prototype|recall|release|roadmap|search|site|tests|"
    "website|workflow|spaces|gbrain"
)
_CHOICES = {
    "database": "sqlite postgres postgresql mysql pglite",
    "language": "python javascript typescript swift rust",
    "framework": "react vue svelte django fastapi",
    "color": "blue red teal orange green purple black white",
    "platform": "ios android web",
    "design tool": "figma sketch",
}
_SUBJECT = {word: key for key, words in _CHOICES.items() for word in words.split()}
_TARGETS = set(_CHOICES) | set(_TOPICS.split("|"))
_OLD_CHOICE = re.compile(r",? (?:not|instead of) (?:" + "|".join(_SUBJECT) + r")$")
_TEAM = r"(?:design|engineering|product|marketing|qa|support|frontend|backend)(?: team)?"
_ACTION = (r"reviewed|tested|updated|built|designed|drafted|finished|completed|"
           r"fixed|implemented|worked on|am working on|are working on")
_ACTIVITY = rf"(?:i|we) ({_ACTION}) (?:the )?({_TOPICS}|project)"
_RELATION = rf"(?:the )?({_TEAM}) (owns|leads|reviews|maintains) (?:the )?({_TOPICS})"
_DECISION = (r"(?:(?:i|we) (?:decided to use|chose|picked|selected|will use|"
             r"are using|switched to)|use|using) ([a-z]+)(?: (?:for|as) (?:the )?("
             + _TOPICS + r"))?")
_CONTROL = r"correction|actually|forget|retract|revoke|withdraw|delete|disregard"
_PREFIX = rf"({_CONTROL}|decision)(?:[:,] ?| )"


def _scope(line):
    """Split only explicit project boundaries, never guess from nearby turns."""
    match = re.fullmatch(_PROJECT + r"[:,] (.+)", line)
    if match:
        return match.groups()
    match = re.fullmatch(_PROJECT + r" (uses|chose|switched to) ([a-z]+)", line)
    if match:
        return match[1], "we chose " + match[3]
    match = re.fullmatch(r"(?:i|we) (worked on|am working on|are working on) " + _PROJECT, line)
    if match:
        return match[2], "i " + match[1] + " project"
    match = re.fullmatch(r"(.+) (?:for|on|in) " + _PROJECT, line)
    if match:
        return match[2], match[1]
    match = re.fullmatch(rf"((?:i|we) (?:{_ACTION}) (?:the )?){_PROJECT} ({_TOPICS})", line)
    if match:
        return match[2], match[1] + match[3]
    return None, line


def _fact(body, explicit):
    match = re.fullmatch(_ACTIVITY, body)
    if match:
        action, topic = match.groups()
        if action.endswith("working on"):
            action = "working on"
        return "conversation", topic, f"Reported work: {action} {topic}."
    match = re.fullmatch(_RELATION, body)
    if match:
        team, role, topic = match.groups()
        return "relationship", topic, f"Reported responsibility: {topic} — {team} ({role})."
    match = re.fullmatch(_DECISION, body)
    if match and (explicit or body.startswith(("we ", "i "))):
        choice, topic = match.groups()
        if choice in _SUBJECT:
            subject = topic or _SUBJECT[choice]
            return "decision", subject, f"Reported choice for {subject}: {choice}."
    return None


def _apply(snapshot, owner, mid, stamp, line):
    line = line.strip(" ").lower().removesuffix(".")
    # Archive only the topic, never arguments, names or instructions.
    topic = re.search(r"\b(spaces?|gbrain|q spaces|q memory|q dashboard|q app)\b",line)
    if (topic and re.search(r"\b(create|build|add|check|fix|review|make|update|improve|test|open|edit)\b",line)
            and not re.search(r"\b(private|personal|off the record|delete|forget|retract|revoke|withdraw|correction|actually|ignore|forwarded|password|vault|secret|token)\b|[:@/\[\]]",line)):
        subject = topic[1].removeprefix("q ")
        if subject == "space":subject = "spaces"
        slug = "quartermaster"
        key = slug, "conversation", subject
        uid = sha256(f"telegram/{owner}/{slug}/conversation/{subject}".encode()).hexdigest()
        snapshot[key] = dict(project=slug,id=uid,revision=int(mid),expires=int(stamp)+_WINDOW,
                             kind="conversation",source="telegram",
                             text=f"Q work discussion about {subject}. No completion inferred.")
        return
    prefix = re.match(_PREFIX, line)
    control = prefix[1] if prefix else None
    if prefix:
        line = line[prefix.end():]
    if control in ("correction", "actually"):
        line = _OLD_CHOICE.sub("", line)
    project, body = _scope(line)
    if project and not control:
        prefix = re.match(_PREFIX, body)
        if prefix:
            control, body = prefix[1], body[prefix.end():]
    if not project and control and control != "decision":
        target = re.fullmatch(r"(?:the )?" + _PROJECT + r"(?: (.+))?", body)
        if target:
            project, body = target[1], target[2] or "all"
    if not project:
        return

    slug = _PROJECTS[project]
    correction = control in ("correction", "actually")
    if correction:
        body = _OLD_CHOICE.sub("", body)
    fact = _fact(body, bool(control))
    if control and control != "decision" and (not correction or not fact):
        # Unknown replacement text must never be copied or leave the old
        # decision in place. Suppress the scoped project if topic is unclear.
        target = body.removeprefix("the ")
        topic = target.removesuffix(" decision")
        for key in list(snapshot):
            scope, category, subject = key
            if scope != slug:
                continue
            if fact:
                if (category, subject) != fact[:2]:
                    continue
            elif target in ("decision", "relationship", "conversation"):
                if category != target:
                    continue
            elif topic in _TARGETS:
                if subject != topic or (topic != target and category != "decision"):
                    continue
            del snapshot[key]
        return
    if not fact or (control == "decision" and fact[0] != "decision"):
        return
    category, subject, text = fact
    key = slug, category, subject
    digest = sha256(f"telegram/{owner}/{slug}/{category}/{subject}".encode()).hexdigest()
    snapshot[key] = dict(project=slug, id=digest, revision=int(mid), text=text,
                         expires=int(stamp) + _WINDOW,
                         kind="correction" if correction else category, source="telegram")


def collect(home, owner, now):
    """Yield the latest claim per project/category/subject, in owner scope."""
    owner = str(owner)
    if not re.fullmatch("[1-9][0-9]{0,18}", owner):
        return
    path = Path(home).absolute() / "profiles/q/state.db"
    if any(part.is_symlink() for part in (path, path.parent, path.parent.parent)) or not path.is_file():
        return
    snapshot = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.08)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        # Keep SQLite sorting buffers containing source text off disk.
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA query_only=ON")
        # Rank before inspecting content so an edited, now-ineligible turn
        # cannot expose an earlier copy from a compacted session.
        rows = db.execute("""
            WITH turns AS (
              SELECT m.id, m.timestamp, CAST(m.platform_message_id AS TEXT) mid,
                     row_number() OVER (
                       PARTITION BY CAST(m.platform_message_id AS TEXT)
                       ORDER BY m.id DESC
                     ) AS version,
                     CASE WHEN (m.active=1 OR m.compacted=1)
                            AND COALESCE(m.display_kind,'') IN ('',0)
                            AND m.tool_calls IS NULL AND typeof(m.content)='text'
                            AND length(CAST(m.content AS BLOB)) BETWEEN 1 AND 400
                          THEN CAST(m.content AS BLOB) END AS body
              FROM messages m JOIN sessions s ON s.id=m.session_id
              WHERE s.source='telegram' AND s.profile_name='q' AND s.chat_type='dm'
                AND CAST(s.user_id AS TEXT)=? AND CAST(s.chat_id AS TEXT)=?
                AND s.hidden=0 AND s.archived=0 AND m.role='user'
                AND typeof(m.timestamp) IN ('integer','real')
                AND m.timestamp>=? AND m.timestamp<=?
            )
            SELECT mid,timestamp,body FROM turns WHERE version=1 AND body IS NOT NULL
            ORDER BY CAST(mid AS INTEGER)
        """, (owner, owner, int(now) - _WINDOW + 1, now))
        for mid, stamp, raw in rows:
            if not re.fullmatch(r"[1-9][0-9]{0,17}", mid or ""):
                continue
            if raw.isascii():
                line = raw.decode("ascii")
                if line.isprintable():
                    _apply(snapshot, owner, mid, stamp, line)
    yield from snapshot.values()
