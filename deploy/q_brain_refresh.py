"""Project an explicitly approved Markdown directory. Never crawl a whole vault.

Run from a Q checkout with the pinned binary and service installed. An update
first disables assistance, then builds an isolated, disposable copy. A failed
build leaves memory disabled. Keep the approved correction history intact.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import q_brain_control as control
from q_brain_project import build


def refresh(source,aliases):
    root=Path.home()/'.local/share/q-brain'
    live=Path.home()/'.hermes/profiles/q/brain'
    live.mkdir(mode=0o700,parents=True,exist_ok=True)
    if live.is_symlink() or live.stat().st_mode&0o077:raise ValueError("Private directory required")
    with (root/'refresh.lock').open('a') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cfg=live/'config.json'
        previous=json.loads(cfg.read_text()) if cfg.exists() else {}
        if previous:control.write(cfg,json.dumps(dict(previous,mode='off')).encode())
        folder=Path(tempfile.mkdtemp(dir=root,prefix="release-"))
        (folder/'.managed-by-q').touch()
        records=build(source,folder/'index')
        if not records:
            subprocess.run(['systemctl','--user','stop','q-brain.service'],check=True)
            (live/'manifest.json').unlink(missing_ok=True)
            print("No current notes. Service disabled.")
            return
        projects={r['project'] for r in records.values()}
        if len(projects)!=1 or previous.get('project',next(iter(projects))) not in projects:
            raise ValueError('Use the existing project only')
        old=live/'manifest.json'
        if old.exists():
            for slug,row in json.loads(old.read_text()).items():
                new=records.get(slug)
                if new and row!=new and int(new['revision'])<=int(row['revision']):
                    raise ValueError("Source revision has not advanced")
        shutil.copytree(folder/'index/notes',folder/'pages/notes')
        env=dict(os.environ,Q_BRAIN_GENERATION=folder.name)
        subprocess.run(['bash',str(root/'q_brain_service.sh'),'prepare'],env=env,check=True)
        control.write(root/'current',(folder.name+'\n').encode())
        subprocess.run(['systemctl','--user','restart','q-brain.service'],check=True)
        for _ in range(90):
            if (folder/'ipc/brain.sock').is_socket():break
            time.sleep(1)
        control.attach(live,folder,aliases)
        # Only remove generations created by this utility, including their
        # disposable PGLite indexes. Source notes are outside this directory.
        for candidate in root.glob("release-*"):
            if (candidate!=folder and not candidate.is_symlink() and
                    (candidate/'.managed-by-q').is_file() and (candidate/'ready').is_file() and (candidate/'index/manifest.json').is_file()
                    and not source.resolve().is_relative_to(candidate.resolve())):
                shutil.rmtree(candidate)


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--alias',action='append',required=True)
    args=parser.parse_args()
    refresh(args.source,args.alias)
