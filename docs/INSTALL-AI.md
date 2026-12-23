# Install Q with an AI agent

Give your AI agent this file and access to a terminal on the target host. Ask it to install Q for your private Telegram chat. It can inspect the host, reuse existing connections, run the checks and report which features it actually verified.

## 1. Identify the target and reuse what exists

Use the intended Linux host and its dedicated non-root service user. On macOS or a host without systemd user services, run the offline rehearsal and report what live setup still needs. Ask for the target host or numeric Telegram owner ID only if it cannot be determined from the request and the trusted configuration for that installation.

| Component | Required for | Existing setup to reuse |
| --- | --- | --- |
| Git or the Q source archive | Installing or updating Q | Use the requested tag or commit from `SaakarChaudhary/Q`. Record the revision. |
| Python 3.11+, `venv`, SQLite 3.35+, POSIX locking and system time zone data | Installer, SQLite and workers | Q's systemd services run `/usr/bin/python3`. Q's `work-source` bridge uses the exact interpreter used to install Q. Keep the installer venv at a stable path. |
| Linux with a running systemd user manager | Live reminders and background tasks | Reuse the dedicated service user and any existing `q` gateway manager. Inspect how it starts at boot. |
| Hermes Agent and the `q` profile | Model and Telegram access | Reuse the existing `q` profile and its working model/provider login. The model provider can be one already supported by Hermes. |
| Private Telegram bot and one positive numeric owner ID | Chat and proactive deliveries | Reuse the bot already attached to `q` and the verified private owner ID. The bot token must be available in `~/.hermes/profiles/q/.env` for delivery by the worker. |
| Composio **Google Super** | Optional Gmail and Google Calendar | Reuse the active Google Super accounts and approved scopes in the same Composio project. A Gmail or Calendar connector available to the installing AI is a separate connection. |
| Docker and `requirements-browser.txt` | Optional isolated browser and private sessions | Use the existing reviewed Docker setup and availability under the Q service user. Make the Python dependency available to each Q interpreter that needs private sessions. |
| `office-requirements.txt` | Optional PDF, spreadsheet, presentation and document features | Reuse a working venv at `~/.hermes/venvs/q-office-v1`. |
| Linux `libpsl.so.5` | Automatic employer-domain verification | Check the library is loadable from the worker. It is packaged as `libpsl5` or `libpsl5t64` depending on the distribution. Discovery of new employer domains fails closed without it. |

Inventory connection presence, account selection and status. Keep tokens, IDs, OAuth URLs containing credentials, and private logs out of the transcript. Existing connections belong to their original profile or service. Ask the owner to complete a missing sign-in through the provider's official flow. Keep going with independent checks while waiting. The portable release excludes the private Vault, mobile app and hosted messaging bridges.

Check the host as the service user. Run the last two commands only on the live Linux target. A missing user manager is a live-service blocker. If Q must run after logout or reboot, verify that the host keeps the user manager running and arrange user lingering with the operator if needed.

```sh
uname -s
git --version
python3 --version
/usr/bin/python3 -c 'import sqlite3, sys; from zoneinfo import ZoneInfo; assert sys.version_info >= (3, 11); assert sqlite3.sqlite_version_info >= (3, 35, 0); ZoneInfo("Asia/Kolkata"); print(sys.version.split()[0], sqlite3.sqlite_version)'
systemctl --user show-environment >/dev/null
```

## 2. Rehearse before changing the live profile

Run these commands from the Q source checkout or extracted release. To obtain a fresh checkout, run `git clone https://github.com/SaakarChaudhary/Q.git` and `cd Q`. If the owner specified a version, check it out before running the tests. Record `git rev-parse HEAD` for a checkout or the tag and archive checksum for a release. Use an existing venv at `.venv` if it matches the chosen interpreter. A failed rehearsal blocks the live installation until diagnosed.

```sh
umask 077
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B examples/demo.py
.venv/bin/python -B deploy/q_portable.py --check
.venv/bin/python -B test/jarvis_work_audit.py
.venv/bin/python -B test/install_check.py
```

`test/install_check.py` creates disposable homes, installs from a generated archive, verifies the deployed files, exercises repeated installation and rolls back. The demo and checks use synthetic state and do not send live messages.

## 3. Prepare Hermes and the private bot

1. Check `hermes --version`, `hermes profile list` and `hermes -p q gateway --help`. If Hermes is absent, install it from the official guide. If the profile is absent, create it with `hermes profile create q`. Check that it resolves to `~/.hermes/profiles/q` under this OS user. The portable installer and worker use these paths even if another `HERMES_HOME` is set. [Hermes setup](https://hermesagent.com/docs/getting-started/quickstart) · [Hermes profiles](https://hermesagent.com/docs/user-guide/profiles)
2. If the `q` profile has no working model connection, use `hermes -p q setup` to configure the intended provider. Reuse an existing provider session associated with `q` when possible. Configure private Telegram through `hermes -p q gateway setup` if missing. New bot creation or OAuth requires the owner to complete the provider prompt. Leave the bot private and confirm the owner has opened its DM with `/start`. [Hermes Telegram setup](https://hermesagent.com/docs/user-guide/messaging/telegram)
3. Reuse the verified owner ID from the current private setup. `TELEGRAM_HOME_CHANNEL` in `~/.hermes/.env` and `TELEGRAM_HOME_CHANNEL` plus `TELEGRAM_ALLOWED_USERS` in `~/.hermes/profiles/q/.env` must match that one owner. The installer writes missing values and refuses conflicts. If they disagree, confirm the intended account and deployment before changing anything. Make sure just one gateway consumes updates for this bot.
4. Verify the selected Hermes version supports the registration calls in `hermes/plugins/jarvis-work/__init__.py`, including `register_middleware("llm_request", ...)` and `pre_gateway_dispatch`. Upstream compatibility varies. Verify Q actually registers `jarvis_work` after startup. A generic Hermes reply alone does not verify Q.

## 4. Install and start Q

1. For an update, record which gateway and timers are running. Stop the `q` gateway through its current manager and stop both Q timers with `systemctl --user stop jarvis-work.timer jarvis-events.timer`. Let any running one-shot services finish before taking a backup. Back up the profile and environment with restricted permissions, and use a consistent backup of `~/.hermes/shared-context/work.sqlite3` if it exists. Review existing approved or overdue work before restarting the timers because it can resume after an upgrade.
2. Set `Q_OWNER` to the verified positive numeric ID in the installer's shell. Run the following as the service user. Keep the rollback ID from the installer. An existing unmanaged `~/.hermes/jarvis-work` needs an explicit migration plan or a separate account. Do not overwrite it.

   ```sh
   : "${Q_OWNER:?Set Q_OWNER to the verified private Telegram owner ID}"
   .venv/bin/python -B deploy/q_portable.py --install "$Q_OWNER"
   .venv/bin/python -B test/q_release.py --installed
   systemctl --user daemon-reload
   ```

3. If the worker cannot find Hermes, set an absolute `Q_HERMES_CLI` in a systemd drop-in for both `jarvis-work.service` and `jarvis-events.service`, then reload the user manager. The units search `~/.local/bin`, `/usr/local/bin`, `/usr/bin` and `/bin`. Restart the existing `q` gateway or use `hermes -p q gateway run` in the foreground for a fresh smoke test. For a new unattended setup, stop the foreground process and use `hermes -p q gateway install` followed by `hermes -p q gateway start` if a gateway service was not installed during setup. Verify it with `hermes -p q gateway status`. [Hermes gateway service](https://hermesagent.com/docs/user-guide/messaging)
4. Once the gateway is serving the intended private profile and the installed check passed, start the timers. Use these commands for a fresh install. On an upgrade, restore the previous running and enabled state unless the owner requested a change.

   ```sh
   systemctl --user enable --now jarvis-work.timer jarvis-events.timer
   systemctl --user list-timers jarvis-work.timer jarvis-events.timer
   ```

The installer enables `jarvis-work` and the local `work-source` bridge in `q`. It does not connect external accounts or grant permissions to send or submit anything.

## 5. Wire the requested optional features

### Gmail, Calendar and agenda

Use the existing Composio Google Super MCP endpoint for the approved account and project. The worker reads `COMPOSIO_MCP_URL` and `COMPOSIO_API_KEY` from `~/.hermes/profiles/q/google.env`. Reuse the existing file if valid. If using `Q_GOOGLE_ENV` to select a different file, set it for the gateway, both worker services and the agenda reader. Use an owner-only file outside the repository. Verify the remote endpoint before sending a key. An ambiguous account is a reason to ask which one to use.

From the owner chat, an account listing followed by a read-only Gmail or calendar request can verify the connection without sending email or editing a calendar. For scheduled agenda snapshots, reuse the existing Q reader schedule or schedule `/usr/bin/python3 -B ~/.hermes/jarvis-work/opportunities.py` as the service user. Keep the reader's normal output private because it can include personal titles and summaries. `--diagnose` returns coverage and a count for a smoke check. It may refresh the local agenda cache, so run it only for the intended installation. Confirm current coverage in the owner chat rather than treating a partial read as an empty agenda.

### Documents, browser and local recall

- **Documents.** Install `hermes/plugins/jarvis-work/office-requirements.txt` with `~/.hermes/venvs/q-office-v1/bin/python -m pip`. Create that venv with `python3 -m venv ~/.hermes/venvs/q-office-v1` if missing. Verify with a synthetic file.
- **Browser.** Build `q-private-web:1` with the Dockerfile and run the synthetic browser checks in the regular [installation guide](INSTALL.md#optional-services). Ensure any interpreter that actually opens private sessions can import `cryptography`, including `/usr/bin/python3` when the worker uses it. Use the host's managed Python packages for the system interpreter. Keep the runtime's network isolation. A passing fixture is evidence for that fixture, not a live employer submission.
- **Semantic recall.** Keep built-in local recall on a basic install. If requested, use the Linux x86-64 ONNX setup, package versions, model revision and checksum checks in the [installation guide](INSTALL.md#optional-memory-features). Reuse existing weights only if they match.

## 6. Verify and report

1. Record the installed revision, Hermes version, the active `q` gateway and both timer states. Check the two worker units for startup errors after their first run. Keep verbose logs local.
2. In the owner's private Telegram DM, verify a normal reply. Send `Remind me in 2 minutes to check Q setup` with a unique test label. Ask for its status, then verify the reminder arrives once in that same DM. If the user is the only person who can send DM messages, ask for that specific check and report it as pending. If an approved second test account exists, verify separately that it has no access to the owner’s work.
3. Test only the requested connections using reads or synthetic data. Do not send external email, create accounts, submit forms, or start a recurring campaign to test installation. Report the evidence for each feature actually exercised and the exact next action for anything still blocked. Separate offline checks, installed-file checks and live results.

If the installation must be reverted, stop the `q` gateway and timers, then follow [rollback](INSTALL.md#roll-back) using the identifier from this installation. If the installer reports newer edits, compare before restoring. Q's rollback preserves the ledger and cannot undo an external action that already happened.
