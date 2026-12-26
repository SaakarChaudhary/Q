#!/bin/bash
# Upgrade an existing Q runtime. Initial installs use q_portable.py.
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:---check}" in
  --local) exec python3 -B deploy/publish_q.py --local ;;
  --snapshot) exec python3 -B deploy/publish_q.py --push ;;
  --apply|--check) mode="${1:---check}" ;;
  *) echo "Choose --local, --snapshot, --check or --apply" >&2; exit 2 ;;
esac
: "${Q_SSH_HOST:?Set the SSH host for your Q installation}"
[[ "$Q_SSH_HOST" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ ]]
ssh_args=(-T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=12 -o ServerAliveInterval=15)
if [[ "$(uname -s)" = Darwin ]]; then ssh_args+=(-o UseKeychain=yes); fi
if [[ -n "${Q_SSH_KEY:-}" ]]; then ssh_args+=(-o IdentitiesOnly=yes -i "$Q_SSH_KEY"); fi
ssh_args+=("$Q_SSH_HOST")
if [[ "$mode" == --apply ]]; then
  revision=$(python3 -B deploy/publish_q.py --push)
  flag=--apply
else
  revision=$(git rev-parse HEAD)
  flag=
fi
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
echo "Q release $revision"
git archive "$revision" | /usr/bin/ssh "${ssh_args[@]}" "set -eu
umask 077
stage=\$(mktemp -d)
trap 'rm -rf -- \"\$stage\"' EXIT
cd \"\$stage\"
tar -xf -
python3 -B deploy/activate_q.py $revision $flag"
