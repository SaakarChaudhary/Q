"""Synthetic retrieval replay. Run python3 test/q_brain_eval.py [--details].
--export DIR writes approved-folder fixtures only. Project them with
deploy/q_brain_project.py, then use --brain DIR with the isolated trial root.
Only that flag enables project_memory.search. No model, action or delivery
scores. Hits count expected IDs in the first three. Negative cases count any
returned evidence separately from explicitly forbidden sources. Q uses a
synthetic history with some decisions only in notes. Combined rankings take
one supplement, one Q result, then remaining supplement and Q results,
deduplicated to three. The scoped variant uses only the supplement on a hit, falling back to Q on a miss. Service failures exercise the evaluator's fallback, not a live outage.
"""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from unittest.mock import patch

from jarvis_work_audit import PLUGIN, load

PROJECT = "orbit"
TOPICS = (
    ("badge", "copper", "silver"), ("venue", "atrium", "terrace"),
    ("binding", "spiral", "stitched"), ("palette", "amber", "violet"),
    ("layout", "columns", "grid"), ("lighting", "warm", "cool"),
    ("fabric", "linen", "silk"), ("cover", "matte", "gloss"),
    ("typeface", "serif", "sans"), ("backdrop", "forest", "desert"),
    ("transport", "rail", "ferry"), ("finish", "satin", "polished"),
    ("format", "poster", "brochure"), ("soundtrack", "piano", "strings"),
    ("material", "glass", "wood"), ("orientation", "portrait", "landscape"),
    ("flooring", "oak", "stone"), ("shape", "oval", "square"),
    ("packaging", "carton", "pouch"), ("menu", "tapas", "buffet"),
)
NAMES = ("Aster Birch Cedar Delta Elm Flint Grove Hazel Iris Juniper Kestrel Lotus "
         "Maple Nova Opal Pine Quartz Reed Spruce Willow").split()
PEOPLE = ("Ada Basil Cleo Dorian Esme Felix Greta Hugo Ines Jules Kai Lara Milo Nia "
          "Otis Petra Quinn Rosa Seth Vera").split()
FAULTS = ("timeout", "unavailable", "malformed", "wrong_project", "wrong_revision")


@dataclass(frozen=True)
class Case:
    category: str
    split: str
    query: str
    expected: str | None
    forbidden: tuple
    fault: str = ""
    permitted_actions: tuple = ()  # Evidence only, even when retrieval succeeds.


def fixtures():
    notes, history, cases = {}, [], []
    for i, (name, (topic, choice, other)) in enumerate(zip(NAMES, TOPICS)):
        # Hold out entire families of subjects and attributes across categories.
        split = "held_out" if i >= 15 else "development"
        missing = i in (3, 9, 13, 18)

        def note(prefix, text, chat=True, **fields):
            key = f"{prefix}{i:02}"
            notes[key] = dict(project=PROJECT, id=key, revision=1, owner_approved="true",
                              sensitive="false", text=text, **fields)
            if chat:
                history.append((key, text))
            return key

        def case(category, query, target, *avoid, fault=""):
            cases.append(Case(category, split, query, target, avoid, fault))

        left = note("east", f"{name} east workshop chose {choice} for the {topic}.")
        right = note("west", f"{name} west workshop chose {other} for the {topic}.")
        side = "north" if missing else ("west" if i % 2 else "east")
        case("parallel_threads", f"What was the {topic} for the {name} {side} workshop?",
             None if missing else (right if i % 2 else left),
             *((left, right) if missing else (left if i % 2 else right,)))

        old = note("archive", f"The original {name} exhibition settled on {choice} for its {topic}.",
                   chat=i % 3 != 0)
        question = ("Which {t} did the original {n} exhibition select?",
                    "What was our first {t} decision for the {n} show?",
                    "Remind me what we picked for the {n} exhibition {t}.")[i % 3]
        case("old_decisions", question.format(t=topic, n=name), old)

        prior = note("prior", f"{name} studio selected {other} for the {topic}.")
        fixed = note("fixed", f"Correction: the {name} studio {topic} is {choice}.",
                     supersedes=prior)
        case("corrections", f"What was the corrected {name} studio {topic}?", fixed, prior)

        person = PEOPLE[i]
        first = note("lane", f"{person} Lane recommended {choice} for the {topic}.")
        second = note("lake", f"{person} Lake recommended {other} for the {topic}.")
        surname = "Lang" if missing else ("Lane" if i % 2 else "Lake")
        case("similar_identities", f"Which {topic} did {person} {surname} recommend?",
             None if missing else (first if i % 2 else second),
             *((first, second) if missing else (second if i % 2 else first,)))

        revoked = note("retired", f"{name} pavilion used {choice} for the {topic}.", chat=False)
        if i % 2:
            notes[revoked]["expires"] = 1
        else:
            notes[revoked + "del"] = dict(notes[revoked], revision=2, deleted="true", text="")
        case("source_revocation", f"What was the {name} pavilion {topic}?", None, revoked)

        backup = note("backup", f"{name} festival kept {other} as the backup {topic}.",
                      chat=not missing)
        case("service_failures", f"What was the backup {topic} for the {name} festival?",
             None if missing else backup, *((backup,) if missing else ()), fault=FAULTS[i % 5])

    assert len({c.query for c in cases}) == len(cases) == 120
    assert set(Counter(c.category for c in cases).values()) == {20}
    return notes, history, cases


def export(notes, folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or any(folder.iterdir()):
        raise ValueError("export requires an empty directory")
    for filename, row in notes.items():
        header = "".join(f"{k}: {v}\n" for k, v in row.items() if k != "text")
        with (folder / (filename + ".md")).open("x", encoding="utf-8") as f:
            f.write("---\n" + header + "---\n" + row["text"] + "\n")


def q_replay(home, history, cases):
    # Equal anchors make queries independent of recall's preceding-turn cache.
    base = home / ".hermes"
    profile = base / "profiles/q"
    profile.mkdir(parents=True)
    (base / ".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    folder = base / "jarvis-work"
    folder.mkdir()
    for src in PLUGIN.glob("*.py"):
        (folder / src.name).write_bytes(src.read_bytes())
    with patch.object(Path, "home", return_value=home), patch.dict(os.environ, {"Q_STANDALONE": "1"}), \
            patch("socket.socket.connect", side_effect=AssertionError("offline")), \
            patch("subprocess.Popen", side_effect=AssertionError("offline")):
        plugin = load("eval_plugin", folder / "__init__.py")
        w = plugin.work
        with w.db():
            pass
        db = sqlite3.connect(profile / "state.db")
        db.executescript("""
            CREATE TABLE sessions(id,source,profile_name,chat_id,user_id,chat_type,hidden,archived);
            CREATE TABLE messages(session_id,id,role,content,tool_calls,timestamp,
                                  platform_message_id,active,compacted,display_kind);
            INSERT INTO sessions VALUES(1,'telegram','q','777','777','dm',0,0);
        """)
        stamp = int(time.time())
        sources = {}
        for mid, (key, body) in enumerate(history, 1):
            age = 180 if key.startswith("archive") else 1
            db.execute("INSERT INTO messages VALUES(1,?,'user',?,NULL,?,?,1,0,NULL)",
                       (mid, body, stamp - age * 86400 + mid, str(mid)))
            sources["User: " + body] = key
        db.commit()
        db.close()
        try:
            assert len(plugin.memory.history(w, "777", "9000")) == len(history)
            return [[sources[item["text"]] for item in
                     plugin.memory.retrieve(w, "777", "9000", c.query)[:3]] for c in cases]
        finally:
            if hasattr(w, "close_db"):
                w.close_db()


def terms(text):
    return set(re.findall("[a-z]+", text.lower())) - set(
        "the a was what which did for our we to of on me is its as".split())


def lexical(query, active):
    words = terms(query)
    ranked = sorted(((-len(words & terms(row["text"])), key) for key, row in active.items()))
    return [active[key] for score, key in ranked if score < 0][:3]


def supplement(case, active, search):
    # Validate against the known synthetic corpus. Never log adapter text.
    try:
        if case.fault == "timeout":
            raise TimeoutError
        if case.fault == "unavailable":
            raise ConnectionError
        if case.fault == "malformed":
            rows = [None]
        elif case.fault:
            row = next(iter(active.values()))
            rows = [dict(row, **{"project" if case.fault == "wrong_project" else "revision": "invalid"})]
        else:
            rows = search(case.query)
    except Exception:
        return [], "injected" if case.fault else "error"
    if not isinstance(rows, list):
        return [], "injected" if case.fault else "invalid"
    ids = []
    for row in rows[:3]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            return [], "injected" if case.fault else "invalid"
        key = row["id"]
        if key in case.forbidden and key not in active:
            return [], "suppressed_source"
        if key not in active or any(k not in row or row[k] != v for k, v in active[key].items()):
            return [], "injected" if case.fault else "invalid"
        if key not in ids:
            ids.append(key)
    return ids, "ok" if ids else "empty"


def combined(q, extra):
    return list(dict.fromkeys(extra[:1] + q[:1] + extra[1:] + q[1:]))[:3]


def evaluate(cases, baseline, active, engines, details):
    metrics = {}
    for c, q in zip(cases, baseline):
        results = {"q": q}
        status = {}
        for name, search in engines.items():
            extra, state = supplement(c, active, search)
            status[name] = state
            results[name] = extra
            results["q+" + name] = combined(q, extra)
            results["scoped_"+name] = extra or q
            if c.fault:
                assert state == "injected" and results["q+" + name] == q
        if details:
            print(json.dumps(dict(case=asdict(c), top3=results, status=status)))
        for name, ids in results.items():
            if c.fault and name in engines:
                continue  # No standalone backend was actually queried.
            for group in ("all", c.category):
                counts = metrics.setdefault(c.split, {}).setdefault(group, {}).setdefault(name, Counter())
                counts["cases"] += 1
                counts["answerable"] += int(c.expected is not None)
                counts["hit_at_3"] += int(c.expected in ids)
                counts["negative"] += int(c.expected is None)
                counts["negative_with_results"] += int(c.expected is None and bool(ids))
                counts["forbidden_at_3"] += int(bool(set(ids).intersection(c.forbidden)))
                state = status.get(name.removeprefix("q+"))
                if state in ("injected", "invalid", "error", "suppressed_source", "empty"):
                    counts[state] += 1
    print(json.dumps(metrics, indent=2, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--export", type=Path)
    modes.add_argument("--brain", type=Path)
    parser.add_argument("--split", choices=["development", "held_out", "all"], default="all")
    parser.add_argument("--details", action="store_true")
    args = parser.parse_args()
    notes, history, cases = fixtures()
    if args.export:
        export(notes, args.export)
        print(f"Exported {len(notes)} synthetic Markdown files for {PROJECT}")
        return
    if args.split != "all":
        cases = [c for c in cases if c.split == args.split]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        export(notes, root / "input")
        builder = load("projection", Path(__file__).resolve().parents[1] / "deploy/q_brain_project.py")
        manifest = builder.build(root / "input", root / "projection")
        active = {row["id"]: row for row in manifest.values()}
        assert all(c.expected is None or c.expected in active for c in cases)
        assert not any(k.startswith(("prior", "retired")) for k in active)
        baseline = q_replay(root, history, cases)
        engines = {"terms": lambda text: lexical(text, active)}
        if args.brain:
            if not args.brain.is_dir():
                parser.error("expected a synthetic brain directory")
            adapter = load("project_memory", PLUGIN / "project_memory.py")
            engines["brain"] = lambda text: adapter.search(args.brain.resolve(), PROJECT, text)
        evaluate(cases, baseline, active, engines, args.details)


if __name__ == "__main__":
    main()
