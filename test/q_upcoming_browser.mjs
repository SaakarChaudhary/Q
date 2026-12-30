// Standalone Upcoming owner journey. No Vault build, Telegram network, or installed profile.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { generateKeyPairSync, sign } from 'node:crypto';
import { once } from 'node:events';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const chromium = createRequire(import.meta.url)('playwright')[process.env.Q_ENGINE||'chromium'];
const origin = 'https://q.example.invalid';
process.env.Q_PUBLIC_ORIGIN = origin;
const { miniServer } = await import('../hermes/q-mini/server.mjs');
const { publicKey: key, privateKey } = generateKeyPairSync('ed25519');
const bot = '123';
const owner = '777';

function launch(id, width) {
  const fields = new URLSearchParams({
    auth_date: String(Math.floor(Date.now()/1000)),
    query_id: 'fixture-' + width + '-' + id,
    user: JSON.stringify({ id: Number(id) })
  });
  const payload = bot + ':WebAppData\n' + [...fields].map(([k,v]) => k + '=' + v).join('\n');
  fields.set('signature', sign(null, Buffer.from(payload), privateKey).toString('base64url'));
  return origin + '/q-app/spaces#tgWebAppData=' + encodeURIComponent(fields.toString());
}

// Each tick starts a fresh worker so changes must survive process boundaries.
function worker(home, step) {
  const code = `
import json, sys, time
from pathlib import Path
from jarvis_work_audit import PLUGIN, load

w = load('browser_fixture', PLUGIN/'work.py')
assert w.ROOT == Path(sys.argv[1])/'.hermes'
q = w.home('q')
u = w.component('upcoming')
now = int(time.time())
if sys.argv[2] == 'seed':
    (q/'state').mkdir(parents=True)
    (w.ROOT/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    with w.db() as c:
        for task, kind, status, chat in [
            ('Feed monitor','watch','waiting','777'), ('Daily report','watch','waiting','777'),
            ('Approval','action','waiting','777'), ('Blocked item','watch','blocked','777'),
            ('Finished item','action','completed','777'), ('Foreign record','watch','waiting','888')]:
            c.execute("""INSERT INTO work(id,origin,source,worker,kind,goal,title,due,cadence,mode,status,chat,changed)
                VALUES(?,'q',?,'q',?,'Hidden goal',?,?,15,?,?,?,?)""",
                (task,task,kind,task,now+600,'each' if task=='Daily report' else 'change',status,chat,now))
        c.execute("""INSERT INTO approvals(task,revision,state,expires,preview)
                     VALUES('Approval',1,'pending',?,'Hidden preview')""",(now+600,))
        c.execute("""INSERT INTO outcome_plans(task,rev,plan,health,coverage,last_run)
                     VALUES('Feed monitor',1,?,'degraded','partial',?)""",
                  (json.dumps(dict(effect='notify',windows=[],cadence=15)),now-300))
        c.execute("""INSERT INTO outcome_runs(task,rev,slot,stamp,health,coverage)
                     VALUES('Feed monitor',1,?,?,'ok','full')""",(now-900,now-890))
    w.continuity.save_reminders(w,'777','10',[(now+3600,'Read report')])
else:
    u.process(w)
u.refresh(w)
with w.db(readonly=True) as c:
    print(json.dumps({r['id']:dict(r) for r in c.execute(
        "SELECT id,title,revision,status,due,cadence FROM work WHERE chat='777'")}))
w.close_db()
`;
  return JSON.parse(execFileSync('python3', ['-B','-c',code,home,step], {
    cwd: fileURLToPath(new URL('.', import.meta.url)),
    env: { HOME:home, PATH:process.env.PATH, PYTHONNOUSERSITE:'1' }, encoding:'utf8'
  }));
}

async function exercise(browser, width, mobile) {
  const home = mkdtempSync(join(tmpdir(), 'q-upcoming-'));
  const profile = join(home,'.hermes/profiles/q');
  let server, page;
  try {
    const initial = worker(home,'seed');
    const id='b'.repeat(32), title='Weekly project planning and expense tracker';
    writeFileSync(join(profile,'spaces',id+'.json'),JSON.stringify({
      id,title,expires:4102444800,html:'<main><header><h1>'+title+'</h1></header><button>Record</button></main>'
    }));
    const reminder = Object.values(initial).find(r => r.title === 'Read report').id;
    server = miniServer({ bot,owner,key,appDir:join(profile,'spaces'),stateDir:join(profile,'space-state') });
    server.listen(0,'127.0.0.1');
    await once(server,'listening');
    const loopback = 'http://127.0.0.1:' + server.address().port;
    page = await browser.newPage({ viewport:{width,height:840}, isMobile:mobile, hasTouch:mobile,
      timezoneId:'Asia/Kolkata', locale:'en-US' });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    // Preserve the HTTPS origin and browser request headers while serving only the loopback API.
    await page.route('**/*', async route => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin === origin && url.protocol === 'blob:') return route.continue();
      if (url.origin !== origin || !url.pathname.startsWith('/q-app/')) return route.abort();
      const response = await fetch(loopback + url.pathname, {
        method:req.method(), headers:req.headers(), body:req.postDataBuffer() || undefined, redirect:'error'
      });
      const headers = Object.fromEntries(response.headers);
      delete headers['content-encoding'];
      delete headers['content-length'];
      await route.fulfill({ status:response.status, headers, body:Buffer.from(await response.arrayBuffer()) });
    });
    const button = (scope,name) => scope.getByRole('button',{ name,exact:true });
    const row = title => page.locator('.qr-row').filter({has:page.getByText(title,{exact:true})});
    const open = async () => {
      await button(page,'Open Reminders').click();
      await page.getByRole('heading',{name:'Reminders',exact:true}).waitFor();
    };
    const denied = page.waitForResponse(r => r.url().endsWith('/session'));
    await page.goto(launch('888',width));
    assert.equal((await denied).status(),403);
    await page.getByText('Open Spaces from Telegram to continue.').waitFor();
    await page.goto('about:blank');
    await page.goto(launch(owner,width));
    const snapshot = page.waitForResponse(r => r.url().endsWith('/reminders'));
    await open();
    assert.doesNotMatch(await (await snapshot).text(),/Foreign record|Hidden goal|Hidden preview|ownerHash|"chat"|"target"/);
    const remindersOnly = async () => {
      assert.doesNotMatch(await page.locator('.qr-host').innerText(),
        /Pending approvals|Blocked tasks|Monitors|Scheduled routines|Recent completions|Approval|Blocked item|Finished item|Feed monitor|Daily report/);
    };
    await row('Read report').waitFor();
    await remindersOnly();
    assert.equal(await page.locator('.qr-filter').count(),2);
    assert.equal(await page.locator('.qr-filter[aria-pressed=true]').getAttribute('aria-label'),'Active, 1');
    assert.ok(await page.locator('.qr-host').evaluate(el => el.scrollWidth <= el.clientWidth));
    assert.equal(await page.locator('iframe').count(),0);
    const alignment = await page.locator('.qr-host').evaluate(host => {
      const list = host.querySelector('.qr-list');
      const controls = host.querySelector('.qr-filters');
      const center = el => {
        const rect = el.getBoundingClientRect();
        return rect.left + rect.width / 2;
      };
      const spacer = document.createElement('div');
      spacer.style.height = '200vh';
      host.append(spacer);
      host.scrollTop = 12;
      const result = [host.scrollTop, center(controls), center(list)];
      spacer.remove();
      host.scrollTop = 0;
      return result;
    });
    assert.ok(alignment[0] > 0);
    for (const x of alignment.slice(1)) assert.ok(Math.abs(x - width / 2) <= 1);
    const dialog = page.getByRole('dialog');
    async function change(title, task, revision, action, fields = {}, fill) {
      await button(row(title),action).click();
      await dialog.waitFor();
      if (fill) await fill();
      const accepted = page.waitForResponse(r => r.url().endsWith('/upcoming') && r.request().postDataJSON().action);
      await button(dialog,action==='Edit' ? 'Save Changes' : 'Confirm '+action).click();
      const response = await accepted;
      assert.equal(response.status(),202);
      assert.deepEqual(response.request().postDataJSON(),{task,revision,action:action.toLowerCase(),fields});
      await dialog.waitFor({state:"hidden"});
      const record = worker(home,'tick')[task];
      assert.equal(record.revision,revision+1);
      await page.evaluate(() => window.dispatchEvent(new Event('focus')));
      await page.locator('.qr-row .qr-state').filter({hasText:'Saving…'}).waitFor({state:'hidden'});
      assert.equal(await page.getByText('Change confirmed by Q.').count(),0);
      return record;
    }

    await button(row('Read report'),'Cancel').click();
    await button(dialog,'Go Back').click();
    const due = new Date(Date.now()+86400000).toISOString().slice(0,10)+'T15:30';
    const fields = {title:'Read edited report',due:Date.parse(due+'+05:30')/1000};
    const edited = await change('Read report',reminder,1,'Edit',fields, async () => {
      await dialog.getByLabel('Title').fill(fields.title);
      await dialog.locator('input[type=datetime-local]').fill(due);
    });
    assert.equal(edited.due,fields.due);
    await row(fields.title).waitFor();
    assert.equal(await row(fields.title).locator('time').getAttribute('datetime'),new Date(fields.due*1000).toISOString());

    assert.equal((await change(fields.title,reminder,2,'Cancel')).status,'cancelled');
    await page.getByText('No Active Reminders').waitFor();
    await remindersOnly();
    assert.equal(await row(fields.title).count(),0);
    await page.getByRole('button',{name:/^History,/}).click();
    await row(fields.title).getByText('Cancelled').waitFor();
    await remindersOnly();
    await page.locator('#back').click();
    await open();
    await page.getByText('No Active Reminders').waitFor();
    assert.equal(await row(fields.title).count(),0);
    await remindersOnly();
    const bar = () => page.locator('header').evaluate(el => {
      const title=el.querySelector('h1'), r=title.getBoundingClientRect(), style=getComputedStyle(title);
      return [el.offsetHeight,style.fontSize,style.fontFamily,style.fontWeight,
              Math.round(r.left+r.width/2),el.scrollWidth];
    });
    const native=await bar();
    assert.equal(native[0],64);
    assert.equal(native[1],'17px');
    assert.equal(native[4],width/2);
    assert.equal(native[5],width);
    await page.locator('#more').click();
    await button(page,title).click();
    await page.frameLocator('iframe').getByText('Record').waitFor();
    assert.equal(await page.frameLocator('iframe').locator('h1').isVisible(),false);
    assert.deepEqual(await bar(),native);
    await page.locator('#more').click();
    await page.keyboard.press('Escape');
    await page.locator('#space-menu').waitFor({state:'hidden'});
    await page.locator('#more').click();
    await button(page,'Reminders').click();
    await page.getByText('No Active Reminders').waitFor();
    assert.deepEqual(await bar(),native);
    const final = worker(home,'tick');
    for (const id of Object.keys(initial)) {
      if (id !== reminder) assert.deepEqual(final[id],initial[id]);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS Upcoming', mobile ? 'mobile' : 'desktop', width, 'signed owner, projection, worker controls and history');
  } finally {
    await page?.close();
    if (server?.listening) {
      server.closeAllConnections();
      await new Promise(resolve => server.close(resolve));
    }
    rmSync(home,{recursive:true,force:true});
  }
}

const browser = await chromium.launch({executablePath:process.env.Q_CHROMIUM});
try {
  await exercise(browser,1280,false);
  await exercise(browser,390,true);
  await exercise(browser,320,true);
} finally {
  await browser.close();
}
