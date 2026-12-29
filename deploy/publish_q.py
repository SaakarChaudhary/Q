"""Publish tracked Q source only. Test the exact git tree before any push."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
REMOTE = "https://github.com/SaakarChaudhary/Q.git"
SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-)[a-zA-Z0-9_-]{24,}"
    rb"|[0-9]{8,12}:[a-zA-Z0-9_-]{30,}|AKIA[A-Z0-9]{16}"
    rb"|(?im:^\s*(?:[A-Z_]*(?:PASSWORD|API_KEY|SECRET|BOT_TOKEN))\s*=\s*['\x22]?[\w.-]{16,})"
)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def validate(name, data):
    path = Path(name)
    if (path.is_absolute() or ".." in path.parts or path.parts[0] not in
            {"design-system", "hermes", "deploy", "test", "docs", "examples", "README.md", "THIRD_PARTY.md",
             "AGENTS.md", "SECURITY.md", "CONTRIBUTING.md", "requirements.txt", "requirements-browser.txt",
             ".gitignore", ".gitattributes", ".github", "LICENSE"} or
            any(part.startswith((".env", ".q-host", ".q-production")) or
                part in {"state","credentials","sessions","backups","node_modules",".hermes"}
                for part in path.parts) or
            path.suffix.lower() in {".pem",".key",".env",".sqlite",".db",".log",".kdbx",".p12"} or
            SECRET.search(data)):
        raise SystemExit("Review excluded path or possible credential in " + name)


def publish(push):
    if git("branch", "--show-current") != "main" or git("remote","get-url","origin") != REMOTE:
        raise SystemExit("Run the release from the Q main checkout.")
    if git("diff","--cached","--name-only"):
        raise SystemExit("Commit or unstage pending changes before automatic publication.")
    if push:
        git("fetch","--quiet",REMOTE,"refs/heads/main")
        git("merge-base","--is-ancestor","FETCH_HEAD","HEAD")
    # A temporary index avoids modifying a developer's staging area on failed tests.
    with tempfile.TemporaryDirectory() as tmp:
        env=dict(os.environ,GIT_INDEX_FILE=str(Path(tmp)/"index"))
        def stage(*args):
            return subprocess.check_output(["git",*args],cwd=ROOT,env=env,text=True).strip()
        stage("read-tree","HEAD")
        stage("add","-u","--","design-system","hermes","test","deploy","docs","examples","README.md")
        tree=stage("write-tree")
        root=Path(tmp)/"release"
        root.mkdir()
        subprocess.run(["tar","-xf","-","-C",root],input=subprocess.check_output(
            ["git","archive",tree],cwd=ROOT),check=True)
        for path in root.rglob("*"):
            if path.is_symlink():raise SystemExit("Symlink in release")
            if path.is_file():validate(str(path.relative_to(root)),path.read_bytes())
        subprocess.run([sys.executable,"-B","design-system/build.py","--check"],cwd=root,check=True)
        for script in ("test/q_runtime_install.py","test/q_vm_jobs.py","test/q_brain_project.py",
                       "test/q_brain_capture.py","test/q_brain_notes.py","test/q_brain_vectors.py",
                       "test/q_brain_live.py","test/q_brain_control.py","test/q_brain_eval.py","test/q_document_events.py",
                       "test/q_telegram_gate.py","test/q_renewals.py","test/q_subscription_sync.py","test/q_receipt_feed.py","test/q_release.py"):
            subprocess.run([sys.executable,"-B",script],cwd=root,check=True,stdout=sys.stderr)
        subprocess.run(["node","--test","hermes/q-mini/server.test.mjs"],cwd=root,check=True,stdout=sys.stderr)
        if not push:return
        if tree != git("rev-parse","HEAD^{tree}"):
            if git("diff","--cached","--name-only"):
                raise SystemExit("Index changed during checks")
            stage("commit","-q","-m","Update tested Q application")
            # Do not stage edits made while the checks were running.
            git("read-tree","HEAD")
        revision=git("rev-parse","HEAD")
        if tree != git("rev-parse",revision+"^{tree}"):raise SystemExit("Release changed during testing")
        git("push",REMOTE,revision+":refs/heads/main")
        if git("ls-remote",REMOTE,"refs/heads/main").split()[0]!=revision:
            raise SystemExit("Q main verification failed")
        print(revision)


if __name__=="__main__":
    if sys.argv[1:] not in (["--local"],["--push"]):raise SystemExit("Choose --local or --push")
    publish(sys.argv[1]=="--push")
