"""Offline tests with synthetic records, no installed adapter or vault required."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest


script = Path(__file__).resolve().parents[1] / "deploy/q_brain_notes.py"
spec = importlib.util.spec_from_file_location("notes", script)
notes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notes)


class Notes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "60 Brain"
        self.projects = self.root / "10 Projects"
        self.projects.mkdir(parents=True)

    def save(self, text="Release checks passed.", project="Q", source="Codex",
             kind="outcome", topics=(), extra="", detail=None, key=None):
        details = {"changes": detail} if detail else {}
        payload = key or "2026-01-03" + project + kind + text + json.dumps(details, sort_keys=True)
        uid = hashlib.sha256((source + "|" + payload).encode()).hexdigest()[:16]
        directory = self.projects / project / (kind.title() + "s") / "2026-01"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"2026-01-03 102030 {source} {uid}.md"
        body = f"# {project} · {kind.title()}\n\n{text}"
        if detail:
            body += "\n\n## What changed\n\n" + detail
        path.write_text(
            f"---\nsource: {source}\ncreated: 2026-01-03T10:20:30.123456+00:00\n"
            f"project: {json.dumps(project)}\nkind: {kind}\ntopics: {json.dumps(topics)}\n"
            f"tags: [brain/record, brain/{kind}]\n{extra}---\n\n{body}\n\n"
            "## Connections\n\n[[Unrelated]]\n- [[Other]] — private excerpt\n", encoding="utf8")
        return path

    def rows(self, projects=None):
        return list(notes.collect(self.root, 1800000000, projects))

    def test_summary_only_and_stability(self):
        path = self.save(detail="Build № 2 passed.", topics=["Testing"])
        before = path.read_bytes()
        row, = self.rows()
        self.assertEqual(row, dict(project="quartermaster", source="codex", kind="outcome",
                                   id=path.stem[-16:], text="Release checks passed.",
                                   revision=1767435630123456, expires=None))
        self.assertEqual(self.rows(), [row])
        self.assertEqual(before, path.read_bytes())

    def test_scope(self):
        self.save(project="Jarvis", kind="finding")
        self.save(project="Jarvis Personal Agent", kind="decision")
        self.save(project="Formula Works", source="Hermes", extra="expires: 1800000001\n")
        for project in ("Personal goals", "Health", "Q private", "Formula Works Archive", ".Q"):
            self.save(project=project)
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(len(self.rows(["quartermaster"])), 2)
        row, = self.rows("formula-works")
        self.assertEqual((row["source"], row["expires"]), ("hermes", 1800000001))
        self.assertEqual(self.rows([]), [])
        self.assertEqual(self.rows(["Health"]), [])

    def test_privacy(self):
        for text in ("Auto-summary of changes", "User: hello Assistant: hi",
                     "raw transcript", "Off the record", "API_KEY=example",
                     "ghp_abcdefghijk", "Password reset", "alice@example.invalid",
                     "ACCESS_TOKEN=example", "Read .env", "Heart rate report", "Personal plans", "https://example.invalid",
                     "private message", "key in ~/.ssh", "One\nTwo", "Hidden\u200bvalue"):
            self.save(text)
        self.save("Auto", topics=["Auto summary"])
        self.save("Digest", topics=["Unverified"])
        self.save("Withdrawn update", topics=["Superseded"])
        self.save("Regular", detail="Confidential")
        self.save("Activity", key="activity-123")
        self.save("Handwritten", source="Saakar")
        self.save("Other", kind="idea")
        self.save("word " * 130 + "a")
        self.assertEqual(self.rows(), [])
        self.save("word " * 129 + "words")
        self.assertEqual(len(self.rows()[0]["text"]), 650)

    def test_invalid(self):
        for n, extra in enumerate(("source: Codex\n", "private: true\n", "expires: never\n",
                                   "supersedes: invalid\n", "deleted: true\n")):
            self.save(str(n), extra=extra)
        self.save("broken").write_bytes(b"\xff")
        self.save("large").write_bytes(b"x" * 48001)
        path = self.save()
        path.write_text(path.read_text().replace("passed", "failed"))
        self.assertEqual(self.rows(), [])

    def test_hidden_and_symlinks(self):
        path = self.save()
        hidden = path.parent / ".hidden"
        hidden.mkdir()
        target = path.rename(hidden / path.name)
        path.symlink_to(target)
        project = self.projects / "Jarvis"
        self.save(project="Jarvis")
        project.symlink_to(project.rename(self.root / "outside"), target_is_directory=True)
        self.assertEqual(self.rows(), [])

    def test_hard_links_and_duplicate_identity(self):
        path = self.save()
        os.link(path, self.root / "alias.md")
        self.assertEqual(self.rows(), [])
        path = self.save("Ambiguous")
        copy = path.with_name(path.name.replace("102030", "102031"))
        copy.write_text(path.read_text().replace("10:20:30", "10:20:31"))
        self.assertEqual(self.rows(), [])

    def test_supersession(self):
        old = self.save(kind="decision").stem[-16:]
        other = self.save("Keep this.", project="Jarvis").stem[-16:]
        new = self.save("Use v2.", project="Jarvis", source="Hermes", kind="correction",
                        topics=["Supersedes " + old]).stem[-16:]
        self.save("Different project.", project="Formula Works", extra=f"supersedes: {other}\n")
        self.assertEqual({r["id"] for r in self.rows("quartermaster")}, {new, other})
        self.save("Use v3.", kind="correction", extra=f"supersedes: {new}\nexpires: 1800000000\n")
        self.assertEqual([r["id"] for r in self.rows("quartermaster")], [other])


if __name__ == "__main__":
    unittest.main()
