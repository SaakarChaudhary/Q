#!/bin/bash
# Run as a dedicated non-root operator. Only the approved projection reaches the container.
set -euo pipefail
umask 077
root=${Q_BRAIN_ROOT:-"$HOME/.local/share/q-brain"}
image=${Q_BRAIN_IMAGE:-q-private-web:1}
cd "$root"
[[ "$(id -u)" != 0 ]]
echo 'e14f21dd9a05c7e885fc06c755af2380ba2819afa898cfd12b5aaa2a2b94357c  gbrain'|sha256sum -c -
generation=${Q_BRAIN_GENERATION:-$(cat current)}
[[ "$generation" =~ ^[a-zA-Z0-9_-]+$ ]]
data="$root/$generation"
flags=(--rm --network none --cap-drop ALL --security-opt no-new-privileges --read-only
       --cpus=1.5 --memory=1800m --pids-limit=90 --user "$(id -u):$(id -g)"
       --tmpfs /tmp:rw,exec,size=256m -v "$root/gbrain:/gbrain:ro" -v "$data/home:/brain"
       -w /brain -e HOME=/brain -e GBRAIN_TELEMETRY=off)
case "${1:-serve}" in
  prepare)
    mkdir -m 700 "$data/home"
    run() { docker run "${flags[@]}" -v "$data/pages:/pages:ro" --entrypoint /gbrain "$image" "$@"; }
    run init --pglite --no-embedding
    run config set maintenance.auto false
    run transcripts archive off
    run import /pages --no-embed --workers 1 --json > "$data/import.json"
    python3 - "$data" <<'CHECK'
import sys,json
from pathlib import Path
folder=Path(sys.argv[1])
r=json.loads((folder/'import.json').read_text())
if r['status']!='success' or r['errors'] or r['imported']!=len(json.loads((folder/'index/manifest.json').read_text())):
    raise SystemExit("Incomplete import")
CHECK
    touch "$data/ready"
    ;;
  serve)
    test -f "$data/ready"
    mkdir -p "$data/ipc"
    exec docker run "${flags[@]}" --init -v "$root/q_brain_server.py:/server.py:ro" \
      -v "$data/index:/index:ro" -v "$data/ipc:/ipc" --entrypoint python3 "$image" -IB /server.py
    ;;
  *) exit 2 ;;
esac
