#!/bin/sh
# Rebuilding an image does not replace a running guest or interrupt jobs.
set -eu
cd "$(dirname "$0")"
docker build -t q-vm:1 .
if docker container inspect q-machine >/dev/null 2>&1; then
    docker start q-machine
else
    docker run -d --name q-machine --restart unless-stopped --network none --cap-drop ALL --read-only --security-opt no-new-privileges --cpus 1.25 --memory 1792m --pids-limit 40 --tmpfs /tmp:rw,nosuid,nodev,size=32m --mount type=volume,source=q-machine-data,target=/disk --log-opt max-size=1m --log-opt max-file=2 q-vm:1
fi
