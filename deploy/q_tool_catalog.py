"""Compress nondeprecated action IDs for Q's local Telegram tool suggestions."""
import csv
import gzip
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

def build(source,destination):
    actions=defaultdict(set)
    with Path(source).open(encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            if row["Deprecated"].lower()!="false":
                continue
            app,action=row["Toolkit"],row["Action ID"]
            if re.fullmatch(r"[a-z0-9_-]+",app) and re.fullmatch(r"[A-Z0-9_.-]+",action):
                actions[app].add(action)
    payload={app:sorted(ids) for app,ids in sorted(actions.items())}
    if not payload:
        raise ValueError("No action IDs")
    Path(destination).write_bytes(gzip.compress(json.dumps(payload).encode(),mtime=0))
    print(len(payload),"toolkits",sum(map(len,payload.values())),"actions")

if __name__=="__main__":
    build(*sys.argv[1:])
