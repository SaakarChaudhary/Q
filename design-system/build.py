"""Compile the source kit into the single-file plugin shipped to Q."""
from pathlib import Path
import re
import sys

root = Path(__file__).resolve().parent
target = root.parent/'hermes/plugins/jarvis-work/space_design.py'


def read(name):
    return (root/name).read_text().strip()


def compile_kit():
    styles = [read(f'tokens/{name}.css') for name in
              ('typography','spacing','elevation','colours','motion')]
    styles += [read(f'components/{name}/style.css') for name in
               ('forms','buttons','navigation','lists','sheets','calendars','charts','search','empty-states')]
    css = '@layer q {\n'+'\n'.join(styles)+'\n}\n'+read('tokens/accessibility.css')
    if re.search(r'@import|url\(|</style', css, re.I):
        raise ValueError('Use only inline, self-contained styles')
    skills = {name:read(f'skills/{name}/SKILL.md').split('---\n',2)[2].strip()
              for name in ('apple-design','interaction-design','accessibility','design-critique')}
    patterns = {name:read(f'patterns/{name}/index.html') for name in
                ('tracker','dashboard','settings','finance','productivity')}
    palette = dict(re.findall(r'--q-([a-z]+):(#[0-9a-f]+)',read('tokens/colours.css').splitlines()[0]))
    return '\n'.join(f'{key} = {value!r}' for key,value in dict(
        PALETTE=palette, CSS=css, SKILLS=skills, STARTERS=patterns,
        AUDIT=read('validation/design-compliance/review.js')).items())


if __name__=='__main__':
    current = target.read_text()
    before, rest = current.split('# BEGIN DESIGN KIT\n')
    _, after = rest.split('# END DESIGN KIT\n')
    result = before+'# BEGIN DESIGN KIT\n'+compile_kit()+'\n# END DESIGN KIT\n'+after
    if '--check' in sys.argv:
        if result != current:
            raise SystemExit('Regenerate the Space kit with python3 design-system/build.py')
    else:
        target.write_text(result)

    server = root.parent/'hermes/q-mini/server.mjs'
    old = server.read_text()
    before, tail = old.split('/* BEGIN SPACE BAR */')
    _, after = tail.split('/* END SPACE BAR */')
    family = re.search(r'--q-family:[^;]+;',read('tokens/typography.css'))[0]
    shell = ':root{'+family+'font-family:var(--q-family)}\n'+read('components/navigation/shell.css')
    new = before+'/* BEGIN SPACE BAR */\n'+shell+'\n/* END SPACE BAR */'+after
    if '--check' in sys.argv:
        if old!=new:
            raise SystemExit('Regenerate shared Space navigation')
    else:
        server.write_text(new)

    client = root.parent/'hermes/q-mini/client.js'
    old = client.read_text()
    before, tail = old.split('/* BEGIN MENU TYPE */')
    _, after = tail.split('/* END MENU TYPE */')
    menus = ':root{'+family.replace('--q-family','--q-menu-family')+'}\n'+read('components/navigation/menus.css')
    new = before+'/* BEGIN MENU TYPE */\n'+menus+'\n/* END MENU TYPE */'+after
    if '--check' in sys.argv:
        if old!=new:
            raise SystemExit('Regenerate shared Space menu type')
    else:
        client.write_text(new)

    native = root.parent/'hermes/q-mini/reminders.css'
    old = native.read_text()
    before, tail = old.split('/* BEGIN SEGMENTS */')
    _, after = tail.split('/* END SEGMENTS */')
    rules = read('components/navigation/style.css')
    segments = rules[rules.index('.q-segments '):].replace('.q-segments','.qr-filters:not([hidden])')
    segments = segments.replace('--q-line','--qr-line').replace('--q-surface','--qr-card')
    new = before+'/* BEGIN SEGMENTS */\n'+segments+'\n/* END SEGMENTS */'+after
    if '--check' in sys.argv:
        if old!=new:
            raise SystemExit('Regenerate native Space controls')
    else:
        native.write_text(new)
