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
  <a href="#what-can-q-do">What Q can do</a> ·
  <a href="#try-it-offline">Offline demo</a> ·
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/ARCHITECTURE.md">How it works</a> ·
  <a href="SECURITY.md">Security</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

I've always wanted a Q of my own. So I started building one.

The ambition is to make Q as capable as possible, while keeping it effortless to talk to.

## What can Q do?

**Plan your day.** Get a morning rundown of your meetings, deadlines and loose ends. If the afternoon fills up, ask Q what can wait.

**Catch up on email.** Find the messages that need a reply, get the short version of a long thread, and review a draft before it goes out.

**Do the legwork.** Give Q a budget and a few things you care about. It can research options, compare the trade-offs and show you the sources behind its recommendation.

**Keep an eye on things.** Ask Q to watch a careers page for roles that fit your criteria, or to put together a weekly reading list. Choose a regular update or a heads-up only when something changes.

**Follow through.** Set a reminder, check whether someone replied, or pick up an earlier conversation by replying to the original message. You can have several things going at once.

You decide which accounts to connect. Email and calendar features need [Google setup](docs/INSTALL.md#optional-services). Q can work with reminders and local tasks without access to either.

## Make Q yours

Q runs on [Hermes Agent](https://github.com/NousResearch/hermes-agent). You host it, choose the model and connect your own Telegram bot. Live use requires a Linux host with systemd user services.

[Set up Q](docs/INSTALL.md) · [Have an AI agent install Q](docs/INSTALL-AI.md) · [Connect your tools](docs/INSTALL.md#optional-services) · [Review permissions](SECURITY.md)

Q keeps task history in a local SQLite database. Your model provider may receive relevant parts of a conversation when Q answers. Read [how Q handles your data](docs/ARCHITECTURE.md) before connecting accounts.

This is a **developer preview**. The private Vault service, mobile app, hosted database and messaging bridges are outside this release. Some sign-ins and online forms still need you to step in.

## Try it offline

On macOS or Linux with **Python 3.11+**, you can run a [small demo](examples/demo.py) without setting up Hermes, Telegram or an API key.

```sh
git clone https://github.com/SaakarChaudhary/Q.git
cd Q
python3 -B examples/demo.py
```

The demo creates a temporary task and reloads it. It sends no messages. To chat with Q, follow the [installation guide](docs/INSTALL.md).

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

It's open source. Make it yours, break things, build things, and contribute back.

If you’ve connected a tool you use every day or taught Q a useful routine, [send a pull request](CONTRIBUTING.md). Ideas and bug reports are welcome in [Issues](https://github.com/SaakarChaudhary/Q/issues). Please use made-up data and keep personal details out of public posts.

[Contributing](CONTRIBUTING.md) · [Report a vulnerability privately](SECURITY.md) · [Third-party software](THIRD_PARTY.md)

**MIT licensed** · Copyright © 2026 [SaakarChaudhary](https://github.com/SaakarChaudhary) · [License text](LICENSE)
