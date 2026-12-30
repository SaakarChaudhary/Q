"""Q Spaces design primitives, build reference and isolated layout checks."""
import re

# BEGIN DESIGN KIT
PALETTE = {'ground': '#0b0b0b', 'surface': '#191919', 'line': '#323232', 'ink': '#f5f5f5', 'muted': '#a7a7a7', 'accent': '#f5f5f5', 'onaccent': '#101010', 'danger': '#ededed'}
CSS = '@layer q {\n:root {color-scheme:dark;background:var(--q-ground);color:var(--q-ink);\n    --q-family:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;\n    font:17px/1.4 var(--q-family);\n    font-variant-numeric:tabular-nums;-webkit-text-size-adjust:100%}\n  *,*::before,*::after {box-sizing:border-box}\n  body,h1,h2,h3,p {margin:0}\n  h1 {font-size:clamp(26px,5vw,34px);font-weight:700;letter-spacing:-.04em;line-height:1.12}\n  h2 {font-size:20px;letter-spacing:-.02em;line-height:1.25}\n  img,video,canvas {max-width:100%}\n  .q-muted {color:var(--q-muted);font-size:14px}\n  .q-value {font-weight:650;letter-spacing:-.04em;font-size:clamp(32px,8vw,52px);line-height:1.15;overflow-wrap:anywhere}\n  .q-danger {color:var(--q-danger)}\n:root{--q-unit:4px;--q-gap:16px;--q-radius:20px;--q-hit:44px}\n  .q-page {width:min(100%,880px);margin-inline:auto;padding:clamp(16px,4vw,32px)}\n  .q-stack {display:grid;grid-template-columns:minmax(0,1fr);gap:var(--q-gap)}\n  .q-row {display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px}\n  .q-row>* {min-width:0;overflow-wrap:anywhere}\n  .q-panel {background:var(--q-surface);border-radius:var(--q-radius);padding:20px}\n  .q-split {display:grid;gap:20px;grid-template-columns:minmax(0,1fr)}\n  .q-split>* {min-width:0}\n  @media(min-width:760px){.q-split{grid-template-columns:minmax(224px,30%) minmax(0,1fr)}}\n:root {--q-glass:rgba(44,44,44,.68);--q-rim:#ffffff2e;--q-solid:#252525;--q-shine:#ffffff35}\n  .q-glass,.q-toolbar,dialog {\n    background:var(--q-solid);color:var(--q-ink);border:1px solid var(--q-rim);\n    box-shadow:inset 0 1px 0 var(--q-shine),inset 0 -1px 0 #0001,0 4px 16px #00000014;\n    border-radius:24px}\n  @supports ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))){\n    .q-glass,.q-toolbar,dialog {background:var(--q-glass);\n      -webkit-backdrop-filter:blur(12px) saturate(1.8) brightness(1);backdrop-filter:blur(12px) saturate(1.8) brightness(1)}}\n  @media(prefers-reduced-transparency:reduce),(prefers-contrast:more),(forced-colors:active){\n    .q-glass,.q-toolbar,dialog {background:var(--q-solid);box-shadow:none;\n      -webkit-backdrop-filter:none;backdrop-filter:none;border-color:currentColor}}\n:root{--q-ground:#0b0b0b;--q-surface:#191919;--q-line:#323232;--q-ink:#f5f5f5;--q-muted:#a7a7a7;--q-accent:#f5f5f5;--q-onaccent:#101010;--q-danger:#ededed}\n@media(prefers-color-scheme:light){\n    :root {color-scheme:light;--q-ground:#f2f2f2;--q-surface:#ffffff;--q-line:#d9d9d9;\n      --q-ink:#161616;--q-muted:#5c5c5c;--q-accent:#191919;--q-onaccent:#FFF;--q-danger:#191919;\n      --q-glass:rgba(255,255,255,.72);--q-rim:#00000014;--q-shine:#ffffff;--q-solid:#ffffff}}\n:root{--q-spring: linear(0, 0.049, 0.157, 0.293, 0.427, 0.554, 0.662, 0.753, 0.824, 0.879, 0.921, 0.952, 0.972, 0.987, 0.996, 1.001, 1.004, 1.006, 1.006, 1.005, 1.005, 1.004, 1.003, 1.003, 1);}\n  @media(hover:hover){button:enabled:hover{filter:brightness(1.08)}}\nbutton,input,select,textarea {font:inherit;color:inherit;max-width:100%}\n  button,input:not([type=checkbox],[type=radio],[type=range]),select,textarea {\n    min-height:var(--q-hit);border-radius:12px;background:var(--q-surface);border:1px solid var(--q-line);padding:9px 14px}\n\n.q-field{display:grid;gap:6px;min-width:0;font-weight:500}\n.q-field :is(input,select,textarea){font-weight:400;min-width:0;width:100%}\n.q-field [aria-invalid=true]{outline:2px solid currentColor}\nbutton {font-weight:600;cursor:pointer;touch-action:manipulation;transition:opacity .14s ease}\n  button:disabled {opacity:.5;cursor:default}\n  button:active:not(:disabled) {opacity:.72}\n  :focus-visible {outline:2px solid var(--q-accent);outline-offset:3px}\n  .q-primary {color:var(--q-onaccent);background:var(--q-accent);border:0}\n\nbutton{min-width:var(--q-hit);transition:opacity 100ms,transform .25s ease;transition-timing-function:var(--q-spring,ease)}\nbutton:enabled:active{transform:scale(.98)}\n\nbutton {border-radius:22px;letter-spacing:-.02em}\n.q-toolbar {display:flex;align-items:center;gap:4px;width:fit-content;max-width:100%;\n    padding:3px;border-radius:28px;flex-wrap:wrap}\n  .q-toolbar button:not(.q-primary) {background:transparent;border:0}\n  .q-toolbar button {min-width:44px;border-radius:22px}\n  .q-toolbar [aria-pressed=true]:not(.q-primary) {background:var(--q-surface)}\n\n.q-segments {align-self:center;display:flex;flex-wrap:nowrap;box-sizing:border-box;gap:2px;\n  background:var(--q-line);border-radius:14px;padding:3px}\n.q-segments button {width:100%;flex-shrink:1;min-width:0;border:0;background:transparent;\n  padding:6px 8px;overflow-wrap:anywhere;transition:background-color .18s ease}\n.q-segments button[aria-pressed=true]{background:var(--q-surface);box-shadow:0 1px 4px #0002}\n\n.q-segments button {border-radius:13px;font-weight:500}\n.q-segments button[aria-pressed=true] {font-weight:600}\n.q-list{margin:0;padding:0 var(--q-gap);background:var(--q-surface);border-radius:var(--q-radius);list-style:none}\n.q-list>li{display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:52px;padding-block:8px;overflow-wrap:anywhere}\n.q-list>li+li{border-block-start:1px solid var(--q-line)}\n.q-list>li>*{min-width:0}\ndialog {max-height:90dvh;width:min(94vw,460px);overflow:auto;padding:24px}\n  dialog::backdrop {background:#0005}\n\ndialog.q-sheet{margin:auto;overscroll-behavior:contain}\n@media(max-width:540px){dialog.q-sheet{margin:auto auto 0;border-radius:24px 24px 0 0;width:100%;max-width:100%;padding:20px 20px calc(20px + env(safe-area-inset-bottom))}}\n.q-calendar{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:2px;text-align:center}\n.q-calendar button{min-width:0;padding:0;border:0;border-radius:12px}\n.q-calendar [aria-current=date]{outline:1px solid currentColor;outline-offset:-3px}\n.q-calendar [aria-pressed=true]{background:var(--q-accent);color:var(--q-onaccent)}\n.q-chart{margin:0;display:grid;gap:10px}\n.q-chart progress{width:100%;height:12px;accent-color:var(--q-ink);border:0;border-radius:6px;background:var(--q-line)}\n.q-chart progress::-webkit-progress-bar{background:var(--q-line);border-radius:6px}\n.q-chart progress::-webkit-progress-value{background:var(--q-ink);border-radius:6px}\n.q-chart progress::-moz-progress-bar{background:var(--q-ink);border-radius:6px}\ninput.q-search[type=search]{width:100%;border:0;border-radius:14px;min-width:0} input.q-search::placeholder{color:var(--q-muted)}\n.q-empty{text-align:center;display:grid;gap:12px;justify-items:center;padding:clamp(24px,8vw,64px) 16px}.q-empty p{max-width:34ch;color:var(--q-muted)}\n}\n[hidden]{display:none!important}\n@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;transition-duration:0s!important;animation-duration:.01ms!important;animation-iteration-count:1!important}}'
SKILLS = {'apple-design': "- Start below the host title bar. Put the live object and one .q-primary action together in a wrapping .q-row. Remove repeated titles and decorative panels.\n- Use .q-page and .q-stack for a single reading order. Use .q-split for list and detail when both fit. Let long labels wrap and keep the selected item visible on resize.\n- Keep content solid. Group navigation or floating actions in one .q-toolbar. Use .q-glass for a floating surface or native dialog for a sheet. Never nest glass or blur each button.\n- Use Q's injected system type and neutral --q-* colors. Keep custom CSS, JS and icons inline. Preserve the opaque fallback and check labels as light and dark content scrolls behind controls.\n\n- Center the scrolling content on the fixed title at every width. Hide the track on native lists or reserve equal space on both edges for visible scrollbars. Check the midpoint with enough rows to scroll, including when the OS always shows scrollbars.", 'interaction-design': '- Use a button for an action, a checkbox for a setting and a link for navigation. Label actions with specific verbs. Give taps visible pressed feedback and toggles a persistent state.\n- Handle form submission once for both Enter and tap. Prevent duplicate saves while pending. Show progress, then confirm only after success. On failure keep edits and offer Retry beside the error.\n- Prefer Undo for reversible edits. For permanent deletion, name the item and consequence in a dialog opened with showModal(). Focus Cancel first, support Escape and restore focus to the trigger or next surviving item.\n- Give swipe and drag actions a visible button alternative. Keep actions reachable with the onscreen keyboard open.', 'accessibility': '- Use headings in reading order, explicit labels for fields and accessible names for icon buttons. Hide decorative SVGs from assistive technology. Provide chart values as text or a table.\n- Tab through the task in DOM order. Keep focus visible above sticky controls. Provide 44 by 44 CSS pixel targets and allow browser zoom.\n- Sync aria-pressed with toggle state. Connect errors with aria-describedby and set aria-invalid. Announce save results in an existing role="status" region.\n- Check normal text at 4.5:1 contrast and essential control boundaries at 3:1. Pair color with text or shape. Respect reduced motion, reduced transparency and forced colors.\n- At 200% zoom and with VoiceOver, find an action, complete it and recover from an error.', 'design-critique': '- Name the main task. At phone width, can you identify the current state and next action at a glance? Remove anything competing with them. Recheck the layout on a wide screen.\n- Walk the flow by accessible button name. Try empty, single and dense lists, long values, a rejected save, retry and reopen. For games, test pause, loss and a second playthrough.\n- Scroll contrasting content beneath glass in both themes. Check the opaque fallback. Open the keyboard and zoom in. Fix clipped labels, covered focus and unreachable actions at their source.\n- Prioritize lost work and blocked tasks, then unclear feedback, then polish. For each finding give the steps, observed impact and smallest fix. Repeat those steps after editing and flag untested states.\n\nImpeccable review adapted for Q\n- Walk the entire task path. Distinguish blocked completion, confusing feedback and optional polish. Cite the screen, observed issue, fix and retest for each.\n- Remove choices that compete with the main action. Keep context visible across steps. Verify real data, both appearances and keyboard use after changes.'}
STARTERS = {'tracker': '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Reading log</title>\n<style>\n[hidden]{display:none!important}\n.q-panel .q-list{padding-inline:0}\nsvg{width:clamp(76px,21vw,116px);transform:rotate(-90deg)}\n#log{width:100%}\n</style>\n</head>\n<body>\n<main class="q-page q-stack">\n  <header class="q-row">\n    <h1>Reading log</h1>\n    <div class="q-toolbar"><button id="undo" disabled>Undo</button></div>\n  </header>\n  <section class="q-panel q-stack">\n    <div class="q-row">\n      <div>\n        <h2>Today</h2>\n        <p class="q-value" data-example-result aria-live="polite"></p>\n        <p class="q-muted" id="goal"></p>\n      </div>\n      <svg viewBox="0 0 100 100" aria-hidden="true" fill="none" stroke-width="9">\n        <circle cx="50" cy="50" r="44" stroke="var(--q-line)"/>\n        <circle id="ring" cx="50" cy="50" r="44" pathLength="100" stroke="currentColor" stroke-linecap="round"/>\n      </svg>\n    </div>\n    <button class="q-primary" id="log" data-example-action>Log 10 pages</button>\n  </section>\n  <section class="q-panel">\n    <h2>Today’s sessions</h2>\n    <ul class="q-list"></ul>\n    <section class="q-empty" hidden>No pages logged today.</section>\n  </section>\n  <dialog class="q-sheet" aria-labelledby="edit-title">\n    <form class="q-stack">\n      <h2 id="edit-title">Edit session</h2>\n      <label class="q-field">Pages read <input type="number" min="1" max="999" required></label>\n      <div class="q-row"><button type="button" id="remove">Delete</button>\n        <button type="button" id="cancel">Cancel</button><button>Save</button></div>\n    </form>\n  </dialog>\n</main>\n<script>\nconst $ = selector => document.querySelector(selector)\nlet sessions = [12, 8], editing\nconst past = [], sheet = $(\'dialog\')\nfunction render() {\n  const pages = sessions.reduce((sum, n) => sum + n, 0)\n  $(\'[data-example-result]\').textContent = pages + (pages === 1 ? \' page\' : \' pages\')\n  $(\'#goal\').textContent = pages >= 40 ? \'40-page goal reached\' : (40 - pages) + \' more to reach 40\'\n  $(\'#ring\').setAttribute(\'stroke-dasharray\', Math.min(100, pages * 2.5) + \' 100\')\n  $(\'#ring\').style.visibility = pages ? \'visible\' : \'hidden\'\n  $(\'#undo\').disabled = !past.length\n  $(\'.q-empty\').hidden = !!sessions.length\n  $(\'ul\').replaceChildren(...sessions.map((count, i) => {\n    const row = document.createElement(\'li\')\n    row.className = \'q-row\'\n    row.innerHTML = `<span>Session ${i + 1}</span><strong>${count} ${count === 1 ? \'page\' : \'pages\'}</strong>\n      <button aria-label="Edit session ${i + 1}">Edit</button>`\n    row.querySelector(\'button\').onclick = () => {\n      editing = i\n      $(\'input\').value = count\n      sheet.showModal()\n    }\n    return row\n  }).reverse())\n}\nfunction change(index, amount, ...values) {\n  past.push(sessions.slice())\n  sessions.splice(index, amount, ...values)\n  sheet.close()\n  render()\n  if (amount) {\n    const buttons = document.querySelectorAll(\'ul button\')\n    const position = Math.max(0, sessions.length - 1 - index)\n    const target = buttons[position] || $(\'#undo\')\n    target.focus()\n  }\n}\n$(\'#log\').onclick = () => change(sessions.length, 0, 10)\n$(\'#undo\').onclick = () => {\n  sessions = past.pop()\n  render()\n  if (!past.length) $(\'#log\').focus()\n}\n$(\'#cancel\').onclick = () => sheet.close()\n$(\'#remove\').onclick = () => change(editing, 1)\n$(\'form\').onsubmit = event => {\n  event.preventDefault()\n  change(editing, 1, $(\'input\').valueAsNumber)\n}\nrender()\n</script>\n</body>\n</html>', 'dashboard': '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Audience</title>\n<style>\n[hidden]{display:none!important}\n.q-panel .q-list{padding-inline:0}\n.q-segments{width:192px;max-width:100%}\nfigure{gap:16px}\nfigure label{display:grid;grid-template-columns:5em 1fr 3em;align-items:center;gap:12px}\nfigure strong{text-align:right}\n@media(min-width:760px){article{display:grid;grid-template-columns:3fr 2fr;gap:24px}}\n@media(max-width:759px){article{display:grid;gap:24px}}\n</style>\n</head>\n<body>\n<main class="q-page q-stack">\n  <header class="q-row">\n    <h1>Audience</h1>\n    <div class="q-segments" role="group" aria-label="Period">\n      <button aria-pressed="true">7 days</button>\n      <button aria-pressed="false" data-example-action>30 days</button>\n    </div>\n  </header>\n  <section class="q-panel q-stack">\n    <div><h2>Site visits</h2>\n      <p class="q-value" data-example-result aria-live="polite"></p>\n      <p class="q-muted" id="trend"></p>\n    </div>\n    <article>\n      <figure class="q-chart"><figcaption><strong>Traffic sources</strong></figcaption></figure>\n      <section><h2>Top pages</h2><ul class="q-list"></ul></section>\n    </article>\n  </section>\n</main>\n<script>\nconst $ = selector => document.querySelector(selector)\nconst periods = [\n  { sources: [684, 342, 228, 114], previous: 1200, pages: [580, 311, 186] },\n  { sources: [2480, 1550, 1240, 930], previous: 5900, pages: [2510, 1630, 840] }\n]\nconst number = n => n.toLocaleString(\'en-US\')\nconst buttons = document.querySelectorAll(\'button\')\nfunction show(i) {\n  buttons.forEach((button, j) => button.setAttribute(\'aria-pressed\', i === j))\n  const { sources, previous, pages } = periods[i]\n  const total = sources.reduce((a, b) => a + b)\n  $(\'[data-example-result]\').textContent = number(total)\n  $(\'#trend\').textContent = \'+\' + Math.round(100 * (total / previous - 1)) +\n    \'% vs. previous \' + buttons[i].textContent\n  $(\'figure\').replaceChildren($(\'figcaption\'))\n  sources.forEach((count, j) => {\n    const label = document.createElement(\'label\')\n    const share = Math.round(100 * count / total)\n    label.innerHTML = `${[\'Search\',\'Direct\',\'Social\',\'Referral\'][j]}\n      <progress value="${count}" max="${total}"></progress><strong>${share}%</strong>`\n    $(\'figure\').append(label)\n  })\n  $(\'ul\').innerHTML = pages.map((count, j) =>\n    `<li class="q-row">${[\'Journal\',\'Archive\',\'About\'][j]}<strong>${number(count)}</strong></li>`).join(\'\')\n}\nbuttons.forEach((button, i) => button.onclick = () => show(i))\nshow(0)\n</script>\n</body>\n</html>', 'settings': '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Focus settings</title>\n<style>\n[hidden]{display:none!important}\n.q-panel .q-list{padding-inline:0}\n[aria-pressed=true]{background:var(--q-accent);color:var(--q-onaccent)}\nli button{min-width:72px}\n</style>\n</head>\n<body>\n<main class="q-page q-stack">\n  <header class="q-row">\n    <h1>Focus settings</h1>\n    <div class="q-toolbar"><button id="reset">Reset</button></div>\n  </header>\n  <section class="q-panel q-stack">\n    <div><h2>Work session</h2>\n      <p class="q-value" data-example-result aria-live="polite"></p>\n      <p class="q-muted" id="summary"></p>\n    </div>\n    <button class="q-primary" data-example-action></button>\n  </section>\n  <section class="q-panel q-stack">\n    <label class="q-field"><strong>Break length</strong>\n      <select><option>5 minutes</option><option>10 minutes</option><option>15 minutes</option></select>\n    </label>\n    <ul class="q-list">\n      <li class="q-row"><span id="auto">Start breaks automatically</span><button aria-labelledby="auto" aria-pressed="true">On</button></li>\n      <li class="q-row"><span id="quiet">Silence reminders</span><button aria-labelledby="quiet" aria-pressed="false">Off</button></li>\n    </ul>\n  </section>\n</main>\n<script>\nconst $ = selector => document.querySelector(selector)\nconst preset = $(\'.q-primary\'), toggles = document.querySelectorAll(\'li button\')\nlet minutes = 25\nfunction render() {\n  $(\'[data-example-result]\').textContent = minutes + \' min\'\n  preset.textContent = minutes === 25 ? \'Switch to 50 minutes\' : \'Switch to 25 minutes\'\n  const enabled = button => button.getAttribute(\'aria-pressed\') === \'true\'\n  toggles.forEach(button => button.textContent = enabled(button) ? \'On\' : \'Off\')\n  $(\'#summary\').textContent = (enabled(toggles[0]) ? \'Automatic\' : \'Manual\') +\n    \' break · \' + $(\'select\').value + (enabled(toggles[1]) ? \' · Quiet\' : \' · Reminders on\')\n}\npreset.onclick = () => {\n  minutes = minutes === 25 ? 50 : 25\n  render()\n}\n$(\'select\').onchange = render\ntoggles.forEach(button => button.onclick = () => {\n  button.setAttribute(\'aria-pressed\', button.getAttribute(\'aria-pressed\') !== \'true\')\n  render()\n})\n$(\'#reset\').onclick = () => {\n  minutes = 25\n  $(\'select\').selectedIndex = 0\n  toggles.forEach((button, i) => button.setAttribute(\'aria-pressed\', i === 0))\n  render()\n}\nrender()\n</script>\n</body>\n</html>', 'finance': '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Weekly spending</title>\n<style>\n[hidden]{display:none!important}\n.q-panel .q-list{padding-inline:0}\nli span{flex:1}\n</style>\n</head>\n<body>\n<main class="q-page q-stack">\n  <header class="q-row">\n    <h1>This week</h1>\n    <div class="q-toolbar"><button id="undo" disabled>Undo</button><button id="custom">Add expense</button></div>\n  </header>\n  <section class="q-panel q-stack">\n    <div><h2>Available to spend</h2>\n      <p class="q-value" data-example-result aria-live="polite"></p>\n    </div>\n    <figure class="q-chart">\n      <progress max="25000" aria-label="Weekly budget used"></progress>\n      <figcaption class="q-muted"></figcaption>\n    </figure>\n    <button class="q-primary" data-example-action>Log coffee · $4.50</button>\n  </section>\n  <section class="q-panel">\n    <h2>Expenses</h2>\n    <ul class="q-list"></ul>\n  </section>\n  <dialog class="q-sheet" aria-labelledby="title">\n    <form class="q-stack">\n      <h2 id="title">Add expense</h2>\n      <label class="q-field">Description<input required pattern=".*\\S.*" maxlength="60" autofocus></label>\n      <label class="q-field">Amount in USD<input type="number" min="0.01" max="99999" step="0.01" inputmode="decimal" required></label>\n      <div class="q-row"><button type="button">Cancel</button><button>Record expense</button></div>\n    </form>\n  </dialog>\n</main>\n<script>\nconst $ = selector => document.querySelector(selector)\nconst expenses = [[\'Lunch\', 1650], [\'Train pass\', 3200], [\'Groceries\', 6275]]\nconst initial = expenses.length, sheet = $(\'dialog\'), bar = $(\'progress\')\nconst money = cents => (cents < 0 ? \'−$\' : \'$\') + (Math.abs(cents) / 100).toFixed(2)\nfunction render() {\n  const spent = expenses.reduce((sum, [, cents]) => sum + cents, 0)\n  bar.value = spent\n  $(\'[data-example-result]\').textContent = money(bar.max - spent)\n  $(\'figcaption\').textContent = money(spent) + \' spent of \' + money(bar.max) +\n    (spent > bar.max ? \' · Over budget\' : \'\')\n  $(\'#undo\').disabled = expenses.length === initial\n  $(\'ul\').replaceChildren(...expenses.map(([name, cents]) => {\n    const row = document.createElement(\'li\')\n    row.className = \'q-row\'\n    row.append(document.createElement(\'span\'), document.createElement(\'strong\'))\n    row.firstChild.textContent = name\n    row.lastChild.textContent = money(cents)\n    return row\n  }))\n}\nfunction add(name, cents) {\n  expenses.unshift([name, cents])\n  render()\n}\n$(\'.q-primary\').onclick = () => add(\'Coffee\', 450)\n$(\'#undo\').onclick = () => {\n  expenses.shift()\n  render()\n  if ($(\'#undo\').disabled) $(\'.q-primary\').focus()\n}\n$(\'#custom\').onclick = () => sheet.showModal()\n$(\'dialog button\').onclick = () => sheet.close()\n$(\'form\').onsubmit = event => {\n  event.preventDefault()\n  add($(\'input\').value.trim(), Math.round($(\'[type=number]\').valueAsNumber * 100))\n  event.target.reset()\n  sheet.close()\n}\nrender()\n</script>\n</body>\n</html>', 'productivity': '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Launch checklist</title>\n<style>\n[hidden]{display:none!important}\n.q-panel .q-list{padding-inline:0}\nprogress{width:100%;height:8px;accent-color:currentColor}\ninput{width:100%}\nli span{flex:1}\nli button{min-width:76px}\nli.done span{text-decoration:line-through;color:var(--q-muted)}\n</style>\n</head>\n<body>\n<main class="q-page q-stack">\n  <header class="q-row">\n    <h1>Launch checklist</h1>\n    <div class="q-toolbar"><button id="new">New task</button></div>\n  </header>\n  <section class="q-panel q-stack">\n    <div><h2>Tasks remaining</h2>\n      <p class="q-value" data-example-result aria-live="polite"></p>\n    </div>\n    <progress aria-label="Tasks completed"></progress>\n    <button class="q-primary" data-example-action>Complete next task</button>\n  </section>\n  <input class="q-search" type="search" aria-label="Search tasks" placeholder="Search tasks">\n  <section class="q-panel">\n    <ul class="q-list"></ul>\n    <section class="q-empty" hidden>No matching tasks. Try another search.</section>\n  </section>\n  <dialog class="q-sheet" aria-labelledby="title">\n    <form class="q-stack">\n      <h2 id="title">New task</h2>\n      <label class="q-field">Task name<input required maxlength="100" pattern=".*\\S.*" autofocus></label>\n      <div class="q-row"><button type="button">Cancel</button><button>Add task</button></div>\n    </form>\n  </dialog>\n</main>\n<script>\nconst $ = selector => document.querySelector(selector)\nconst search = $(\'.q-search\'), next = $(\'.q-primary\'), sheet = $(\'dialog\')\nfunction add(name, done = false) {\n  const row = document.createElement(\'li\')\n  row.className = \'q-row\'\n  row.innerHTML = \'<span></span><button></button>\'\n  row.firstChild.textContent = name\n  row.classList.toggle(\'done\', done)\n  row.lastChild.onclick = () => {\n    row.classList.toggle(\'done\')\n    render()\n  }\n  $(\'ul\').append(row)\n}\nfunction render() {\n  const rows = [...$(\'ul\').children]\n  const remaining = rows.filter(row => !row.classList.contains(\'done\')).length\n  $(\'[data-example-result]\').textContent = remaining + \' of \' + rows.length\n  $(\'progress\').max = rows.length\n  $(\'progress\').value = rows.length - remaining\n  rows.forEach(row => {\n    const name = row.firstChild.textContent\n    row.hidden = !name.toLowerCase().includes(search.value.trim().toLowerCase())\n    const action = row.classList.contains(\'done\') ? \'Reopen\' : \'Done\'\n    row.lastChild.textContent = action\n    row.lastChild.setAttribute(\'aria-label\', action + \' · \' + name)\n  })\n  $(\'.q-empty\').hidden = !!$(\'li:not([hidden])\')\n  next.disabled = !$(\'li:not([hidden],.done)\')\n  next.textContent = !remaining ? \'All tasks complete\' : next.disabled ? \'No open matches\' : \'Complete next task\'\n}\nnext.onclick = () => {\n  const button = $(\'li:not([hidden],.done) button\')\n  button.click()\n  if (next.disabled) button.focus()\n}\nsearch.oninput = render\n$(\'#new\').onclick = () => sheet.showModal()\n$(\'dialog button\').onclick = () => sheet.close()\n$(\'form\').onsubmit = event => {\n  event.preventDefault()\n  add($(\'dialog input\').value.trim())\n  search.value = \'\'\n  event.target.reset()\n  sheet.close()\n  render()\n  $(\'li:last-child button\').focus()\n}\nadd(\'Proofread release notes\')\nadd(\'Check mobile layout\')\nadd(\'Schedule announcement\')\nadd(\'Export screenshots\', true)\nrender()\n</script>\n</body>\n</html>'}
AUDIT = '// Impeccable audit and critique adapted for Q\'s isolated browser review.\nif (themed) {\n  const scope = dialog || document;\n  const shown = selector => [...scope.querySelectorAll(selector)].filter(visible);\n  if (shown(\'.q-primary\').length > 1) blockers.add(\'Keep one primary action on this surface\');\n  if (shown(\':is(.q-glass,.q-toolbar,dialog) :is(.q-glass,.q-toolbar)\').length)\n    blockers.add(\'Separate glass surfaces or keep the inner group solid\');\n  for (const group of shown(\'.q-segments\')) {\n    if (group.querySelectorAll(\'button[aria-pressed=true]\').length !== 1)\n      blockers.add(\'Select one segment with aria-pressed\');\n  }\n  for (const el of shown(\'button, input, select, textarea, [role=button]\').slice(0,100)) {\n    const named = el.getAttribute(\'aria-label\')?.trim() || el.title?.trim() ||\n      el.getAttribute(\'aria-labelledby\')?.split(/\\s+/).some(id=>document.getElementById(id)?.textContent.trim()) ||\n      [...(el.labels || [])].some(l=>l.innerText.trim()) ||\n      (el.matches(\'button,[role=button]\') && (el.innerText.trim() || el.querySelector(\'img[alt]:not([alt=""])\'))) ||\n      el.matches(\'input[type=submit],input[type=reset],input[type=button][value]\');\n    if(!named) blockers.add(\'Give each control an accessible name: \'+label(el));\n  }\n  if (shown(\'.q-panel .q-panel\').length) notes.add(\'Replace stacked cards with one divided list\');\n  if (shown(\'h1\').length>1) notes.add(\'Choose a single screen title\');\n}'
# END DESIGN KIT
RULES = [
    'Q supplies the Spaces back button, centered title and options menu. Keep app actions below the shared bar. Do not repeat its title or add another logo, back bar or fake phone frame.',
    'Lead with the task or the live object. Pick one dominant number, canvas or list and one primary action per view. Keep them visible together.',
    'Use the system font, sentence case, tabular numbers, 26–34px headings, 16px body, 13–14px supporting text. Align edges on a 4px grid with 16px phone gutters and 24–32px between sections.',
    'Use Liquid Glass on navigation, floating toolbars and sheets with .q-toolbar or .q-glass. Keep the work surface solid. Never stack glass layers. Respect light and dark appearance, increased contrast, reduced transparency and reduced motion.',
    'Adapt to window width. On compact screens use one column and a sheet. On iPad use .q-split for list and detail when useful. On Mac support Tab, Enter, Escape, pointer hover and focus return. Do not imitate system status bars or window buttons.',
    'Use only black, white and neutral gray. Remove duplicated labels, decorative banners, illustrations without a purpose and explanatory paragraphs. Show at most one recovery message. Use contrast, weight and shape for selection and errors. Keep illustrations specific to the task. No decorative emoji, gradients on controls, glowing borders, ornamental pills or nested cards.',
    'Controls need clear names, 44px hit areas, focus and pressed states. Never hide overflow to pass a test. Wrap long names and amounts and keep dialogs scrollable above the keyboard.',
    'Use real data only. Design the first empty view, one item, dense data, validation, saving, offline or rejected saves, and return visits. Preserve input on a failed save. Use specific verbs and name the recovery action.',
    'For games, make the stage the scene. Fit both width and height and scale coordinates with the canvas. Leave the player visible at start. Show score and pause during play. Pause on blur, resume deliberately. Show final and best scores, explain the loss briefly, offer replay and reset transient state. Test the second playthrough.',
    'Review the smallest and largest screens and every reachable ending. Use the reference for hierarchy and spacing, never its example content. Honor explicit user style choices.'
]
EXAMPLE = """<main class="q-page q-stack">
  <div class="q-row"><h1>Today</h1><button class="q-primary" id="add">Add entry</button></div>
  <section class="q-panel q-stack"><p class="q-muted">Time recorded</p>
    <p class="q-value">0 min</p></section>
  <p role="status" aria-live="polite"></p>
</main>"""


def guide():
    return dict(palette=PALETTE, principles=RULES, example=EXAMPLE,light=dict(ground="#f2f2f2",surface="#ffffff",ink="#161616",muted="#5c5c5c",accent="#191919",onaccent="#ffffff",danger="#191919"),
        automatic='Q injects system defaults, --q-<palette key> variables and .q-* classes before your styles. No imports. Replace the example text and wire all controls.',
        classes='q-toolbar Liquid Glass control group, q-glass floating surface, q-split adaptive columns, q-page centered content, q-stack vertical group, q-row wrapping toolbar, q-panel one grouped surface, q-value metric, q-muted secondary, q-primary button, q-danger error.',
        review='Before publishing, review HTML or a workspace draft. Supply steps as accessible button names in order to exercise transitions. Fix blockers and review warnings. Use real interaction tests for timeouts, collisions, saved state and replay.')


def strip_layer(html):
    # Keep one current, low-specificity layer when editing an existing Space.
    return re.sub(r'<style data-q-design="1">.*?</style>', '', html, flags=re.S)


def apply(html):
    html=strip_layer(html)
    layer='<style data-q-design="1">'+CSS+'</style>'
    head=re.search(r'<head(?:\s[^>]*)?>',html,re.I)
    if head:
        return html[:head.end()]+layer+html[head.end():]
    prefix=re.match(r'\s*(?:<!doctype[^>]+>\s*)?(?:<html[^>]*>)?',html,re.I).end()
    return html[:prefix]+layer+html[prefix:]


# All measurements execute inside the offline preview container.
MEASURE = r"""() => {
 const blockers=new Set(), notes=new Set();
 for(const el of document.querySelectorAll('[role=progressbar], [aria-busy=true], [class*=spinner i], [class*=loader i], [class*=skeleton i], [class*=loading i], [id*=loader i]')){
   if([el,...el.querySelectorAll('*')].some(node=>[null,'::before','::after'].some(pseudo=>getComputedStyle(node,pseudo).animationName!=='none')))blockers.add('Use only the built-in .q-loader');
 }
 const themed=document.querySelector('style[data-q-design]');
 if(themed){
   const colored=c=>{const m=c.match(/^rgba?\((\d+), *(\d+), *(\d+)/);return m&&Math.max(+m[1],+m[2],+m[3])-Math.min(+m[1],+m[2],+m[3])>8};
   for(const e of [...document.querySelectorAll('html,body,main,header,button,input,nav,dialog,h1,h2,p,section')].slice(0,100)){
     if(!e.getClientRects().length)continue;
     const s=getComputedStyle(e);
     if(colored(s.color)||colored(s.backgroundColor))blockers.add('Use neutral gray for '+e.tagName.toLowerCase()+' or custom style if explicitly requested');
   }
   const messages=[...document.querySelectorAll('p,h1,h2,h3,[role=status]')].filter(e=>e.getClientRects().length).map(e=>e.innerText.trim()).filter(x=>x.length>5);
   if(new Set(messages).size<messages.length)notes.add('Remove repeated headings or status text');
   if(messages.some(m=>m.length>100))notes.add('Shorten supporting copy or reveal detail on demand');
 }
 // One measurement pass has no DOM writes. Discard geometry before the next step.
 const bounds=new WeakMap();
 const box=e=>{
   if(!bounds.has(e))bounds.set(e,e.getBoundingClientRect());
   return bounds.get(e);
 };
 const visible=e=>e.getClientRects().length && box(e).width>0 && box(e).height>0 &&
    getComputedStyle(e).visibility==='visible' && !e.closest('[hidden],[inert]');
 const label=e=>(e.getAttribute('aria-label')||e.innerText||e.title||e.id||e.tagName).trim().slice(0,30);
 const controls=[...document.querySelectorAll('button,input,select,textarea,a[href],[role=button]')].filter(visible);
 const width=document.documentElement.clientWidth;
 if(document.documentElement.scrollWidth>width+2)blockers.add('Page scrolls sideways');
 const dialog=document.querySelector('dialog[open],[role=dialog][aria-modal=true]');
 for(const e of controls.slice(0,100)){
   if(dialog&&!dialog.contains(e))continue;
   const r=box(e), name=label(e);
   if((r.left < -2 || r.right>width+2) && !e.closest('[data-q-scroll]'))blockers.add('Off-screen control: '+name);
   if(e.matches('button,[role=button]')){
     if(!e.innerText.trim()&&!e.getAttribute('aria-label')&&!e.title&&!e.getAttribute('aria-labelledby')) notes.add('Label icon: '+name);
     if(r.height<43.9 || r.width<(e.dataset.qCell==='date'?32:43.9))notes.add('Small target: '+name);
     if(e.scrollWidth>e.clientWidth+2 && getComputedStyle(e).overflowX==='hidden')blockers.add('Clipped label: '+name);
   }
   if(r.top>=0 && r.bottom<=innerHeight && !e.disabled && !e.closest('[aria-hidden=true]') && getComputedStyle(e).pointerEvents!=='none'){
     const at=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
     if(at && !e.contains(at) && !at.contains(e) && !e.labels?.length)notes.add('Check overlap: '+name);
   }
 }
 """ + AUDIT + r"""
 const faces=new Set(), ink=new Set();
 for(const e of [...document.querySelectorAll('h1,h2,h3,p,button,label,small,li')].filter(visible).slice(0,80)){
   const s=getComputedStyle(e);
   faces.add(s.fontFamily); ink.add(s.color);
   if(parseFloat(s.fontSize)<12)notes.add('Tiny type: '+label(e));
   if(e.matches('h1,h2,h3,p') && e.scrollHeight>e.clientHeight+2 && s.overflowY==='hidden')notes.add('Clipped text: '+label(e));
 }
 if(faces.size>2)notes.add('More than two type families');
 if(ink.size>6)notes.add('More than six text colors');
 if(document.querySelectorAll('.q-primary:not([hidden])').length>1 &&
   [...document.querySelectorAll('.q-primary')].filter(visible).length>1)notes.add('Competing primary actions');
 if(document.querySelector('.q-panel .q-panel'))notes.add('Nested panels');
 const canvas=[...document.querySelectorAll('canvas')].find(visible);
 if(canvas && box(canvas).height>innerHeight+2)notes.add('Canvas taller than viewport');
 if(!document.body.innerText.trim()&&!document.querySelector('canvas,svg,img,video,input,textarea'))blockers.add('Empty screen');
 return {blockers:[...blockers].slice(0,5),notes:[...notes].slice(0,6),controls:controls.length};
}"""

BRIEF = ('Use Q styling unless the owner requests another look for that specific Space. '
    'Read q_spaces design and the matching starter. Apply the supplied skills and test before publishing. '
    'For default Q use native Apple-like system type, Liquid Glass controls, graphite or light surfaces, monochrome black, white and gray only, one title, minimal copy, no redundant counts, legends or onboarding paragraphs. Show an error once with a recovery action. Use adaptive '
    'spacing, and deliberate empty, error, success and ending states. For a requested style set '
    'style=custom and scope it to this Space. Use only the built-in .q-loader for loading in all themes. Preserve existing styles and saved data on edits.')

PATTERNS = {
    'dashboard':['Lead with the decision the metrics support. Show units, time range and accessible chart values. Verify each filter changes the data.'],
    'settings':['Use grouped labelled controls. Persist each preference, explain dependencies inline and confirm the value survives reopening.'],
    'finance':['Keep currency explicit and amounts aligned. Verify totals, rounding, date ranges and persistence after edits.'],
    'productivity':['Show the next action first. Verify completion, recovery and persistence. Keep past items behind History.'],
    'calendar': [
        'Start with the active month, total and a single Add action. Use Today and labelled month arrows. Keep weekday columns equal at every width.',
        'Mark today with a ring, selected date with a fill and scheduled dates with a dot plus a readable count. A selected day filters the list. Make clearing the selection obvious.',
        'Check a six-row month, a Sunday start, year rollover, leap day, day 31, empty month, long labels and multiple currencies. Explain how shorter months work.'],
    'tracker': [
        'Put the current value and time range above history. A count needs a unit. A trend needs a comparison period. Leave unknown values blank and distinguish them from zero.',
        'Make recording the next entry a single action. Group history by date. Keep editing, deleting with recovery, and correcting a duplicate within reach.',
        'Test empty, one entry, a long history, a rejected save and a previously saved entry after an update.'],
    'game': [
        'Treat the scene as the primary surface. Use art to show depth and movement. Keep the HUD readable over the lightest and darkest frames. Avoid floating panels over panels.',
        'Offer a direct start and one-line controls. A tap on pause must not trigger play. Freeze simulation on blur. Require a deliberate resume. Support touch and keyboard.',
        'At the end keep the scene visible, show score and best, acknowledge a record and offer one obvious replay. Test rapid tapping, small heights, second run, interrupted saves and return from background.'],
    'utility': [
        'Open on the most common task. Place inputs next to the result, carry units through calculations and keep the last valid answer during edits.',
        'Show a concrete example only as a placeholder. Label invalid fields in place and keep the user’s values. Support keyboard submission where safe.',
        'Test narrow windows, long values, zeros, very large results, undo or cancel, and reopening saved work.']
}


def validate(pattern,style):
    if pattern not in PATTERNS or style not in ('q','custom'):
        raise ValueError('Choose a supported pattern and style.')


def reference(pattern='utility',style='q'):
    validate(pattern,style)
    details=guide()
    details.update(pattern=pattern,checks=PATTERNS[pattern],style=style,brief=BRIEF)
    details['reference']=dict(
        dashboard='Summary, segmented time range and labelled comparison chart.',
        settings='Inset grouped rows, visible current values and a sheet for complex choices.',
        finance='Period total, itemized ledger and one entry action.',
        productivity='Active list, completion control and on-demand history.',
        calendar='Subscriptions • month navigation floating above a seven-column grid, selected day and an upcoming list. On wide windows show them side by side.',
        game='Starwing • full-bleed scene, in-play score, separate glass pause, final score and single replay action.',
        utility='One result, inputs with units, controls grouped in a compact glass toolbar, inline validation.',
        tracker='One primary value with its time period, one recording action and divided history rows.'
    )[pattern]
    if style=='q':
        details['skills']=SKILLS
        details['classes']+=' q-list on ul with li rows, q-field on label, q-search on search input, q-chart on figure with progress, q-segments on button group (one aria-pressed=true), q-sheet on dialog, q-calendar on date grid, q-empty on empty section.'
        if pattern in STARTERS:
            details['starter']='Request chapter=starter for working sample HTML. Replace demo data and connect QState before publishing.'
    if style=='custom':
        details.pop('reference')

        for key in ('palette','light','example','classes','automatic'):
            details.pop(key)
        details['principles']=[RULES[i] for i in (0,1,4,6,7,8,9)]
        details['automatic']='Provide your own complete CSS. Preserve the requested visual direction and pass usability checks.'
    details['loading']='Only use <span class="q-loader" role="status" aria-label="Loading"></span>. Its animation is supplied by Q in all themes. Hide it when complete, on error, or when cancelled. No other spinner, skeleton or loading animation.'
    return details


def review(w,html,steps=(),style='q'):
    import base64
    import json
    if not isinstance(steps,(list,tuple)) or len(steps)>6 or not all(
            isinstance(step,str) and 0<len(step)<=80 for step in steps):
        raise ValueError('Use up to six button names for review.')
    code='steps='+repr(list(steps))+'\nmeasure='+repr(MEASURE)+'\ncompare='+str(style=='q')+'\n'+DRIVER
    data=w.component('computer').execute(dict(files={'index.html':base64.b64encode(html.encode()).decode()},
        return_files=False,language='python',timeout=42,code=code))
    if data['exit'] or data.get('truncated'):
        raise ValueError('Could not finish layout review. Check the script and reduce the number of steps.')
    rows=json.loads(data['output'])
    if [x['size'] for x in rows]!=['320×460','390×700','844×340','820×1024','1280×800']:
        raise ValueError('Incomplete layout review.')
    return dict(passed=not any(row['blockers'] for row in rows),screens=rows)


DRIVER=r"""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, Error
html=Path('index.html').read_text()
# Use an opaque origin, like the live Telegram frame. Never load owner state.
prefix='''<!doctype html><meta charset=utf-8><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'"><script>
{let value=null;window.QState=Object.freeze({load:()=>structuredClone(value),save:async v=>{
if(!v||typeof v!=='object'||Array.isArray(v)||new TextEncoder().encode(JSON.stringify(v)).length>65536)throw Error('Invalid state');
value=structuredClone(v)}});}
</script>'''
rows=[]
with sync_playwright() as p:
    browser=p.chromium.launch(args=['--disable-dev-shm-usage'])
    for width,height in [(320,460),(390,700),(844,340),(820,1024),(1280,800)]:
        ctx=browser.new_context(viewport=dict(width=width,height=height),color_scheme='dark' if width in (390,844) else 'light',reduced_motion='reduce',service_workers='block')
        page=ctx.new_page()
        page.set_default_timeout(2500)
        errors=[]
        ctx.route('**/*',lambda route:route.abort())
        page.on('console',lambda msg:errors.append('Blocked asset: inline CSS, JS, fonts and images only')
            if msg.type=='error' and 'Content Security Policy' in msg.text and 'Refused to load' in msg.text else None)
        page.on('pageerror',lambda e:errors.append('Script: '+str(e)[:70]))
        page.set_content('<style>*{margin:0}iframe{width:100vw;height:100vh;border:0}</style><iframe sandbox="allow-scripts"></iframe>')
        page.eval_on_selector('iframe','(el,s)=>el.srcdoc=s',prefix+html)
        page.wait_for_timeout(450)
        frame=page.frames[1]
        notes=[]
        for index,step in enumerate(['']+steps):
            if step:
                try:
                    frame.get_by_role('button',name=step,exact=True).click(timeout=2300)
                    page.wait_for_timeout(220)
                except Error:
                    errors.append('Cannot activate step '+str(index)+': '+step)
                    break
            result=frame.evaluate(measure)
            key=('After '+step+': ') if step else ''
            errors.extend(key+x for x in result['blockers'])
            notes.extend(key+x for x in result['notes'])
        if compare:
            metrics=frame.evaluate('''() => {
              const body=getComputedStyle(document.body), root=getComputedStyle(document.documentElement);
              const bg=body.backgroundColor==='rgba(0, 0, 0, 0)'?root.backgroundColor:body.backgroundColor;
              return [bg,body.fontFamily,document.querySelectorAll('.q-primary').length];
            }''')
            if metrics[0] not in ('rgb(11, 11, 11)','rgb(242, 242, 242)'):notes.append('Compare background to Q graphite #0b0b0b')
            if 'system' not in metrics[1].lower():notes.append('Compare body type to system UI')
        rows.append(dict(size=str(width)+'×'+str(height),blockers=list(dict.fromkeys(errors))[:5],
                         notes=list(dict.fromkeys(notes))[:6],stepsChecked=index if not errors else None))
        ctx.close()
    browser.close()
print(json.dumps(rows,ensure_ascii=False))
"""

# Shared with the printable and interactive Q guide. A chapter is addressable
# from the builder so a small change need not load the whole handbook.
CHAPTERS = {
'identity': ('The identity', 'Make the work feel personal.', [
('Keep the Q recognizable', 'Use an upright capital Q with a closed bowl and a visible tail. Reserve the serif mark for the library, onboarding and quiet signatures. A user opening a calendar needs the calendar, once, at the top.'),
('Give the object the best space', 'Ask what the owner came to see or change. A calendar leads with the active month. A note opens on the text. A game gives the scene the full stage. Remove decorative introductions that compete with that first action.'),
('Let the owner set the style', 'A plain request inherits Q. A request for a pixel arcade, a paper journal or an existing visual identity applies to that Space alone. Carry that direction through later edits. Keep names, data and controls usable in any style.')]),
'material': ('Material and depth', 'Glass belongs where you act.', [
('Use three layers', 'Start with a quiet background. Put stable content on an opaque surface. Float a small control group above it. A blur earns its place when content moves behind the controls and the grouping helps navigation.'),
('Shape the edge', 'For the web approximation, combine 22px backdrop blur, modest saturation, a translucent tint, a one-pixel rim and a fine top highlight. Use a short ambient shadow. Keep visible contrast over both the lightest and darkest parts of a scene.'),
('Know where to stop', 'Use one glass layer at a time. Keep long text, charts, calendar cells and form values opaque. Remove blur for increased contrast or reduced transparency. When the browser lacks backdrop filtering, fall back to an opaque fill.')]),
'color': ('Appearance', 'Contrast creates hierarchy.', [
('Light and dark are peers', 'Follow the system appearance. In light mode use a pale gray canvas, white groups and black actions. In dark mode use graphite, lighter charcoal groups and white actions. Preserve the same hierarchy in both.'),
('Make emphasis scarce', 'Let neutral surfaces occupy most of the screen. Reserve the strongest contrast for the next action. Identify destructive choices with a precise verb, a symbol and confirmation. A date can use a ring for today, a fill for selection and a dot for a scheduled event.'),
('Test actual combinations', 'Target at least 4.5 to 1 contrast for normal text and 3 to 1 for large text and essential control shapes. Test the composed background under translucent surfaces. Keep labels or symbols alongside color-coded states.')]),
'type': ('Typography and language', 'Say exactly what changes.', [
('Use a familiar voice', 'Use the platform system stack for controls and content. Set page titles at 26–34px, section titles at 20px, body text at 16–17px and supporting text at 13–14px. Use semibold for hierarchy and regular for reading. Reserve display lettering for the subject.'),
('Set numbers for scanning', 'Use tabular figures for changing values. Put units near the number. Align comparable amounts and show the relevant period. Let a long amount wrap onto its own line before shrinking the text. Keep separate totals for different currencies.'),
('Write for the next decision', 'Use sentence case. Prefer “Add subscription” to “Get started”. Name what succeeded, what is pending and how to recover. “Couldn’t save. Your edits are still here.” is useful only if the editor actually kept the edits.')]),
'layout': ('Adaptive layout', 'Follow the window.', [
('Compact • under 600px', 'Use a single column with 16px side margins. Keep the main action near the object. Present brief edits in a bottom sheet that can scroll when the keyboard opens. Telegram owns the outer safe area, title and back navigation.'),
('Regular • 600 to 959px', 'Use 24px margins. Show two panes only when both remain useful. At 760px and above a 224px list can sit beside a flexible detail view. Collapse to one column in split view and retain the selected item.'),
('Wide • 960px and up', 'Use 32px margins and a sensible maximum content width. Put a list, inspector or summary beside the work where comparison helps. Keep paragraphs short enough to scan. Support resizing, pointer feedback and full keyboard access.')]),
'controls': ('Controls and motion', 'Make each interaction predictable.', [
('Use one clear action', 'Match the shape to its role. Use a capsule for a compact toolbar or main action, a circle for a single icon and a rounded rectangle for an editable field. Give mobile controls a 44px target. Dense calendar cells may share a grid with 32px minimum width and 44px height.'),
('Move with intent', 'Give a press immediate feedback. Use about 140ms for a control state and 220–300ms for a sheet or view transition. Preserve spatial direction on return. No looping decoration around reading or typing. In reduced motion, remove travel and keep the end state.'),
('Support several inputs', 'Name every icon. Tab follows visual order. Enter activates a focused control. Escape closes the top sheet or pauses play. Return focus to the trigger. Keep destructive controls apart from frequent actions and confirm the precise consequence.')]),
'states': ('Completeness', 'Design the last ten seconds.', [
('Before data arrives', 'Distinguish loading, a new empty account and a filter with no matches. Show the Formula Works isometric loader only while work is happening. Hide it when the operation succeeds, fails or is cancelled. With reduced motion, show its still frame. An empty tracker shows one next action. An empty filtered list offers Clear filters. Never seed personal records without permission.'),
('While something changes', 'Preserve drafts and scroll position. Prevent repeated saves while one is in flight. Keep the last confirmed value until the new one is accepted. On conflict, offer a reload and preserve the draft for comparison.'),
('After the action', 'Show the result in place. Save a valid state before claiming success. Test a second item, undo or cancel, a failed save, a long label, relaunch and a stale edit from another device. Keep a recoverable path when the network disappears.')]),
'games': ('Play', 'Make the ending worth reaching.', [
('Start inside the scene', 'Show the player, a readable goal and a single way to begin. Teach the first input in one line. Fit the scene to the shorter dimension. Map pointer coordinates to the displayed canvas after every resize.'),
('Protect the run', 'Keep the HUD quiet and readable against changing art. Give pause its own target. Freeze simulation and sound when the app loses focus. Resume deliberately. Recalculate elapsed time so a return from the background cannot cause an instant loss.'),
('Finish and restart', 'Leave the scene visible. Show the final result, best score and a short explanation when the cause is unclear. Offer one replay button. Preserve the best score and reset obstacles, velocity, timers and input. Play twice and check the second result.')]),
'privacy': ('Trust and continuity', 'Keep the owner in control.', [
('Build on the right surface', 'Use chat for a short answer, a native poll for a choice and a Space for repeated interaction. Keep private data inside the owner session. A Space must never ask for a password or contain a token. Use the approved connector separately when fresh data is needed.'),
('Keep state independent', 'Read QState.load() at launch. A missing value means first use. Save a JSON object up to 64 KiB with await QState.save(value). Preserve unknown fields. Never overwrite a record you could not read. State lives on the server, outside the page code.'),
('Revise without starting over', 'Look up the existing Space before editing. Use its ID, version and saved style. Inspect the schema before changing it. Test old records against the revision. A conflicting edit requires reading the latest version again.')]),
'release': ('Review and delivery', 'Check the real interaction.', [
('Review five windows', 'Render at 320 × 460, 390 × 700, 844 × 340, 820 × 1024 and 1280 × 800. Check the smallest height with the primary sheet open. Exercise at least one meaningful action, a return path and a second attempt.'),
('Separate failure from taste', 'Block script errors, horizontal overflow and controls outside the viewport. Review tiny targets, overlapping elements, excess color and typography drift. Check contrast, reading order, legibility over artwork and the emotional tone by eye.'),
('Deliver once', 'Verify the actual Telegram launcher. Check that the intended Space opens and the Back action returns to the library. Confirm saved state survives a new session. If delivery is uncertain, inspect the receipt before trying again.')])
}
