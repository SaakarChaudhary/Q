# Project memory for Q

Q can compare its existing recall against a local [GBrain](https://github.com/garrytan/gbrain) index. This is opt-in. The portable installer leaves memory off. Telegram routing, reminders, approval checks and delivery receipts stay with Q. There is no global Hermes prompt hook.

## Live work recall

An owner can explicitly opt into live recall independently of the scored shadow trial below. This does not certify the trial or provide a quality benchmark. The deployment operator controls the private host. Each generation contains only that owner's eligible work records. A query must resolve to one configured project. Q checks the manifest digest, expiry, suppression and exact turn again before adding any evidence. Selected summaries can reach Q's configured chat model. The offline index never receives an API key.

The host reads selected Codex and Hermes records from the existing Obsidian bridge, a rolling 30-day projection of recognized owner work statements, and aggregates of validated watch results. The Telegram archive keeps the latest structured statement per topic. Raw transcription is disabled. The validator exports keyed, anonymous aggregate reports back through the shared ledger. Full drafts still require manual review. No email, contact graph or personal profile is imported. Filtering cannot guarantee that deliberately saved work summaries contain no private information.

Each changed snapshot and at least one daily rebuild runs local GBrain backlinks, extract, embed and orphan checks. The broker uses MiniLM vectors, keyword matches and links between work topics. It returns at most three IDs. There is no generative dream phase. Unchanged snapshots reuse the same database. A failed refresh stops contributing context once the hour-long lease expires.

### Operator setup

Requires the pinned binary and image below, a qpublic1 baseline with the Docker reference, a local recall-encoder model, the Obsidian bridge and Q work schema. Check ALIASES and the collector allowlists before activation. The scripts use the standard Linux profile layout. With these prerequisites installed, run from the checkout.

```bash
set -eu
umask 077
base="$HOME/.local/share/q-brain/v2"
units="$HOME/.config/systemd/user"
mkdir -p "$base/deploy" "$units"
install -m 600 deploy/q_brain_*.py deploy/q_brain_engine.sh "$base/deploy/"
install -m 600 deploy/q-brain-live.service deploy/q-brain-sync.{service,timer} "$units/"
for unit in jarvis-work jarvis-events; do
  mkdir -p "$units/$unit.service.d"
  printf '[Service]\\nEnvironment=Q_BRAIN_OUTCOMES=1\\n' > "$units/$unit.service.d/brain.conf"
done
systemctl --user daemon-reload
python3 -B "$base/deploy/q_brain_live.py" enable
systemctl --user enable q-brain-live.service
systemctl --user enable --now q-brain-sync.timer
systemctl --user disable --now q-brain.service
```

Inspect q-brain-sync.service logs and the current generation's ready.json. To stop recall use `python3 deploy/q_brain_control.py --off` and disable the live timer and service. The first enable saves the original private profile in v2/rollback. Keep the original database available for manual recovery. Suppression affects prompt inclusion. For permanent removal retire the upstream record and rebuild.

## Single-project shadow trial

### Isolation

Use one private Q owner and one project per index. The approved Markdown folder is the source of truth. Do not point the importer at a home directory, a live Obsidian vault or a repository. Export only selected, reviewed notes. The approval field is a human attestation. The scanner cannot classify arbitrary prose. Keep credentials, personal relationships, raw messages, attachments and private client data out. The manifest and database contain plaintext. Protect and retain them accordingly.

The service uses one PGLite writer. The unprivileged container has no network, no credentials, a read-only root, a private database and an IPC socket. Keep the host Docker account trusted. The wrapper uses read-only MCP and calls only search. Neither the model nor Telegram sees the socket. Search terms must already occur in the approved vocabulary. Returned IDs are resolved against the pinned manifest. Shadow mode records only trial start, result category, result count and duration, capped at 2 MB. Historical project queries are eligible after private routing. A direct reply, approval or active task takes priority. A failure leaves the original Q response path available.

## Install on an existing Linux x86-64 Q server

Use the dedicated Q account, a working Docker installation, the q-private-web:1 image described in [Spaces](../hermes/q-mini/README.md), Python 3.11 or newer, and user systemd. Build and test outside the live host first. Keep the binary and private project data outside git.

```sh
set -eu
umask 077
root="$HOME/.local/share/q-brain"
mkdir -p "$root" "$HOME/.config/systemd/user"
curl -fLsS https://github.com/garrytan/gbrain/releases/download/v0.60.887.0/gbrain-linux-x64.tar.xz -o "$root/release.xz"
echo "0fd34ebef47789cb00debaca11c2e575e42e2aee8e08a1689cc204dd23d98c1f  $root/release.xz" | sha256sum -c -
tar -C "$root" -xf "$root/release.xz" gbrain
chmod 500 "$root/gbrain"
install -m 600 deploy/q_brain_service.sh deploy/q_brain_server.py "$root/"
install -m 600 deploy/q-brain.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable q-brain.service
```

The launcher also verifies the uncompressed binary. Its /tmp permits native library loading inside the container. The service disables telemetry, automatic maintenance, transcript archiving and embeddings. No model credentials are needed. To test with synthetic material, use a dedicated test account and run the following from the checkout.

```sh
python3 -B test/q_brain_eval.py --export "$root/approved"
python3 -B deploy/q_brain_refresh.py "$root/approved" --alias Orbit
python3 -B test/q_brain_eval.py --brain "$HOME/.hermes/profiles/q/brain"
python3 -B deploy/q_brain_control.py --report
```

The evaluator compares Q recall, term overlap and optional GBrain keyword matches. It reports both a naive merge and a scoped policy that uses the supplement on a hit. The test measures retrieval, not grounded model responses. Simulated provider failures are counted only in combined results. It does not send messages. Do not run the synthetic workload against a live trial.

## Corrections and maintenance

Use a protected flat directory of Markdown files following `python3 deploy/q_brain_project.py --help`. Give each revision a new filename. Keep IDs stable, increment the revision, and include older tombstones. Use supersedes for a replaced ID. Run refresh to build a new projection, inspect the private suggestions.json for duplicate candidates and check service readiness. The refresh pauses the previous trial before rebuilding. No automatic merges, recurring writes or external actions run. If a refresh fails, keep memory off until the source is corrected. Rebuild from reviewed originals rather than restoring an old index.

For urgent withdrawal, run `python3 deploy/q_brain_control.py --suppress NOTE_ID` immediately, then retire the record and rebuild. A suppression blocks recall independently of the database. To turn off retrieval run `python3 deploy/q_brain_control.py --off` and stop the process with `systemctl --user stop q-brain.service`. Remove obsolete generations, exports, metrics and backups according to your retention policy. Turning off retrieval is not deletion.

## Review before enabling answers

The seven-day shadow trial ends without automatic promotion. Use --report to inspect the sample. The --review FILE option requires a separate owner-reviewed JSON report matching the current index and suppression list. Include index, suppressed, owner_approved, evaluated, baseline, grounded, p95_ms, violations, regressions and routine_lookups. Scores are fractions from zero to one. Baseline is the stronger simpler approach with the same model, source material and token budget. Require 30 shadow observations, 120 graded examples, a 10 percentage point improvement, p95 below 150 ms, no routine lookups, and zero violations or regressions. The report is an operator attestation, not automatic ground truth. If insufficient, stay off. A new index requires a new trial.

## Separate follow-through workers

- The opt-in [document worker](../deploy/q_document_events.py) matches operator-verified inbound document metadata against live WhatsApp history. Run --once from this checkout in a trusted scheduled job. Configure the account and verification feed as documented in the module. The history schema alone lacks forwarding and file provenance. The Telegram tool refuses registration without a configured feed. Matches prepare a draft only. Nothing is sent.
- The opt-in [receipt reader](../deploy/q_receipt_feed.py) accepts a specific mailbox and an independently verified merchant template. Pipe its structured output to [subscription_sync](../hermes/plugins/jarvis-work/subscription_sync.py) with a current owner session, as shown in the reader. Preview first. Only --apply writes the selected Space. Revisions and manual edits are checked before saving. Refunds and cancellations retain their own event types. A mailbox without a matching format is not automatically classified.
- The Reminders Space continues to use Q's existing ledger. No imported note can schedule, approve or complete a task.
