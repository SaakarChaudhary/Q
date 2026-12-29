#!/bin/bash
# Upgrade an existing Q runtime. Initial installs use q_portable.py.
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:---check}" in
  --local) exec python3 -B deploy/publish_q.py --local ;;
  --snapshot) exec python3 -B deploy/publish_q.py --push ;;
  --apply|--check|--verify-live) mode="${1:---check}" ;;
  *) echo "Choose --local, --snapshot, --check, --apply or --verify-live" >&2; exit 2 ;;
esac
: "${Q_SSH_HOST:?Set the SSH host for your Q installation}"
[[ "$Q_SSH_HOST" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@-]*$ ]]
ssh_args=(-T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=12 -o ServerAliveInterval=15)
if [[ "$(uname -s)" = Darwin ]]; then ssh_args+=(-o UseKeychain=yes); fi
if [[ -n "${Q_SSH_KEY:-}" ]]; then ssh_args+=(-o IdentitiesOnly=yes -i "$Q_SSH_KEY"); fi
ssh_args+=("$Q_SSH_HOST")
if [[ "$mode" == --apply ]]; then
  : "${Q_LIVE_FEATURES:?Declare comma-separated live feature IDs before deployment}"
  [[ "$Q_LIVE_FEATURES" =~ ^[a-z][a-z0-9_-]*(,[a-z][a-z0-9_-]*)*$ ]]
  python3 -B -c 'import os; a=os.environ["Q_LIVE_FEATURES"].split(","); assert len(set(a))==len(a)'
  revision=$(python3 -B deploy/publish_q.py --push)
  flag=--apply
else
  revision=$(git rev-parse HEAD)
  flag=
fi
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
if [[ "$mode" == --verify-live ]]; then
  # Keep the JSON off the command line. read consumes the cleanup flag and JSON
  # before Python reads the gate source from the same SSH stream.
  pairs=$(python3 -B deploy/telegram_gate.py --request)
  source_code=$(git show "$revision:deploy/telegram_gate.py")
  printf '%s\n' "$Q_LIVE_CLEANUP" "$pairs" "$source_code" |
    /usr/bin/ssh "${ssh_args[@]}" "set -eu
umask 077
IFS= read -r Q_LIVE_CLEANUP
IFS= read -r Q_LIVE_PAIRS
export Q_LIVE_PAIRS Q_LIVE_CLEANUP
python3 -B - --verify-live $revision"
  exit
fi
echo "Q release $revision"
pending=
if [[ "$mode" == --apply ]]; then
  pending="Q_LIVE_FEATURES=$Q_LIVE_FEATURES python3 -B deploy/telegram_gate.py --pending $revision"
fi
git archive "$revision" | /usr/bin/ssh "${ssh_args[@]}" "set -eu
umask 077
stage=\$(mktemp -d)
trap 'rm -rf -- \"\$stage\"' EXIT
cd \"\$stage\"
tar -xf -
test -f deploy/telegram_gate.py
if [ '$flag' = '--apply' ]; then python3 -B test/q_access.py --docker; python3 -B test/q_session.py --docker; fi
python3 -B deploy/activate_q.py $revision $flag
$pending"
