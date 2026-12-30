"""Install only Q runtime code on an existing VPS. Dry-run unless --apply."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = Path("hermes/plugins/jarvis-work")
GATEWAY = "hermes-gateway.service"
TIMERS = ("jarvis-work.timer", "jarvis-events.timer", "baymax-coach-events.timer", "jarvis-autorepair.timer")


def manifest(value):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate manifest key")
        return result

    raw = value if value.lstrip().startswith("{") else Path(value).read_text()
    data = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(data, dict) or not data:
        raise ValueError("Expected a nonempty path-to-SHA256 object")
    for key, digest in data.items():
        path = Path(key)
        if (not path.parts or path.is_absolute() or ".." in path.parts or str(path) != key
                or path.parts[0] == "q-runtime" or not isinstance(digest, str)
                or not re.fullmatch("[0-9a-fA-F]{64}", digest)):
            raise ValueError("Invalid manifest entry: " + key)
    return {key: digest.lower() for key, digest in data.items()}


def targets():
    names = runpy.run_path(str(ROOT / "test/q_release.py"))["runtime"]
    for name in names:
        if not name.isidentifier() or name == "__init__":
            raise ValueError("Invalid runtime name")
        yield name + ".py", Path("jarvis-work") / (name + ".py")
        if name == "opportunities":
            yield "opportunities.py", Path("profiles/q/scripts/q-opportunities.py")
    yield "composio-actions.json.gz", Path("jarvis-work/composio-actions.json.gz")
    yield "__init__.py", Path("profiles/q/plugins/jarvis-work/__init__.py")


def read(path):
    if path.is_symlink() or path.resolve() != path:
        raise ValueError(f"Unsafe path: {path}")
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError(f"Not a regular file: {path}")
    return path.read_bytes(), mode & 0o777


def plan(home, expected):
    changes = {}
    for name, rel in targets():
        source = PACKAGE / name
        payload = read(ROOT / source)
        if payload is None:
            raise ValueError(f"Missing source: {source}")
        new = payload[0]
        if name.endswith(".py"):
            compile(new, str(source), "exec")
        dest = home / rel
        if not dest.parent.is_dir():
            raise ValueError(f"Missing VPS directory: {dest.parent}")
        old = read(dest)
        # A source can have multiple deployed copies. A reviewed repair baseline
        # may pin their old bytes separately. Release markers stay source-only.
        prior = expected.get("installed/"+str(rel), expected.get(str(source)))
        if old is None:
            if prior is not None:
                raise ValueError(f"Missing previously installed file: {rel}")
        elif hashlib.sha256(old[0]).hexdigest() != prior:
            raise ValueError(f"Unrecognized installed file or SHA256 mismatch: {rel}")
        if old is None or old[0] != new:
            changes[rel] = (old, new)
    return changes


def write(path, data, mode):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fchmod(fd, mode)
            os.fsync(fd)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def backup(home, changes):
    folder = home / "backups"
    if folder.resolve() != folder:
        raise ValueError("Unsafe backup directory")
    folder.mkdir(mode=0o700, exist_ok=True)
    dest = Path(tempfile.mkdtemp(prefix="q-runtime-", dir=folder))
    inventory = {}
    for rel, (old, _) in changes.items():
        inventory[str(rel)] = old is not None
        if old is not None:
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            write(dest / rel, *old)
    (dest / "files.json").write_text(json.dumps(inventory, indent=2))
    print("Backup", dest, flush=True)


def system(*args):
    return subprocess.run(["systemctl", "--user", *args], check=True, timeout=150,
                          stdout=subprocess.PIPE, text=True).stdout.strip()


def state(unit, field="ActiveState"):
    return system("show", unit, "--property=" + field, "--value")


def wait_workers():
    deadline = time.monotonic() + 90
    for timer in TIMERS:
        unit = timer.replace(".timer", ".service")
        while state(unit) != "inactive":
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Worker not idle: {unit}")
            time.sleep(1)


def start_gateway(home):
    log = home / "logs/gateway.log"
    try:
        before = log.stat()
    except FileNotFoundError:
        before = None
    system("start", GATEWAY)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            with log.open("rb") as stream:
                current = os.fstat(stream.fileno())
                if before and os.path.samestat(before, current) and current.st_size >= before.st_size:
                    stream.seek(before.st_size)
                fresh = stream.read()
            status = json.loads((home / "gateway_state.json").read_text())
            channel = status["platforms"]["q:telegram"]
            if (re.search(rb"(?i)\b(?:gateway (?:is )?(?:ready|started|running)|"
                          rb"telegram\b[^\n]*\bconnected|connected to telegram|started polling)\b", fresh)
                    and status["gateway_state"] == "running" and channel["state"] == "connected"
                    and not channel.get("needs_attention") and status["pid"] > 0
                    and str(status["pid"]) == state(GATEWAY, "MainPID")
                    and state(GATEWAY) == "active"):
                return
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            pass
        time.sleep(1)
    raise RuntimeError("No fresh gateway readiness log and live Q Telegram connection")


def verify(installed=False):
    cmd = [sys.executable, "-B", "test/q_release.py"]
    if installed:
        cmd.append("--installed")
    subprocess.run(cmd, cwd=ROOT, check=True)


def install(home, expected, changes):
    guard = runpy.run_path(str(ROOT / PACKAGE / "cron_guard.py"))
    with ExitStack() as cleanup:
        lock = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
        cleanup.callback(os.close, lock)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        written = []
        stopped = False
        starting = False
        try:
            with guard["quiet_window"](home):
                if plan(home, expected) != changes:
                    raise RuntimeError("Plan changed while waiting")
                if state(GATEWAY) != "active":
                    raise RuntimeError("Expected an active gateway")
                for timer in TIMERS:
                    active = state(timer)
                    if active == "active":
                        cleanup.callback(system, "start", timer)
                        system("stop", timer)
                    elif active != "inactive":
                        raise RuntimeError(f"Unexpected state for {timer}: {active}")
                if state("jarvis-autorepair.service") not in ("inactive","failed"):
                    raise RuntimeError("Watchdog is currently checking the gateway")
                status_file=home/"gateway_state.json"
                if status_file.exists() and json.loads(status_file.read_text()).get("active_agents"):
                    raise RuntimeError("Gateway is handling a request")
                stopped = True
                system("stop", GATEWAY)
            wait_workers()
            if plan(home, expected) != changes:
                raise RuntimeError("Plan changed while stopping workers")
            backup(home, changes)
            for rel, (old, new) in changes.items():
                path = home / rel
                if read(path) != old:
                    raise RuntimeError(f"Concurrent edit: {rel}")
                mode = old[1] if old else 0o600
                write(path, new, mode)
                written.append(rel)
                if read(path) != (new, mode):
                    raise RuntimeError(f"Readback failed: {rel}")
            verify(installed=True)
            starting = True
            start_gateway(home)
        except BaseException:
            if starting:
                system("stop", GATEWAY)
            if written:
                with ExitStack() as rollback:
                    for rel in written:
                        old, _ = changes[rel]
                        if old is None:
                            rollback.callback((home / rel).unlink, missing_ok=True)
                        else:
                            rollback.callback(write, home / rel, *old)
            if stopped:
                system("start", GATEWAY)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--expected", required=True, help="Prior SHA256 JSON file or inline object, keyed relative to q-runtime/")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    home = Path.home().resolve() / ".hermes"
    if (home / "jarvis-work/portable").exists():
        parser.error("Portable installation detected")
    expected = manifest(args.expected)
    changes = plan(home, expected)
    for rel, (old, _) in changes.items():
        print("create" if old is None else "replace", rel)
    print("Apply" if args.apply else "Dry run", len(changes), "changes", flush=True)
    verify()
    if args.apply:
        if changes:
            install(home, expected, changes)
        else:
            verify(installed=True)
        print("Installed runtime verified")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
