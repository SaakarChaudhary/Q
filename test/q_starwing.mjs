import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {homedir} from 'node:os';
import {join} from 'node:path';
const {chromium}=createRequire(import.meta.url)('playwright');
const executablePath=process.env.CHROMIUM_PATH || join(homedir(),'Library/Caches/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-mac-arm64/chrome-headless-shell');
const browser=await chromium.launch({executablePath});
try {
  const page=await browser.newPage({hasTouch:true});
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.addInitScript(()=>{
    const centers=[.5,.27,.72,.36,.55];
    Math.random=()=>centers.shift()??.5;
    window.saves=[];
    window.QState={load:()=>({best:0}),save:async value=>saves.push(value)};
    let tick=0,callback;
    performance.now=()=>tick;
    window.requestAnimationFrame=fn=>{callback=fn};
    window.advance=count=>{
      while(count>0){
        const steps=Math.min(4,count);
        callback(tick+=16*steps);
        count-=steps;
      }
    };
  });
  const advance=n=>page.evaluate(n=>advance(n),n);
  const mode=async expected=>assert.equal(await page.locator('main').getAttribute('data-mode'),expected);
  const shot=async name=>{
    assert(await page.evaluate(()=>{
      const box=document.querySelector('button:not([hidden])').getBoundingClientRect();
      return box.top>=0&&box.bottom<=innerHeight&&box.left>=0&&box.right<=innerWidth&&
        document.documentElement.scrollHeight===innerHeight&&document.documentElement.scrollWidth===innerWidth;
    }));
    if(process.argv[2])await page.screenshot({path:join(process.argv[2],'starwing-'+name+'.png')});
  };
  for(const [width,height] of [[320,450],[1280,800],[390,760]]){
    await page.setViewportSize({width,height});
    await page.goto(new URL('../hermes/q-mini/starwing.html',import.meta.url).href);
    await advance(1);
    await mode('ready');await shot(width);
    await page.locator('#launch').tap();
    await advance(32);await mode('run');await shot(width+'-flight');
    await page.locator('#pause').tap();
    await advance(200);await mode('paused');await shot(width+'-paused');
    await page.keyboard.press('Escape');await mode('run');
    await page.touchscreen.tap(100,220);await advance(39);
    await page.keyboard.press('ArrowUp');await advance(39);
    await mode('run');
    assert.equal(await page.textContent('#score'),'1');
    await advance(100);await mode('over');await shot(width+'-over');
    assert.deepEqual(await page.evaluate(()=>saves),[{best:1}]);
    await page.keyboard.press('Space');await mode('run');
    assert.equal(await page.textContent('#score'),'0');
    await page.keyboard.press('p');await mode('paused');
    await page.locator('#launch').click();await mode('run');
    await advance(110);await mode('over');
    assert.deepEqual(await page.evaluate(()=>saves),[{best:1}]);
    assert.equal(await page.textContent('#best'),'1');
    await page.locator('#launch').click();await mode('run');
  }
  assert.deepEqual(errors,[]);
  console.log('Starwing passed at all three sizes');
}finally{await browser.close()}
