# Q Vault

Open **Spaces** in Q’s private Telegram chat, then tap **Vault** at the top. The first launch creates a vault only after you choose a unique passphrase of at least 14 characters. Store a recovery copy of the passphrase separately. Q cannot reset it. Avoid entering credentials in chat.

Logins support an account name, website, username, password and notes. A file entry accepts an attachment up to 8 MiB. The encrypted database is limited to 24 MiB. You can search, edit or delete individual items, generate a password, rotate the vault passphrase and export a KDBX backup. Open the backup with a compatible KeePass client using the vault passphrase. Export individual files only to trusted destinations because these exports are decrypted. Password copies enter the system clipboard.

## Automatic sign-in

New manual logins and older entries without an access setting are **Private**. Unlocking preserves existing explicit grants. Separately approved registration workflows retain their verified enrollment behavior. Unconfirmed candidates stay private.

Open a login, enter its exact HTTPS sign-in page, username and password, check the hostname under **Q access**, turn on **Use for sign-in** and save. The sign-in service can fill the login for that origin on future tasks. Q’s assistant does not receive the password. Changing the hostname requires fresh approval. Only one login per origin can be enabled. Select **Q access** on the Vault shelf to review enabled logins and search by title or site. To revoke, open the login, switch **Use for sign-in** off and save.

URLs with query strings, fragments, credentials in the URL, nonstandard ports or complex paths are unsupported.

For an owner task, Q checks for an existing session first. An isolated sign-in process can use the saved credential without another approval, even when the Mac is asleep. An authenticated cookie session is cached encrypted for up to seven days, subject to the site's expiry and a current Vault grant. Editing the credentials invalidates the older session. Disable automatic sign-in and save, or delete the item, to withdraw access. Q checks the grant before reuse. The timer also removes invalid cached sessions. Revocation does not cancel already submitted work or log out other devices. Use the site's own controls to revoke remote sessions.

## Sign-in verification

Open a login and choose a Second step. Existing logins default to Ask me when needed. To delegate verification, enable automatic sign-in and choose one method per site. Changing the method replaces the grant and invalidates the old session.

- **Email code.** Use the account's exact Gmail address as the username. Enter the complete sender address used for that site's sign-in notices. The private broker uses the connected Composio Google Super identity, checks for a fresh, unambiguous sign-in notice and validates recipient, sender, domain, time and provider authentication evidence. It never falls back to another account or the Google CLI. This requires Google Super to read the matching message metadata and preview. Sites using an unrelated sending domain, masked address, forwarding, missing authentication metadata or an unsupported message format may need manual verification. If the site uses a tenant subdomain, a notice from a parent domain must identify that exact host.
- **Authenticator app.** Use the site's additional authenticator option if available. Store its setup key or supported otpauth URI directly in Vault. Show setup code displays a temporary code for pairing. Confirm setup at the website and save the entry. Keep a separate recovery method. The supported format is six digits with SHA-1 and a 30-second period. The [PyOTP library](https://pyotp.readthedocs.io/en/stable/) generates time-based codes in the sign-in service. Granting the same service both factors reduces their independence. Use manual verification for accounts where separation matters.
- **Ask me when needed.** Keep control of the second step, including phone approvals and other unsupported methods. Never send setup keys, QR codes or verification codes in chat.

Only ordinary same-origin HTTPS sign-in forms with one recognizable code field can continue automatically. The isolated worker can complete one enrolled second step after it begins the matching login. It stops at CAPTCHA, ambiguous verification, a site change, an unsupported method or a failed sign-in. It never tries extra passwords. Correct the entry or use Connect Q manually. Toggle access off, save and re-enable to request a fresh attempt after resolving a problem. Existing authorization checks for other actions remain unchanged.

## Boundaries

- Only a fresh Telegram launch signed for Q and its configured owner can request a short-lived session. Signed launches expire after five minutes and cannot be replayed. The server session expires after 15 minutes. The vault locks on deactivation or after 90 seconds of inactivity.
- The browser uses KDBX 4 through kdbxweb and Argon2id through hash-wasm. The frontend sends an encrypted database to the VPS and reads it back to check the digest after saving. Concurrent stale saves are rejected. Keep encrypted backups in a separate location.
- Optional biometric unlock stores a random key using Telegram's device biometric manager. The wrapped passphrase remains in that client's local storage. A passphrase is still required on other devices. Removing biometric access on one device does not manage other devices. If a device is lost, revoke its Telegram access and rotate credentials as appropriate.
- Automatic sign-in adds an encrypted, site-specific copy of each authorized login and its configured sign-in method, sealed on-device to the sign-in service using [libsodium sealed boxes](https://doc.libsodium.org/public-key_cryptography/sealed_boxes). The service alone receives the decryption key through systemd. It decrypts a single login in memory for an isolated browser, without exposing the password to the model, chat or command line. The VPS operator is inside the trust boundary for automatic logins. The Vault store holds ciphertext, site digests, opaque binding IDs, launch digests and revision information. TLS, the client device, the Telegram client and the server that supplies the client code are part of the trust boundary. This implementation has functional tests and has not had an independent security audit.
- This is independent of Obsidian and the enrolled browser sessions used by Q. The model has no plaintext password or file lookup tool. Automatic sign-in is site-specific and does not authorize other writes. The encrypted KeePass export remains portable. No third-party password manager was imported.

## Maintenance

From a full checkout the build copies the shared Google adapter from jarvis-work into the standalone Vault service. Rebuild before packaging the broker. The build checks the Telegram SDK digest whether supplied via Q_TELEGRAM_SDK, placed in telegram-web-app.js or fetched with curl. Review upstream changes before updating the digest.

Run npm ci, npm run build, npm test and the browser tests check_ui.py, test_login.py and test_factors.py using Playwright, PyKeePass, PyNaCl and PyOTP. The tests use synthetic launches and randomly generated fixtures. Release server.mjs, public/, q-vault.service, deploy.py, broker.py, login_worker.py, factors.py, the dereferenced google_super.py module and the q-signin service/socket files. The service requires the prebuilt private browser image. Retain the host sign-in key and corresponding public key across upgrades. Never deploy the test fixture. Browser code is bundled locally. The Telegram SDK snapshot is bundled with console calls removed.

The deployment installs a versioned client and an isolated loopback service. The system service is q-vault.service. The Caddy route is /q-vault/ under the configured hostname. Its private owner menu is set through the Telegram Bot API after the public route and negative authorization tests pass. A menu change or application update must preserve the persistent database in the systemd state directory. Do not remove or initialize that directory during a rollback.

References include the [Telegram Mini App API](https://core.telegram.org/bots/webapps), [Telegram Bot API](https://core.telegram.org/bots/api#setchatmenubutton), [KeePass file specification](https://keepass.info/help/kb/kdbx.html), [kdbxweb](https://github.com/keeweb/kdbxweb) and [Argon2 guidance](https://www.rfc-editor.org/rfc/rfc9106.html).

## New employer registrations

A confirmed application profile can cover new employer career sites without listing each one. The coordinator checks the job, the hiring organization and a separate careers link from the employer. A hosted portal must have a dedicated employer origin. Complicated forms and third-party login redirects may require intervention.

The owner can approve email verification for this flow once. During a new signup the broker checks only the selected Gmail account for a fresh registration notice from the exact portal host. A configured sender takes priority. The broker rejects mismatched, ambiguous, forwarded or stale notices, password resets and unrelated sign-ins. It stores a newly matched sender in the encrypted login only after the site confirms registration. Existing logins retain their chosen sign-in method. An uncertain signup is held for review and its candidate login stays private. Pausing applications stops new work. Disable an existing automatic login in Vault to revoke future sign-in access.

## Application CV

Open a saved PDF in Vault and choose **Use this CV for 24 hours**. This enables one PDF up to 5 MB. Q can read it for job matching and attach it under an approved application workflow. The selection alone never authorizes a submission. **Stop CV access** on the Vault home screen revokes access. Replacing the selection, saving a Vault change or reaching the time limit also invalidates earlier previews. Locking the app alone does not revoke the selection.

The client seals an additional copy for the local broker. The server keeps that encrypted copy separately from the original Vault and deletes it on revocation or expiry. The broker checks the purpose, file type, revision and lifetime. Q verifies the selected file against the preview before sending. A Vault request has no fallback to a Telegram upload. Keep your passphrase and any verification codes out of chat.
