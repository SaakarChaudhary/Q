# Installing Q

Installing with an AI agent? Give it the [AI installation guide](INSTALL-AI.md).

## Requirements

Use a dedicated Linux user with a local filesystem, systemd user services, Python 3.11 or newer and SQLite 3.35 or newer. Automatic employer domain verification also requires libpsl.so.5 on Linux. If it is absent, discovery of new employer domains fails closed. The demo and standard tests also run on macOS. The runtime relies on POSIX file locking and the system time zone database.

Install [Hermes Agent](https://github.com/NousResearch/hermes-agent) separately. Create a profile named `q` under the default Hermes home and configure your model provider and private Telegram bot using your Hermes installation. The gateway must support the hooks and request middleware registered in `hermes/plugins/jarvis-work/__init__.py`. Check these before rollout. The extension also uses internal Telegram adapter methods for optional reactions. Compatibility with every upstream version has not been established.

The user services execute `/usr/bin/python3`. Verify that interpreter and make the Hermes CLI available to the service user. When the CLI is outside the configured search path, set `Q_HERMES_CLI` in both systemd user units with a local drop-in. Use an absolute path. The source bridge uses the interpreter that runs the installer, so retain its virtual environment.

## Rehearse the installation

Run the tests in the [README](../README.md). The following additional rehearsal writes only to a temporary directory.

```sh
demo_home="$(mktemp -d)"
.venv/bin/python -B deploy/q_portable.py --install 777 --home "$demo_home"
HOME="$demo_home" .venv/bin/python -B test/q_release.py --installed
```

The numeric ID in the rehearsal is synthetic. Keep the displayed rollback identifier. Do not start services for this temporary profile.

## Install for one owner

Use your actual numeric private Telegram user ID for `Q_OWNER`. The installer checks for conflicting owner values and rejects an unmanaged runtime. It updates the root and profile environment files, profile configuration and assistant instructions, and writes runtime files under `~/.hermes/jarvis-work`. It installs user service definitions in `~/.config/systemd/user`. The q profile queues overlapping chat messages. Existing configuration formatting or comments may change when YAML is rewritten.

Stop the q gateway and both timers before upgrading. Keep your own backup of the profile and ledger. Run from the repository root as the dedicated user.

```sh
.venv/bin/python -B deploy/q_portable.py --install "$Q_OWNER"
.venv/bin/python -B test/q_release.py --installed
systemctl --user daemon-reload
systemctl --user enable --now jarvis-work.timer jarvis-events.timer
systemctl --user list-timers jarvis-work.timer jarvis-events.timer
```

Start the gateway that serves the q profile. Verify private chat access with a harmless reminder and a status request. Confirm that another chat cannot trigger an action. No campaign starts during installation. Do not grant standing permissions until you have verified scope, account selection and receipt handling.

## Optional services

- **Google** uses a separately configured Composio Google Super connection. Supply a private file at `~/.hermes/profiles/q/google.env` or set `Q_GOOGLE_ENV` to its path. Required names are `COMPOSIO_MCP_URL` and `COMPOSIO_API_KEY`. Use the trusted endpoint for your own account, restrict file permissions to the owner and keep it outside the repository.
- **Documents** use a separate environment. Create it with `python3 -m venv ~/.hermes/venvs/q-office-v1` and use its pip to install `hermes/plugins/jarvis-work/office-requirements.txt`.
- **Browser** needs Docker and the Python dependencies in `requirements-browser.txt` in each runtime that uses private sessions. Review Docker permissions first. Build the image and run the isolated checks below. The build requires internet access. Tests use synthetic sites and documents.

```sh
docker build -t q-private-web:1 -f hermes/plugins/jarvis-work/Browser.Dockerfile hermes/plugins/jarvis-work
.venv/bin/python -m pip install -r requirements-browser.txt
for check in q_browser q_receipts q_portal q_browser_flow q_ten_forms; do
  .venv/bin/python -B "test/$check.py" || exit 1
done
```

## Roll back

Stop the gateway and timers. Substitute the identifier printed by the installer for `BACKUP_ID`. If the installer reports newer edits, compare them before restoring. The rollback checks file content and leaves the SQLite ledger, backups and external actions intact.

```sh
systemctl --user disable --now jarvis-work.timer jarvis-events.timer
.venv/bin/python -B deploy/q_portable.py --rollback "$BACKUP_ID"
systemctl --user daemon-reload
```

Restart only the components that were in use before the change. For a rehearsal, supply the same `--home` to rollback.

## Optional memory features

The default search uses local words and topic history. The gateway can also use a local ONNX model on Linux x86-64. No weights are bundled. Create a private directory named `recall-encoder` under the Q profile, with the following contents.

- Install `onnxruntime==1.22.1`, `tokenizers==0.21.4` and `numpy==2.2.6` into the `lib` subdirectory with pip `--target` for the host's `/usr/bin/python3`. The reference runtime uses Python 3.12.
- From [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41), save `onnx/model_quint8_avx2.onnx` as `model.onnx` and `tokenizer.json` under its original name.
- Check the model SHA-256 against `b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21` and the tokenizer against `be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037`. Reload the plugin after installation.

The private agenda cache needs an external scheduled reader. If you configure the optional Google integration, schedule the included `opportunities.py` reader separately. Without a recent snapshot, Q flags missing coverage. The installer turns routine memory notifications off. It does not start jobs, install model dependencies or connect accounts.
