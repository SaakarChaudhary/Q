import {createRequire} from 'node:module';
import {execFileSync} from 'node:child_process';
import assert from 'node:assert/strict';
import {compare} from '../visual-regression/snapshot.mjs';
const {chromium,webkit} = createRequire(import.meta.url)('playwright');
const {measure,examples,invalid} = JSON.parse(execFileSync('python3',['-B','-c',`
import json,runpy
d=runpy.run_path("hermes/plugins/jarvis-work/space_design.py")
apply=d['apply']
print(json.dumps(dict(measure=d['MEASURE'],examples={k:apply(v) for k,v in d['STARTERS'].items()},
    invalid=apply('<main><button></button><div class="q-segments"><button>One</button></div></main>'))))
`]));
const engine=process.env.Q_WEBKIT?webkit:chromium;
const browser=await engine.launch({executablePath:engine===chromium?process.env.Q_CHROMIUM:undefined});
const errors=[];
try {
  for (const [width,height] of [[320,460],[390,700],[844,340],[820,1024],[1280,800]]) {
    for(const colorScheme of ['dark','light']) {
      const page=await browser.newPage({viewport:{width,height},colorScheme,reducedMotion:'reduce',locale:'en-US'});
      page.setDefaultTimeout(2500);
      page.on('pageerror',e=>errors.push(e.message));
      await page.route('**/*',r=>r.abort());
      for(const [name,html] of Object.entries(examples)) {
        const id=[engine.name(),name,width,colorScheme].join('-');
        await page.goto('about:blank');
        await page.setContent(html);
        const audit=async()=>{
          const {blockers}=await page.evaluate('('+measure+')()');
          assert.deepEqual(blockers,[],id+' '+blockers.join(', '));
        };
        await audit();
        if(process.argv[2]) await compare(page,id,process.argv[2],process.argv.includes('--update'));
        const result=page.locator('[data-example-result]');
        const previous=await result.textContent();
        await page.locator('[data-example-action]').press('Enter');
        assert.notEqual(await result.textContent(),previous,id);
        await audit();
      }
      await page.setContent(invalid);
      const {blockers}=await page.evaluate('('+measure+')()');
      assert(blockers.some(x=>x.includes('accessible name')));
      assert(blockers.some(x=>x.includes('Select one segment')));
      await page.close();
      console.log('PASS',engine.name(),width,colorScheme);
    }
  }
  assert.deepEqual(errors,[]);
} finally { await browser.close(); }
