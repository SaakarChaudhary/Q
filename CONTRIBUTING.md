# Contributing

Start with the [offline checks](README.md#verify-before-connecting-accounts). Use synthetic data and a disposable home directory. Avoid development on an account that runs live timers.

For a behavioral change, include a failing example, the fix and a regression check. For changes to provider writes, cover duplicate requests, ambiguous responses, revoked permissions and restart recovery. Use simulated transports. Keep tests independent of private services.

Add new core fixtures to `test/q_release.py`. Update the explicit build list in `deploy/q_portable.py` when adding files to the distribution. Run `python3 -B test/install_check.py` with PyYAML installed and inspect the output of `git diff --check` before opening a pull request. Describe any new dependencies and permissions. Follow [SECURITY.md](SECURITY.md) for sensitive reports.

## Telegram live verification

Run `python3 -B test/q_telegram_gate.py` offline. With the existing release SSH configuration, `deploy/release-q.sh --apply` creates a pending receipt at `~/.hermes/.q-telegram-live.json` on the server. Each successful apply starts a new check, even for the same revision. Pending or failed checks never block deploying fixes.

After every deployment, use Mac Telegram to chat naturally with Q in the owner's DM. Test each requested feature separately. Codex must compare the reply and actual effects with the expected behavior. Clean up temporary test records and verify their removal. Stay within existing permissions and never trigger unauthorized external sends. If blocked, report the pending checks.

From the deployed revision, submit one entry per requested feature. Each `feature` is your attestation of a specific observed outcome. Use a short non-sensitive description and distinct integer IDs for the owner's message (`anchor`) and Q's reply (`receipt`). Replace these example values.

```sh
Q_LIVE_PAIRS='[{"feature":"Draft saved without sending","anchor":101,"receipt":102},{"feature":"Filter excluded archived items","anchor":103,"receipt":104}]' \
Q_LIVE_CLEANUP=verified deploy/release-q.sh --verify-live
```

The gate checks fresh owner turns, linked outputs and Q's sent text. It cannot judge meaning, feature coverage or cleanup independently. Keep raw chat out of inputs and logs. Report completion only after all requested outcomes, cleanup and the command pass.

Before applying, export Q_LIVE_FEATURES as unique comma-separated lowercase feature IDs, for example `lookup,correction,cleanup`. Use those same IDs in Q_LIVE_PAIRS. A partial set cannot complete a release. Deployment exercises a disposable computer with the real task permissions first. Build q-computer:1 from Computer.Dockerfile if missing.
