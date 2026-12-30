import { gzip, gzipSync } from 'node:zlib';
import { createServer } from 'node:http';
import { createHash, createPublicKey, randomBytes, verify } from 'node:crypto';
import {
  closeSync, constants, existsSync, fstatSync, linkSync, mkdirSync, openSync, readFileSync, readdirSync,
  realpathSync, renameSync, unlinkSync, watch, writeFileSync
} from 'node:fs';
import { join } from 'node:path';

const telegramKey = createPublicKey({
  key: Buffer.from('302a300506032b6570032100' +
    'e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d', 'hex'),
  type: 'spki', format: 'der'
});
const origin = process.env.Q_PUBLIC_ORIGIN || 'https://q.example.invalid';
if (new URL(origin).origin !== origin || !origin.startsWith('https://')) throw Error('Invalid Q_PUBLIC_ORIGIN');
const reminderId = '00000000000000000000000000000001';
const tasksId = '00000000000000000000000000000002';
const reminderScript = readFileSync(new URL('./reminders.js', import.meta.url));
const reminderStyle = readFileSync(new URL('./reminders.css', import.meta.url));
const loader = readFileSync(new URL('./loader.css', import.meta.url));
const shell = readFileSync(new URL('./index.html', import.meta.url));
const client = readFileSync(new URL('./client.js', import.meta.url));
const maxState = 64 * 1024;
const seconds = () => Math.floor(Date.now() / 1000);
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const digest = value => createHash('sha256').update(value).digest('hex');

// The isolated document inherits these directives. Only static assets enter the parent DOM.
// The child's additional policy removes same-origin script, style and API access.
const policy = [
  "default-src 'none'", "script-src 'self' 'unsafe-inline'", "style-src 'self' 'unsafe-inline'",
  "img-src data:", "font-src data:", "connect-src 'self'", "frame-src blob:",
  "base-uri 'none'", "form-action 'none'", "frame-ancestors https://web.telegram.org " + origin
].join('; ');

function proof(raw, bot, owner, key, now) {
  const fields = new URLSearchParams(raw);
  const names = [...fields.keys()];
  if (new Set(names).size !== names.length ||
      names.some(name => !/^\w+$/.test(name) || /[\r\n]/.test(fields.get(name)))) return;
  const date = fields.get('auth_date');
  const signature = fields.get('signature');
  if (!/^\d{1,12}$/.test(date) || now - Number(date) > 300 || Number(date) > now + 30 ||
      !/^[\w-]{86}(?:==)?$/.test(signature ?? '')) return;
  const signed = bot + ':WebAppData\n' + names.filter(k => k !== 'hash' && k !== 'signature')
    .sort().map(k => k + '=' + fields.get(k)).join('\n');
  if (!verify(null, Buffer.from(signed), key, Buffer.from(signature, 'base64url'))) return;
  let user;
  try { user = JSON.parse(fields.get('user')); } catch { return; }
  if (!object(user) || user.is_bot || !Number.isSafeInteger(user.id) || String(user.id) !== owner) return;
  return digest(signed);
}

function readJSON(path, limit, cache, project) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = fstatSync(fd, { bigint: true });
    if (!stat.isFile() || stat.size > limit) throw Error('Invalid file');
    // Validate the open descriptor even on hits. Publication replaces files atomically.
    const stamp = cache && [stat.dev, stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].join(':');
    const hit = cache?.get(path);
    if (hit && hit.stamp === stamp) return hit.value;
    const parsed = JSON.parse(readFileSync(fd, 'utf8'));
    const value = project ? project(parsed) : parsed;
    if (cache && value && cache.admit(value)) {
      cache.delete(path);
      if (cache.size >= cache.limit) cache.delete(cache.keys().next().value);
      cache.set(path, { stamp, value });
    }
    return value;
  } finally { closeSync(fd); }
}

function readConnect(dir, id) {
  let record;
  try { record = readJSON(join(dir, '.connect-' + id), 4096); }
  catch (error) { return error.code === 'ENOENT' ? undefined : null; }
  const now = seconds();
  if (!object(record) || Object.keys(record).length !== 4 || record.id !== id ||
      record.kind !== 'mac' || !Number.isSafeInteger(record.expires) ||
      record.expires <= now || record.expires > now + 86400 ||
      typeof record.host !== 'string' || record.host.length > 253 ||
      !record.host.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) return null;
  return record;
}

function connectRequested(path, id) {
  try {
    const record = readJSON(path, 256);
    if (!object(record) || record.id !== id || !Number.isSafeInteger(record.requested) ||
        record.requested <= 0) throw Error('Invalid request');
    return true;
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    return false;
  }
}

// Publish a complete record without replacing a concurrent or earlier request.
function requestConnect(path, id) {
  const temp = path + '.' + randomBytes(16).toString('hex') + '.tmp';
  const fd = openSync(temp, constants.O_CREAT | constants.O_EXCL | constants.O_WRONLY | constants.O_SYNC, 0o600);
  try {
    try { writeFileSync(fd, JSON.stringify({ id, requested: seconds() })); }
    finally { closeSync(fd); }
    try { linkSync(temp, path); }
    catch (error) {
      if (error.code !== 'EEXIST' || !connectRequested(path, id)) throw error;
    }
  } finally { unlinkSync(temp); }
}

function readApp(dir, id, cache, forEntry = false) {
  try {
    const app = readJSON(join(dir, id + '.json'), 2 * 1024 * 1024, cache, record => {
      if (!object(record) || (record.id !== undefined && record.id !== id) ||
          !Number.isSafeInteger(record.expires) || typeof record.title !== 'string' ||
          !record.title.trim() || typeof record.html !== 'string') return;
      if (forEntry && (record.native || record.version?.startsWith('native-') ||
          record.title.trim().toLowerCase() === 'vault' || !record.html.trim())) return;
      const updated = record.updated ?? 0;
      if (!Number.isSafeInteger(updated) || updated < 0 || updated > 8640000000000) return;
      return { title: record.title, updated, expires: record.expires, html: cache ? undefined : record.html };
    });
    if (!app || app.expires <= seconds()) return;
    return { id, title: app.title, updated: app.updated, html: app.html };
  } catch { return; }
}

function library(dir, cache) {
  const cards = [];
  const names = new Set(readdirSync(dir));
  for (const name of names) {
    if (!/^[a-f0-9]{32}\.json$/.test(name)) continue;
    const id = name.slice(0, 32);
    if (names.has('.connect-' + id)) continue;
    const app = readApp(dir, id, cache);
    if (app) cards.push({ id: app.id, title: app.title, updated: app.updated });
  }
  return cards.sort((a, b) => b.updated - a.updated || a.id.localeCompare(b.id));
}

function readState(path) {
  try {
    const state = readJSON(path, maxState + 128);
    if (!object(state) || !/^[a-f0-9]{32}$/.test(state.revision) || !object(state.value) ||
        Buffer.byteLength(JSON.stringify(state.value)) > maxState) throw Error('Invalid state');
    return { revision: state.revision, value: state.value };
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    return { revision: null, value: null };
  }
}

function replaceState(path, value) {
  const revision = randomBytes(16).toString('hex');
  const temp = path + '.' + revision + '.tmp';
  // Node's permission model blocks fsync(fd), including writeFileSync({flush:true}).
  // Request synchronous writes when opening the exclusive, same-directory temp file.
  const flags = constants.O_CREAT | constants.O_EXCL | constants.O_WRONLY | constants.O_SYNC;
  const fd = openSync(temp, flags, 0o600);
  try {
    try { writeFileSync(fd, JSON.stringify({ revision, value })); }
    finally { closeSync(fd); }
    renameSync(temp, path);
    const saved = readState(path);
    if (saved.revision !== revision || JSON.stringify(saved.value) !== JSON.stringify(value)) {
      throw Error('State readback failed');
    }
    return revision;
  } catch (error) {
    try { unlinkSync(temp); } catch {}
    throw error;
  }
}

function validEdit(action, fields, reminder, now) {
  const keys = Object.keys(fields);
  if (action !== 'edit') return keys.length === 0;
  if (!reminder) return keys.length === 1 && Number.isSafeInteger(fields.minutes)
    && fields.minutes > 0 && fields.minutes <= 525600;
  return keys.length > 0 && keys.every(k => k === 'title'
    ? typeof fields.title === 'string' && fields.title.trim() && [...fields.title].length <= 200
      && !/[\x00-\x1f\ud800-\udfff]/u.test(fields.title)
    : k === 'due' && Number.isSafeInteger(fields.due) && fields.due > now && fields.due < 8640000000000);
}

async function body(req, limit) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > limit) return;
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString('utf8');
}

export function miniServer({ bot, owner, appDir, stateDir, key = telegramKey }) {
  if (![bot, owner].every(id => typeof id === 'string' && /^[1-9]\d*$/.test(id)) ||
      !appDir || !stateDir) throw Error('Set Q_BOT_ID, Q_OWNER_ID, Q_APP_DIR and Q_STATE_DIR');
  appDir = realpathSync(appDir);
  mkdirSync(stateDir, { recursive: true, mode: 0o700 });
  stateDir = realpathSync(stateDir);
  if (appDir === stateDir) throw Error('Use separate state and app directories');
  // Fail before listening if this runtime cannot persist and replace a record.
  const probe = join(stateDir, '.probe-' + randomBytes(16).toString('hex'));
  try {
    replaceState(probe, { test: 1 });
    replaceState(probe, { test: 2 });
  } finally {
    try { unlinkSync(probe); } catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  const metadata = Object.assign(new Map(), { limit: 512, admit: app => app.title.length <= 1024 });
  const reminders = Object.assign(new Map(), { limit: 1, admit: () => true });
  const sessions = new Map();
  const used = new Map();

  return createServer({ requestTimeout: 15000 }, async (req, res) => {
    res.setHeader('Cache-Control', 'private, no-store');
    res.setHeader('Content-Security-Policy', policy);
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('X-DNS-Prefetch-Control', 'off');
    res.setHeader('Cross-Origin-Resource-Policy', 'same-origin');
    res.setHeader('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), fullscreen=(), payment=(), display-capture=()');
    // One recent interaction for private follow-ups. No titles, form values, tokens or screenshots.
    let interaction;
    function send(status, data, type = 'application/json') {
      if (interaction) {
        const record = { ...interaction, at: seconds(), status };
        try {
          const latest = join(stateDir, '.last-interaction');
          const temp = latest + '.' + randomBytes(10).toString('hex');
          writeFileSync(temp, JSON.stringify(record), { flag: 'wx', mode: 0o600 });
          try { renameSync(temp, latest); } catch { unlinkSync(temp); }
        } catch { /* Diagnostics must never change a save result. */ }
      }
      res.statusCode = status;
      if (data === undefined) return res.end();
      res.setHeader('Content-Type', type + '; charset=utf-8');
      const bytes = type === 'application/json' ? Buffer.from(JSON.stringify(data)) : data;
      if (bytes.length < 1024 || type !== 'application/json') return res.end(bytes);
      res.setHeader('Vary', 'Accept-Encoding');
      if (!acceptsGzip(req)) return res.end(bytes);
      gzip(bytes, { level: 4 }, (error, compressed) => {
        if (error || compressed.length >= bytes.length) return res.end(bytes);
        res.setHeader('Content-Encoding', 'gzip');
        res.end(compressed);
      });
    }
    try {
      if (req.method === 'GET') {
        const asset = /^\/q-app\/(spaces|[a-f0-9]{32})$/.test(req.url) ? page : assets.get(req.url);
        if (asset) {
          res.setHeader('Vary', 'Accept-Encoding');
          if (asset !== page) {
            res.setHeader('Cache-Control', 'private, no-cache');
            res.setHeader('ETag', asset.tag);
            if (req.headers['if-none-match'] === asset.tag) return send(304);
          }
          if (!acceptsGzip(req)) return send(200, asset.bytes, asset.type);
          res.setHeader('Content-Encoding', 'gzip');
          return send(200, asset.compressed, asset.type);
        }
        return send(404);
      }
      if (req.method !== 'POST' || req.headers.origin !== origin ||
          req.headers['x-q-spaces'] !== '1' ||
          (req.headers['sec-fetch-site'] && req.headers['sec-fetch-site'] !== 'same-origin')) return send(403);

      const now = seconds();
      for (const cache of [used, sessions]) {
        for (const [id, until] of cache) if (until <= now) cache.delete(id);
      }
      if (req.url === '/q-app/session') {
        const raw = await body(req, 16384);
        const launch = raw && proof(raw, bot, owner, key, seconds());
        if (!launch || used.has(launch)) return send(403);
        used.set(launch, seconds() + 332);
        const token = randomBytes(32).toString('base64url');
        sessions.set(digest(token), seconds() + 3600);
        return send(200, { token });
      }
      const auth = /^Bearer ([\w-]{43})$/.exec(req.headers.authorization || '');
      const until = auth && sessions.get(digest(auth[1]));
      if (!until || until <= seconds()) return send(403);
      // Only the authenticated, trusted library can request reminder records.
      // Do not hand them to generated HTML or accept writes through QState.
      if (req.url === '/q-app/reminders' || req.url === '/q-app/upcoming') {
        const control = req.url === '/q-app/upcoming';
        let input;
        if (control) {
          try { input = JSON.parse(await body(req, 32768)); } catch { return send(400); }
          if (!object(input)) return send(400);
          if (until <= seconds()) return send(403);
        }
        if (!readApp(appDir, reminderId, metadata)) return send(404);
        try {
          const { snapshot, tag, ownerHash } = readJSON(join(appDir, '.reminders'), 2 * 1024 * 1024, reminders,
            ({ownerHash, ...snapshot}) => ({ ownerHash, snapshot, tag: digest(JSON.stringify(snapshot)) }));
          if (ownerHash !== undefined && ownerHash !== digest(owner)) return send(403);
          if (!Array.isArray(snapshot.items)) return send(503);
          if (control) {
            if (!ownerHash) return send(409);
            if (typeof input.key === 'string' && /^[a-f0-9]{64}$/.test(input.key)) {
              const record = readState(join(stateDir, '.upcoming-' + input.key));
              return send(200, { result: record.value?.result || (record.value ? 'pending' : 'unknown') });
            }
            const { task, revision, action, fields } = input;
            if (Object.keys(input).length !== 4 || typeof task !== 'string' || !Number.isSafeInteger(revision)
                || !['edit','pause','resume','cancel','complete','reopen','bulk'].includes(action) || !object(fields)) return send(400);
            const at = seconds();
            const reminder = snapshot.items.find(i => i.id === task);
            const personal = snapshot.tasks?.find(i => i.id === task);
            const item = personal || reminder || snapshot.work?.find(i => i.id === task);
            if (!Number.isSafeInteger(snapshot.asOf) || at < snapshot.asOf || at - snapshot.asOf > 300 ||
                item?.revision !== revision || !(action==='bulk' ? item.actions?.includes(fields.operation) : item.actions?.includes(action))) return send(409);
            if (action==='bulk') {
              const {records,kind,operation,changes}=fields;
              if (!Array.isArray(records) || records.length<1 || records.length>200 || !object(changes)
                  || !['tasks','reminders'].includes(kind) || !['edit',kind==='tasks'?'complete':'cancel'].includes(operation)
                  || (operation==='edit') !== !!Object.keys(changes).length
                  || records[0]?.[0]!==task || records[0]?.[1]!==revision) return send(400);
              const source=kind==='tasks'?snapshot.tasks:snapshot.items;
              if (!source || !records.every(r=>Array.isArray(r) && r.length===2 &&
                  source.some(i=>i.id===r[0] && i.revision===r[1] && i.actions?.includes(operation)))) return send(409);
            } else if (personal && action === 'edit') {
              if (!Object.keys(fields).length || !Object.keys(fields).every(k =>
                  k === 'title' ? validEdit('edit',{title:fields.title},true,at)
                  : k === 'due' ? fields.due === null || /^\d{4}-\d{2}-\d{2}$/.test(fields.due)
                  : k === 'at' && (fields.at === null || typeof fields.at === 'string' && Date.parse(fields.at)>at*1000))) return send(400);
            } else if (!validEdit(action, fields, reminder, at)) return send(400);
            const key = digest(task + ':' + revision);
            const path = join(stateDir, '.upcoming-' + key);
            const previous = readState(path).value;
            if (previous && previous.result !== 'refused') return send(409);
            replaceState(path, { owner, at, task, revision, action, fields });
            return send(202, { key });
          }
          res.setHeader('X-Q-Snapshot', tag);
          if (req.headers['x-q-snapshot'] === tag) return send(204);
          return send(200, snapshot);
        } catch { return send(503); }
      }
      if (req.url === '/q-app/library') return send(200, library(appDir, metadata));
      const match = /^\/q-app\/(open|state|connect)\/([a-f0-9]{32})$/.exec(req.url);
      if (!match) return send(404);
      const [, action, id] = match;
      if (action === 'connect' && await body(req, 0) !== '') return send(400);
      if (until <= seconds()) return send(403);
      const connect = readConnect(appDir, id);
      if (connect !== undefined || action === 'connect') {
        if (!connect || action === 'state') return send(404);
        const path = join(stateDir, '.connect-' + id);
        if (action === 'connect') {
          requestConnect(path, id);
          return send(200, { requested: true });
        }
        return send(200, { native: 'connect', id, host: connect.host, requested: connectRequested(path, id) });
      }
      interaction = { id, action };
      let input;
      if (action === 'state') {
        const raw = await body(req, maxState + 128);
        if (raw === undefined) return send(413);
        try { input = JSON.parse(raw); } catch { return send(400); }
        if (!object(input) || !object(input.value)) return send(400);
        if (Buffer.byteLength(JSON.stringify(input.value)) > maxState) return send(413);
      }
      if (until <= seconds()) return send(403);
      const app = readApp(appDir, id, action === 'state' ? metadata : undefined);
      if (!app) return send(404);
      if (id===reminderId || id===tasksId) return action==='open'
        ? send(200,{id,title:id===tasksId?'Tasks':'Reminders',native:id===tasksId?'tasks':'reminders'}) : send(403);
      // Single listener, no await between compare and atomic same-directory rename.
      const path = join(stateDir, id + '.json');
      const state = readState(path);
      if (action === 'open') return send(200, { ...app, ...state });
      if (state.revision !== input.revision) return send(409);
      return send(200, { revision: replaceState(path, input.value) });
    } catch { send(500); }
  });
}

const entryHex = value => typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);

function safeEntryValue(value) {
  if (!object(value) || Buffer.byteLength(JSON.stringify(value)) > maxState) return false;
  const stack = [value];
  while (stack.length) {
    for (const [key, item] of Object.entries(stack.pop())) {
      if (key === '__proto__' || key === 'constructor' || key === 'prototype') return false;
      if (typeof item === 'number' && !Number.isFinite(item)) return false;
      if (item !== null && typeof item === 'object') stack.push(item);
    }
  }
  return true;
}

// Keep the compare and replace synchronous on the same event loop as web and renewal saves.
function applyEntry(appDir, stateDir, input, result) {
  const { id, version, revision, until, value } = input;
  const now = seconds();
  if (Object.keys(input).length !== 6 || !entryHex(id) || [reminderId,tasksId].includes(id) ||
      !(revision === null || entryHex(revision)) || !Number.isSafeInteger(until) ||
      until <= now || until > now + 30 || !safeEntryValue(value) ||
      readConnect(appDir, id) !== undefined) return;
  const app = readApp(appDir, id, undefined, true);
  if (!app || version !== digest(app.html)) return;
  const path = join(stateDir, id + '.json');
  if (readState(path).revision !== revision) {
    result.status = 'conflict';
    return;
  }
  result.revision = replaceState(path, value);
  result.status = 'saved';
}

// A transient receipt failure must not turn an already committed save into a
// conflict on the next poll. The single pending slot is identified by its nonce.
let unpublishedEntry;

export function consumeEntry(appDir, stateDir) {
  const file = join(stateDir, '.entry.pending');
  let result = { nonce: null, status: 'invalid', revision: null };
  let input;
  try {
    input = readJSON(file, maxState + 512);
  } catch (error) {
    if (error.code === 'ENOENT') return false;
  }
  if (object(input) && entryHex(input.nonce)) {
    if (unpublishedEntry?.file === file && unpublishedEntry.result.nonce === input.nonce) {
      result = unpublishedEntry.result;
    } else {
      result.nonce = input.nonce;
      try { applyEntry(appDir, stateDir, input, result); }
      catch { /* Malformed or unreadable state must never be reset. */ }
    }
  }
  try {
    replaceState(join(stateDir, '.entry.result'), result);
    unlinkSync(file);
    unpublishedEntry = undefined;
    return result.status === 'saved';
  } catch {
    unpublishedEntry = { file, result };
    return false;
  }
}

// Private, opt-in handoff. Only the existing single writer may update Space state.
// No network route or owner session is created for background writes.
export function consumeRenewal(appDir, stateDir, id) {
  if (!/^[a-f0-9]{32}$/.test(id) || [reminderId,tasksId].includes(id)) return false;
  const file = join(stateDir, '.renewals.pending');
  if (!existsSync(file)) return false;
  try {
    const input = readJSON(file, maxState + 512);
    const app = readApp(appDir, id);
    const value = input.value;
    if (!app || app.title !== 'Subscriptions' || input.space !== id ||
        input.version !== digest(app.html) || !Number.isSafeInteger(input.until) ||
        input.until < seconds() || input.until > seconds() + 30 ||
        !object(value) || !Array.isArray(value.subscriptions) ||
        !object(value.renewalNoticesV1) || Buffer.byteLength(JSON.stringify(value)) > maxState) return false;
    const path = join(stateDir, id + '.json');
    const state = readState(path);
    if (input.revision !== state.revision) return false;
    const prior = state.value || {};
    const rows = prior.subscriptions || [];
    const next = value.subscriptions;
    if (!Array.isArray(rows) || next.length < rows.length) return false;
    const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
    for (const k of new Set([...Object.keys(prior), ...Object.keys(value)])) {
      if (k !== 'subscriptions' && k !== 'renewalNoticesV1' && !same(prior[k], value[k])) return false;
    }
    for (const [i,row] of next.entries()) {
      if (i < rows.length && same(rows[i],row)) continue;
      if (!object(row) || !/^[a-f0-9]{64}$/.test(row.renewalSeries) ||
          !object(value.renewalNoticesV1[row.renewalSeries]) ||
          (i < rows.length && rows[i].renewalSeries !== row.renewalSeries) ||
          !['monthly','annual'].includes(row.cycle) || !/^[A-Z]{3}$/.test(row.currency) ||
          !/^\d{1,12}(?:\.\d{1,3})?$/.test(row.amount) || !(Number(row.amount)>0) ||
          !/^20\d\d-\d\d-\d\d$/.test(row.date) || typeof row.name !== 'string' ||
          !row.name.trim() || row.name.length>140) return false;
    }
    replaceState(path,value);
    return true;
  } catch { return false; }
  finally { try { unlinkSync(file); } catch {} }
}

// Both producers publish complete files by atomic rename. Treat notifications as
// hints only. A single timer covers startup races, missed notifications and errors.
export function watchHandoffs(appDir, stateDir, space) {
  const handlers = new Map([['.entry.pending', () => consumeEntry(appDir, stateDir)]]);
  if (space) handlers.set('.renewals.pending', () => consumeRenewal(appDir, stateDir, space));
  function drain(name) {
    for (const [file, consume] of handlers) {
      if ((!name || name === file) && existsSync(join(stateDir, file))) consume();
    }
  }
  let watcher;
  try {
    watcher = watch(stateDir, { persistent: false }, (event, name) => {
      if (event === 'rename' && (!name || handlers.has(name))) drain(name);
    });
    watcher.on('error', () => watcher.close());
  } catch { /* Filesystems without notifications use the fallback. */ }
  const timer = setInterval(drain, 1000).unref();
  drain();
  return () => { clearInterval(timer); watcher?.close(); };
}

if (import.meta.main) {
  const { Q_BOT_ID: bot, Q_OWNER_ID: owner, Q_APP_DIR: appDir, Q_STATE_DIR: stateDir } = process.env;
  const server = miniServer({ bot, owner, appDir, stateDir });
  if (!process.argv.includes('--check-storage')) {
    server.listen(18786, '127.0.0.1');
    server.once('close', watchHandoffs(appDir, stateDir, process.env.Q_SUBSCRIPTION_SPACE));
  }
}

const css = `
:root {
  color-scheme: dark;
  --action: #69b5ff;
  --action-fill: #0a70dc;
  --group-radius: 20px;
  --ink: #f5f5f5;
  --muted: #a7a7a7;
  --accent: #f5f5f5;
  --line: #323232;
  --surface: #1c1c1e;
  background: #0b0b0b;
  color: var(--ink);
  font: 100%/1.45 -apple-system, system-ui, sans-serif;
  -webkit-text-size-adjust: 100%;
}
* { box-sizing: border-box }
[hidden] { display: none }
body {
  margin: 0;
  display: flex;
  flex-direction: column;
  height: 100vh;
  height: min(100dvh, var(--viewport, 100dvh));
  padding: max(env(safe-area-inset-top, 0px), var(--top, 0px))
           max(env(safe-area-inset-right, 0px), var(--right, 0px))
           max(env(safe-area-inset-bottom, 0px), var(--bottom, 0px))
           max(env(safe-area-inset-left, 0px), var(--left, 0px));
}
svg { flex: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 2; fill: none }
button {
  background: transparent;
  color: var(--accent);
  border: 0;
  border-radius: 12px;
  display: inline-flex;
  justify-content: center;
  align-items: center;
  min-height: 44px;
  min-width: 44px;
  padding: 0;
  font: inherit;
  cursor: pointer;
  touch-action: manipulation;
  -webkit-tap-highlight-color: transparent;
}
button:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px }
button:disabled { color: var(--muted); cursor: wait }
button:active { background: var(--accent); color: #101010 }
main {
  width: min(100%, 40rem);
  margin-inline: auto;
  padding: 0 24px 24px;
  overflow: auto;
}
.heading, header, li { display: flex; align-items: center; gap: 16px }
.heading { justify-content: space-between; margin: 32px 0 24px }
h1, h2 { margin: 0 }
h1 { display: flex; align-items: baseline; gap: 8px; font-size: 2rem; font-weight: 650; letter-spacing: -.045em; line-height: 1.2 }
.mark { font: normal 1.18em/1 Georgia, 'Times New Roman', serif; color: var(--accent) }
#refresh { margin-right: -8px; color: var(--muted) }
#refresh:active { color: #101010 }
ul { list-style: none; margin: 0; padding: 0; background: var(--surface); border-radius: 16px }
li { position: relative; padding: 16px 48px 16px 16px; min-height: 72px }
li + li::before { content: ''; position: absolute; top: 0; inset-inline: 60px 0; height: 1px; background: var(--line) }
.icon { color: var(--accent); stroke-width: 1.5 }
li div { min-width: 0 }
h2 { font-size: 1.0625rem; font-weight: 500; letter-spacing: -.02em; line-height: 1.3; overflow-wrap: anywhere }
time { display: block; color: var(--muted); font-size: .8125rem; margin-top: 4px }
time:empty { display: none }
li button { position: absolute; inset: 0; width: 100%; height: 100%; justify-content: flex-end; padding-right: 16px; color: var(--muted) }
li button:active { background: #ffffff0d; color: var(--accent) }
@media (hover: hover) {
  button:enabled:hover:not(:active) { color: var(--accent) }
  li button:hover:not(:active) { background: #ffffff08 }
}
@media (max-width: 420px) {
  main { padding-inline: 16px }
  .heading { margin: 24px 0 16px }
  li { gap: 12px }
  li + li::before { left: 56px }
}
p {
  margin: 0 auto;
  padding: 12px 24px;
  max-width: 24rem;
  overflow: auto;
  color: var(--muted);
  text-align: center;
  font-size: .9375rem;
  white-space: pre-line;
}
p:empty { display: none }
body:not(:has(iframe)) p { margin-block: auto }
.empty::first-line { color: var(--ink); font-size: 1.25rem; font-weight: 600; line-height: 2 }
body:not(:has(iframe)) p.q-loader {margin:auto;padding:0;font-size:0}
iframe { flex: 1; min-height: 0; width: 100%; border: 0; background: #0b0b0b }

:root {--glass:rgba(55,55,55,.62);--rim:#ffffff2b;--shine:#ffffff38;--base:#000}
body {background:var(--base)}
#refresh {margin:0}
header {padding:6px 12px}
.heading {position:sticky;top:0;z-index:1;padding:10px 0;margin-block:12px;
  background:linear-gradient(var(--base) 72%,transparent)}
@media(min-width:760px){
 main{width:min(100%,980px);padding:0 40px 40px}
 ul{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:24px}
 li.vault{grid-column:1/-1}
 li:nth-child(3)::before{left:60px}
 .heading{margin-block:24px 16px}}
@media(prefers-color-scheme:light){
 :root{color-scheme:light;--ink:#161616;--muted:#5c5c5c;--accent:#191919;
 --line:#dedee3;--surface:#fff;--base:#f2f2f7;--action:#0066cc;--action-fill:#0066cc;--glass:#ffffffba;--rim:#0001;--shine:white;background:var(--base)}
 li button:hover:not(:active){background:#00000006}
 iframe{background:var(--base)}}
#connect { width:min(100%,26rem); margin:auto; padding:24px; text-align:center; overflow:auto }
#connect h2 { font-size:1.4rem; font-weight:600 }
#connect p { padding:12px 0 }
#connect button { width:100%; margin-top:8px; background:var(--accent); color:var(--base); font-weight:600 }
#connect button:focus-visible { outline-color:var(--base); outline-offset:-5px }
#connect button:is(:disabled,:active) { opacity:.7 }
#connect-status { color:var(--ink); font-weight:500 }
/* BEGIN SPACE BAR */
:root{--q-family:-apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif;font-family:var(--q-family)}
header:not([hidden]) {
  display:grid;grid-template-columns:minmax(104px,1fr) minmax(0,max-content) minmax(104px,1fr);align-items:center;
  gap:8px;padding:10px 16px;min-height:64px;flex-shrink:0;
}
#back {justify-self:start;gap:4px;padding:0 16px 0 8px;font:500 1.0625rem/1.25 var(--q-family)}
#more {justify-self:end;width:44px;height:44px}
#title {display:block;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  text-align:center;font:600 1.0625rem/1.3 var(--q-family);letter-spacing:-.02em}
#back,#more,#refresh,#space-menu {
  background:var(--surface);border:1px solid var(--rim);border-radius:100px;
  box-shadow:inset 0 1px 0 var(--shine),0 3px 12px #00000014;color:var(--ink)
}
#space-menu {
  position:fixed;inset:auto;top:calc(max(env(safe-area-inset-top,0px),var(--top,0px)) + 54px);
  right:calc(max(env(safe-area-inset-right,0px),var(--right,0px)) + 12px);
  margin:0;width:min(18rem,90vw);max-height:calc(100% - 80px);overflow:auto;
  padding:6px;border-radius:22px;box-shadow:inset 0 1px 0 var(--shine),0 12px 40px #0002
}
#space-menu::backdrop {background:#0002}
#space-menu button {justify-content:space-between;width:100%;text-align:start;gap:10px;
  font:400 1.0625rem/1.3 var(--q-family);min-height:48px;border-radius:15px;padding:10px 12px;overflow-wrap:anywhere;color:var(--ink)}
#space-menu button:is(:hover,:active){background:var(--line)}
#switch-label {padding:12px 12px 4px;color:var(--muted);font-size:.8125rem;
  border-top:1px solid var(--rim);margin-top:4px}
#back:active,#more:active{opacity:.68}
@media(max-width:399px){
  header:not([hidden]){grid-template-columns:minmax(44px,1fr) minmax(0,max-content) minmax(44px,1fr)}
  #back{padding:0;width:44px;height:44px}
  #back span{display:none}
}
@supports ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))){
  #refresh,#back,#more,#space-menu{background:var(--glass);backdrop-filter:blur(22px) saturate(1.8);-webkit-backdrop-filter:blur(22px) saturate(1.8)}
}
@media(prefers-reduced-transparency:reduce),(prefers-contrast:more),(forced-colors:active){
  #refresh,#back,#more,#space-menu{background:var(--surface);backdrop-filter:none;-webkit-backdrop-filter:none;box-shadow:none;border-color:currentColor}
}
#more path{stroke-width:3.5}
#space-menu button:focus-visible {outline-offset:-3px}

/* Keep the scrolling column centered on the same axis as the fixed title. */
:where(main, .qr-host, #connect, #space-menu) {
  scrollbar-width: none;
}
:where(main, .qr-host, #connect, #space-menu)::-webkit-scrollbar {
  display: none;
}
@media (forced-colors: active), (prefers-contrast: more) {
  :where(main, .qr-host, #connect, #space-menu) {
    scrollbar-width: auto;
    scrollbar-gutter: stable both-edges;
  }
  :where(main, .qr-host, #connect, #space-menu)::-webkit-scrollbar {
    display: block;
  }
}
/* END SPACE BAR */
header:not([hidden]) {
  background: var(--base);
}
#title, h2 { font-size: 1.0625rem; letter-spacing: -.022em }
#title { font-weight: 600 }
#back, #more, #refresh { color: var(--action) }
#space-menu { border-radius: 24px; padding: 8px }
#reload-space { color: var(--action) }
#switch-label { font-weight: 500; margin-top: 6px; padding: 14px 12px 6px }
.heading { margin-block: 8px 16px; padding-block: 12px }
.heading h1 { font-size: 2.125rem; font-weight: 700; letter-spacing: -.04em }
.mark { font: inherit; color: inherit }
main { padding-inline: clamp(16px, 4vw, 36px) }
ul { border-radius: var(--group-radius); overflow: hidden }
li { gap: 12px; min-height: 66px; padding-block: 13px }
li + li::before { left: 60px }
li .icon { color: var(--action); stroke-width: 1.8 }
li button { border-radius: 0 }
li button svg { width: 16px; height: 16px; stroke-width: 2.5 }
time { margin-top: 2px; font-size: .8125rem }
#connect button { border-radius: 22px; color: white; background: var(--action-fill) }
@media (prefers-reduced-motion: no-preference) {
  button { transition: background-color .18s ease, opacity .15s ease }
}
@media (forced-colors: active) {
  #back, #more, #refresh, #reload-space { color: ButtonText }
}
`;

function acceptsGzip(req) {
  return req.headers['accept-encoding']?.split(',').some(entry =>
    /^\s*gzip\s*(?:;\s*q=(?:1(?:\.0*)?|0\.\d*[1-9]\d*))?\s*$/i.test(entry));
}

// Built once per process. Only generic scripts and styles may be revalidated.
function asset(bytes, type) {
  return { bytes, type, compressed: gzipSync(bytes), tag: 'W/"' + digest(bytes) + '"' };
}
const page = asset(shell, 'text/html');
const assets = new Map([
  ['/q-app/client.js', asset(client, 'text/javascript')],
  ['/q-app/client.css', asset(Buffer.from(css), 'text/css')],
  ['/q-app/loader.css', asset(loader, 'text/css')],
  ['/q-app/reminders.js', asset(reminderScript, 'text/javascript')],
  ['/q-app/reminders.css', asset(reminderStyle, 'text/css')]
]);
