---
name: interaction-design
description: Wire touch, keyboard, feedback and recovery for HTML Space controls.
---
- Use a button for an action, a checkbox for a setting and a link for navigation. Label actions with specific verbs. Give taps visible pressed feedback and toggles a persistent state.
- Handle form submission once for both Enter and tap. Prevent duplicate saves while pending. Show progress, then confirm only after success. On failure keep edits and offer Retry beside the error.
- Prefer Undo for reversible edits. For permanent deletion, name the item and consequence in a dialog opened with showModal(). Focus Cancel first, support Escape and restore focus to the trigger or next surviving item.
- Give swipe and drag actions a visible button alternative. Keep actions reachable with the onscreen keyboard open.
