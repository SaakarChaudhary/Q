<p align="center">
  <img src="docs/Q.svg" width="144" height="144" alt="Q">
</p>

<p align="center"><strong>Your personal assistant on Telegram.</strong></p>

<p align="center">
  <a href="https://github.com/SaakarChaudhary/Q/actions/workflows/checks.yml"><img alt="Offline checks" src="https://github.com/SaakarChaudhary/Q/actions/workflows/checks.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-92e7c9?style=flat"></a>
  <img alt="Python 3.11 or newer" src="https://img.shields.io/badge/python-3.11%2B-92beff?style=flat">
  <a href="https://github.com/SaakarChaudhary/Q/releases"><img alt="Developer preview" src="https://img.shields.io/badge/status-developer%20preview-e8c485?style=flat"></a>
</p>

<p align="center">
  <a href="https://formulaworks.in/q">Meet Q</a> ·
  <a href="#try-it-offline">Offline demo</a> ·
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/INSTALL-AI.md">Install with an AI agent</a> ·
  <a href="docs/ARCHITECTURE.md">How it works</a> ·
  <a href="SECURITY.md">Security</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

I always thought Bond had the better car and Q had the better job.

So I built a Quartermaster of my own. I wanted to hand over a job on Monday, change my mind on Wednesday, and pick it up on Friday without explaining the whole thing again.

> **You** · Keep an eye on Thursday’s sleeper from London to Edinburgh. A cabin under £200.
>
> **Q** · Just the one berth?
>
> **You** · Yes. Let me know if one opens up.
>
> *Two days and several unrelated conversations later…*
>
> **Q** · £185 for a cabin on the 23:45. You’d arrive at 07:23, with an hour to spare before your meeting.

*A little more time for yourself.*

## What can Q do?

**Brief you before the day starts.** Ask what needs your attention. Q can pull together your calendar, outstanding replies and deadlines, then flag the meeting you’ll need to prepare for.

**Catch up on email.** Ask what changed since you last replied, who’s waiting on whom, or which question everyone has politely avoided. Q can draft a reply for you to review.

**Research a decision.** Give Q the constraints that matter. Ask for a shortlist, the case against its first choice, or a comparison you can open in a spreadsheet. Follow the sources if you’d like to check the work.

**Keep watch.** Pick a page to monitor and tell Q what would make an update worth sending. Ask for a weekly brief or just a message when something changes.

**Pick up where you left off.** Reply to an earlier Telegram message to change the brief. Q keeps track of the work attached to that conversation, even after a restart. If a send times out, it checks for evidence of delivery before trying again.

## Make Q yours

Q is an open-source extension for [Hermes Agent](https://github.com/NousResearch/hermes-agent). You run it on your own Linux host with systemd user services, choose a model and connect a private Telegram bot.

Start with reminders and local tasks. Connect Google when you want Q to read your inbox or calendar. The sleeper example is fictional. For a watch like that, Q needs access to the listings and your meeting time.

[Install Q](docs/INSTALL.md) · [Give the setup guide to your AI agent](docs/INSTALL-AI.md) · [Connect Google and other tools](docs/INSTALL.md#optional-services)

**Privacy and permissions.** Q stores task history locally in SQLite. Your model provider may receive relevant parts of the conversation. Review [how Q handles your data](docs/ARCHITECTURE.md) and [which actions require approval](SECURITY.md) before connecting accounts.

**Developer preview.** This release includes the Telegram extension and background workers. The private Vault service, mobile app, hosted database and messaging bridges are separate projects. Some sign-ins and online forms still require your input.

## Try it offline

The [demo](examples/demo.py) runs on macOS or Linux with **Python 3.11+**. You can try it before setting up Hermes, Telegram or an API key.

```sh
git clone https://github.com/SaakarChaudhary/Q.git
cd Q
python3 -B examples/demo.py
```

The demo gives Q a supplier comparison, reloads it and checks that there’s still exactly one task. Everything runs in a temporary directory.

## Verify before connecting accounts

<details>
<summary>Run the offline checks and rehearse the installation</summary>

These are the same checks that run in [GitHub Actions](.github/workflows/checks.yml).

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B deploy/q_portable.py --check
.venv/bin/python -B test/jarvis_work_audit.py
.venv/bin/python -B test/install_check.py
```

The installer tests cover reproducible archives, repeated installation, rollback, conflicting owners and symlink handling.

</details>

## Contributing

I’d like Q to be as capable as we can make it, and easy enough to talk to before coffee.

If you’ve taught Q a useful routine or connected a tool you rely on, [send a pull request](CONTRIBUTING.md). If Q misunderstood you, [open an issue](https://github.com/SaakarChaudhary/Q/issues) with the exchange you expected and what happened instead. Use fictional details in public examples.

[Contributing](CONTRIBUTING.md) · [Report a vulnerability privately](SECURITY.md) · [Third-party software](THIRD_PARTY.md)

**MIT licensed** · Copyright © 2026 [SaakarChaudhary](https://github.com/SaakarChaudhary) · [License text](LICENSE)
