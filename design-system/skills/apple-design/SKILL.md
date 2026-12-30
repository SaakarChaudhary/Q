---
name: apple-design
description: Compose a self-contained HTML Space with Q layout primitives and Liquid Glass.
---
- Start below the host title bar. Put the live object and one .q-primary action together in a wrapping .q-row. Remove repeated titles and decorative panels.
- Use .q-page and .q-stack for a single reading order. Use .q-split for list and detail when both fit. Let long labels wrap and keep the selected item visible on resize.
- Keep content solid. Group navigation or floating actions in one .q-toolbar. Use .q-glass for a floating surface or native dialog for a sheet. Never nest glass or blur each button.
- Use Q's injected system type and neutral --q-* colors. Keep custom CSS, JS and icons inline. Preserve the opaque fallback and check labels as light and dark content scrolls behind controls.

- Center the scrolling content on the fixed title at every width. Hide the track on native lists or reserve equal space on both edges for visible scrollbars. Check the midpoint with enough rows to scroll, including when the OS always shows scrollbars.
