# How a request becomes a result

The main package is [hermes/plugins/jarvis-work](../hermes/plugins/jarvis-work). Its name stays stable so the gateway, tools and worker services agree on the plugin identity.

1. **Ingress.** The gateway checks the private owner and chat before accepting a turn. The conversation module records the selected message, task and revision. A later reply can select a different goal without changing the earlier turn's selection.
2. **Context.** Q reads current goal status and prior evidence. It stores references and hashed topic words for follow-ups. Message text may still exist in Hermes and the delivery ledger. The response middleware budgets completed tool traces separately from live work.
3. **Work.** The work timer claims due tasks. The planner tracks allowed steps, while the worker evaluates new evidence and may request a missing decision. A task revision invalidates outdated work.
4. **Approval.** The event timer processes eligible actions. Some actions require a delivered preview. A campaign approval defines a wider, explicit scope. A reminder or a reply on a different message grants no additional authority.
5. **Reconciliation.** A provider's acceptance, a sent copy and an employer's response are different stages. If a write might have happened, Q holds the reservation and looks for evidence. Browser history that is loading or contradictory cannot prove success.

## Storage

The private ledger lives in `~/.hermes/shared-context/work.sqlite3`. It uses separate read and write connections per thread with durable SQLite commits. Use the SQLite backup API or stop writers and take a consistent snapshot. Copying a live database file alone can miss data in its write-ahead log.

## Tests and measurements

The release suite uses disposable state. The optional browser checks intercept requests. The ten-form scenario verifies ten synthetic receipts, with no employer contacted. Run `python3 -B test/q_benchmark.py` to measure warm local processing in microseconds. Model calls, real message delivery, network latency and browser startup are excluded.

## Limits

Only the private q profile is supported. The standalone worker has no private Postgres or mobile dependency. Hooks for external messaging, managed sign-in and dedicated vault enrollment require services that are outside this project. The site-specific public careers reader is read-only. It cannot submit an application. Workday challenges and workflows requiring multiple independent writes may need direct human action.

## Local retrieval

For an authorized Telegram DM the plugin ranks eligible private exchanges, prior deliveries, local work and recent agenda metadata. It examines up to 800 session rows, 240 exchanges and 300 previous deliveries. The gateway precomputes subject weights and evidence for up to eight recurring questions. It checks the source version before using a cached index. RAM holds short-lived associations for up to 15 minutes plus the cleanup interval. The original message stores have their own retention policies. Answer generation can send selected evidence to the configured model provider. Predicted topics never authorize actions. Use a dedicated private runtime.

A goal records whether its deadline was automatic. Moving it recalculates a default window. An explicit deadline remains binding. Request identity separates scheduled time from the next retry. The release check includes regression cases for changed instructions, duplicate requests, chat delivery errors, unrelated subjects and resumption.

## Verified method reuse and reply timing

The reviewer checks a proposed learning rule against the task before it can enter the private method store. A later request in the same task family can reuse it. The worker checks the original successful validation against the exact task revision, occurrence, owner and family. The next reviewer receives the rule and its validation status without copying the original task or its correspondence. Rules never authorize actions.

For supported native Telegram replies, the gateway logs timing measurements through the first successful reply attached to the incoming message. Interim sends, unrelated messages and subsequent chunks do not count. The timing entry contains a route and durations only. Telegram timestamps are rounded to the second, and the send acknowledgement does not establish the time of screen display.

## Calendar coverage and candidate history

The optional calendar collection records its actual end boundary. Date and time-range questions require a recent snapshot covering the full requested interval. Partial or missing sources defer to the agent. Calendar events, due dates and Q reminders are separate. When relevant, a previous dated notice appears as historical context only. Schedules and permissions cannot be created from that evidence.

The read-only job_access operation checks the selected connected mailbox for Workday candidate history associated with a specific tenant. A previous application is a hint, not proof of current login access. A credential missing from the local store does not imply a new account is needed. The check never changes an account, requests a password reset or submits a form. The portable package does not include the private sign-in service.
