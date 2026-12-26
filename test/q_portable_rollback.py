"""Offline portable installer regressions. All source and home data are synthetic."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class PortableRollback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.home = root / "home"
        self.h = self.home / ".hermes"
        self.q = self.h / "profiles/q"
        self.q.mkdir(parents=True)
        self.env = self.q / ".env"
        self.env.write_bytes(b"FIXTURE=original\n")
        self.env.chmod(0o640)
        (self.q / "config.yaml").write_bytes(b'{"display": {}}\n')
        (self.q / "SOUL.md").write_bytes(b"")
        (self.h / "untouched").write_bytes(b"keep")

        script = Path(__file__).resolve().parents[1] / "deploy/q_portable.py"
        spec = importlib.util.spec_from_file_location("portable_fixture", script)
        self.portable = importlib.util.module_from_spec(spec)
        self.addCleanup(os.umask, os.umask(0o077))
        spec.loader.exec_module(self.portable)
        plugin = root / "plugin"
        plugin.mkdir()
        (plugin / "behavior.md").write_text("Fixture behavior")
        (plugin / "work.py").write_text("# fixture\n")
        self.portable.PLUGIN = plugin
        self.portable.files = lambda: sorted(plugin.iterdir())
        self.enterContext(patch.object(self.portable, "print", create=True))
        if importlib.util.find_spec("yaml") is None:
            # The offline fixture only needs the JSON subset of YAML.
            codec = SimpleNamespace(safe_load=json.loads, safe_dump=lambda obj, **kw: json.dumps(obj))
            self.enterContext(patch.dict(sys.modules, yaml=codec))

    def snapshot(self):
        return {p.relative_to(self.home): (p.read_bytes(), p.stat().st_mode & 0o777)
                for p in self.home.rglob("*") if p.is_file() and "backups" not in p.parts}

    def install(self):
        self.portable.install(self.home, "777")
        self.folder, = (self.h / "backups").glob("portable-*")
        self.manifest = self.folder / "manifest.json"
        self.saved_env = self.folder / self.env.relative_to(self.home)

    def rollback(self):
        self.portable.rollback(self.home, self.folder.name)

    def assert_refused(self):
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.rollback()
        self.assertEqual(self.snapshot(), before)

    def test_round_trip_preserves_empty_files_modes_and_unmanaged_data(self):
        before = self.snapshot()
        self.install()
        data = json.loads(self.manifest.read_bytes())
        self.assertEqual(data["version"], 2)
        entry = data["files"][".hermes/profiles/q/.env"]
        self.assertTrue(entry["existed"])
        self.assertEqual(entry["original_sha256"], hashlib.sha256(b"FIXTURE=original\n").hexdigest())
        self.assertFalse(data["files"][".hermes/.env"]["existed"])
        self.assertNotIn("FIXTURE=original", self.manifest.read_text())
        self.rollback()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.saved_env.read_bytes(), b"FIXTURE=original\n")

    def test_missing_corrupt_or_mode_changed_original_refuses_whole_plan(self):
        self.install()
        self.saved_env.unlink()
        self.assert_refused()
        self.saved_env.write_bytes(b"FIXTURE=modified\n")
        self.saved_env.chmod(0o640)
        self.assert_refused()
        self.saved_env.write_bytes(b"FIXTURE=original\n")
        self.saved_env.chmod(0o644)
        self.assert_refused()

    def test_unexpected_backup_for_new_file(self):
        self.install()
        (self.folder / ".hermes/.env").write_bytes(b"unexpected")
        self.assert_refused()

    def test_later_edit_or_missing_destination_prevents_any_restore(self):
        self.install()
        self.env.write_bytes(b"newer edit")
        self.assert_refused()
        self.env.unlink()
        self.assert_refused()

    def test_legacy_requires_all_originals_and_keeps_manifest(self):
        self.install()
        files = json.loads(self.manifest.read_bytes())["files"]
        legacy = {name: record["installed_sha256"] for name, record in files.items()}
        self.manifest.write_text(json.dumps(legacy))
        self.assert_refused()  # Includes new files without backups.
        legacy = {k: v for k, v in legacy.items() if files[k]["existed"]}
        self.manifest.write_text(json.dumps(legacy))
        saved = self.manifest.read_bytes()
        self.saved_env.unlink()
        self.assert_refused()
        self.saved_env.write_bytes(b"FIXTURE=original\n")
        self.rollback()
        self.assertEqual(self.env.read_bytes(), b"FIXTURE=original\n")
        self.assertEqual(self.manifest.read_bytes(), saved)
        self.assertTrue((self.h / "jarvis-work/portable").is_file())

    def test_symlinks_in_backup_or_destination_are_refused(self):
        self.install()
        real = self.saved_env.rename(self.saved_env.with_name("real"))
        self.saved_env.symlink_to(real)
        self.assert_refused()
        self.saved_env.unlink()
        real.rename(self.saved_env)
        real = self.q.rename(self.q.with_name("real"))
        self.q.symlink_to(real, target_is_directory=True)
        self.assert_refused()

    def test_invalid_or_ambiguous_manifest_is_refused(self):
        self.install()
        raw = self.manifest.read_text()
        data = json.loads(raw)
        entry = data["files"][".hermes/.env"]
        for name in ("../outside", str(self.env), ".hermes/untouched", ".hermes/./.env"):
            with self.subTest(name=name):
                self.manifest.write_text(json.dumps({**data, "files": {name: entry}}))
                self.assert_refused()
        for bad in (raw[:-1], '{"version":2,' + raw[1:], json.dumps({**data, "version": 3})):
            self.manifest.write_text(bad)
            self.assert_refused()
        del entry["existed"]
        self.manifest.write_text(json.dumps(data))
        self.assert_refused()

    def test_interrupted_install_restores_only_completed_writes(self):
        before = self.snapshot()
        replace = os.replace

        def fail_once(src, dest):
            if dest == self.env:
                # Another writer has just saved the same bytes a later step would install.
                (self.h / "jarvis-work/work.py").write_bytes(b"# fixture\n")
                raise OSError("fixture install failure")
            replace(src, dest)

        with patch.object(os, "replace", side_effect=fail_once), self.assertRaisesRegex(OSError, "fixture install"):
            self.install()
        before[Path(".hermes/jarvis-work/work.py")] = (b"# fixture\n", 0o600)
        self.assertEqual(self.snapshot(), before)

    def test_failed_atomic_restore_leaves_destination_intact_and_no_temp_files(self):
        self.install()
        before = self.snapshot()
        with patch.object(os, "replace", side_effect=OSError("fixture restore failure")):
            with self.assertRaisesRegex(OSError, "fixture restore"):
                self.rollback()
        self.assertEqual(self.snapshot(), before)

    def test_late_restore_failure_recovers_replaced_and_deleted_files_for_retry(self):
        original = self.snapshot()
        self.install()
        installed = self.snapshot()
        replace = os.replace

        def fail_late(src, dest):
            if dest == self.env:
                self.assertEqual((self.q / "SOUL.md").read_bytes(), b"")
                self.assertFalse((self.h / ".env").exists())
                raise OSError("late failure")
            replace(src, dest)

        with patch.object(os, "replace", side_effect=fail_late), self.assertRaisesRegex(OSError, "late failure"):
            self.rollback()
        self.assertEqual(self.snapshot(), installed)
        self.rollback()
        self.assertEqual(self.snapshot(), original)


if __name__ == "__main__":
    unittest.main()
