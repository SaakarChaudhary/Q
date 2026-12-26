"""Check the previous installation before switching to the verified commit."""
import fcntl
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

import q_runtime_install as runtime


def release_hashes():
    paths={runtime.PACKAGE/name for name,_ in runtime.targets()}
    return {str(p):hashlib.sha256((runtime.ROOT/p).read_bytes()).hexdigest() for p in paths}


def record(home,rev,hashes):
    if runtime.plan(home,hashes):
        raise RuntimeError("Runtime differs from release")
    payload=json.dumps(dict(revision=rev,files=hashes),indent=2).encode()
    marker=home/".q-production.json"
    runtime.write(marker,payload,0o600)
    if runtime.read(marker)!=(payload,0o600):
        raise RuntimeError("Revision record verification failed")
    print("Verified installed Q revision",rev)


def main():
    rev=sys.argv[1]
    if not re.fullmatch("[0-9a-f]{40}",rev):raise ValueError("Invalid revision")
    home=Path.home()/".hermes"
    marker=home/".q-production.json"
    with (home/".q-production.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous=json.loads(marker.read_text())
        applying=sys.argv[2:]==["--apply"]
        hashes=release_hashes()
        # A retry after a lost receipt is safe only if every target already
        # matches the published tree. Mixed or unknown revisions still fail.
        try:
            identical=not runtime.plan(home,hashes)
        except ValueError:
            identical=False
        if applying and identical:
            runtime.verify(installed=True)
        else:
            if applying:
                deadline=time.monotonic()+180
                while json.loads((home/"gateway_state.json").read_text()).get("active_agents"):
                    if time.monotonic()>=deadline:
                        raise SystemExit("Gateway is serving a request. Retry once idle.")
                    time.sleep(5)
            cmd=[sys.executable,"-B","deploy/q_runtime_install.py","--expected",json.dumps(previous["files"])]
            subprocess.run(cmd+(["--apply"] if applying else []),check=True)
        if applying:record(home,rev,hashes)


if __name__=="__main__":
    main()
