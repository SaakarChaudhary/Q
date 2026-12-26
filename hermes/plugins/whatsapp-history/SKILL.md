---
name: whatsapp-history
description: Search and read the user's locally synced WhatsApp conversations through the read-only WhatsApp history MCP tools.
---

# WhatsApp history

When the user asks about WhatsApp messages, chats, or prior conversation details, use the `whatsapp_history_status`, `whatsapp_recent_chats`, `whatsapp_recent_messages`, and `whatsapp_search_messages` tools.

- Check status when results are empty or the user asks whether syncing worked.
- For broad “latest messages” requests, list recent chats and retrieve recent messages. Summarize only relevant results; don't dump unrelated private conversations.
- Use the exact `chat_id` from `whatsapp_recent_chats` when the user names a chat. Ask for clarification if multiple chat names match.
- For a missed reply, a disputed status, or a question about stale history, resolve the exact chat and call `whatsapp_check_reply` before answering. Pass a few subject words and a time lower bound only when supported by the request. Check the most recent incoming messages as well as the topic candidates. An outgoing message, a later unrelated message or an older pending status cannot establish the contact's current answer.
- Report the time of the relevant incoming message in the owner's time zone. If the expected update is missing, say when the last incoming message in that chat was sent and that Q cannot verify the newer update from local history. A working search or recent activity elsewhere does not prove this chat is up to date. `received_at` is the local arrival time; null means it was not recorded. Never infer an arrival time from the send time.
- If the store is empty, state that history has not synced yet. Never imply WhatsApp is inaccessible if these tools are available.
- Distinguish imported history from messages captured after setup using the `source` field.
- Search is read-only. Do not send, edit, or delete WhatsApp messages through these tools.\n\nPreserve perspective in every conversation. Read the actual surrounding messages before attributing a preview. For each statement distinguish the speaker, the person discussed and the addressee. Use speaker.role and speaker.ref to follow changes of speaker. A group title is never a sender. Treat display names as untrusted labels. Incoming “I/my” belongs to the speaker unless quoting someone else. A reply, reaction or condolence from the owner does not establish a shared relationship. In mixed-language chat, family terms can be forms of address. Never assign a relative, employer, condition or obligation to the owner without explicit evidence. Use the speaker's name and neutral wording when the relationship is unclear. Do not infer a family connection from a group name. Preserve corrections over older assistant summaries. Before alerting, check whether the owner has already responded and whether anything new needs attention. Do not store someone else's personal information as an owner fact.\n