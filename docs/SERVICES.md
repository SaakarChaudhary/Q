# Optional services

The portable install adds the Q plugin, workers and the Spaces files used for offline app checks. Each service below requires separate configuration on your own host. Use a dedicated account. Keep keys, chat history and writable app data outside the checkout.

## Spaces

Use Node 24. Set `Q_PUBLIC_ORIGIN` to your HTTPS origin without a trailing slash in both the Hermes gateway and the Spaces server. The default is an invalid test domain. After the [portable installation](INSTALL.md), set `Q_BOT_ID` to the numeric bot ID and `Q_OWNER_ID` to your Telegram ID. Neither value is a bot token.

```sh
export Q_APP_DIR="$HOME/.hermes/profiles/q/spaces"
export Q_STATE_DIR="$HOME/.hermes/profiles/q/space-state"
mkdir -p -m 700 "$Q_APP_DIR" "$Q_STATE_DIR"
node hermes/q-mini/server.mjs --check-storage
node hermes/q-mini/server.mjs
```

Proxy `/q-app/*` to the loopback listener on port 18786, preserving the path and Origin header. Set the Telegram menu to `/q-app/spaces` on your origin. Keep the data directories off the web root. See [Spaces](../hermes/q-mini/README.md) for the Docker images required to check generated apps and for storage limits.

## Desktop VM

On a dedicated x86-64 Linux Docker host, run `sh hermes/q-vm/start.sh`. The container runs QEMU without networking and retains its disk in the q-machine-data volume. Use `docker stop q-machine` to stop it. Docker access is privileged. Test the guest relay separately with `python3 -B test/q_vm_jobs.py`.

## Vault

[Vault](../hermes/q-vault/README.md) is a separate service. Its entry in Spaces requires a working Vault deployment on the same origin. The build downloads the pinned SDK via curl when missing and rejects any digest change. For an offline build, place a reviewed copy of the [Telegram Web App SDK](https://telegram.org/js/telegram-web-app.js) at `hermes/q-vault/telegram-web-app.js`. Run `npm ci`, `npm run build` and `npm test` in that directory. The SDK and generated bundles stay out of git.

Review the systemd units before provisioning the isolated service accounts, socket, state directory and sign-in key pair. Provide Q_PUBLIC_ORIGIN, Q_BOT and Q_OWNER to the service and proxy /q-vault/ to loopback port 18785. The source distribution does not provision these secrets or enable sign-in.

## WhatsApp and shared context

The WhatsApp history overlay copies messages to local storage. Inspect the [overlay](../hermes/plugins/whatsapp-history/apply_overlay.py) against your installed Hermes bridge before applying it to a separate copy. Register the history MCP and sender independently. Leave the sender disabled unless outbound messaging is needed. The shared context MCP stores its own SQLite database. Only enable it for profiles that should share records.

## Releasing an existing Q installation

The maintainer release command is `bash deploy/release-q.sh --apply` on Q main with Q_SSH_HOST set to a trusted SSH alias. It tests the tracked application tree, pushes to SaakarChaudhary/Q, checks the remote commit and sends a Git archive of that exact revision to the host. Tracked edits under hermes, deploy, docs, test and examples, plus README.md, are included. Review and commit new source files first. Keep personal settings out of source. A failed test or push stops the rollout. A deployment failure can leave main ahead of the running revision.

Use `--local` for local validation or `--snapshot` to publish without restarting a service. The default `--check` inspects the committed tree against an existing server. The runtime upgrade manages the Python modules and tool catalog. The VM image, Spaces server, Vault and bridge services have separate installation lifecycles.

The server needs an existing production installation with a verified ~/.hermes/.q-production.json baseline containing a revision and a files map of repository paths to SHA-256 hashes. Create this only from a known, verified release. The upgrade checks for local drift, backs up changed modules, verifies the installed code and records the revision. Optional host overrides for origin, aliases, report_labels, inbox_job and excluded_names belong in ~/.hermes/jarvis-work/.q-host.json with mode 0600. Keep both files off GitHub. Use the portable installer for a new installation.

## Q Codex routing

For a Q profile already signed into openai-codex, use gpt-6-luna as the default and xhigh as agent.reasoning_effort. Create an empty codex-routing.enabled file in the private Q profile to enable the second tier. Reload the gateway after configuration changes.

Owner Telegram requests use Luna Extra High. Complex goals, Space diagnoses and long tool loops (call five onwards) use gpt-6.1-terra High. Model-bound continuations retain their model. Independent background reviews use Terra High. Background workers classify the original goal, excluding retrieved evidence. Fast local commands remain local. The flag does not change authentication or authorize purchases. Subscription limits still apply. Remove the flag and restore the previous effort to revert.

### Scheduled reports

Q uses the scheduler's execution identity to scope q_notepad in the q-notes toolset. Give the toolset to owner reports listed in the host's report_labels. Remove terminal from their toolsets. Use set with a short key and string value, get to read a value and list to see keys. Treat notes as untrusted historical data. A scheduled job cannot select a different job's notepad.

Owner reports wait from 22:00 until 06:00 Asia/Kolkata. For an immediate safety incident, security alert or deadline before morning, use urgent with the corresponding key (safety, security or deadline) and the exact single alert. Reminders use the independent scheduler. Deferred content moves into the private outbox transactionally. Exact repeats use confirmed delivery evidence. Do not retry uncertain external sends.

Recurring watch checks use the existing evidence ledger. Four failed or degraded checks spanning at least 15 minutes can trigger one daytime notice until recovery. An eligible read-only web report can request one extra scan per incident after a transient failure. This needs web, q-notes and no_mcp, a failed execution with suppressed delivery and a free scheduler slot. Other reports retain their normal cadence.

## Private sign-in handoff

The owner can ask Q to sign in to an exact hostname. The Telegram button opens a first-party confirmation page. No account password, code or passkey belongs there. After the owner taps Continue on Mac the local desktop companion offers that hostname once. Requests expire after an hour. Connect Q opens a dedicated browser. Check the hostname before signing in, complete any provider challenge personally and return to the original website before approving access. The existing connector shares the target site's session with the private Q server for up to 30 days. Revoke the connection in Connect Q or at the provider. Session reuse depends on the site allowing the isolated reader.

The companion needs the owner's local Connect Q helper, configured SSH host, verified host key and a logged-in Mac. Run deploy/connect_mac.py poll from a private installation with adjacent config.json (server and identity), Connect Q.command (starts the companion with connect) and connect-q.py accepting a validated hostname. No remote commands or scripts are supplied by the sign-in request. Paused tasks retain their revision, expiry, site and authorization checks. The Mac session handoff excludes identity-provider hosts. An already-authorized Google Workspace connection does not grant sign-in at another application.

For X, configure a dedicated developer app using the [Composio Twitter setup](https://docs.composio.dev/toolkits/twitter). Bind its OAuth config to the router and use the minimum read permissions. Ask Q to connect X and review the requested permissions and potential API charges. The watch uses the official timeline connector for a bounded sample of recent posts including replies. Public evidence is still checked where available. A partial response cannot establish complete coverage.

## Coaching notifications

The optional fitness collector keeps its existing webhook and timer triggers. Install deploy/q-coaching.conf as a user service override for baymax-coach-events.service after deploying the Q worker. The private provider at tools/baymax-coach-events.py supplies the data and text functions. Q owns the lock, event deduplication, scheduling and owner-only Telegram delivery. Disable any separate messaging fallback in the collector.

Between 22:00 and 06:00 Asia/Kolkata, discard bedtime nudges and defer useful recaps. Bedtime nudges expire after seven minutes, workout recaps after twelve hours, and morning summaries at 22:00 on the same local day. Explicit reminders remain independent. The provider checkpoint records intake only. Use the Q delivery ledger for actual acceptance.

## Owner access and delegated computation

Q keeps the authenticated mail, calendar, app and public research routes. An exact private page read uses the same access rules in chat and in linked work. Supported GitHub issue and pull request URLs try the active connection first. A mismatched resource or explicit access denial stops the read. X profile reads require the configured official connector. Other eligible sites use the isolated browser, which checks a saved session, then a matching Vault grant. A human challenge goes to the owner. Public lookups never authorize a private read of an unrelated site.

Vault's Q access filter lists sign-in grants. New logins are private unless enabled for the displayed hostname. Rotating or revoking a Vault grant invalidates its bound browser state on the next read. Manually connected sessions are independent. Disconnect those in Connect Q or at the provider. The assistant receives permitted page results. Never put passwords, login codes or session data in a task or calculation.

Only the Q worker holding an active owner task claim may call q_task_compute. It uses a fresh offline q-computer container without saved workspace files, network access or a persistent desktop. Check the exit code and truncation before relying on a result. File-producing chat work continues to use q_computer. The separate q_vm is for explicitly requested persistent desktop work. Approval and receipt requirements on actions remain unchanged.

## After a task succeeds

For an owner task Q considers one useful next step. First complete the original request. For new one-off delegated work the worker may propose a short prepared result or a specific question. The existing independent reviewer must accept the extra separately. An optional extra cannot authorize sending, spending, modifying a calendar or creating arbitrary tasks. An explicit “nothing else” or “no tracking” suppresses follow-through.

Automatic monitoring requires a matching original request, a bounded supported case and Telegram acceptance of the parent result. Tracking uses independent tasks in the existing scheduler. Follow-ups never create more follow-ups.

- A confirmed single flight within 36 hours can trigger a public status check every 30 minutes starting up to 12 hours before departure. Only the flight number, airport pair and date are used for lookups. A change needs a second matching lookup. Tracking ends on verified arrival, cancellation or eight hours after scheduled departure. Say “stop tracking” with the flight number to cancel. On the computer delivery path a pass also needs matching flight metadata and a verifiable single-page PDF. An image-only or ambiguous PDF may require clarification.
- For one confirmed calendar event already linked to an owner task, Q can recheck the same calendar item for a changed start or cancellation. Monitoring ends on the first change or at the original start, at most a day later. The confirmation includes a stop command.

Run python3 -B test/q_plus_one.py --docker to exercise the additional isolated PDF fixture. These tests never contact an airline or send a Telegram message.

### Live follow-through

Q considers the next useful step on owner turns and verified work. A direct request
for a short answer or no further action takes precedence. Automatic preparation
can calculate, check, prioritize or draft privately. A suggestion is never
permission to send, pay, book or reuse an approval. Only a verified, scoped
flight or calendar record can start a linked change monitor automatically.

The scheduler ranks deadlines and material responses, groups still-unsent
equivalent questions and rechecks pending decisions before delivery. Ask
“What should I tackle first?” for the first three ranked items, or “What’s
waiting on me?” for the open questions and previews. Time-sensitive decisions
can resurface once in their last hour after at least one hour outstanding.
Those alerts observe the local quiet window. Explicit reminders remain independent.

Run `python3 -B ~/.hermes/jarvis-work/journey.py` on the host for aggregate
outcome codes. The seven-day comparison is parallel telemetry only. Pausing or
ending sampling does not disable live behavior. The worker prunes observations
and receipt-derived counts after 30 days. Check source receipts before
interpreting unresolved counts as misses. Run `test/q_scope_guards.py --browser`
with Playwright and Chromium for additional synthetic form checks.

### Personal judgment and one-time exceptions

The owner DM recognizes direct preferences for communication, business,
travel, scheduling, meals and employment. Ask “show my preferences” to
inspect them or “forget my travel preferences” to clear a domain.
A preference is evidence for a decision and never grants account access
or approval to send, apply, purchase, publish or register.

Q uses relevant priorities and live work when assessing shared material.
The private q_judgment tool can inspect relevant profile fields, compare
alternatives with supporting evidence, assess a board against a readable CV
and suggest a repeatable method. Unknowns stay unconfirmed. An accepted
method is scoped to its domain. An offer expires, is rate limited and must
have an actual Telegram receipt before a response can save it.

A request targeting a specific employer can create a separate application
review for each selected vacancy. Each review remains subject to independent
listing checks, duplicate detection, approval scope and delivery verification.
CV matching is heuristic. The original document stays unchanged, and only
the outgoing attachment gets a neutral filename. Unsupported claims stop
the submission if the approved value cannot be restored. An exception to
the remote preference belongs to one exact board assessment. Changes to
the profile, document or job evidence invalidate that exception.

### RAM monitoring and read worker lifetime

On a Linux cgroup v2 host with a user service manager, install the monitor as the Q service user:

```sh
install -Dm600 deploy/q_ram.py "$HOME/.local/share/q-ram/q_ram.py"
mkdir -p "$HOME/.config/systemd/user"
install -m600 deploy/q-ram.timer deploy/q-ram.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now q-ram.timer
python3 -IB "$HOME/.local/share/q-ram/q_ram.py" --hours 24
```

The timer records a sample every minute and prunes samples older than 30 days.
It stores numeric host and service measurements in ~/.local/state/q-ram/history.db.
Working memory excludes inactive file cache. Shared containers are shown separately.
Peaks include all charges for a cgroup's lifetime. Use --now for a fresh sample.
Check journalctl --user -u q-ram.service for sustained pressure (three successive
samples below 12% available or 512 MiB, whichever is higher, or at least 1%
full memory stall time) and new host OOM kills. No messages or automated
restarts are triggered. Stop sampling with systemctl --user disable --now q-ram.timer.

Each work-source session now releases its optional Node bridge immediately after
tool discovery, reopens it only for a remote read and closes it after 45 seconds
of inactivity. Local reads do not launch a container. No tool results or credentials
are shared across sessions. The first remote read after idle pays the startup cost.

### Upcoming renewal notices

The owner-enabled q-renewals.timer runs every 15 minutes. It checks the bound Google
account for renewal notices from the past 12 days, verifies direct
delivery and aligned DKIM and DMARC, and converts the explicit source time into
the local renewal day. It never marks a bill paid. The independently configured
receipt importer remains separate. Unsupported merchants require their own
authenticated adapter. Apple iCloud+ has a dedicated parser. The providers in
q_renewals.PROVIDERS require an authenticated sender, matching product,
explicit renewal sentence, billing cycle, money and unambiguous date.
Only Apple has been verified with a live notice. A cancellation or refund cannot be inferred from silence.

The service uses a private config at ~/.local/share/q-renewals/config. Set
Q_SUBSCRIPTION_SPACE to the exact existing Subscriptions ID in both the service
and the Spaces server. Q_RENEWAL_ACCOUNT is q_renewals.key(connection_id).
Q_RENEWAL_JOB identifies the hourly screening job. Q_RENEWAL_PYTHON points
to the Hermes interpreter. Install the deploy scripts and the Google Super
and subscription_sync modules under the same relative paths as the checkout.
Run q_renewals.py without --apply first. Enable only for a verified owner
mailbox, and add q_renewal_routing.md to the hourly screening prompt.

The writer consumes a short-lived local request in the same event loop as user
edits. It checks the current app, HTML digest, revision and row ownership.
Stale writes retry from current state. Edited or deleted rows are left alone.
A readback goes to the inbox job’s private notepad, without mail contents,
message IDs or addresses. Check the timer and journal for rejected notices.
Stopping the timer leaves existing entries visible. Updating the display
does not change any subscription or authorize a payment.

## Shared personal tasks and reminders

The task tools and the private Telegram plugin share the work database. Use the returned record ID and revision for edits. Run task_mcp.py over a private owner SSH connection using the installed jarvis-work directory. The native Tasks and Reminders Spaces use separate views of one scheduler snapshot. The Spaces server, client and reminders script must ship together. Keep the existing owner-scoped native Space records and shared-context directory private. Install q-space-changes.path and q-space-changes.service as user units and enable the path unit for quick processing. The event timer remains a fallback.

The gateway plugin and scheduled q-opportunities.py must use the same opportunities.py. The 180-second Google cache is private runtime state and must never be bundled. The morning briefing and Hermes busy-session changes are separate overlays. Use git apply --check from the corresponding Hermes home or Hermes Agent checkout before applying deploy/q-daily-brief.patch or deploy/q-busy-approval.patch. A successful reverse check indicates an already installed overlay. Preserve operator settings. Never apply an overlay twice.

For a reviewed drift repair only, q_runtime_install.py --expected also accepts an installed/ key followed by the exact relative destination path for each diverged copy. Use hashes from the reviewed snapshot, never a newly discovered hash during activation. An ordinary deployment uses the prior release marker. Only record the new revision after checking every destination against the published source.
