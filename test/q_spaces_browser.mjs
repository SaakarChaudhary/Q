// End-to-end with a synthetic Telegram identity. All browser traffic stays in the fixture.
import { createRequire } from 'node:module';
import { generateKeyPairSync, sign } from 'node:crypto';
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { once } from 'node:events';
import assert from 'node:assert/strict';
import { vaultServer } from '../hermes/q-vault/server.mjs';
import { miniServer } from '../hermes/q-mini/server.mjs';
const chromium=createRequire(import.meta.url)('playwright')[process.env.Q_ENGINE||'chromium'];
const origin='https://q.example.invalid';
const { publicKey:key, privateKey }=generateKeyPairSync('ed25519');
const dir=mkdtempSync(tmpdir()+'/spaces-');
const id='a'.repeat(32);
const file=dir+'/'+id+'.json';
const html=readFileSync(new URL('../hermes/q-mini/subscriptions.html',import.meta.url),'utf8');
const app={id,html,title:'Subscriptions',expires:4102444800};
writeFileSync(file,JSON.stringify(app));
const server=miniServer({bot:'123',owner:'456',key,appDir:dir,stateDir:dir+'/data'});
server.listen(0,'127.0.0.1');
await once(server,'listening');
const vault=vaultServer({bot:'123',owner:'456',key,origin,dbPath:':memory:'});
vault.listen(0,'127.0.0.1');
await once(vault,'listening');
let browser;
try {
 browser=await chromium.launch({executablePath:process.env.Q_CHROMIUM||undefined});
 const plan={name:'Fixture Plan',amount:'129',currency:'INR',cycle:'monthly',date:new Date().toISOString().slice(0,8)+'01'};
 const edited={name:'Fixture Annual',amount:'42.75',currency:'USD',cycle:'annual',date:plan.date.slice(0,8)+'17'};
 const profile=process.env.Q_SPACES_PROFILE==='1';
 if(profile){
  for(let i=2;i<=101;i++){
   const appId=i.toString(16).padStart(32,'0');
   writeFileSync(dir+'/'+appId+'.json',JSON.stringify({...app,id:appId,updated:1700000000+i,html:html.repeat(4)}));
  }
 }
 const times=[];
 for (const width of profile ? Array.from({length:12},(_,i)=>390+i) : [390,1080]) {
  const page=await browser.newPage({timezoneId:'UTC',viewport:{width,height:840}});
  const errors=[];
  page.setDefaultTimeout(5000);
  page.on('pageerror',e=>{errors.push(e.message);console.log(e.message)});
  page.on('console',m=>{if(m.type()==='error')console.log(m.text().slice(0,200))});
  let authorization, rejectNext=false;
  const writes=[];
  async function saved(subscriptions){
   // Read independently of the iframe cache and the server's storage format.
   const response=await fetch('http://127.0.0.1:'+server.address().port+'/q-app/open/'+id,{
    method:'POST',headers:{origin,authorization,'x-q-spaces':'1'}
   });
   assert.equal(response.status,200);
   const {value,revision}=await response.json();
   assert.deepEqual(value.subscriptions,subscriptions);
   return revision;
  }
  let bytes=0;
  await page.route('**/*', async route=>{
   const req=route.request(),u=new URL(req.url());
   if (u.origin!==origin) return route.abort(); if (u.protocol==='blob:') return route.continue();
   if(u.pathname==='/q-app/open/'+id)authorization=req.headers().authorization;
   if(u.pathname==='/q-app/state/'+id){
    writes.push(req.postDataJSON().value.subscriptions);
    if(rejectNext){
     rejectNext=false;
     return route.fulfill({status:503,json:{}});
    }
   }
   const backend=u.pathname.startsWith('/q-vault/')?vault:server;
   const res=await fetch('http://127.0.0.1:'+backend.address().port+u.pathname,{
    headers:req.headers(),method:req.method(),body:req.postDataBuffer()||undefined});
   const headers=Object.fromEntries(res.headers);
   const body=Buffer.from(await res.arrayBuffer());
   // Node fetch already decoded the payload.
   bytes+=Number(headers['content-length'] ?? body.length);
   delete headers['content-encoding'];
   delete headers['content-length'];
   await route.fulfill({status:res.status,headers,body});
  });
  const data={auth_date:String(Math.floor(Date.now()/1000)),query_id:'fixture'+width,user:'{"id":456}'};
  const signed='123:WebAppData\n'+Object.entries(data).map(([k,v])=>k+'='+v).join('\n');
  data.signature=sign(null,Buffer.from(signed),privateKey).toString('base64url');
  const start=performance.now();
  await page.goto(origin+'/q-app/spaces#tgWebAppData='+encodeURIComponent(new URLSearchParams(data)));
  const image=await page.evaluate(()=>getComputedStyle(document.documentElement).getPropertyValue('--q-load-image').slice(0,40));
  assert.ok(image.includes('data:image/webp'), 'Q animated loader missing');
  await page.emulateMedia({reducedMotion:'reduce'});
  assert.ok(await page.evaluate(()=>getComputedStyle(document.documentElement).getPropertyValue('--q-load-image').includes('image/png')));
  await page.emulateMedia({reducedMotion:'no-preference'});
  const first=page.locator('li button').first();
  await first.waitFor();
  const elapsed=performance.now()-start;
  console.log('Spaces',width,bytes,'body bytes',Math.round(elapsed),'ms');
  if(profile){
   assert.equal(await page.locator('li').count(),102);
   assert.deepEqual(errors,[]);
   times.push(elapsed);
   await page.close();
   continue;
  }
  assert.equal(await first.getAttribute('aria-label'),'Open Vault');
  await page.locator('li button').nth(1).click();
  const frame=page.frameLocator('iframe');
  await frame.locator('#add').waitFor();
  assert.ok(await frame.locator('body').evaluate(b=>{
    const loader=document.createElement('span');
    loader.className='q-loader';
    b.append(loader);
    const ok=getComputedStyle(loader).backgroundImage.includes('data:image/webp');
    loader.remove();
    return ok;
  }), 'Missing loader in sandbox');
  assert.equal(await frame.locator('body').evaluate(b=>b.scrollWidth<=innerWidth),true);
  assert.equal(await frame.locator('body').evaluate(()=>{try{return parent.document.title}catch{return 'isolated'}}),'isolated');
  if(process.env.Q_SCREEN)await page.screenshot({path:process.env.Q_SCREEN+'/'+width+'.png'});
  const field=id=>frame.locator('#'+id);
  const entry=name=>frame.locator('.entry',{hasText:name});
  async function fill(values){
   for(const [key,value] of Object.entries(values)){
    if(key==='currency'||key==='cycle')await field(key).selectOption(value);
    else await field(key).fill(value);
   }
  }
  async function checkForm(values){
   assert.ok(await field('editor').isVisible());
   for(const [key,value] of Object.entries(values)){
    assert.equal(await field(key).inputValue(),value,key);
    assert.ok(await field(key).isEnabled(),key);
   }
   assert.ok(await field('submit').isEnabled());
  }
  async function submit(expected){
   await field('submit').click();
   await field('editor').waitFor({state:'hidden'});
   await saved(expected);
  }
  if(width===390){
   await field('add').click();
   await fill(plan);
   await submit([plan]);
   await field('next').click();
   await frame.locator('.day.due').click();
   await entry(plan.name).waitFor();
   await entry(plan.name).click();
   await checkForm(plan);
   await field('name').fill('Discarded Fixture');
   await field('close').click();
   await entry(plan.name).click();
   await checkForm(plan);
   assert.deepEqual(writes,[[plan]]);
   const revision=await saved([plan]);

   await fill(edited);
   rejectNext=true;
   await field('submit').click();
   await field('error').waitFor();
   assert.match(await field('error').innerText(),/couldn.t save/i);
   await checkForm(edited);
   assert.deepEqual(writes,[[plan],[edited]]);
   assert.equal(await saved([plan]),revision);
   assert.ok(await entry(plan.name).isVisible());
   assert.equal(await entry(edited.name).count(),0);

   await submit([edited]);
   await entry(edited.name).waitFor();
   assert.equal(await entry(plan.name).count(),0);
   await page.locator('#back').click();
   await page.locator('li button').first().waitFor();
   writeFileSync(file,JSON.stringify({...app,title:'Updated subscriptions'}));
  }else{
   // browser.newPage creates a fresh context with a separate signed launch.
   await entry(edited.name).waitFor();
   assert.equal(await page.locator('#title').innerText(),'Updated subscriptions');
   await entry(edited.name).click();
   await checkForm(edited);
   await field('remove').click();
   await field('cancel').click();
   await checkForm(edited);
   assert.deepEqual(writes,[]);
   await saved([edited]);
   await field('remove').click();
   await submit([]);
   assert.deepEqual(writes,[[]]);
   assert.equal(await frame.locator('.entry').count(),0);
   await page.locator('#back').click();
   await page.locator('li button').nth(1).click();
   await field('add').waitFor();
   assert.equal(await frame.locator('.entry').count(),0);
   assert.equal(await frame.locator('.day.due').count(),0);
   await saved([]);
  }
  if(width===1080)await page.locator('#back').click();
  await first.waitFor();
  assert.equal(await first.getAttribute('aria-label'),'Open Vault');
  if(width===1080){
    const rid='0'.repeat(31)+'1', now=Math.floor(Date.now()/1000);
    const nativeFile=dir+'/'+rid+'.json';
    writeFileSync(nativeFile,JSON.stringify({id:rid,title:'Reminders',html:'',updated:now,expires:4102444800}));
    const snapshot=title=>writeFileSync(dir+'/.reminders',JSON.stringify({asOf:now,
      items:[{id:'fixture',revision:1,title,status:'waiting',changed:now,due:now+900}]}));
    snapshot('First reminder');
    await page.locator('#refresh').click();
    await page.getByRole('button',{name:'Open Reminders'}).click();
    await page.getByText('First reminder').waitFor();
    const selected=page.locator('.qr-filter[aria-pressed=true]');
    await selected.hover();
    assert.ok(await selected.evaluate(el=>{
      const c=getComputedStyle(el);
      return Math.abs(Number(c.color.match(/\d+/)[0])-Number(c.backgroundColor.match(/\d+/)[0]))>120;
    }));
    assert.equal(await page.locator('iframe').count(),0);
    const unchanged=page.waitForResponse(r=>r.url().endsWith('/reminders') && r.status()===204);
    await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
    assert.equal((await unchanged).headers()['cache-control'],'private, no-store');
    await page.getByText('First reminder').waitFor();
    snapshot('Reminder from chat');
    await page.getByText('Reminder from chat').waitFor({timeout:8500});
    await page.locator('#back').click();
    await first.waitFor();
    assert.equal(await page.locator('.qr-host').count(),0);
    console.log('PASS authenticated reminders, live update without reopening, teardown');
    rmSync(nativeFile);
    rmSync(file);
    const refresh=page.waitForResponse(r=>r.url().endsWith('/library'));
    await page.locator('#refresh').click();
    await refresh;
    await page.waitForFunction(()=>document.querySelectorAll('li').length===1);
    assert.equal(await first.getAttribute('aria-label'),'Open Vault');
  }
  await first.click();
  await page.locator('#phrase').waitFor();
  assert.equal(await page.locator('#welcome').textContent(),'Create Vault');
  if(process.env.Q_SCREEN)await page.screenshot({path:process.env.Q_SCREEN+'/vault-'+width+'.png'});
  const final=new URL(page.url());
  assert.equal(final.origin,origin);
  assert.equal(final.search,'');
  assert.equal(final.hash,'');
  assert.deepEqual(errors,[]);
  await page.close();
 }
 if(profile){
  times.sort((a,b)=>a-b);
  console.log('Median signed launch to visible library (ms)',(times[5]+times[6])/2);
 } else console.log('PASS signed launch, sandbox, calendar recurrence, cancel, rejected edit, retry, fresh client, deletion and Vault');
} finally {
 await browser?.close();
 vault.close();
 server.close();
 rmSync(dir,{recursive:true,force:true});
}
