// Standalone Upcoming owner journey. No Vault build, Telegram network, or installed profile.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { generateKeyPairSync, sign } from 'node:crypto';
import { once } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)('playwright');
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
    const reminder = Object.values(initial).find(r => r.title === 'Read report').id;
    server = miniServer({ bot,owner,key,appDir:join(profile,'spaces'),stateDir:join(profile,'space-state') });
    server.listen(0,'127.0.0.1');
    await once(server,'listening');
    const loopback = 'http://127.0.0.1:' + server.address().port;
    page = await browser.newPage({ viewport:{width,height:840}, isMobile:mobile, hasTouch:mobile,
      timezoneId:'Asia/Kolkata', locale:'en-US', serviceWorkers:'block' });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    // Preserve the HTTPS origin and browser request headers while serving only the loopback API.
    await page.route('**/*', async route => {
      const req = route.request();
      const url = new URL(req.url());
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
      await page.getByRole('heading',{name:'Q Upcoming'}).waitFor();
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
    for (const name of ['Pending approvals','Blocked tasks','Monitors','Scheduled routines','Recent completions']) {
      await page.getByRole('heading',{name,exact:true}).waitFor();
    }
    for (const title of ['Approval','Blocked item','Finished item']) {
      await row(title).waitFor();
      assert.equal(await row(title).getByRole('button').count(),0);
    }
    const monitor = row('Feed monitor');
    await monitor.getByText('Coverage · partial').waitFor();
    assert.match(await monitor.innerText(),/Next slot [^—]+Last slot [^—]+Last success [^—]/);
    assert.ok(await page.locator('.qr-host').evaluate(el => el.scrollWidth <= el.clientWidth));
    assert.equal(await page.locator('iframe').count(),0);
    const dialog = page.getByRole('dialog');
    async function change(title, task, revision, action, fields = {}, fill) {
      await button(row(title),action).click();
      await dialog.waitFor();
      if (fill) await fill();
      const accepted = page.waitForResponse(r => r.url().endsWith('/upcoming') && r.request().postDataJSON().action);
      await button(dialog,action==='Edit' ? 'Save changes' : 'Confirm '+action.toLowerCase()).click();
      const response = await accepted;
      assert.equal(response.status(),202);
      assert.deepEqual(response.request().postDataJSON(),{task,revision,action:action.toLowerCase(),fields});
      await page.getByText(/Change queued/).waitFor();
      const record = worker(home,'tick')[task];
      assert.equal(record.revision,revision+1);
      await page.evaluate(() => window.dispatchEvent(new Event('focus')));
      await page.getByText('Change confirmed by Q.').waitFor();
      return record;
    }

    await button(row('Read report'),'Cancel').click();
    await button(dialog,'Go back').click();
    const due = new Date(Date.now()+86400000).toISOString().slice(0,10)+'T15:30';
    const fields = {title:'Read edited report',due:Date.parse(due+'+05:30')/1000};
    const edited = await change('Read report',reminder,1,'Edit',fields, async () => {
      await dialog.getByLabel('Title').fill(fields.title);
      await dialog.locator('input[type=datetime-local]').fill(due);
    });
    assert.equal(edited.due,fields.due);
    await row(fields.title).waitFor();
    assert.equal(await row(fields.title).locator('time').getAttribute('datetime'),new Date(fields.due*1000).toISOString());

    const watch = 'Feed monitor';
    assert.equal((await change(watch,watch,1,'Pause')).status,'paused');
    assert.equal((await change(watch,watch,2,'Resume')).status,'waiting');
    await button(monitor,'Pause').waitFor();
    assert.equal((await change(watch,watch,3,'Edit',{minutes:30},
      () => dialog.getByLabel('Interval in minutes').fill('30'))).cadence,30);
    await monitor.getByText(/Every 30 min/).waitFor();
    assert.equal((await change(watch,watch,4,'Cancel')).status,'cancelled');
    await monitor.waitFor({state:'detached'});
    assert.equal((await change(fields.title,reminder,2,'Cancel')).status,'cancelled');
    await row(fields.title).getByText('Cancelled').waitFor();
    await page.getByRole('button',{name:/^Active,/}).click();
    await row(fields.title).waitFor({state:'detached'});
    await row('Daily report').waitFor();
    await page.getByRole('button',{name:/^History,/}).click();
    await row(fields.title).getByText('Cancelled').waitFor();
    await page.locator('#back').click();
    await open();
    await row(fields.title).getByText('Cancelled').waitFor();
    assert.equal(await monitor.count(),0);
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
} finally {
  await browser.close();
}
