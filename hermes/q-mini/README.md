# Q Spaces

Send “open my spaces” in your private Q chat to open the library. To create one, describe what you want to use. For example, “Build a reading tracker where I can rate books, filter by genre and see my monthly progress.” To revise it, ask Q to change the named Space. The previous code is kept as a .previous file, and the app ID keeps saved entries separate from the code.

A Space is a self-contained HTML document. It has no direct access to Telegram, Vault, external APIs or the host filesystem. Q can gather authorized data separately. A Space does not automatically refresh connected data. Use inline scripts and styles, mobile-friendly layouts and the asynchronous storage bridge. Never include API keys. Saved state on the server is regular JSON, up to 64 KiB per Space. It is not end-to-end encrypted.

```js
const model = window.QState.load() ?? { items: [] };
await window.QState.save(model);
```

Always handle rejected saves. If another device has made changes, reopen the Space before editing. The app must preserve its state format or implement an explicit migration. A Telegram launch is owner-only and verified with the signed Telegram data. The generic shell contains no Space content. Never place generated pages directly in a trusted origin or change the iframe sandbox to allow same-origin access.

## Running on the private Q host

Build the two images from hermes/plugins/jarvis-work, in order.

```sh
docker build -t q-private-web:1 -f Browser.Dockerfile .
docker build -t q-computer:1 -f Computer.Dockerfile .
```

Use a minimal Docker build context containing only these Dockerfiles and office-requirements.txt. The workstation has network disabled and no host mounts. It snapshots up to 100 files or 10 MiB per workspace on successful completion. Up to eight projects are retained. Snapshots expire after seven days without a successful run and are pruned at the next workspace request. Published Spaces persist independently.

Run node --test hermes/q-mini/server.test.mjs and python3 -B test/q_spaces.py. The optional test/q_spaces_browser.mjs requires Playwright and Chromium. The browser exercise uses a simulated Telegram identity and a temporary state folder. Run python3 -B test/q_computer.py --docker for an isolated live container test.

See [service setup](../../docs/SERVICES.md) for host configuration. Vault is pinned first and verifies each launch separately.

## The Q design system

Q uses black, gray and white by default. Show one title, the useful content and a clear action. Remove duplicate helper copy and show an error only once. It follows the system appearance and uses a CSS approximation of Liquid Glass for navigation and controls. Ask for a specific style to override it on one Space. Editing an app created before the design system preserves its original CSS.

The builder reads q_spaces design with a pattern of calendar, tracker, utility, game, dashboard, settings, finance or productivity. The result includes a chapter index and, for five patterns, an interactive starter. Request chapter material, layout, games or another index key for the full guidance. The reference and CSS live together in space_design.py. Use q_spaces review with the draft and, optionally, steps containing visible button names. Review never publishes. Publication repeats the layout checks on five sizes in the isolated computer. Advisory notes still need visual judgment.

Run python3 -B test/q_space_design.py --docker to check the templates and a known broken layout. Run the Playwright fixtures test/q_spaces_browser.mjs and test/q_starwing.mjs for state restoration and gameplay.

## Loading

Use only the Formula Works animation. Add a hidden span with class q-loader, role status and an accessible label. Show it only during the asynchronous operation and hide it in the completion handler, including on failure. No spinners or skeletons. The trusted shell supplies the same CSS to all Spaces including custom themes. Vault loads the same local stylesheet. The source is loader.json. The lossless transparent WebP in loader.css follows the original 216 frames over 3.6 seconds, with a static first frame for reduced motion.

## Publication checks

A Space needs a working flow before publication. Pass the same flow to review and publish. Use button clicks, input values and assertions on the visible outcome in a disposable session. Apps with saved data must reopen and show the outcome again. The runner uses the installed Spaces shell and a separate instance of its Node server, a synthetic Telegram identity and temporary storage in an offline container. No test writes reach the owner's records. Only results and counts are recorded. Test edits, deletion, failures and real integrations separately where applicable.

For example, after filling a name and clicking Save, expect the new row, reopen, and expect the same row. A modal opening alone does not prove the task worked. The web service also verifies startup create and replace under the actual Node permission flags, and reads each saved revision back before acknowledging it.

## Reporting problems and removing Spaces

Send a screenshot of the failure in the private Q chat. If the affected Space is clear, Q should diagnose the current version with synthetic inputs. A screenshot is evidence, never permission to replay a payment or enter private values. The server keeps one private, overwritten interaction marker containing the Space ID, action, time and HTTP status. Chat uses this hint for 20 minutes. No form fields are included.

Send “delete Reading Tracker” or reply “delete it” to a current launch message. “List deleted Spaces” shows Trash. “Restore Reading Tracker” brings back the same Space, its links and saved entries. Vault is protected. Trash retains the files until restored and is not a secure erase.

## Follow-through

Q looks for relevant Spaces and proposes one useful follow-up when publishing a new Space. A proposal does not grant an app access to an account. The assistant should take safe steps within the original scope before asking for a separate permission.

A one-off chat reminder automatically provisions the trusted Reminders view. “Open my reminders app” also opens it on demand. The scheduler owns all changes. This read-only view refreshes every five seconds while visible. It shows up to 200 records with pending reminders first. It does not include arbitrary cron jobs or external calendars. Removing the view stops sync until it is restored. Generated HTML cannot request reminder data or write to this view. A custom Space named Reminders is never overwritten.
