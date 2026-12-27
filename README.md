<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/Q-upright-black.gif">
    <img src="docs/Q-upright-white.gif" width="180" height="180" alt="Q">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/SaakarChaudhary/Q/actions/workflows/checks.yml"><img alt="Offline checks" src="https://github.com/SaakarChaudhary/Q/actions/workflows/checks.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-92e7c9?style=flat"></a>
  <img alt="Python 3.11 or newer" src="https://img.shields.io/badge/python-3.11%2B-92beff?style=flat">
  <a href="https://github.com/SaakarChaudhary/Q/releases"><img alt="Developer preview" src="https://img.shields.io/badge/status-developer%20preview-e8c485?style=flat"></a>
</p>

<p align="center">
  <a href="https://formulaworks.in/q">Meet Q</a> ·
  <a href="#what-can-q-do">Capabilities</a> ·
  <a href="#connect-your-tools">Connections</a> ·
  <a href="#try-it-offline">Offline demo</a> ·
  <a href="docs/INSTALL.md">Install</a> ·
  <a href="docs/ARCHITECTURE.md">How it works</a> ·
  <a href="SECURITY.md">Security</a> ·
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

I always thought Bond had the better car and Q had the better job.

So I built a Quartermaster of my own. I wanted to hand over a job on Monday, change my mind on Wednesday, and have the answer by Friday without explaining the whole thing again.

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

**Brief you before the day starts.** Ask *“What needs my attention before noon?”* With your calendar and inbox connected, Q can bring together the meeting you need to prepare for, the reply you owe and the deadline that quietly moved to Friday.

**Read the correspondence.** Ask what changed in a long email thread, who’s waiting on whom, or which question everyone has politely avoided. Q can draft a reply for review and check later to see whether anyone answered.

**Research a decision.** Give Q a budget, a deadline and the one thing you refuse to compromise on. Ask for a shortlist with sources, a spreadsheet comparing the options or a one-page brief making the case against the favourite.

**Keep watch.** Follow a careers page, track a shortlist of openings or collect reading for the weekend. Choose a regular briefing or ask Q to interrupt you only when something changes.

**Take a change of plan in stride.** Reply to Monday’s message on Friday with *“Same brief, but keep it under £150.”* Q revises the original task. Work survives restarts, and when a send times out, Q looks for evidence of delivery before trying again.

**Keep several conversations going.** Q uses Telegram reply IDs, open questions and recently delivered messages to interpret short answers. If Q is still working after three seconds, a temporary reaction appears until the reply arrives. Reply directly to a message to select a particular thread.

**Build a [Space](hermes/q-mini/README.md).** Ask for a reading list, subscription calendar or another small app. Stateful apps have a save and reopen check. The built-in Reminders view follows chat reminders. You can also move a Space to Trash or restore it.

**Run code.** Choose a temporary Docker workspace for files and previews or a [persistent VM](docs/SERVICES.md) for longer projects. Both require local setup.

## Connect your tools

Telegram is where you brief Q. Your connections determine what it can look up and act on. Start with a private bot and add the services you actually use.

### Composio · Gmail, Calendar and other apps

Q’s built-in Google integration uses **Composio Google Super**. For other apps, such as GitHub, Linear or Slack, you can give Hermes access to your own Composio session through the Model Context Protocol (MCP).

<details>
<summary>Connect a Composio project</summary>

1. In [Composio](https://dashboard.composio.dev/), create or reuse a project. [Create a session](https://docs.composio.dev/docs/sessions/create-and-reuse) with a stable user ID for the owner. Enable the toolkits you want, including `googlesuper` for Q’s Google features. A scoped key needs session management to configure sessions and session tool execution to use them.
2. [Authorize the account](https://docs.composio.dev/docs/sessions/connections) for each app through its sign-in link. Enabling a toolkit makes its actions discoverable. Signing in gives those actions access to the account you choose.
3. For Google, save the session’s MCP URL and project key as `COMPOSIO_MCP_URL` and `COMPOSIO_API_KEY` in `~/.hermes/profiles/q/google.env`. Restrict the file to the service user with `chmod 600 ~/.hermes/profiles/q/google.env`. See [Google setup and agenda refresh](docs/INSTALL-AI.md#gmail-calendar-and-agenda).
4. For general app access, put the same two variables in the Q profile’s private `.env` and merge this entry into the existing `mcp_servers` section of `~/.hermes/profiles/q/config.yaml`. Preserve the installer’s `work-source` entry.

```yaml
mcp_servers:
  composio:
    url: "${COMPOSIO_MCP_URL}"
    headers:
      x-api-key: "${COMPOSIO_API_KEY}"
```

Run `hermes -p q mcp test composio`, enable the server for Telegram in your profile’s tool settings, then restart the Q gateway. Verify with a read such as *“Which GitHub account is connected?”* If an app is missing, check the session’s enabled toolkits and the account connected under that user ID.

Once the session is configured, try *“Connect GitHub”* in Telegram. The local action catalog helps Q choose tools. Each connection still requires provider authorization.

[Composio over MCP](https://docs.composio.dev/docs/sessions-via-mcp) · [Hermes MCP configuration](https://hermesagent.com/docs/user-guide/features/mcp)

</details>

### WhatsApp · Baileys

Hermes can pair with WhatsApp as a linked device through **Baileys**. Q’s task controls stay in your private Telegram chat.

<details>
<summary>Pair WhatsApp and check the connection</summary>

1. Install Node.js 20 or newer and npm on the Hermes host. Run `hermes -p q gateway setup` and choose **WhatsApp**.
2. Select the account mode and restrict access to the intended chats. On your phone, open **WhatsApp → Settings → Linked Devices → Link a Device** and scan the QR code. Run `hermes -p q whatsapp` to open pairing again.
3. Restart the gateway and run `hermes -p q gateway status` to check the adapter.

Pairing connects the channel. The optional [history adapter](hermes/plugins/whatsapp-history) and [sender](hermes/plugins/whatsapp-send) require separate setup. Read the [service notes](docs/SERVICES.md) before enabling them.

[Hermes WhatsApp setup](https://hermesagent.com/docs/user-guide/messaging/whatsapp)

</details>

### Voice calls · VoIP

Q can preview a single English call to an approved Indian number through [Bolna](docs/VOICE.md). Review the number, call brief and estimated cost in Telegram. Only the owner can confirm. Calling is disabled until configured.

For other providers, Hermes offers an optional telephony skill. Twilio can deliver a spoken message. Vapi or Bland can handle a two-way conversation. Each requires a provider account and may incur call charges.

<details>
<summary>Set up a calling provider</summary>

```sh
hermes -p q skills install official/productivity/telephony
```

1. Choose a provider and configure an outbound number you control. For Twilio, save `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_PHONE_NUMBER` in the Q profile’s private `.env`.
2. For conversational calls, set `PHONE_PROVIDER` to `vapi` or `bland`. Vapi uses `VAPI_API_KEY` and `VAPI_PHONE_NUMBER_ID`. Bland uses `BLAND_API_KEY`.
3. Start a fresh Hermes session, load the telephony skill and run its `diagnose` check. For a first call, use your own number and confirm the destination and the message before placing it.

Calling runs through the optional Hermes skill. The Q worker does not place calls as part of a routine watch.

[Hermes telephony guide](https://hermesagent.com/docs/user-guide/skills/optional/productivity/productivity-telephony)

</details>

### Documents, web research and recall

- **Documents.** Install the office environment to produce Excel workbooks, Word documents, PowerPoint decks and PDFs. [Set up document tools](docs/INSTALL.md#optional-services)
- **Browser.** Build the isolated Docker image to work with supported forms and uploads. Try the synthetic sites before using a live account. [Run the browser checks](docs/INSTALL.md#optional-services)
- **Memory.** Q keeps task history locally. Add the optional on-device encoder to help it recognise a subject when you phrase a question differently. [Configure local recall](docs/INSTALL.md#optional-memory-features)

## Make Q yours

Q is an open-source extension for [Hermes Agent](https://github.com/NousResearch/hermes-agent). You run it on your own Linux host with systemd user services, choose a model and connect a private Telegram bot.

Reminders and local tasks work with the base installation. The fictional sleeper example above assumes access to the listings and your meeting time.

[Install Q](docs/INSTALL.md) · [Give the setup guide to your AI agent](docs/INSTALL-AI.md) · [Choose your connections](#connect-your-tools)

**Privacy and permissions.** Q stores task history locally in SQLite. Your model provider may receive relevant parts of the conversation. Review [how Q handles your data](docs/ARCHITECTURE.md) and [which actions require approval](SECURITY.md) before connecting accounts.

**Developer preview.** This release includes the Telegram extension and background workers. The [optional services](docs/SERVICES.md) include Spaces, Vault, the desktop VM and WhatsApp adapters. The portable installer leaves these services off. Some sign-ins and online forms still require your input.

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

For optional project recall, the seven-day read-only trial and receipt reconciliation, see [Project memory](docs/GBrain.md).

[Outcome plans and Upcoming](docs/OUTCOMES.md) covers monitored events, private reminders, review and reversible Space controls.
