"""Synthetic offline checks for the owner-approved projection."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

script = Path(__file__).resolve().parents[1] / "deploy/q_brain_project.py"
spec = importlib.util.spec_from_file_location("projection", script)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class Projection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "approved"
        self.out = self.root / "output"
        self.src.mkdir()
        self.out.mkdir()

    def note(self, id="a", text="Example", **options):
        fields = dict(project="p01", id=id, revision=1, owner_approved="true", sensitive="false")
        fields.update(options)
        header = "".join(f"{k}: {v}\n" for k, v in fields.items())
        path = self.src / f"source-{len(list(self.src.iterdir()))}.md"
        path.write_text(f"---\n{header}---\n{text}\n", encoding="utf-8")
        return path

    def build(self):
        return app.build(self.src, self.out, now=100)

    def cli(self):
        return subprocess.run([sys.executable, "-B", str(script), str(self.src), str(self.out)],
                              capture_output=True, text=True)

    def test_cli_and_stable_provenance(self):
        source = self.note(text="Blue ✓", expires=9000000000)
        before = source.read_bytes()
        proc = self.cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(source.read_bytes(), before)
        manifest = json.loads((self.out / "manifest.json").read_text())
        slug, = manifest
        self.assertRegex(slug, r"^notes/[a-f0-9]{32}$")
        self.assertEqual(manifest[slug], dict(project="p01", id="a", revision="1",
                                             text="Blue ✓", expires=9000000000))
        self.assertEqual((self.out / (slug + ".md")).read_text(), "# Project note\n\nBlue ✓\n")
        for path in [self.out, *self.out.rglob("*")]:
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.note(revision=10, text="New")
        self.note(revision=2, text="Other")
        self.out = self.root / "fresh"
        self.assertEqual(self.build(), {slug: dict(project="p01", id="a", revision="10",
                                                   text="New", expires=None)})

    def test_corrections_expiry_and_tombstones(self):
        self.note("c", "expired", supersedes="b", expires=100)
        self.note("b", "old", supersedes="a")
        self.note("a", "older")
        self.note("a", "other project", project="p02")
        self.note("d", "", revision=2, deleted="true")
        self.note("d", "deleted")
        self.note("d", "attempted revival", revision=3)
        self.note("e", "original")
        self.note("e", "expired edit", revision=2, expires=99)
        self.note("f", "original")
        self.note("g", "replacement", supersedes="f", expires=101)
        self.assertCountEqual([v["text"] for v in self.build().values()],
                              ["other project", "replacement"])
        self.assertEqual(len(list((self.out / "notes").iterdir())), 2)

    def test_withdrawal_never_falls_back(self):
        self.note("a")
        self.note("a", revision=2, owner_approved="false")
        self.note("b", sensitive="true")
        self.note("c", expires=0)
        self.assertEqual(self.build(), {})
        self.assertEqual(list((self.out / "notes").iterdir()), [])
        self.assertEqual(json.loads((self.out / "suggestions.json").read_text()), [])

    def test_local_suggestions_only(self):
        self.note("a", "Same text")
        self.note("b", "Same  text")
        self.note("c", "Same text", project="p02")
        self.note("d", "Same text", sensitive="true")
        manifest = self.build()
        self.assertEqual(len(manifest), 3)
        self.assertEqual(json.loads((self.out / "suggestions.json").read_text()),
                         [[s for s, v in manifest.items() if v["project"] == "p01"]])

    def test_reject_invalid_snapshot_before_writing(self):
        path = self.note()
        valid = path.read_text()
        for bad in ("no header", valid.replace("sensitive: false\n", ""),
                    valid.replace("owner_approved: true\n", ""),
                    valid.replace("true", "yes"), valid.replace("id: a", "id: ../a"),
                    valid.replace("id: a", "id: a\nid: b"), valid.replace("revision: 1", "revision: -1"),
                    valid.replace("id: a", "id: a\nexpires: tomorrow"),
                    valid + "password: synthetic", valid + "![asset](test.png)"):
            with self.subTest(case=bad):
                path.write_text(bad)
                with self.assertRaises(ValueError):
                    self.build()
                self.assertFalse(any(self.out.iterdir()))
        path.write_text(valid)
        self.note(text="conflicting body")
        with self.assertRaises(ValueError):
            self.build()

    def test_paths_and_no_overwrite(self):
        path = self.note()
        link = self.src / "link.md"
        link.symlink_to(path)
        with self.assertRaises(ValueError):
            self.build()
        link.unlink()
        alias = self.root / "alias"
        alias.symlink_to(self.out)
        for output in (alias, self.src, self.src / "child"):
            with self.assertRaises(ValueError):
                app.build(self.src, output)
        sentinel = self.out / "existing"
        sentinel.write_text("keep")
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(sentinel.read_text(), "keep")

    def test_cli_redacts_failures(self):
        self.note(text="token: synthetic-value")
        proc = self.cli()
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("synthetic-value", proc.stdout + proc.stderr)
        self.assertFalse(any(self.out.iterdir()))


if __name__ == "__main__":
    unittest.main()
