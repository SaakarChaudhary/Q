# Q release completion

After every deployment, keep the task pending until every user-requested feature passes a live check. A build, deployment, or generic bot reply cannot establish completion.

1. List the requested features and the observable outcome each should produce. From Telegram on the Mac, chat naturally as the owner in Q's private DM. Use a fresh exchange per feature after deployment. Preserve existing authorization boundaries. Never send externally or trigger provider actions without authorization.
2. Codex must read each response and verify the feature-specific effect against the request, including resulting state where relevant. Record the owner's message ID and Q's corresponding reply ID. Keep chat content out of logs and receipts.
3. Remove temporary test records and verify cleanup without disturbing real data. If any step is blocked or fails, report what remains pending. Fixes can be deployed immediately. Repeat all checks against the latest deployment.
4. Follow [the live verification procedure](CONTRIBUTING.md#telegram-live-verification). Only submit passing outcomes. Claim completion only after verification succeeds.
