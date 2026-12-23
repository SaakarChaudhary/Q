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

## Job applications across multiple employers

A counted run uses a separate case for each employer. The coordinator reviews up to 15 listings at once and prepares up to three cases per timer pass. A site that asks for human verification keeps its own hold. Other matches can proceed. Receipt evidence determines the count. A pending or uncertain write reserves capacity until reconciled.

Q retries temporary listing failures after one, five and fifteen minutes while the original authorization is active. The schedule is stored with the task revision, employer and listing. These retries apply only to reads that occur before registration. Workday listing, application and résumé-upload links for the same tenant and requisition share a duplicate check.

With a supported Workday vacancy URL, job_access checks the public account screen. It reports a fixed category such as human verification or a consent prompt. This check sends no forms and returns no field values. Missing employer metadata never authorizes a submission. The private Vault service handles registration for supported forms. Dynamic Workday sign-up and legal consent still require review.

On a host with the isolated browser image installed, run `python3 -B test/q_ten_forms.py --mixed` to exercise 20 simulated receipts plus a held site and a replacement. The scenario supplies fixture listings and synthetic responses. It makes no requests to employers.

## Short chat turns

For an owner asking about a specific task, Q checks the current revision, actual approvals and pending verification records. A reply to an old message stays bound to that message. A named lookup requires a unique subject. Ambiguous questions and requests that combine a status check with another instruction stay with the full agent.

A direct count such as “Apply to 20 jobs for me” starts a background search only with an approved reusable profile that covers the count. One-time and daily approvals cannot authorize another batch. A simple request with one supported Workday link creates a tracked application goal with a review step. Saving the request grants no account or submission permission. A reaction acknowledges queuing. A receipt confirms an action. More complex instructions stay with the full agent.

### Individual reviews for counted applications

A worker assigned a counted application task can now suggest a web form with a single owner-uploaded résumé. The form and receipt must use the candidate’s site. Q checks the employer, attachment field, email, application title, prior attempts and remaining capacity. The owner must review and approve the exact preview. The worker verifies the PDF again at dispatch. A delayed confirmation triggers a receipt read without replaying the submission.

The optional office environment can read up to four PDF pages for matching. Install pypdf in the worker interpreter or its office environment to enable this step. The worker extracts a limited set of professional lines and treats them as untrusted data. A chat attachment has no verified relationship to a file inside an encrypted vault. A correction to eligibility checks can update an existing uncommitted task without changing its unit, permissions or deadline.

The optional local attachment service supports an explicit `resume=vault` source. A job can reference a selected PDF by its name, digest, expiration and grant identifier. Approval, replacement and revocation checks bind to that selection. A request for a missing Vault document stops without substituting an upload. The standalone release excludes the private service. Existing installations can continue using the approved Telegram upload path.

## Public vacancy discovery

Q retains provider and board names from public search result URLs for 30 days. The read-only `job_discover` action accepts search terms and an optional public board URL. It reads published openings from Greenhouse, Lever and Ashby using fixed HTTPS hosts. This is board-by-board coverage. Q cannot search a provider's entire inventory from a single employer link.

A pass refreshes at most nine due boards with three workers. Q keeps minimal listing fields for one hour, reports partial reads and holds unavailable sources for later. It checks local action records before returning up to twelve ranked leads. A lead is only a candidate for review. The original listing, eligibility, salary and destination still require verification. No private query, résumé or applicant field is sent to the feed endpoints.

For installations with local SearXNG and an explicitly configured free Keenable extraction service, eligible empty searches can use Yahoo and Keenable concurrently. The search result is deduplicated and capped. A failed search does not establish the absence of matches.

Provider references cover the [Greenhouse job board](https://docs.greenhouse.io/job-board.html), [Lever public postings](https://github.com/lever/postings-api) and [Ashby public postings](https://developers.ashbyhq.com/docs/public-job-posting-api).

When a parallel application goal is between scheduled passes, the idle worker can prepare public listing details from its existing index. It checks up to four openings per batch and waits at least 90 seconds between batches on a goal. It gives different employers a turn, skips fresh results and prioritizes previously unread postings. A denied or rate-limited board goes on hold. This process excludes fixed shortlists, unstarted searches and completed or cancelled tasks. It cannot approve a submission, change a deadline or contact a recruiter.

Explicit city and remote-country alternatives narrow these public reads. The ranking step surfaces pay evidence found beyond the first results page. A mention of compensation still needs to be verified against all requirements.

### Fast follow-ups during a running request

On Hermes installations with the shared session queue, Q keeps private owner replies and standalone questions separate before the adapter groups rapid messages. The same Hermes authorization and delivery path handles each message. Ordinary text fragments keep the default debounce. Legacy adapters retain their original behavior.

Run `python3 -B test/q_threads.py --hermes` in the Hermes environment to exercise simultaneous replies to different earlier messages with the native burst handler and a simulated transport.

## Incoming confirmation checks

Q reopens a candidate acknowledgement through the selected mailbox before closing a tracked application. It checks the message ID, sender, recipient when supplied, timestamp and content. It leaves ambiguous or truncated records unresolved. A positive preview cannot override a refusal in the reopened message.

For counted submissions, the mailbox and listing must match a recorded attempt. Form receipts also have to identify the approved role. A matched delayed email closes that attempt and cancels any further browser receipt check in the same transaction. A read-only request to monitor existing receipts can still observe externally submitted applications.

### Short recaps

For an explicit short comparison of earlier findings, the private gateway can ask its configured model to summarize a few relevant past answers without tools. It skips this route for mixed instructions, live checks, sensitive topics and quoted edits. A two-item comparison must have distinct supporting terms from two records. Missing support or a declined answer returns control to the regular agent. The gateway can prepare the configured profile's client on an owner turn without issuing a model request.

The application worker gets separate checks for the requested PDF, readable matching evidence and ledger coverage. Local employer history and connected mailbox coverage remain separate.
