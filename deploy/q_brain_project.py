"""Build a disposable, owner-only snapshot. No network, importer or source writes.

    python3 deploy/q_brain_project.py approved/ empty-output/

Use a dedicated, trusted, flat directory of UTF-8 .md files. Example file:

    ---
    project: p01
    id: n02
    revision: 1
    owner_approved: true
    sensitive: false
    supersedes: n01
    expires: 2000000000
    ---
    Use the blue prototype for the next review.

Use opaque project and source IDs (1-64 ASCII letters, digits, underscores
or hyphens, starting with a letter or digit). The first five fields are
required. Flags are literal true or false. Only owner_approved: true with
sensitive: false permits publication. Use plain key: value lines without
YAML quoting, comments or nesting.
Revision is a positive increasing integer per (project, id), exported as a
decimal string. Optional expires is Unix seconds. Optional supersedes names
one older ID in the same project. To retire n02 add another record with its
ID, a higher revision, deleted: true and no body. Keep correction records and
tombstones in every input snapshot. Retired IDs cannot be reused. Expiry or
withdrawal never restores an older version. No state survives between builds.

Approval is a human review of the entire note in a protected export folder.
Never include secrets, personal data, transcripts or attachments. The checks
below cannot classify arbitrary prose. Import only notes/ into a fresh index.
Keep manifest.json and suggestions.json private and local. Manifest keys
are extensionless notes/<digest> slugs, each mapping to project, id, revision,
text and expires (integer or null). Recheck expiry at read time. Suggestions
are arrays of slugs with matching text within one project for manual review.
No notes are merged.
Discard incomplete builds and replace old snapshots and indexes together.
"""
import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import time


_REQUIRED = {"project", "id", "revision", "owner_approved", "sensitive"}
_ALLOWED = _REQUIRED | {"expires", "deleted", "supersedes"}
# Backstop for accidental inclusion even in an explicitly approved file.
_RESTRICTED = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----|\b(?:password|passcode|otp|api[_ -]?key|"
    r"secret|token)\s*[:=]|\bbearer\s+\S+|\b(?:sk-|ghp_|github_pat_)\S{10,}|"
    r"!\[|\bfile://|\x00", re.I)


def _record(path):
    if path.is_symlink() or not path.is_file() or path.suffix != ".md":
        raise ValueError("expected only regular Markdown files")
    with path.open(encoding="utf-8") as stream:
        if stream.readline() != "---\n":
            raise ValueError("missing header")
        fields = {}
        for line in stream:
            if line.rstrip("\n") == "---":
                break
            key, sep, value = line.rstrip("\n").partition(": ")
            if not sep or key not in _ALLOWED or key in fields:
                raise ValueError("invalid or duplicate field")
            fields[key] = value
        else:
            raise ValueError("unterminated header")
        if not _REQUIRED <= fields.keys():
            raise ValueError("incomplete header")
        for key in ("project", "id", "supersedes"):
            if key in fields and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", fields[key]):
                raise ValueError("invalid identifier")
        if fields.get("supersedes") == fields["id"]:
            raise ValueError("self correction")
        if not re.fullmatch(r"[1-9][0-9]{0,17}", fields["revision"]):
            raise ValueError("invalid revision")
        if "expires" in fields and not re.fullmatch(r"0|[1-9][0-9]{0,11}", fields["expires"]):
            raise ValueError("invalid expiry")
        for key in ("owner_approved", "sensitive", "deleted"):
            if key in fields and fields[key] not in ("true", "false"):
                raise ValueError("invalid flag")
        approved = fields["owner_approved"] == "true" and fields["sensitive"] == "false"
        body = stream.read().strip() if approved and fields.get("deleted") != "true" else None
        return fields, body


def _write(path, content):
    with path.open("x", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(content)


def build(source, output, *, now=None):
    """Return the manifest. Publish it last, after validating the entire snapshot."""
    source, output = Path(source), Path(output)
    if source.is_symlink() or output.is_symlink() or not source.is_dir():
        raise ValueError("expected real directories")
    src, dst = source.resolve(), output.resolve()
    if src == dst or src in dst.parents or dst in src.parents:
        raise ValueError("directories must be disjoint")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("output must be empty")

    latest, seen, retired = {}, set(), set()
    for path in source.iterdir():
        fields, body = _record(path)
        project, note_id = fields["project"], fields["id"]
        key = (project, note_id)
        revision = int(fields["revision"])
        if (key, revision) in seen:
            raise ValueError("ambiguous source revision")
        seen.add((key, revision))
        # Apply suppressions across ALL revisions before filtering visibility.
        if fields.get("deleted") == "true":
            retired.add(key)
        if "supersedes" in fields:
            retired.add((project, fields["supersedes"]))
        if key not in latest or revision > int(latest[key]["revision"]):
            latest[key] = dict(project=project, id=note_id, revision=fields["revision"],
                               text=body, expires=int(fields["expires"]) if "expires" in fields else None)

    now = time.time() if now is None else now
    manifest = {}
    groups = defaultdict(list)
    for key, record in sorted(latest.items()):
        body, expiry = record["text"], record["expires"]
        if key in retired or body is None or (expiry is not None and expiry <= now):
            continue
        if not body or _RESTRICTED.search(body):
            raise ValueError("empty or restricted note")
        digest = hashlib.sha256("\0".join(key).encode()).hexdigest()
        slug = "notes/" + digest[:32]
        if slug in manifest:
            raise ValueError("slug collision")
        manifest[slug] = record
        groups[key[0], " ".join(body.split())].append(slug)

    suggestions = [group for group in groups.values() if len(group) > 1]
    output.mkdir(mode=0o700, exist_ok=True)
    output.chmod(0o700)
    (output / "notes").mkdir(mode=0o700)
    for slug, record in manifest.items():
        _write(output / (slug + ".md"), "# Project note\n\n" + record["text"] + "\n")
    _write(output / "suggestions.json", json.dumps(suggestions) + "\n")
    _write(output / "manifest.json", json.dumps(manifest, sort_keys=True) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source")
    parser.add_argument("output")
    args = parser.parse_args()
    try:
        result = build(args.source, args.output)
    except (OSError, ValueError):
        parser.exit(1, "Projection failed. Check the approved files and empty destination.\n")
    print(f"Projected {len(result)} notes.")
