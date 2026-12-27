# From request to verified outcome

The private Telegram gateway keeps ordinary conversation on the fast path. When delegating work, preserve the user's objective, constraints and next useful authorised action. Each stored task plan identifies its executors and what counts as proof. Q checks capability boundaries and can ask a second agent to compare a proposed compound workflow against the current request. The plan reviewer cannot grant a permission or perform the task. A failed plan can be corrected once. A missing source or unresolved decision should be surfaced before making a commitment.

## Event watches

For example, ask Q to watch a publisher's announcements and remind you of an announced workshop. Supply the original HTTPS publisher, a clear trigger and timezone. A structured plan can use the following fields alongside the usual title, instructions and source ID.

```json
{
  "objective":"Be ready when registration opens",
  "source_url":"https://example.org/events",
  "trigger":"Official announcement of the next registration opening time",
  "effect":"reminder",
  "until_stopped":true,
  "mode":"change",
  "minutes":15,
  "timezone":"America/Los_Angeles",
  "windows":[{"start":"00:00","end":"06:00","minutes":60},{"start":"08:00","end":"20:00","minutes":15}]
}
```

The private owner confirms the exact preview with the supplied watch code within 15 minutes. The scheduler stores UTC slots. Windows include their start and exclude their end. PST means fixed UTC minus eight hours. Use an IANA zone for seasonal clock changes. A delayed check skips missed intervals. A failed evidence review does not stop the parent routine. Repeated failures generate a health notice and appear in Upcoming.

A researcher can return evidence but cannot schedule reminders. The reviewer checks the actual source and timing text. The host checks the source path, resolves the local date before converting to India time, updates the private reminder transactionally and reads it back. A post ID can supply the X publication instant but cannot prove authorship or content on its own. Corrections must explicitly reference an already observed event. If the publication has no verifiable time, a reviewed announcement can still be reported without a reminder. A reminder receipt confirms scheduling. Transport acceptance is tracked separately.

## Owner controls

Open Reminders in Spaces to see Upcoming. Eligible actions use the task ID and revision, pass through the authenticated native screen and are checked again by the worker. The UI waits for the worker to apply or refuse a change. Shared watches, managed cron jobs and operations needing an approval or a receipt may be read-only. Cancel a waiting reminder with stop. Use edit_reminder to change a pending reminder without creating another. Pausing a watch prevents new checks, while already scheduled reminders have their own controls.

Name a Space to move it to Trash. Implicit or uncertain requests may require confirmation. Undo restores the last verified move when the app and its saved state have not changed. Vault is protected. Forwarded messages, ambiguous names and unconfirmed tool arguments do not grant access.

## Operations

Install the matching runtime and Mini App together. The worker needs the existing private work database and space-state directory. Use the same Q_PUBLIC_ORIGIN, owner, app and state directories as the signed Spaces service. Updates to the worker schema are additive. Keep the previous application and service configuration for rollback. Do not restore an old database over later approvals or deliveries.

Q_BRAIN_OUTCOMES=1 on the worker enables idempotent metadata-only staging for verified reports. Human review remains required before any export to the approved knowledge folder. This switch does not grant access to accounts or activate memory in replies.

Run python3 -B test/q_release.py for offline checks. Pass extra integer seeds to test/q_random_workflows.py to replay scheduler, review failure, restart, cancellation and reminder cases. Use node --test hermes/q-mini/server.test.mjs and node test/q_upcoming_browser.mjs with Playwright and Chromium for the dashboard.
