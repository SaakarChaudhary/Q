"""Offline VPS rollout tests. No real services, transport, or owner home."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

script = Path(__file__).resolve().parents[1] / "deploy/q_runtime_install.py"
spec = importlib.util.spec_from_file_location("installer", script)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class Rollout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.h = root / "home/.hermes"
        self.src = root / "q-runtime"
        self.enterContext(patch.object(app, "ROOT", self.src))
        self.enterContext(patch.object(Path, "home", return_value=self.h.parent))
        self.enterContext(patch.object(app, "print", create=True))
        self.enterContext(patch.object(app.subprocess, "run", side_effect=self.run_command))
        (self.src / "test").mkdir(parents=True)
        (self.src / "test/q_release.py").write_text(
            'runtime = ("work", "opportunities", "new_module", "cron_guard")')
        pkg = self.src / app.PACKAGE
        pkg.mkdir(parents=True)
        self.prior = {}
        for name, rel in app.targets():
            (pkg / name).write_bytes(b"# new\n")
            path = self.h / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if name != "new_module.py":
                path.write_bytes(b"# old\n")
                path.chmod(0o640)
                self.prior[str(app.PACKAGE / name)] = hashlib.sha256(path.read_bytes()).hexdigest()
        (pkg / "cron_guard.py").write_text("""
from contextlib import contextmanager
@contextmanager
def quiet_window(home):
    lock = home / 'quiet'
    lock.touch()
    try:
        yield
    finally:
        lock.unlink()
""")
        self.expected = root / "expected.json"
        self.expected.write_text(json.dumps(self.prior))
        self.log = self.h / "logs/gateway.log"
        self.log.parent.mkdir()
        self.log.write_text("Gateway ready\n")
        self.status = self.h / "gateway_state.json"
        self.status.write_text(json.dumps({"pid": 123, "gateway_state": "running",
                                          "platforms": {"q:telegram": {"state": "connected"}}}))
        self.units = {app.GATEWAY: "active", app.TIMERS[0]: "active",
                      app.TIMERS[1]: "inactive", app.TIMERS[2]: "active", app.TIMERS[3]: "active"}
        self.initial = self.units.copy()
        self.calls = []
        self.fresh = True
        self.fail_test = False
        self.work = self.h / "jarvis-work/work.py"
        self.new = self.h / "jarvis-work/new_module.py"
        self.original = self.snapshot()

    def snapshot(self):
        return {rel: app.read(self.h / rel) for _, rel in app.targets()}

    def run_command(self, cmd, **kwargs):
        self.calls.append(cmd)
        self.assertTrue(kwargs["check"])
        if cmd[0] == sys.executable:
            self.assertEqual(cmd[1:3], ["-B", "test/q_release.py"])
            self.assertEqual(kwargs["cwd"], self.src)
            if "--installed" in cmd:
                if self.fail_test:
                    raise RuntimeError("installed test failed")
                for name, rel in app.targets():
                    self.assertEqual((self.h / rel).read_bytes(), (self.src / app.PACKAGE / name).read_bytes())
            return
        self.assertEqual(cmd[:2], ["systemctl", "--user"])
        action, unit = cmd[2:4]
        if action == "show":
            value = "123" if "--property=MainPID" in cmd else self.units.get(unit, "inactive")
            return app.subprocess.CompletedProcess(cmd, 0, stdout=value)
        self.assertIn(action, ("stop", "start"))
        self.assertIn(unit, self.units)
        if action == "stop" and self.units[unit] == "active" and not self.new.exists():
            self.assertTrue((self.h / "quiet").exists())
        self.units[unit] = "active" if action == "start" else "inactive"
        if unit == app.GATEWAY and action == "start" and self.fresh:
            with self.log.open("a") as stream:
                stream.write("Gateway started\n")
        return app.subprocess.CompletedProcess(cmd, 0, stdout="")

    def invoke(self, *args):
        with patch.object(sys, "argv", [str(script), "--expected", str(self.expected), *args]):
            app.main()

    def test_release_marker_requires_exact_install(self):
        import json
        import runpy
        with patch.dict(sys.modules,{"q_runtime_install":app}):
            activate=runpy.run_path(str(script.with_name("activate_q.py")))
        rev="1"*40
        marker=self.h/".q-production.json"
        hashes=activate["release_hashes"]()
        with self.assertRaises((ValueError,RuntimeError)):
            activate["record"](self.h,rev,hashes)
        self.assertFalse(marker.exists())
        self.invoke("--apply")
        activate["record"](self.h,rev,hashes)
        self.assertEqual(marker.stat().st_mode & 0o777,0o600)
        self.assertEqual(json.loads(marker.read_text()),dict(revision=rev,files=hashes))

    def test_split_copy_baseline(self):
        rel = "profiles/q/scripts/q-opportunities.py"
        path = self.h / rel
        path.write_bytes(b"# reviewed split copy")
        with self.assertRaises(ValueError):
            app.plan(self.h, self.prior)
        baseline = dict(self.prior)
        baseline["installed/"+rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        changes = app.plan(self.h, app.manifest(json.dumps(baseline)))
        self.assertIn(Path(rel), changes)
        self.assertIn(Path("jarvis-work/opportunities.py"), changes)
        path.write_bytes(b"# concurrent edit")
        with self.assertRaises(ValueError):
            app.plan(self.h, baseline)

    def test_dry_run(self):
        self.invoke()
        self.assertEqual(self.snapshot(), self.original)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse((self.h / "backups").exists())

    def test_watchdog(self):
        self.units["jarvis-autorepair.service"]="active"
        with self.assertRaisesRegex(RuntimeError, "Watchdog"):
            self.invoke("--apply")
        self.assertEqual(self.snapshot(),self.original)
        self.assertEqual(self.units["jarvis-autorepair.timer"],"active")
        self.assertFalse(any(cmd[2:4]==["stop",app.GATEWAY] for cmd in self.calls))

    def test_apply(self):
        sentinel = self.h / "profiles/q/SOUL.md"
        sentinel.write_text("untouched")
        self.invoke("--apply")
        self.assertEqual(self.units, self.initial)
        self.assertFalse(any(app.TIMERS[1] in c and c[2] != "show" for c in self.calls))
        self.assertTrue(any("--installed" in c for c in self.calls))
        self.assertEqual(self.new.read_bytes(), b"# new\n")
        self.assertEqual(self.work.stat().st_mode & 0o777, 0o640)
        self.assertEqual(sentinel.read_text(), "untouched")
        folder, = (self.h / "backups").iterdir()
        self.assertEqual(app.read(folder / "jarvis-work/work.py"), (b"# old\n", 0o640))
        self.assertFalse(json.loads((folder / "files.json").read_text())["jarvis-work/new_module.py"])

    def test_drift_in_copies_and_untracked_file(self):
        for rel in ("profiles/q/scripts/q-opportunities.py",
                    "profiles/q/plugins/jarvis-work/__init__.py", "jarvis-work/new_module.py"):
            with self.subTest(rel=rel):
                path = self.h / rel
                path.write_bytes(b"# unexpected")
                with self.assertRaisesRegex(ValueError, "SHA256"):
                    self.invoke("--apply")
                if path == self.new:
                    path.unlink()
                else:
                    path.write_bytes(b"# old\n")
        self.assertFalse(self.calls)

    def test_deleted_or_symlink(self):
        self.work.unlink()
        with self.assertRaisesRegex(ValueError, "Missing previously"):
            self.invoke("--apply")
        self.work.symlink_to(self.h / "missing")
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            self.invoke("--apply")
        self.assertFalse(self.calls)

    def test_manifest(self):
        self.assertEqual(app.manifest(json.dumps(self.prior)), self.prior)
        for raw in ('{}', '{"x":"bad"}', '{"x":1,"x":2}', json.dumps({"../x": "0"*64})):
            with self.assertRaises(ValueError):
                app.manifest(raw)

    def test_concurrent_edit(self):
        def drift():
            self.work.write_bytes(b"# external")
        with patch.object(app, "wait_workers", drift), self.assertRaisesRegex(ValueError, "SHA256"):
            self.invoke("--apply")
        self.assertEqual(self.units, self.initial)
        self.assertEqual(self.work.read_bytes(), b"# external")
        self.assertFalse(self.new.exists())

    def test_installed_failure(self):
        self.fail_test = True
        with self.assertRaisesRegex(RuntimeError, "installed test failed"):
            self.invoke("--apply")
        self.assertEqual(self.snapshot(), self.original)
        self.assertEqual(self.units, self.initial)

    def test_no_changes_checks_installed_without_restart(self):
        for name, rel in app.targets():
            data = (self.src / app.PACKAGE / name).read_bytes()
            (self.h / rel).write_bytes(data)
            self.prior[str(app.PACKAGE / name)] = hashlib.sha256(data).hexdigest()
        self.expected.write_text(json.dumps(self.prior))
        self.invoke("--apply")
        self.assertEqual(len(self.calls), 2)
        self.assertIn("--installed", self.calls[-1])
        self.assertFalse((self.h / "backups").exists())

    def test_timer_stop_failure(self):
        system = app.system
        def interrupted(action, unit, *args):
            result = system(action, unit, *args)
            if action == "stop" and unit == app.TIMERS[-1]:
                raise RuntimeError("stop interrupted")
            return result
        with patch.object(app, "system", interrupted), self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.invoke("--apply")
        self.assertEqual(self.snapshot(), self.original)
        self.assertEqual(self.units, self.initial)

    def test_wrong_pid(self):
        self.status.write_text(self.status.read_text().replace("123", "456"))
        with patch.object(app.time, "sleep"), patch.object(app.time, "monotonic", side_effect=[0, 0, 1, 100]):
            with self.assertRaisesRegex(RuntimeError, "fresh gateway"):
                self.invoke("--apply")
        self.assertEqual(self.snapshot(), self.original)
        self.assertEqual(self.units, self.initial)

    def test_partial_write(self):
        write = app.write
        def fail(path, data, mode):
            if path == self.h / "jarvis-work/cron_guard.py":
                raise OSError("write failed")
            write(path, data, mode)
        with patch.object(app, "write", fail), self.assertRaisesRegex(OSError, "write failed"):
            self.invoke("--apply")
        self.assertEqual(self.snapshot(), self.original)
        self.assertEqual(self.units, self.initial)

    def test_stale_log(self):
        self.fresh = False
        with patch.object(app.time, "sleep"), patch.object(app.time, "monotonic", side_effect=[0, 0, 1, 100]):
            with self.assertRaisesRegex(RuntimeError, "fresh gateway"):
                self.invoke("--apply")
        self.assertEqual(self.snapshot(), self.original)
        self.assertEqual(self.units, self.initial)


if __name__ == "__main__":
    unittest.main()
