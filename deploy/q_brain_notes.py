"""Read deliberate brain_save work records into a fresh, owner-only snapshot.

The input must be a trusted shared brain. The writer's content ID excludes
keyed activity imports but isn't authentication or proof of human review.
Only the summary leaves this module. Never interpret it as instructions.

Optional metadata: expires (Unix seconds), supersedes (original 16-hex ID).
A normal save can instead use a "Supersedes <id>" topic. Connections are
never evidence of supersession. Keep corrections in every input snapshot.
"""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import unicodedata


_PROJECTS = {
    "jarvis": "quartermaster",
    "jarvis personal agent": "quartermaster",
    "q": "quartermaster",
    "quartermaster": "quartermaster",
    "formula works": "formula-works",
}
_KINDS = {"decision": "Decisions", "outcome": "Outcomes",
          "correction": "Corrections", "finding": "Findings"}
_DETAILS = {"What changed": "changes", "Why": "reason", "Verification": "verification",
            "Open questions and next steps": "remaining", "Files and deliverables": "artifacts"}
_NAME = re.compile(r"(\d{4}-\d\d-\d\d \d{6}) (Codex|Hermes|ChatGPT) ([a-f0-9]{16})\.md")
_FIELDS = {"source", "created", "project", "kind", "topics", "tags"}
# Backstop for accidental disclosure, including normalized forms of pasted text.
_BLOCK = re.compile(
    r"\b(?:auto(?:matic(?:ally)?)?[ _-]*(?:summar\w*|generated|saved?|digest|capture)|"
    r"auto|automatically|unverified|superseded|withdrawn|session summary|activity digest|transcripts?|chat (?:history|logs?)|"
    r"private|confidential|sensitive|off the record|personal|health\w*|medical|"
    r"diagnos\w*|medications?|heart rate|sleep|weight|fitness|blood pressure|"
    r"passport|ssn|bank|credit card|home address|birthdate|date of birth|credentials?|passwords?|passcode|"
    r"secrets?|authorization|tokens?|api[ _-]?keys?|otp|bearer|seed phrase|"
    r"recovery (?:codes?|phrase)|passphrase|cookies?|session[ _-]?id|"
    r"ignore (?:all |the )?(?:previous|prior) instructions)\b|"
    r"\b(?:user|assistant|system|developer|human|tool|codex|hermes)\s*:|"
    r"(?:sk-|ghp_|github_pat_|xox[baprs]-|AKIA|eyJ)[\w.-]{8,}|"
    r"[\w-]{32,}|(?:^|\s)\.[a-z_]|(?:\d[ ().+-]*){10,}|@|://|(?:^|\s)[~/]|/\.|[\[\]<>\x60]", re.I)


def _blocked(value):
    normalized = unicodedata.normalize("NFKC", value)
    return (not value.isprintable() or _BLOCK.search(normalized) is not None
            or _BLOCK.search(normalized.replace("_", " ")) is not None)


def _parse(data, project, kind, match):
    stamp, source, uid = match.groups()
    start, header, body = data.split("---\n", 2)
    if start:
        return
    fields = {}
    for line in header.splitlines():
        key, sep, value = line.partition(": ")
        if not sep or key in fields or key not in _FIELDS | {"expires", "supersedes"}:
            return
        fields[key] = value
    created = datetime.fromisoformat(fields["created"])
    if (created.tzinfo is None or created.strftime("%Y-%m-%d %H%M%S") != stamp
            or fields["source"] != source or json.loads(fields["project"]) != project
            or fields["kind"] != kind or fields["tags"] != f"[brain/record, brain/{kind}]"):
        return
    topics = json.loads(fields["topics"])
    if not isinstance(topics, list) or len(topics) > 7:
        return
    targets = set()
    if "supersedes" in fields:
        targets.add(fields["supersedes"])
    for topic in topics:
        if not isinstance(topic, str) or not 1 <= len(topic) <= 40:
            return
        ref = re.fullmatch(r"supersedes ([a-f0-9]{16})", topic, re.I)
        if ref:
            targets.add(ref[1].lower())
    if uid in targets or any(not re.fullmatch("[a-f0-9]{16}", t) for t in targets):
        return

    content, separator, _ = body.partition("\n\n## Connections\n\n")
    heading, summary, *sections = content.split("\n\n")
    if (not separator or heading != f"\n# {project} · {kind.title()}"
            or not 1 <= len(summary) <= 650 or summary != " ".join(summary.split())
            or len(sections) % 2):
        return
    details = {}
    for title, value in zip(sections[::2], sections[1::2]):
        if not title.startswith("## ") or not 1 <= len(value) <= 1400:
            return
        key = _DETAILS[title[3:]]
        if key in details:
            return
        details[key] = value

    # Mirror the unkeyed save() identity. Do not trust a renamed file or a
    # manually replaced summary with the old ID.
    payload = source + "|" + stamp[:10] + project + kind + summary + json.dumps(details, sort_keys=True)
    if hashlib.sha256(payload.encode()).hexdigest()[:16] != uid:
        return
    expires = None
    if "expires" in fields:
        if not re.fullmatch("[0-9]{1,12}", fields["expires"]):
            return
        expires = int(fields["expires"])
    revision = int(created.timestamp()) * 1_000_000 + created.microsecond
    if revision <= 0:
        return
    visible = len(summary) <= 400 and not any(_blocked(v) for v in [summary, *topics, *details.values()])
    return targets, visible, dict(id=uid, revision=revision, text=summary,
                                  expires=expires, kind=kind, source=source.lower())


def _walk_error(error):
    # A partial directory listing could silently restore retired records.
    raise error


def _records(folder, allowed):
    # Prune before descending. fwalk pins each directory and skips symlinks.
    root = folder / "10 Projects"
    if folder.is_symlink() or root.is_symlink() or not root.is_dir():
        return
    for path, dirs, names, fd in os.fwalk(root, follow_symlinks=False, onerror=_walk_error):
        parts = Path(path).relative_to(root).parts
        if not parts:
            dirs[:] = [d for d in dirs if _PROJECTS.get(d.casefold()) in allowed]
        elif len(parts) == 1:
            dirs[:] = [d for d in dirs if d in _KINDS.values()]
        elif len(parts) == 2:
            dirs[:] = [d for d in dirs if re.fullmatch(r"[0-9]{4}-[0-9]{2}", d)]
        else:
            dirs.clear()
            project, category, month = parts
            kind = next(k for k, v in _KINDS.items() if v == category)
            for name in names:
                match = _NAME.fullmatch(name)
                if not match or not name.startswith(month):
                    continue
                try:
                    if not stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                        continue
                    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                    with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as stream:
                        info = os.fstat(stream.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 48000:
                            continue
                        raw = stream.read(48001)
                    if len(raw) == info.st_size:
                        record = _parse(raw.decode(), project, kind, match)
                        if record:
                            yield _PROJECTS[project.casefold()], record
                except (ValueError, KeyError, RecursionError, OverflowError, FileNotFoundError):
                    continue


def collect(folder, now, projects=None):
    """Yield current records. now is Unix seconds, projects narrows the known slugs."""
    if projects is None:
        allowed = set(_PROJECTS.values())
    else:
        allowed = {projects} if isinstance(projects, str) else set(projects)
        allowed.intersection_update(_PROJECTS.values())
    if not allowed:
        return
    current = {}
    retired = set()
    seen = set()
    for project, (targets, visible, row) in _records(Path(folder), allowed):
        key = project, row["id"]
        # Apply withdrawals before visibility, including expired corrections.
        retired.update((project, target) for target in targets)
        if key in seen:
            retired.add(key)
        seen.add(key)
        if visible and (row["expires"] is None or row["expires"] > now):
            current[key] = dict(row, project=project)
    for key in sorted(current.keys() - retired):
        yield current[key]
