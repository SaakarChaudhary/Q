"""Executed only in Q's disposable container. Host validates every returned byte."""
import base64
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile

root = Path('/work')
job = json.load(sys.stdin)
for name, encoded in job['files'].items():
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(base64.b64decode(encoded))

resource.setrlimit(resource.RLIMIT_FSIZE, (16 << 20, 16 << 20))
with tempfile.TemporaryFile() as log:
    argv = ['python', '-B', '-c', job['code']] if job['language']=='python' else ['/bin/bash', '-ec', job['code']]
    if job['language']=='javascript':
        argv=['node','-e',job['code']]
    try:
        status = subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, timeout=job['timeout']).returncode
    except subprocess.TimeoutExpired:
        status = 124
    log.seek(0)
    result = dict(exit=status, output=log.read(12000).decode('utf8', 'replace'),
                  truncated=bool(log.read(1)), files={})

if not status and job.get('return_files',True):
    total = 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in files:
            item = Path(folder) / name
            if item.is_symlink() or not item.is_file():
                continue
            total += item.stat().st_size
            if total > 10 << 20 or len(result['files']) >= 100:
                sys.exit('Workspace limit exceeded')
            result['files'][item.relative_to(root).as_posix()] = base64.b64encode(item.read_bytes()).decode()
print(json.dumps(result))
