# Security policy

The default branch is the supported developer preview. For a suspected vulnerability use GitHub's private vulnerability reporting option on the repository when available. Otherwise ask the maintainer to arrange a private channel without sharing technical details publicly. Include the affected version and a minimal reproduction with synthetic data.

## Before connecting real services

- Run Q under a dedicated OS account with a private Telegram bot. Keep the owner ID, provider accounts and API credentials outside source control. The installer does not create a general-purpose multi-user security boundary.
- Treat the profile, model prompts, SQLite database and backups as sensitive. Restrict filesystem access. Some tools need to send selected content to a model or provider. Check the provider's terms and retention settings before enabling it.
- Keep browser tasks isolated. The browser runs in a networkless container. The host mediates requests, checks the destination and matches eligible form payloads before dispatch. Docker access is powerful. Never expose the Docker socket to an untrusted application or user.
- Confirm a write only on the matching preview. Treat a reaction as acknowledgement. If a response was lost, check the destination first. Do not repeatedly authorize the same action.
- A browser or email confirmation can be incomplete or misleading. Inspect the original evidence for important submissions. Review the exact scope before enabling recurring actions.
- Do not include real screenshots, session cookies, private task content, contact lists, service logs or credentials in issues, fixtures or pull requests. Rotate any exposed credentials at the original provider.
