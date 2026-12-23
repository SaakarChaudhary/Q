<p align="center">
  <img src="docs/Q.svg" width="144" height="144" alt="Q">
</p>

<p align="center">
  <a href="https://github.com/SaakarChaudhary/Q/actions/workflows/checks.yml"><img alt="Offline checks" src="https://github.com/SaakarChaudhary/Q/actions/workflows/checks.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-92e7c9?style=flat"></a>
  <img alt="Python 3.11 or newer" src="https://img.shields.io/badge/python-3.11%2B-92beff?style=flat">
  <a href="https://github.com/SaakarChaudhary/Q/releases"><img alt="Developer preview" src="https://img.shields.io/badge/status-developer%20preview-e8c485?style=flat"></a>
</p>

<p align="center">
  <a href="#try-it-offline">Try the demo</a> ·
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/ARCHITECTURE.md">How it works</a> ·
  <a href="SECURITY.md">Security</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

**Q** is an independent [Hermes Agent](https://github.com/NousResearch/hermes-agent) extension that keeps track of unfinished work in your private Telegram chat. It remembers which message started a task, when to check back, and what evidence would show the work is done.

The idea is to see how much Q can take on while keeping the conversation this short.

> **You** Can I make the 6:10?
>
> **Q** If you run. The 6:25 gets you there four minutes later.

## Fifteen messages later, just reply

The conversation moves on. The worker restarts. You reply to that train message.

> **You** How long did I have to change platforms on the first one?
>
> **Q** Three minutes. Two platforms over.

This example illustrates how replies work. The [thread tests](test/q_threads.py) cover replies to the first and last of fifteen messages arriving while Q is busy.

## Try it offline

You need **Python 3.11+** on macOS or Linux. The demo runs in a temporary directory and blocks socket connections. You can try it without an API key, a Telegram bot or a Hermes installation.

```sh
git clone https://github.com/SaakarChaudhary/Q.git
cd Q
python3 -B examples/demo.py
```

```text
Created: Compare two suppliers - waiting
After reload: same goal, no duplicate
Stopped. No messages sent.
```

[Read the demo](examples/demo.py) to see Q reopen the same task after a restart. If you downloaded a ZIP, unpack it and run the last command from the folder containing `examples/`.

## What happens when plans change?

| In the chat | What Q keeps track of |
| --- | --- |
| You reply to an old message. | The original task and its revision, even if a newer conversation is active. |
| You repeat a request. | The existing goal, so a retry can reuse it without creating a second schedule. |
| You change a deadline. | The revised time and which earlier work is now out of date. |
| One source is unavailable. | The unresolved item and the remaining work that can proceed independently. |
| A send times out. | The uncertain outcome. Q checks for a receipt before another attempt. |
| You ask what’s still open. | Active goals, confirmed progress, pending decisions and scheduled routines. |

### Under the hood

```mermaid
flowchart LR
    A[Telegram reply] --> B[Match task and revision]
    B --> C[(SQLite)]
    C --> D[Worker]
    D --> E{Outcome}
    E -->|Needs input| F[Ask in chat]
    E -->|Uncertain| G[Check for a receipt]
    E -->|Confirmed| H[Record result]
    F --> C
    G --> C
    H --> C
```

The gateway handles conversation and quick reads. Two user timers handle due work and delivery. A local SQLite database holds the task history. An optional local encoder helps match related questions. The model provider can receive selected context. See [architecture and evidence](docs/ARCHITECTURE.md) for storage and retention details.

## Connect your own bot

Live use requires a **Linux host with systemd user services**, a compatible Hermes installation, a model provider and your own private Telegram bot. The installer uses the profile name `q` and the internal plugin name `jarvis-work`. The default time zone is Asia/Kolkata.

1. [Rehearse the installation](docs/INSTALL.md#rehearse-the-installation) in a temporary home.
2. [Install for one owner](docs/INSTALL.md#install-for-one-owner) and check access with a harmless reminder.
3. Enable [optional integrations](docs/INSTALL.md#optional-services) individually. Review [permissions and security](SECURITY.md) before connecting real accounts.

> [!IMPORTANT]
> This is a **developer preview**. The private Vault service, mobile app, hosted database, messaging bridges and personal schedules are excluded. Some actions require compatible services you supply. Sign-ins, declarations and complex forms can still require a person. The offline checks use synthetic data and cannot demonstrate live provider compatibility.

## Verify before connecting accounts

Run the same core checks as [GitHub Actions](.github/workflows/checks.yml).

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B deploy/q_portable.py --check
.venv/bin/python -B test/jarvis_work_audit.py
.venv/bin/python -B test/install_check.py
```

The installer tests cover reproducible archives, repeated installation, rollback, conflicting owners and symlink handling.

## Contributing

If you build something for your own setup that others might use, [send a pull request](CONTRIBUTING.md). Still thinking it through? [Share the idea](https://github.com/SaakarChaudhary/Q/issues/new).

Found a case where Q loses the thread or repeats a task? [Open an issue](https://github.com/SaakarChaudhary/Q/issues) with the smallest conversation that reproduces it, using made-up names and data. Please keep real chat logs, tokens and personal files private.

[Contributing](CONTRIBUTING.md) · [Report a vulnerability privately](SECURITY.md) · [Third-party software](THIRD_PARTY.md)

*With a nod to Q Branch.*

**MIT licensed** · Copyright © 2026 [SaakarChaudhary](https://github.com/SaakarChaudhary) · [License text](LICENSE)
