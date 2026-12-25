"""Test the public installer and the resulting archive using temporary homes."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def run(*args, fail=False, root=ROOT):
    proc = subprocess.run([sys.executable, "-B", "deploy/q_portable.py", *args],
                          cwd=root, capture_output=True, text=True, timeout=60)
    if (proc.returncode != 0) != fail:
        raise AssertionError(proc.stderr[-500:] or proc.stdout)
    return proc.stdout.strip()


with TemporaryDirectory() as tmp:
    folder = Path(tmp)
    install = folder / "home"
    install.mkdir()
    args = ["--install", "777", "--home", install]
    run("--build", folder / "a.zip")
    run("--build", folder / "b.zip")
    assert (folder / "a.zip").read_bytes() == (folder / "b.zip").read_bytes()
    with zipfile.ZipFile(folder / "a.zip") as archive:
        assert archive.testzip() is None
        for logo in ("Q.svg", "Q-upright-white.gif", "Q-upright-black.gif"):
            assert archive.read("Q/docs/" + logo) == (ROOT/"docs"/logo).read_bytes()
        for path in archive.namelist():
            assert path.startswith("Q/") and ".." not in Path(path).parts
            assert not set(Path(path).parts) & {".env", ".git", ".hermes", "backups", "__pycache__"}
        archive.extractall(folder)
    release = folder / "Q"
    print("PASS Reproducible source archive")
    conf = install / ".hermes/profiles/q/config.yaml"
    conf.parent.mkdir(parents=True)
    conf.write_text("sample: keep\n")
    soul = conf.with_name("SOUL.md")
    previous = "My instructions\n\n<!-- Q GOALS -->\nOriginal plugin instructions\n"
    soul.write_text(previous)
    first = run(*args, root=release)
    assert soul.read_text().count("<!-- Q GOALS -->") == 1
    assert soul.read_text().startswith("My instructions") and "Original plugin instructions" not in soul.read_text()
    backup = first.split()[-1]
    assert run(*args, root=release) == "Already installed"
    env = dict(os.environ, HOME=str(install))
    subprocess.run([sys.executable, "-B", "test/q_release.py", "--installed"],
                   cwd=release, env=env, check=True, timeout=180, stdout=subprocess.DEVNULL)
    assert (install / ".hermes/.env").stat().st_mode & 0o077 == 0
    print("PASS Installed release in isolated home, repeated install unchanged")
    rollback = ["--rollback", backup, "--home", install]
    current = conf.read_bytes()
    conf.write_text("later: change\n")
    run(*rollback, fail=True)
    assert conf.read_text()=="later: change\n"
    conf.write_bytes(current)
    run(*rollback)
    assert conf.read_text()=="sample: keep\n"
    assert soul.read_text()==previous
    assert not (install / ".hermes/jarvis-work/work.py").exists()
    print("PASS Rollback refuses newer edits and restores original settings")
    (install / ".hermes/.env").write_text("TELEGRAM_HOME_CHANNEL=778\n")
    run(*args, fail=True)
    assert (install / ".hermes/.env").read_text()=="TELEGRAM_HOME_CHANNEL=778\n"
    print("PASS Conflicting owner refused")
    (install / ".hermes/.env").unlink()
    external = folder / "unrelated"
    external.write_text("untouched")
    (install / ".hermes/.env").symlink_to(external)
    run(*args, fail=True)
    assert external.read_text()=="untouched"
    print("PASS Symlink refused without modifying its target")
