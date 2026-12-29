import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash, generateKeyPairSync, sign } from 'node:crypto';
import { existsSync, statSync, readdirSync, mkdtempSync, mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { once } from 'node:events';
import { miniServer, consumeRenewal, consumeEntry, watchHandoffs } from './server.mjs';

const { privateKey, publicKey } = generateKeyPairSync('ed25519');
const bot = '123456789';
const owner = '987654321';
const a = 'ab'.repeat(16);
const b = 'cd'.repeat(16);
const now = Math.floor(Date.now() / 1000);
const origin = 'https://q.example.invalid';
let sequence = 0;

function signed({ id = +owner, date = now, botId = bot, is_bot = false, key = privateKey } = {}) {
  const user = JSON.stringify({ id, first_name: 'A & B', is_bot });
  const query = 'test-' + ++sequence;
  const bytes = Buffer.from(`${botId}:WebAppData\nauth_date=${date}\nquery_id=${query}\nuser=${user}`);
  const signature = sign(null, bytes, key).toString('base64url');
  return new URLSearchParams({ user, signature, query_id: query, hash: 'unused', auth_date: date }).toString();
}

async function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'q-mini-'));
  const appDir = join(root, 'apps');
  const stateDir = join(root, 'state');
  mkdirSync(appDir);
  const publish = (id, changes) => writeFileSync(join(appDir, id + '.json'), JSON.stringify({
    id, title: 'Private title', html: '<p>Private body</p>', updated: now, expires: 4102444800, ...changes
  }));
  publish(a);
  const options = { bot, owner, appDir, stateDir, key: publicKey };
  const server = miniServer(options);
  t.after(async () => {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    rmSync(root, { recursive: true, force: true });
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const base = 'http://127.0.0.1:' + server.address().port + '/q-app/';
  const get = path => fetch(base + path);
  const post = (path, token, body = '', extra = {}) => fetch(base + path, {
    method: 'POST', body, headers: {
      origin, 'X-Q-Spaces': '1', ...(token && { authorization: 'Bearer ' + token }), ...extra
    }
  });
  const login = async () => {
    const result = await post('session', null, signed());
    assert.equal(result.status, 200);
    return (await result.json()).token;
  };
  const save = (token, id, revision, value) => post('state/' + id, token, JSON.stringify({ revision, value }));
  return { options, server, base, get, post, login, save, publish, appDir, stateDir };
}

test('public routes serve an identical generic shell and separate assets only', async t => {
  const { get, post, options } = await fixture(t);
  assert.throws(() => miniServer({ ...options, bot: '' }));
  assert.throws(() => miniServer({ ...options, owner: 'abc' }));
  assert.throws(() => miniServer({ ...options, stateDir: options.appDir }));
  const result = await get(a);
  assert.match(result.headers.get('cache-control'), /no-store/);
  assert.match(result.headers.get('content-security-policy'), /frame-src blob:/);
  const shell = await result.text();
  assert.doesNotMatch(shell, /Private|tgWebAppData|telegram\.org/);
  for (const path of ['spaces', b]) assert.equal(await (await get(path)).text(), shell);
  for (const path of ['client.js', 'client.css']) assert.equal((await get(path)).status, 200);
  for (const path of [a.toUpperCase(), a + '.json', a + '/', a.slice(1), 'library', 'open/' + a, 'state/' + a]) {
    assert.equal((await get(path)).status, 404);
  }
  for (const path of ['library', 'open/' + a, 'state/' + a]) {
    for (const token of [null, 'z'.repeat(43)]) assert.equal((await post(path, token)).status, 403);
  }
});

test('only fresh signed owner data for this bot works, once', async t => {
  const { post } = await fixture(t);
  const good = signed();
  for (const data of ['', 'user=oops', signed({ id: 22 }), signed({ is_bot: true }),
    signed({ botId: '999' }), signed({ date: now - 301 }), signed({ date: now + 120 }),
    signed({ key: generateKeyPairSync('ed25519').privateKey }), good + '&user=duplicate',
    good.replace('test-', 'forged-'), good.replace('signature=', 'signature=%0A')]) {
    assert.equal((await post('session', null, data)).status, 403);
  }
  for (const headers of [{ origin: 'null' }, { origin: 'https://evil.invalid' },
    { 'X-Q-Spaces': '0' }, { 'Sec-Fetch-Site': 'cross-site' }]) {
    assert.equal((await post('session', null, good, headers)).status, 403);
  }
  const result = await post('session', null, good);
  assert.equal(result.status, 200);
  const { token } = await result.json();
  assert.equal((await post('session', null, good.replace('unused', 'replay'))).status, 403);
  assert.equal((await post('open/' + a, token, '', { origin: 'null' })).status, 403);
  assert.equal((await post('state/' + a, token, '', { origin: 'null' })).status, 403);
});

test('Mac handoff stays private and publishes one complete request only after confirmation', async t => {
  const { get, post, login, appDir, stateDir } = await fixture(t);
  const path = join(stateDir, '.connect-' + b);
  const host = 'accounts.example.test';
  writeFileSync(join(appDir, '.connect-' + b), JSON.stringify({ id: b, host, kind: 'mac', expires: now + 600 }));
  const endpoint = 'connect/' + b;
  const token = await login();
  assert.equal((await get(endpoint)).status, 404);
  assert.equal((await post(endpoint)).status, 403);
  assert.equal((await post(endpoint, token, '', { origin: 'null' })).status, 403);
  assert.equal((await post(endpoint, token, '{"host":"other.test"}')).status, 400);
  assert.equal((await post('connect/' + a, token)).status, 404);
  assert.deepEqual((await (await post('library', token)).json()).map(app => app.id), [a]);
  const open = async () => (await post('open/' + b, token)).json();
  const expected = { native: 'connect', id: b, host, requested: false };
  assert.deepEqual(await open(), expected);
  assert.equal(existsSync(path), false);
  const confirm = async session => {
    const response = await post(endpoint, session);
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { requested: true });
  };
  const second = await login();
  await Promise.all([confirm(token), confirm(second)]);
  const record = JSON.parse(readFileSync(path, 'utf8'));
  assert.deepEqual(record, { id: b, requested: record.requested });
  assert.ok(Number.isInteger(record.requested) && record.requested >= now && record.requested <= Date.now()/1000);
  const stat = statSync(path, { bigint: true });
  assert.equal(stat.mode & 0o777n, 0o600n);
  await confirm(token);
  assert.equal(statSync(path, { bigint: true }).ctimeNs, stat.ctimeNs);
  assert.deepEqual(await open(), { ...expected, requested: true });
  assert.deepEqual(readdirSync(stateDir), ['.connect-' + b]);
});

test('Mac handoff revalidates metadata on confirmation and rejects unsafe records', async t => {
  const { login, post, appDir, stateDir } = await fixture(t);
  const token = await login();
  const path = join(appDir, '.connect-' + a);
  const publish = changes => writeFileSync(path, JSON.stringify({
    id: a, host: 'login.example.test', expires: now + 600, kind: 'mac', ...changes
  }));
  publish({});
  assert.deepEqual(await (await post('library', token)).json(), []);
  assert.equal((await post('state/' + a, token, '{"revision":null,"value":{}}')).status, 404);
  assert.equal((await (await post('open/' + a, token)).json()).native, 'connect');
  for (const changes of [{ id: b }, { expires: now }, { expires: now + 90000 }, { expires: now + .5 },
    { kind: 'other' }, { url: 'https://example.test' }, ...['', 'A.test', 'example.test/path',
      'user@host', 'host:443', 'https://host', 'a..b', '-a.test', 'a-.test', 'a'.repeat(64),
      'host?query', 'host#fragment', null].map(host => ({ host }))]) {
    publish(changes);
    assert.equal((await post('connect/' + a, token)).status, 404);
    assert.equal((await post('open/' + a, token)).status, 404);
  }
  rmSync(path);
  symlinkSync(join(appDir, a + '.json'), path);
  assert.equal((await post('connect/' + a, token)).status, 404);
  assert.equal(existsSync(join(stateDir, '.connect-' + a)), false);
});

test('library orders live cards, omits HTML and blocks expired, malformed and linked files', async t => {
  const { login, publish, post, appDir, save } = await fixture(t);
  const token = await login();
  publish(b, { title: 'Newest', updated: now + 1 });
  const expired = '0'.repeat(32);
  const linked = '1'.repeat(32);
  const mismatch = '2'.repeat(32);
  publish(expired, { expires: now });
  publish(mismatch, { id: a });
  symlinkSync(join(appDir, a + '.json'), join(appDir, linked + '.json'));
  writeFileSync(join(appDir, '3'.repeat(32) + '.json'), '{');
  assert.deepEqual(await (await post('library', token)).json(), [
    { id: b, title: 'Newest', updated: now + 1 }, { id: a, title: 'Private title', updated: now }
  ]);
  for (const id of [expired, linked, mismatch, a.toUpperCase(), '%2e%2e%2f' + a]) {
    assert.equal((await post('open/' + id, token)).status, 404);
    assert.equal((await save(token, id, null, {})).status, 404);
  }
});

test('two devices race safely, state survives an edit and stays scoped to one app', async t => {
  const { login, post, publish, save, stateDir } = await fixture(t);
  const one = await login();
  const two = await login();
  publish(b);
  const open = async (token, id) => (await post('open/' + id, token)).json();
  assert.equal((await open(one, a)).value, null);
  const race = await Promise.all([save(one, a, null, { count: 1 }), save(two, a, null, { count: 2 })]);
  assert.deepEqual(race.map(r => r.status).sort(), [200, 409]);
  const { revision } = await race.find(r => r.ok).json();
  publish(a, { html: 'Edited' });
  const app = await open(two, a);
  assert.equal(app.html, 'Edited');
  assert.equal(app.revision, revision);
  assert.equal(app.value.count, race.findIndex(r => r.ok) + 1);
  assert.equal((await open(one, b)).value, null);
  assert.equal((await save(two, b, revision, {})).status, 409);
  const value = { html: '</script>', list: [42, { done: true }] };
  assert.equal((await save(two, a, revision, value)).status, 200);
  assert.deepEqual((await open(one, a)).value, value);
  assert.deepEqual(JSON.parse(readFileSync(join(stateDir, a + '.json'))).value, value);
  assert.equal((await save(one, a, revision, {})).status, 409);
});

test('rejects invalid, oversized or corrupted state without resetting it', async t => {
  const { login, post, save, stateDir } = await fixture(t);
  const token = await login();
  for (const value of [null, 'string', [], 1]) assert.equal((await save(token, a, null, value)).status, 400);
  assert.equal((await save(token, a, null, { x: 'é'.repeat(32768) })).status, 413);
  assert.equal((await save(token, a, null, { x: 'x'.repeat(80000) })).status, 413);
  assert.equal((await save(token, a, null, { x: 'x'.repeat(65528) })).status, 200);
  const path = join(stateDir, a + '.json');
  writeFileSync(path, '{');
  assert.equal((await post('open/' + a, token)).status, 500);
  assert.equal((await save(token, a, null, {})).status, 500);
  assert.equal(readFileSync(path, 'utf8'), '{');
});

test('missing state loads as null while a saved empty object remains an object', async t => {
  const { login, post, save } = await fixture(t);
  const token = await login();
  const load = async () => (await (await post('open/' + a, token)).json()).value;
  assert.equal(await load(), null);
  assert.equal((await save(token, a, null, {})).status, 200);
  assert.deepEqual(await load(), {});
});

test('owner-only activity reports the actual action and status without form data', async t => {
  const {login,post,save,stateDir}=await fixture(t);
  const latest=join(stateDir,'.last-interaction');
  const token=await login();
  await post('open/'+a,token);
  const read=()=>JSON.parse(readFileSync(latest,'utf8'));
  assert.equal(read().action,'open');
  await save(token,a,null,{name:'synthetic value'});
  assert.equal(read().status,200);
  await save(token,a,null,{name:'not recorded'});
  const failure=read();
  assert.deepEqual(failure,{id:a,action:'state',status:409,at:failure.at});
  assert.ok(Number.isInteger(failure.at));
  await post('open/'+b,'untrusted');
  assert.deepEqual(read(),failure);
});

test('reminders are private, read-only, and immediately unavailable after removal', async t=>{
  const {login,post,save,publish,appDir}=await fixture(t);
  const id='0'.repeat(31)+'1';
  const token=await login();
  assert.equal((await post('reminders',token)).status,404);
  publish(id);
  assert.equal((await post('reminders',null)).status,403);
  assert.equal((await post('reminders',token)).status,503);
  assert.equal((await (await post('open/'+id,token)).json()).native,'reminders');
  assert.equal((await save(token,id,null,{items:[]})).status,403);
  const path=join(appDir,'.reminders');
  writeFileSync(path,JSON.stringify({items:[{title:'fixture'}],asOf:now}));
  assert.equal((await (await post('reminders',token)).json()).items[0].title,'fixture');
  writeFileSync(path,JSON.stringify({items:[],asOf:now}));
  assert.deepEqual((await (await post('reminders',token)).json()).items,[]);
  rmSync(join(appDir,id+'.json'));
  assert.equal((await post('reminders',token)).status,404);
});

test('gzip preserves all assets and only generic styles and scripts revalidate', async t => {
  const { base, login, post, publish } = await fixture(t);
  let raw = 0, compressed = 0, repeat = 0;
  for (const path of ['spaces', 'loader.css', 'client.js', 'client.css', 'reminders.js', 'reminders.css']) {
    const plain = await fetch(base + path, { headers: { 'accept-encoding': 'gzip;q=0' } });
    assert.equal(plain.headers.get('content-encoding'), null);
    const response = await fetch(base + path, { headers: { 'accept-encoding': 'gzip' } });
    assert.equal(response.headers.get('content-encoding'), 'gzip');
    assert.equal(response.headers.get('vary'), 'Accept-Encoding');
    const bytes = Buffer.from(await plain.arrayBuffer());
    assert.deepEqual(Buffer.from(await response.arrayBuffer()), bytes);
    raw += bytes.length;
    compressed += Number(response.headers.get('content-length'));
    const tag = response.headers.get('etag');
    if (path === 'spaces') {
      assert.equal(tag, null);
      repeat += Number(response.headers.get('content-length'));
      continue;
    }
    assert.ok(tag);
    const hit = await fetch(base + path, { headers: { 'if-none-match': tag } });
    assert.equal(hit.status, 304);
    assert.match(hit.headers.get('cache-control'), /private, no-cache/);
    assert.equal(await hit.text(), '');
  }
  t.diagnostic(JSON.stringify({ raw, compressed, repeat }));
  assert.ok(compressed > 0 && compressed < raw);
  const token = await login();
  const html = 'fixture'.repeat(10000);
  publish(a, { html });
  const app = await post('open/' + a, token);
  assert.match(app.headers.get('cache-control'), /no-store/);
  assert.equal(app.headers.get('content-encoding'), 'gzip');
  assert.equal((await app.json()).html, html);
});

test('conditional reminders check authorization, publication and contents even with equal asOf', async t => {
  const { login, post, publish, appDir } = await fixture(t);
  const token = await login();
  const id = '0'.repeat(31) + '1';
  publish(id);
  const path = join(appDir, '.reminders');
  const update = title => writeFileSync(path, JSON.stringify({ asOf: now, items: [{ title }] }));
  update('Before');
  const first = await post('reminders', token);
  const headers = { 'x-q-snapshot': first.headers.get('x-q-snapshot') };
  const poll = auth => post('reminders', auth, '', headers);
  assert.equal((await poll(null)).status, 403);
  const same = await poll(token);
  assert.equal(same.status, 204);
  assert.equal(await same.text(), '');
  update('Edited');
  assert.equal((await (await poll(token)).json()).items[0].title, 'Edited');
  publish(id, { expires: now });
  assert.equal((await poll(token)).status, 404);
});

test('warm library respects edits, deletion and symlink replacement', async t => {
  const { login, post, publish, appDir } = await fixture(t);
  const token = await login();
  const list = async () => (await (await post('library', token)).json()).map(app => app.title);
  assert.deepEqual(await list(), ['Private title']);
  publish(a, { title: 'Changed title' });
  assert.deepEqual(await list(), ['Changed title']);
  const path = join(appDir, a + '.json');
  rmSync(path);
  assert.deepEqual(await list(), []);
  publish(b);
  symlinkSync(join(appDir, b + '.json'), path);
  assert.deepEqual(await list(), ['Private title']);
});

test('Upcoming admits only scoped, supported revision-bound controls and persists one request', async t => {
  const { login, post, publish, appDir, stateDir } = await fixture(t);
  const token = await login();
  const id = '0'.repeat(31)+'1';
  publish(id);
  const snapshot = { ownerHash: createHash('sha256').update(owner).digest('hex'), asOf: now,
    items: [{ id:a, revision:2, actions:['edit','cancel'] }], work:[] };
  const save = () => writeFileSync(join(appDir,'.reminders'), JSON.stringify(snapshot));
  save();
  const edit = {task:a,revision:2,action:'edit',fields:{title:'New title'}};
  const send = changes => post('upcoming',token,JSON.stringify({...edit,...changes}));
  assert.equal((await post('upcoming',null,JSON.stringify(edit))).status,403);
  assert.equal((await send({revision:1})).status,409);
  assert.equal((await send({action:'resume'})).status,409);
  assert.equal((await send({fields:{title:'Example',target:'123'}})).status,400);
  assert.equal((await send({owner:'123'})).status,400);
  const response = await send({});
  assert.equal(response.status,202);
  const { key } = await response.json();
  const record = JSON.parse(readFileSync(join(stateDir,'.upcoming-'+key)));
  assert.deepEqual(record.value, {...edit,owner,at:record.value.at});
  assert.equal((await send({})).status,409);
  snapshot.ownerHash = 'bad';
  save();
  assert.equal((await post('reminders',token)).status,403);
});

test('renewals respect the same revision as interactive edits and never replace manual data', async t => {
  const {appDir,stateDir,login,save,post,publish} = await fixture(t);
  const token=await login();
  const html='<p>Subscriptions</p>';
  publish(a,{title:'Subscriptions',html});
  const manual={name:'Manual'};
  const original={subscriptions:[manual],extra:true};
  const {revision}=await (await save(token,a,null,original)).json();
  const row={name:'Storage',date:'2030-02-28',amount:'25',cycle:'monthly',currency:'INR',renewalSeries:'a'.repeat(64)};
  const value={...original,subscriptions:[manual,row],renewalNoticesV1:{[row.renewalSeries]:{}}};
  const write=(patch={})=>{
    writeFileSync(join(stateDir,'.renewals.pending'), JSON.stringify({
      space:a,version:createHash('sha256').update(html).digest('hex'),until:Math.floor(Date.now()/1000)+15,
      revision,value,...patch}));
    return consumeRenewal(appDir,stateDir,a);
  };
  assert.equal(write({space:b}),false);
  assert.equal(write({version:'wrong'}),false);
  assert.equal(write({until:1}),false);
  assert.equal(write({value:{...value,subscriptions:[row]}}),false);
  assert.equal(write({revision:null}),false);
  assert.equal(write(),true);
  assert.equal(write(),false);
  assert.equal((await save(token,a,revision,original)).status,409);
  assert.deepEqual((await (await post('open/'+a,token)).json()).value,value);
});

function entryBroker({ appDir, stateDir }, html = '<p>Private body</p>') {
  const pending = join(stateDir, '.entry.pending');
  const result = join(stateDir, '.entry.result');
  const version = createHash('sha256').update(html).digest('hex');
  const stage = (patch = {}) => {
    const input = { id: a, version, revision: null, until: Math.floor(Date.now()/1000) + 15,
      value: {}, nonce: (++sequence).toString(16).padStart(32, '0'), ...patch };
    writeFileSync(pending, JSON.stringify(input), { mode: 0o600 });
    return input;
  };
  const submit = (patch = {}) => {
    const input = stage(patch);
    const saved = consumeEntry(appDir, stateDir);
    assert.equal(existsSync(pending), false);
    assert.equal(statSync(result).mode & 0o777, 0o600);
    const wrapper = JSON.parse(readFileSync(result));
    assert.match(wrapper.revision, /^[a-f0-9]{32}$/);
    assert.equal(saved, wrapper.value.status === 'saved');
    assert.deepEqual(wrapper.value, {
      nonce: typeof input.nonce === 'string' && /^[a-f0-9]{32}$/.test(input.nonce) ? input.nonce : null,
      status: wrapper.value.status, revision: saved ? wrapper.value.revision : null
    });
    if (saved) assert.match(wrapper.value.revision, /^[a-f0-9]{32}$/);
    return wrapper.value;
  };
  return { stage, submit, pending, result };
}

test('local entries share web revisions and grant no HTTP access', async t => {
  const local = await fixture(t);
  const { appDir, stateDir, post, login, get, save } = local;
  const { submit, result } = entryBroker(local);
  assert.equal(consumeEntry(appDir, stateDir), false);
  assert.equal(existsSync(result), false);
  const value = { list: [null, 42, { done: false }] };
  const first = submit({ value });
  assert.equal(first.status, 'saved');
  assert.equal(statSync(join(stateDir, a + '.json')).mode & 0o777, 0o600);
  assert.equal((await post('open/' + a, null)).status, 403);
  assert.equal((await save(null, a, first.revision, {})).status, 403);
  const token = await login();
  for (const path of ['.entry.pending', '.entry.result', 'entry']) {
    assert.equal((await get(path)).status, 404);
    assert.equal((await post(path, token)).status, 404);
  }
  const open = async () => (await post('open/' + a, token)).json();
  assert.deepEqual((await open()).value, value);
  assert.equal((await save(token, a, null, {})).status, 409);
  const web = await (await save(token, a, first.revision, { web: true })).json();
  assert.equal(submit({ revision: first.revision }).status, 'conflict');
  assert.equal(submit().status, 'conflict');
  assert.deepEqual((await open()).value, { web: true });
  const last = submit({ revision: web.revision, value: { x: 'é'.repeat(32764) } });
  assert.equal(last.status, 'saved');
  assert.equal((await open()).revision, last.revision);
  assert.equal((await save(token, a, web.revision, {})).status, 409);
});

test('entries and renewals cannot overwrite one another with stale revisions', async t => {
  const local = await fixture(t);
  const { publish, appDir, stateDir } = local;
  const html = 'Subscriptions';
  publish(a, { title: html, html });
  const { submit } = entryBroker(local, html);
  const value = { subscriptions: [], renewalNoticesV1: {} };
  const renew = revision => {
    writeFileSync(join(stateDir, '.renewals.pending'), JSON.stringify({
      space: a, version: createHash('sha256').update(html).digest('hex'),
      until: now + 15, revision, value
    }));
    return consumeRenewal(appDir, stateDir, a);
  };
  const entry = submit({ value: { subscriptions: [] } });
  assert.equal(entry.status, 'saved');
  assert.equal(renew(null), false);
  assert.equal(renew(entry.revision), true);
  assert.equal(submit({ revision: entry.revision }).status, 'conflict');
  assert.deepEqual(JSON.parse(readFileSync(join(stateDir, a + '.json'))).value, value);
});

test('entries reject unsafe payloads, expired requests and protected or changed apps', async t => {
  const local = await fixture(t);
  const { publish, appDir, stateDir } = local;
  const { submit } = entryBroker(local);
  const native = '0'.repeat(31) + '1';
  publish(native);
  for (const patch of [
    { id: native }, { id: '../' + a }, { id: [a] }, { id: b }, { id: a.toUpperCase() },
    { revision: 'bad' }, { revision: undefined }, { nonce: [a] }, { nonce: 'bad' },
    { until: now - 1 }, { until: now + 60 }, { until: now + 1.5 }, { version: '0'.repeat(64) },
    { extra: true }, { value: [] }, { value: null }, { value: { x: 'é'.repeat(32765) } },
    ...['__proto__', 'constructor', 'prototype'].map(key => ({ value: { rows: [{ [key]: 1 }] } }))
  ]) assert.equal(submit(patch).status, 'invalid');
  for (const changes of [
    { native: 'reminders' }, { version: 'native-reminders-v1' }, { title: ' VaULT ' },
    { expires: now }, { id: b }, { html: 'edited' }
  ]) {
    publish(a, changes);
    assert.equal(submit().status, 'invalid');
  }
  publish(a);
  const marker = join(appDir, '.connect-' + a);
  writeFileSync(marker, JSON.stringify({ id: a, kind: 'mac', expires: now + 120, host: 'example.org' }));
  assert.equal(submit().status, 'invalid');
  writeFileSync(marker, '{');
  assert.equal(submit().status, 'invalid');
  assert.deepEqual(readdirSync(stateDir), ['.entry.result']);
});

test('entry handoff rejects symlinks and corrupt state, retaining pending until result publication', async t => {
  const local = await fixture(t);
  const { appDir, stateDir } = local;
  const { pending, result, submit } = entryBroker(local);
  const path = join(stateDir, a + '.json');
  writeFileSync(path, '{');
  assert.equal(submit().status, 'invalid');
  assert.equal(readFileSync(path, 'utf8'), '{');
  rmSync(result);
  mkdirSync(result);
  symlinkSync(path, pending);
  assert.equal(consumeEntry(appDir, stateDir), false);
  assert.equal(existsSync(pending), true);
  rmSync(result, { recursive: true });
  assert.equal(consumeEntry(appDir, stateDir), false);
  assert.equal(existsSync(pending), false);
  assert.deepEqual(JSON.parse(readFileSync(result)).value, { nonce: null, status: 'invalid', revision: null });
});

test('retrying receipt publication preserves the committed revision', async t => {
  const local = await fixture(t);
  const { appDir, stateDir } = local;
  const { stage, pending, result } = entryBroker(local);
  mkdirSync(result);
  const { nonce } = stage();
  assert.equal(consumeEntry(appDir, stateDir), false);
  assert.equal(existsSync(pending), true);
  const path = join(stateDir, a + '.json');
  const { revision } = JSON.parse(readFileSync(path));
  rmSync(result, { recursive: true });
  assert.equal(consumeEntry(appDir, stateDir), true);
  assert.equal(existsSync(pending), false);
  assert.deepEqual(JSON.parse(readFileSync(result)).value, { nonce, status: 'saved', revision });
  assert.equal(JSON.parse(readFileSync(path)).revision, revision);
});

test('pending entries are drained at startup and after publication', async t => {
  const local = await fixture(t);
  const { stage, pending, result } = entryBroker(local);
  const a1 = stage({ value: { items: ['A'] } });
  const stop = watchHandoffs(local.appDir, local.stateDir);
  t.after(stop);
  const first = JSON.parse(readFileSync(result)).value;
  assert.equal(first.nonce, a1.nonce);
  assert.equal(first.status, 'saved');
  const a2 = stage({ revision: first.revision, value: { items: ['B'] } });
  for (let n = 0; n < 100 && existsSync(pending); n++) {
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  const second = JSON.parse(readFileSync(result)).value;
  assert.equal(second.nonce, a2.nonce);
  assert.equal(second.status, 'saved');
  assert.notEqual(second.revision, first.revision);
});
