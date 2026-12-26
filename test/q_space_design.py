"""Q default styling is scoped, repeatable, and reviewable before release."""
import sys
from pathlib import Path
from jarvis_work_audit import PLUGIN, load

design=load('design',PLUGIN/'space_design.py')
html='<!doctype html><html><head><title>Test</title></head><body><main>Example</main></body></html>'
assert design.strip_layer(design.apply(html))==html
assert design.apply(design.apply(html))==design.apply(html)
assert 'palette' not in design.reference('game','custom')
assert 'palette' in design.reference('calendar')
assert design.reference('calendar')['checks']!=design.reference('game')['checks']
def luminance(color):
    parts=[int(color[i:i+2],16)/255 for i in (1,3,5)]
    return sum(weight*(x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4)
               for x,weight in zip(parts,[.2126,.7152,.0722]))
for dark,light in [('ground','ink'),('surface','muted'),('onaccent','accent'),('ground','danger')]:
    ratio=(luminance(design.PALETTE[light])+.05)/(luminance(design.PALETTE[dark])+.05)
    assert ratio>=4.5,(dark,light,ratio)
print('PASS Q design layer, scoped overrides, pattern checks and text contrast')

if '--docker' in sys.argv:
    from types import SimpleNamespace
    w=SimpleNamespace(component=lambda name:load(name,PLUGIN/(name+'.py')))
    examples=PLUGIN.parents[1]/'q-mini'
    for page,steps in [('subscriptions',['Add subscription','Close']),('starwing',['Launch'])]:
        result=design.review(w,design.apply((examples/(page+'.html')).read_text()),steps)
        print(page,result,flush=True)
        assert result['passed']
    bad='<main><button onclick="this.style.width=\'1800px\'">Expand</button></main>'
    result=design.review(w,bad,['Expand'],'custom')
    assert not result['passed'] and all('After Expand' in r['blockers'][0] for r in result['screens'])
    print('PASS state-dependent layout failures detected before publication')
    green='<main><button style="background:#00cc77">Start</button></main>'
    assert not design.review(w,design.apply(green))['passed']
    assert design.review(w,green,style='custom')['passed']
    print('PASS default grayscale and explicit custom palette')
    spinner='<style>@keyframes spin{to{transform:rotate(360deg)}} .spinner{animation:spin 1s linear infinite}</style><main><div class="spinner">Loading</div></main>'
    assert not design.review(w,spinner,style='custom')['passed']
    print('PASS custom themes cannot substitute a CSS spinner')

flow=load('flow',PLUGIN/'space_flow.py')
scenario=[dict(op='click',selector='#add'),dict(op='fill',selector='#name',value='Fixture Plan'),
          dict(op='fill',selector='#amount',value='1240'),dict(op='fill',selector='#date',value='2026-09-14'),
          dict(op='click',selector='#submit'),dict(op='expect',selector='.entry',value='Fixture Plan'),
          dict(op='reopen'),dict(op='expect',selector='.entry',value='Fixture Plan')]
for bad in ([],scenario[:1],scenario[:-2],scenario[:-1],[{'op':'exec'}]):
    try:flow.check(None,html,bad,'tracker')
    except ValueError:pass
    else:raise AssertionError('Missing proof was accepted')
if '--docker' in sys.argv:
    w.ROOT=PLUGIN.parents[1]
    proof=flow.check(w,design.apply((examples/'subscriptions.html').read_text()),scenario,'calendar')
    assert proof==dict(passed=True,steps=8,saves=1,restored=True)
    # The UI updates immediately but no save occurs. It must fail publication.
    broken="""<main><button id="add" onclick="document.querySelector('p').textContent='Fixture Plan'">Add</button><p class="entry"></p></main>"""
    try:flow.check(w,broken,scenario[:1]+scenario[5:],'tracker')
    except ValueError as error:assert 'acknowledged' in str(error),error
    else:raise AssertionError('A cosmetic update passed as a save')
    print('PASS real write, fresh authenticated reopen, and rejected cosmetic update')
