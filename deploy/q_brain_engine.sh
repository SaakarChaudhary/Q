#!/bin/bash
set -eu
cd "$HOME/.local/share/q-brain"
cd v2
if [[ $1 == serve ]]; then set -- serve "$(cat current)"; fi
[[ $2 =~ ^gen-[0-9a-f]+$ ]] || exit 1
exec docker run --rm --init --network none --cap-drop ALL --read-only --security-opt no-new-privileges --cpus=1.5 --memory=2000m --pids-limit=90 --user "$(id -u):$(id -g)" --tmpfs /tmp:rw,exec,size=256m -v "$PWD/../gbrain:/gbrain:ro" -v "$PWD/deploy:/app:ro" -v "${PWD}/$2:/brain" -v "$HOME/.hermes/profiles/q/recall-encoder:/enc:ro" -w /brain -e HOME=/brain -e GBRAIN_TELEMETRY=off -e LLAMA_SERVER_BASE_URL=http://127.0.0.1:18087/v1 -e OPENBLAS_NUM_THREADS=1 -e RAYON_NUM_THREADS=1 --entrypoint python3 q-private-web:1 -IB /app/q_brain_engine.py "$1"
