# Q Spaces

The host owns Back, the centered title and Space options. Both native Reminders and sandboxed apps share that bar. Options switches Spaces and reloads the current one. Compact widths collapse the back label. Titles stay centered and truncate. App content scrolls below the bar. Vault has its own protected host.

Use the same system type and controls for navigation in every app. Keep an app's own actions in the content area. Avoid repeating the Space title. Existing custom apps keep their content styling. The host sets type on semantic menus, toolbars and dialog controls.

## Authoring

Request q_spaces design with tracker, dashboard, settings, finance or productivity. Read chapter starter for a self-contained example. Calendar, utility and game references remain available. Replace fixture data, wire QState where needed and run the real task including a fresh reopen for saved work. The starter is an interactive reference with transient demo data. Unchanged samples fail publication.

The four short skills are available in design responses. Layout review checks the actual rendered DOM. It blocks unnamed controls, invalid segment selection, nested glass and competing primary actions in the default theme. The rest of the design critique is guidance.

## Build and verification

Edit tokens, components, patterns, skills or validation sources here. Run from the repository root.

```sh
python3 design-system/build.py
python3 design-system/build.py --check
python3 -B test/q_space_design.py
python3 -B test/q_spaces.py
node --test hermes/q-mini/server.test.mjs
node test/q_upcoming_browser.mjs
node design-system/validation/interaction-tests/browser.mjs
```

Browser checks require Playwright and its installed browsers. Set Q_ENGINE=webkit for the host journey and Q_WEBKIT=1 for the pattern checks. To make visual baselines, pass an external directory and --update to browser.mjs. Review the PNGs and rerun with the same directory without --update on the same OS and browser version. Keep baselines outside the public repository. These checks use disposable fixtures.

The compiler embeds CSS, examples, review rules and skill bodies in space_design.py and the shared host styles in server.mjs and client.js. Publication rejects stale generated files. Deploy both the worker and the Spaces service when the shared shell changes.

## Sources and changes

- [Apple HIG Skills](skills/NOTICE.md) adapted into four Q web skills. MIT.
- [Liquid Glass Web](https://github.com/IshiakiZ/liquid-glass-web/tree/5c38cd6d74befdcdb9cad0033545bc34dc89d372) adapted CSS material fallback and sampled snappy easing in elevation and motion. No optical JS runtime. [MIT](licenses/liquid-glass-web.txt).
- [Framework7](https://github.com/framework7io/framework7/tree/98e6fa417e9c132c04fa136c40e70293a1257ca2/src/core/components/button) adapted segmented controls and iOS press timing to native buttons and CSS. [MIT](licenses/framework7.txt).
- [Impeccable](https://github.com/pbakaus/impeccable/tree/6e7765487e0753ba4ac7fd9cd8af6b6086e7d78a/.agents/skills/impeccable/reference) adapted critique, audit and polish guidance into the Q design critique and DOM checks. [Apache 2.0](licenses/impeccable-LICENSE) and [notices](licenses/impeccable-NOTICE.md).
