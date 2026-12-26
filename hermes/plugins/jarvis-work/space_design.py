"""Q Spaces design primitives, build reference and isolated layout checks."""
import re

PALETTE = dict(ground='#0b0b0b', surface='#191919', line='#323232', ink='#f5f5f5',
               muted='#a7a7a7', accent='#f5f5f5', onaccent='#101010', danger='#ededed')
TOKENS = ':root{' + ''.join('--q-'+k+':'+v+';' for k,v in PALETTE.items()) + '}'
CSS = "@layer q{"+TOKENS+"}" + """
@layer q {
  :root {color-scheme:dark;background:var(--q-ground);color:var(--q-ink);
    font:16px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;
    font-variant-numeric:tabular-nums;-webkit-text-size-adjust:100%}
  *,*::before,*::after {box-sizing:border-box}
  body,h1,h2,h3,p {margin:0}
  h1 {font-size:clamp(26px,5vw,34px);font-weight:650;letter-spacing:-.035em;line-height:1.12}
  h2 {font-size:20px;letter-spacing:-.02em;line-height:1.25}
  img,video,canvas {max-width:100%}
  button,input,select,textarea {font:inherit;color:inherit;max-width:100%}
  button,input:not([type=checkbox],[type=radio],[type=range]),select,textarea {
    min-height:44px;border-radius:12px;background:var(--q-surface);border:1px solid var(--q-line);padding:9px 14px}
  button {font-weight:600;cursor:pointer;touch-action:manipulation;transition:opacity .14s ease}
  button:disabled {opacity:.5;cursor:default}
  button:active:not(:disabled) {opacity:.72}
  :focus-visible {outline:2px solid var(--q-accent);outline-offset:3px}
  .q-page {width:min(100%,880px);margin-inline:auto;padding:clamp(16px,4vw,32px)}
  .q-stack {display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
  .q-row {display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px}
  .q-row>* {min-width:0;overflow-wrap:anywhere}
  .q-panel {background:var(--q-surface);border-radius:18px;padding:20px}
  .q-muted {color:var(--q-muted);font-size:14px}
  .q-primary {color:var(--q-onaccent);background:var(--q-accent);border:0}
  .q-value {font-weight:650;letter-spacing:-.04em;font-size:clamp(32px,8vw,52px);line-height:1.15;overflow-wrap:anywhere}
  .q-danger {color:var(--q-danger)}
  :root {--q-glass:rgba(44,44,44,.68);--q-rim:#ffffff2e;--q-solid:#252525;--q-shine:#ffffff35}
  .q-glass,.q-toolbar,dialog {
    background:var(--q-solid);color:var(--q-ink);border:1px solid var(--q-rim);
    box-shadow:inset 0 1px 0 var(--q-shine),inset 0 -1px 0 #0001,0 4px 16px #00000014;
    border-radius:24px}
  .q-toolbar {display:flex;align-items:center;gap:4px;width:fit-content;max-width:100%;
    padding:3px;border-radius:28px;flex-wrap:wrap}
  .q-toolbar button:not(.q-primary) {background:transparent;border:0}
  .q-toolbar button {min-width:44px;border-radius:22px}
  .q-toolbar [aria-pressed=true]:not(.q-primary) {background:var(--q-surface)}
  .q-split {display:grid;gap:20px;grid-template-columns:minmax(0,1fr)}
  .q-split>* {min-width:0}
  dialog {max-height:90dvh;width:min(94vw,460px);overflow:auto;padding:24px}
  dialog::backdrop {background:#0005}
  @media(min-width:760px){.q-split{grid-template-columns:minmax(224px,30%) minmax(0,1fr)}}
  @media(prefers-color-scheme:light){
    :root {color-scheme:light;--q-ground:#f2f2f2;--q-surface:#ffffff;--q-line:#d9d9d9;
      --q-ink:#161616;--q-muted:#5c5c5c;--q-accent:#191919;--q-onaccent:#FFF;--q-danger:#191919;
      --q-glass:rgba(255,255,255,.72);--q-rim:#00000014;--q-shine:#ffffff;--q-solid:#ffffff}}
  @supports ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))){
    .q-glass,.q-toolbar,dialog {background:var(--q-glass);
      -webkit-backdrop-filter:saturate(165%) blur(22px);backdrop-filter:saturate(165%) blur(22px)}}
  @media(prefers-reduced-transparency:reduce),(prefers-contrast:more),(forced-colors:active){
    .q-glass,.q-toolbar,dialog {background:var(--q-solid);box-shadow:none;
      -webkit-backdrop-filter:none;backdrop-filter:none;border-color:currentColor}}
  @media(hover:hover){button:enabled:hover{filter:brightness(1.08)}}

}
[hidden]{display:none!important}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;transition-duration:0s!important;animation-duration:.01ms!important;animation-iteration-count:1!important}}
"""
RULES = [
    'Design for the usable area below Telegram’s own title bar. Do not repeat its title or add another logo, back bar or fake phone frame.',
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
    'Read q_spaces design for the relevant pattern, then review before publish. '
    'For default Q use native Apple-like system type, Liquid Glass controls, graphite or light surfaces, monochrome black, white and gray only, one title, minimal copy, no redundant counts, legends or onboarding paragraphs. Show an error once with a recovery action. Use adaptive '
    'spacing, and deliberate empty, error, success and ending states. For a requested style set '
    'style=custom and scope it to this Space. Use only the built-in .q-loader for loading in all themes. Preserve existing styles and saved data on edits.')

PATTERNS = {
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
        calendar='Subscriptions • month navigation floating above a seven-column grid, selected day and an upcoming list. On wide windows show them side by side.',
        game='Starwing • full-bleed scene, in-play score, separate glass pause, final score and single replay action.',
        utility='One result, inputs with units, controls grouped in a compact glass toolbar, inline validation.',
        tracker='One primary value with its time period, one recording action and divided history rows.'
    )[pattern]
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
