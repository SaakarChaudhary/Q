import { DatabaseSync } from 'node:sqlite';
import { mkdirSync, chmodSync } from 'node:fs';
import path from 'node:path';

const root = process.env.HERMES_HOME || path.join(process.env.HOME || '.', '.hermes');
const dir = path.join(root, 'whatsapp');
mkdirSync(dir, { recursive: true, mode: 0o700 });
try { chmodSync(dir, 0o700); } catch {}
const db = new DatabaseSync(path.join(dir, 'history.sqlite3'));
try { chmodSync(path.join(dir, 'history.sqlite3'), 0o600); } catch {}
db.exec(`PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA busy_timeout=5000;
CREATE TABLE IF NOT EXISTS messages (
 chat_id TEXT NOT NULL, message_id TEXT NOT NULL, ts INTEGER NOT NULL,
 sender_id TEXT, from_me INTEGER NOT NULL DEFAULT 0, is_group INTEGER NOT NULL DEFAULT 0,
 kind TEXT NOT NULL DEFAULT 'text', text TEXT NOT NULL DEFAULT '',
 push_name TEXT, source TEXT NOT NULL DEFAULT 'live', PRIMARY KEY(chat_id,message_id)
);
CREATE INDEX IF NOT EXISTS messages_ts ON messages(ts DESC);
CREATE INDEX IF NOT EXISTS messages_chat_ts ON messages(chat_id,ts DESC);
CREATE TABLE IF NOT EXISTS chats(chat_id TEXT PRIMARY KEY, name TEXT, is_group INTEGER DEFAULT 0, last_ts INTEGER DEFAULT 0, last_text TEXT DEFAULT '');
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(text, chat_id UNINDEXED, message_id UNINDEXED, tokenize='unicode61');
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages WHEN new.text <> '' BEGIN
 INSERT INTO messages_fts(text,chat_id,message_id) VALUES(new.text,new.chat_id,new.message_id);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages WHEN old.text <> '' BEGIN
 DELETE FROM messages_fts WHERE chat_id=old.chat_id AND message_id=old.message_id;
END;`);

// Existing rows have unknown arrival times. Stamp only new local inserts,
// including writes from a bridge that was already running during migration.
db.exec('BEGIN IMMEDIATE');
try {
  if (!db.prepare('PRAGMA table_info(messages)').all().some(column => column.name === 'received_at')) {
    db.exec('ALTER TABLE messages ADD COLUMN received_at INTEGER');
  }
  db.exec(`CREATE TRIGGER IF NOT EXISTS messages_receipt_time AFTER INSERT ON messages
    WHEN NEW.received_at IS NULL BEGIN
      UPDATE messages SET received_at=unixepoch() WHERE rowid=NEW.rowid;
    END;`);
  db.exec('COMMIT');
} catch (error) {
  db.exec('ROLLBACK');
  throw error;
}

const insertMessage = db.prepare(`INSERT OR IGNORE INTO messages(chat_id,message_id,ts,sender_id,from_me,is_group,kind,text,push_name,source) VALUES(?,?,?,?,?,?,?,?,?,?)`);
const upsertChat = db.prepare(`INSERT INTO chats(chat_id,name,is_group,last_ts,last_text) VALUES(?,?,?,?,?)
 ON CONFLICT(chat_id) DO UPDATE SET name=COALESCE(excluded.name,chats.name), is_group=excluded.is_group,
 last_ts=MAX(chats.last_ts,excluded.last_ts), last_text=CASE WHEN excluded.last_ts>=chats.last_ts THEN excluded.last_text ELSE chats.last_text END`);

function unwrap(message) {
  let m = message || {};
  for (let i=0; i<6; i++) {
    const key = ['ephemeralMessage','viewOnceMessage','viewOnceMessageV2','documentWithCaptionMessage','deviceSentMessage'].find(k => m?.[k]?.message);
    if (!key) break;
    m = m[key].message;
  }
  const text = m.conversation || m.extendedTextMessage?.text || m.imageMessage?.caption || m.videoMessage?.caption || m.documentMessage?.caption || m.buttonsResponseMessage?.selectedDisplayText || '';
  const kind = text ? 'text' : Object.keys(m)[0]?.replace(/Message$/, '') || 'unknown';
  return { text: String(text || '').slice(0, 12000), kind };
}

function stamp(t) {
  if (t && typeof t.toNumber === 'function') return stamp(t.toNumber());
  if (t && typeof t === 'object' && Number.isFinite(t.low)) {
    const low = t.low >>> 0;
    const high = Number.isFinite(t.high) ? t.high : 0;
    return stamp(high * 0x100000000 + low);
  }
  if (typeof t === 'number') return t > 1e12 ? Math.floor(t/1000) : t;
  if (typeof t === 'string' && /^\d+$/.test(t)) return stamp(Number(t));
  return Math.floor(Date.now()/1000);
}

export function saveMessage(msg, source='live') {
  const key=msg?.key||{}; const chat=key.remoteJid;
  if (!chat || !key.id || chat.includes('status')) return;
  const {text,kind}=unwrap(msg.message);
  const ts=stamp(msg.messageTimestamp);
  const sender=key.participant || key.remoteJidAlt || chat;
  const group=chat.endsWith('@g.us') ? 1 : 0;
  insertMessage.run(chat,String(key.id),ts,String(sender),key.fromMe?1:0,group,kind,text,String(msg.pushName||''),source);
  upsertChat.run(chat,null,group,ts,text.slice(0,500));
}

export function saveHistorySet({ messages=[], chats=[], contacts=[] }={}) {
  const tx=db.prepare('SELECT 1'); void tx;
  db.exec('BEGIN');
  try {
    for (const m of messages) saveMessage(m,'backfill');
    for (const c of chats) {
      const id=c.id||c.jid; if (id) upsertChat.run(id,c.name||c.subject||c.notify||'',String(id).endsWith('@g.us')?1:0,stamp(c.conversationTimestamp||c.lastMessageRecvTimestamp||0),'');
    }
    for (const c of contacts) {
      const id=c.id||c.jid; if (id) upsertChat.run(id,c.name||c.notify||'',String(id).endsWith('@g.us')?1:0,0,'');
    }
    db.exec('COMMIT');
  } catch (e) { db.exec('ROLLBACK'); throw e; }
  prune();
}

export function saveLiveBatch(messages=[]) {
  db.exec('BEGIN');
  try { for (const m of messages) saveMessage(m,'live'); db.exec('COMMIT'); }
  catch (e) { db.exec('ROLLBACK'); throw e; }
  prune();
}

function prune() {
  db.prepare("DELETE FROM messages WHERE ts < ?").run(Math.floor(Date.now()/1000)-365*86400);
  db.exec(`DELETE FROM messages WHERE rowid IN (SELECT rowid FROM messages ORDER BY ts DESC LIMIT -1 OFFSET 100000)`);
}

export function historyStatus() {
  const counts=db.prepare('SELECT COUNT(*) n, MIN(ts) oldest, MAX(ts) newest, SUM(source=\'backfill\') backfill FROM messages').get();
  const chats=db.prepare('SELECT COUNT(*) n FROM chats').get().n;
  return {messages:counts.n||0,chats,oldest:counts.oldest||null,newest:counts.newest||null,backfilled:counts.backfill||0,retentionDays:365,maxMessages:100000};
}

export function recentMessages({chatId='',limit=20,since=0}={}) {
  const n=Math.max(1,Math.min(Number(limit)||20,100));
  const stmt=chatId
    ? db.prepare('SELECT chat_id,message_id,ts,sender_id,from_me,is_group,kind,text,push_name,source FROM messages WHERE chat_id=? AND ts>=? ORDER BY ts DESC LIMIT ?')
    : db.prepare('SELECT chat_id,message_id,ts,sender_id,from_me,is_group,kind,text,push_name,source FROM messages WHERE ts>=? ORDER BY ts DESC LIMIT ?');
  return (chatId?stmt.all(chatId,Number(since)||0,n):stmt.all(Number(since)||0,n)).reverse();
}

export function searchMessages({query,chatId='',limit=20,since=0}={}) {
  const q=String(query||'').trim().split(/\s+/).filter(Boolean).map(x=>`"${x.replaceAll('"','""')}"`).join(' AND ');
  if (!q) return [];
  const n=Math.max(1,Math.min(Number(limit)||20,100));
  const sql=`SELECT m.chat_id,m.message_id,m.ts,m.sender_id,m.from_me,m.is_group,m.kind,m.text,m.push_name,m.source
    FROM messages_fts f JOIN messages m ON m.chat_id=f.chat_id AND m.message_id=f.message_id
    WHERE messages_fts MATCH ? AND m.ts>=? ${chatId?'AND m.chat_id=?':''} ORDER BY m.ts DESC LIMIT ?`;
  return (chatId?db.prepare(sql).all(q,Number(since)||0,chatId,n):db.prepare(sql).all(q,Number(since)||0,n));
}

export function recentChats({limit=30}={}) {
 return db.prepare('SELECT chat_id,name,is_group,last_ts,last_text FROM chats ORDER BY last_ts DESC LIMIT ?').all(Math.max(1,Math.min(Number(limit)||30,100)));
}
