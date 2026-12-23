# Q Goals for Hermes

A private Telegram assistant that keeps track of work across messages and restarts. Q links a reply to the task it came from, asks for approval when an action needs it, and keeps receipts separate from drafts and attempts.

**Status · Developer preview.** This is an independent extension for Hermes Agent. The core runs locally with Python and SQLite. A live deployment requires a compatible Hermes gateway, model, Telegram account and Linux user services.

## Try it in a minute

From the repository root with Python 3.11 or newer on Linux or macOS, run the offline demo.

```sh
python3 -B examples/demo.py
```

It creates a temporary task, reloads the worker, checks that a repeated request selects the same task and stops it. No account, network access or API key is needed.

```text
Created: Compare two suppliers - waiting
After reload: same goal, no duplicate
Stopped. No messages sent.
```

## Working memory and recurring requests

Q searches the private owner’s past exchanges, earlier updates, open goals and recent agenda entries. Local history retrieval works without a model download. An optional local encoder adds semantic matching. Repeated questions can prepare relevant context ahead of time. Fresh checks, approval state and receipts take precedence over recalled information.

An ongoing read-only task can run until cancelled. The worker keeps the original schedule after a temporary outage, checks for duplicate goals and carries recovery history across restarts. Separate requests can share one message. Explicit deadlines and approvals continue to apply.

## What it does

- **Return to an old conversation.** Reply to a previous update while other work is open. Each incoming message keeps its own task reference and revision. When the original message cannot be identified, Q may need clarification.
- **Keep work moving.** One-off goals, recurring checks, reminders and counted research share a durable task ledger. Independent results can progress while another item waits for input.
- **Distinguish attempts from results.** The worker can check a destination or a matching receipt. A missing response holds a potentially completed write for reconciliation.
- **Use the right amount of detail.** Direct local time and date checks skip the model. More involved decisions can include alternatives, evidence and uncertainty. Request trimming is specific to supported OpenAI Codex Responses sessions.

## Try these after setup

1. Ask Q to compare two suppliers and include a source for each delivery estimate.
2. Ask for a reminder to review the comparison in 20 minutes.
3. Reply to the comparison and ask which supplier could meet a tighter deadline.
4. Ask what is still pending. Stop the goal when finished.

## Verify before connecting accounts

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B deploy/q_portable.py --check
.venv/bin/python -B test/jarvis_work_audit.py
.venv/bin/python -B test/install_check.py
```

The tests use temporary homes, fixtures and simulated transports. The installer check also builds two archives, compares their bytes, installs into a disposable home and checks rollback. GitHub Actions runs these checks without deployment credentials.

## Live setup and limits

Read [Installation and rollback](docs/INSTALL.md) before installing. Use a dedicated account. The installer changes the q profile, installs a plugin and writes two systemd user timers. You choose when to start them.

The plugin retains the internal name `jarvis-work` for compatibility. The default time zone is Asia/Kolkata. Google integrations, office document creation and browser checks have additional dependencies. The private Vault, mobile app, messaging bridges, hosted database and personal schedules are excluded. Some internal tool actions refer to those optional integrations. Leave them disabled unless you supply compatible services.

A local fixture pass cannot establish that a particular provider or employer portal will work. Complex sign-ins, personal declarations, multi-step server writes and verification challenges may require human assistance. No hosted service, model subscription, API credits or connected accounts are provided.

## Project guide

- [Architecture and evidence](docs/ARCHITECTURE.md)
- [Security and private reporting](SECURITY.md)
- [Contributing](CONTRIBUTING.md)
- [Third-party software](THIRD_PARTY.md)

## License

Copyright (c) 2026 [SaakarChaudhary](https://github.com/SaakarChaudhary). Licensed under the [MIT License](LICENSE).
