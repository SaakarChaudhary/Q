import {createServer} from 'node:http';
import {createHash, createPublicKey, randomBytes, verify} from 'node:crypto';
import {chmodSync,readFileSync,unlinkSync} from 'node:fs';
import {createServer as socketServer} from 'node:net';
import {DatabaseSync} from 'node:sqlite';
import {fileURLToPath} from 'node:url';

export const telegramKey=createPublicKey({
  key: Buffer.from('302a300506032b6570032100'+'e7bf03a2fa4602af4580703d88dda5bb59f32ed8b02a56c187fe7d34caed242d','hex'),
  type:'spki',format:'der'
});
const digest=b=>createHash('sha256').update(b).digest('hex');
const cap=24*1024*1024;
const ttl=15*60*1000;
const prefix='/q-vault/';
const signature=Buffer.from('03d9a29a67fb4bb5','hex');
const types={'':'text/html; charset=utf-8','vault.css':'text/css; charset=utf-8','vault.js':'text/javascript; charset=utf-8','telegram.js':'text/javascript; charset=utf-8'};
const assets=new Map(Object.entries(types).map(([name,type])=>[prefix+name,[type, readFileSync(new URL('public/'+(name||'index.html'),import.meta.url))]]));
const policy=["default-src 'none'","script-src 'self' 'wasm-unsafe-eval'","style-src 'self' 'unsafe-inline'","img-src 'self' data:","connect-src 'self'","form-action 'none'","base-uri 'none'","object-src 'none'","frame-ancestors https://web.telegram.org https://*.telegram.org"].join('; ');

function check(raw,{bot,owner,key},now) {
  const params=new URLSearchParams(raw);
  const keys=[...params.keys()];
  if (new Set(keys).size!==keys.length || keys.some(k=>!/^\w+$/.test(k))) return;
  const auth=Number(params.get('auth_date'));
  const sig=params.get('signature')||'';
  if (!Number.isSafeInteger(auth) || Math.abs(now/1000-auth)>300 || !/^[\w-]{86}(?:==)?$/.test(sig)) return;
  const signed=bot+':WebAppData\n'+keys.filter(k=>k!=='hash'&&k!=='signature').sort().map(k=>k+'='+params.get(k)).join('\n');
  if (!verify(null,Buffer.from(signed),key,Buffer.from(sig,'base64url'))) return;
  const user=JSON.parse(params.get('user'));
  if (!user || user.is_bot || String(user.id)!==owner) return;
  return digest(signed);
}

async function body(req,limit) {
  if (Number(req.headers['content-length'])>limit) throw Error('limit');
  const parts=[];
  let size=0;
  for await (const part of req) {
    if ((size+=part.length)>limit) throw Error('limit');
    parts.push(part);
  }
  return Buffer.concat(parts);
}

export function vaultServer({bot,owner,origin,dbPath,key=telegramKey,browserKey,grantSocket}) {
  if (!/^\d+$/.test(bot) || !/^\d+$/.test(owner)) throw Error('Owner binding missing');
  const db=new DatabaseSync(dbPath);
  db.exec('PRAGMA synchronous=FULL; PRAGMA secure_delete=ON; PRAGMA journal_mode=DELETE; CREATE TABLE IF NOT EXISTS vault(id INTEGER PRIMARY KEY CHECK(id=1), rev TEXT NOT NULL, data BLOB NOT NULL); CREATE TABLE IF NOT EXISTS launches(proof TEXT PRIMARY KEY, expires INTEGER NOT NULL);');
  db.exec('CREATE TABLE IF NOT EXISTS access(site TEXT PRIMARY KEY,binding TEXT UNIQUE,sealed TEXT NOT NULL)');
  db.exec(`CREATE TABLE IF NOT EXISTS receiving(id INTEGER PRIMARY KEY, pub TEXT);
    CREATE TABLE IF NOT EXISTS registered(site TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS intake(site TEXT PRIMARY KEY,binding TEXT UNIQUE,box TEXT,grantBox TEXT,state TEXT,stamp INTEGER);`);
  // One opaque, short-lived, explicitly selected résumé. No file list or
  // attachment retrieval API is exposed to the browser or language model.
  db.exec("CREATE TABLE IF NOT EXISTS job_cv(id INTEGER PRIMARY KEY CHECK(id=1),rev TEXT,binding TEXT,expires INTEGER,box BLOB)");
  function removeExpired(){
    db.prepare("DELETE FROM job_cv WHERE expires<=?").run(Date.now());
  }
  const sweep=setInterval(removeExpired,60000);
  sweep.unref();
  function currentCV(){
    removeExpired();
    return db.prepare("SELECT c.binding,c.rev,c.expires,c.box FROM job_cv c JOIN vault v ON v.id=c.id AND v.rev=c.rev").get();
  }
  const inboxKey=()=>db.prepare("SELECT pub FROM receiving WHERE id=1").get()?.pub;
  const boxOK=x=>typeof x==="string" && /^[A-Za-z0-9+/]{100,14000}={0,2}$/.test(x);
  function privateRequest(line){
    if(/^[a-f0-9]{64}$/.test(line)){
      return db.prepare("SELECT binding,sealed FROM access WHERE site=?").get(line) ||
        db.prepare("SELECT binding,grantBox AS sealed FROM intake WHERE site=? AND state='verified'").get(line)||{};
    }
    const {action,site,binding,box,grantBox,state,pub}=JSON.parse(line);
    if(action==="job_cv"){
      const row=currentCV();
      if(!row || (binding && binding!==row.binding))return {};
      return {...row,box:Buffer.from(row.box).toString("base64")};
    }
    if(!/^[a-f0-9]{64}$/.test(site))return {};
    const registered=db.prepare("SELECT 1 FROM registered WHERE site=?").get(site) ||
          db.prepare("SELECT 1 FROM access WHERE site=?").get(site);
    const existing=db.prepare("SELECT state,binding FROM intake WHERE site=?").get(site);
    if(action==="check")return {pub:inboxKey()||null,exists:!!registered,pending:existing?.state,binding:existing?.binding};
    if(!/^[a-f0-9]{32}$/.test(binding))return {};
    if(action==="reserve"&&!registered&&!existing&&pub&&pub===inboxKey()&&boxOK(box)&&boxOK(grantBox)){
      db.prepare("INSERT INTO intake VALUES(?,?,?,?,'pending',?)").run(site,binding,box,grantBox,Date.now());
      return {reserved:true};
    }
    if(action==="finish"&&['verified','uncertain','existing','held'].includes(state)){
      if(state==='verified' && registered)return {};
      if(box!==undefined||grantBox!==undefined){
        if(state!=='verified'||!pub||pub!==inboxKey()||!boxOK(box)||!boxOK(grantBox))return {};
        const updated=db.prepare("UPDATE intake SET state=?,stamp=?,box=?,grantBox=? WHERE site=? AND binding=? AND state='pending'").run(state,Date.now(),box,grantBox,site,binding);
        return {saved:updated.changes===1};
      }
      const result=db.prepare("UPDATE intake SET state=?,stamp=? WHERE site=? AND binding=? AND state='pending'").run(state,Date.now(),site,binding);
      return {saved:result.changes===1};
    }
    return {};
  }
  let local;
  if(grantSocket){
    try{unlinkSync(grantSocket)}catch(e){if(e.code!=='ENOENT')throw e}
    local=socketServer(socket=>{
      socket.on('error',()=>socket.destroy());
      socket.setTimeout(2000,()=>socket.destroy());
      let input='';
      socket.on('data',b=>{
        input+=b.toString();
        if(input.length>32000)return socket.destroy();
        if(!input.endsWith('\n'))return;
        const k=input.trim();
        try{socket.end(JSON.stringify(privateRequest(k))+'\n')}
        catch{socket.destroy()}
      });
    });
    local.listen(grantSocket,()=>chmodSync(grantSocket,0o660));
  }
  const sessions=new Map();
  const server=createServer({maxHeaderSize:16384,requestTimeout:30000},async(req,res)=>{
    res.setHeader('Cache-Control','no-store, private');
    res.setHeader('Referrer-Policy','no-referrer');
    res.setHeader('X-Content-Type-Options','nosniff');
    res.setHeader('Content-Security-Policy',policy);
    res.setHeader('Permissions-Policy','camera=(), microphone=(), geolocation=()');
    const finish=(status,value='',type='text/plain; charset=utf-8')=>{
      res.writeHead(status,{'Content-Type':type});
      res.end(value);
    };
    try {
      const asset=assets.get(req.url);
      if(req.method==='GET' && asset) return finish(200,asset[1],asset[0]);
      const now=Date.now();
      for (const [id,end] of sessions) if (end<now) sessions.delete(id);
      if(req.headers['x-q-vault']!=='1'||(req.headers.origin && req.headers.origin!==origin) ||
         (req.headers['sec-fetch-site'] && req.headers['sec-fetch-site']!=='same-origin')) return finish(403);
      if(req.url===prefix+'session' && req.method==='POST'){
        const proof=check((await body(req,8192)).toString('utf8'),{bot,owner,key},now);
        if(!proof)return finish(403);
        db.prepare('DELETE FROM launches WHERE expires<?').run(now);
        if(!db.prepare('INSERT OR IGNORE INTO launches VALUES(?,?)').run(proof,now+610000).changes)return finish(403);
        const token=randomBytes(32).toString('base64url');
        sessions.set(digest('Bearer '+token),now+ttl);
        return finish(200,token);
      }
      const id=digest(req.headers.authorization||'');
      if(!sessions.has(id))return finish(401);
      if(req.url===prefix+'session'&&req.method==='DELETE'){
        sessions.delete(id);
        return finish(204);
      }
      if(req.url===prefix+'key' && req.method==='GET' && browserKey)return finish(200,browserKey);
      if(req.url===prefix+'inbox'&&req.method==='GET'){
        db.prepare("UPDATE intake SET state='uncertain' WHERE state='pending' AND stamp<?").run(now-600000);
        const rows=db.prepare("SELECT site,binding,box,state FROM intake WHERE state!='pending' ORDER BY stamp LIMIT 100").all();
        return finish(200,JSON.stringify(rows),'application/json');
      }
      if(req.url===prefix+'cv' && browserKey && sessions.has(id)){
        if(req.method==='GET'){
          const row=currentCV();
          return finish(200,JSON.stringify(row?{expires:row.expires}:{}),'application/json');
        }
        const current=()=>db.prepare("SELECT rev FROM vault WHERE id=1").get()?.rev;
        const rev=current();
        if(!rev||req.headers['if-match']!=='"'+rev+'"')return finish(412);
        if(req.method==='DELETE'){
          db.exec("DELETE FROM job_cv");
          return finish(204);
        }
        if(req.method!=='PUT')return finish(405);
        if(req.headers['content-type']!=='application/octet-stream')return finish(415);
        const sealed=await body(req,5001024);
        if(!sessions.has(id)||Date.now()>sessions.get(id))return finish(401);
        if(current()!==rev)return finish(412);
        if(sealed.length<128 || sealed.subarray(0,5).toString()==='%PDF-')return finish(422);
        const expires=Date.now()+86400000;
        db.prepare('INSERT OR REPLACE INTO job_cv VALUES(1,?,?,?,?)').run(rev,digest(sealed),expires,sealed);
        return finish(204);
      }
      if(req.url!==prefix+'data')return finish(404);
      if(req.method==='GET'){
        const row=db.prepare('SELECT rev,data FROM vault WHERE id=1').get();
        if(!row)return finish(204);
        res.setHeader('ETag','"'+row.rev+'"');
        return finish(200,Buffer.from(row.data),'application/octet-stream');
      }
      if(req.method!=='PUT')return finish(405);
      let bytes,grants=[],index;
      if(browserKey){
        if(req.headers['content-type']!=='application/x-q-vault')return finish(415);
        const buffer=await body(req,cap+1048580);
        const length=buffer.readUInt32BE(0);
        if(length>1048576)return finish(413);
        index=JSON.parse(buffer.subarray(4,4+length).toString());
        grants=index.grants;
        if(!index.pub||!/^[A-Za-z0-9+/]{43}=$/.test(index.pub)||!Array.isArray(index.sites)||
           !Array.isArray(index.consumed)||index.sites.some(x=>!/^[a-f0-9]{64}$/.test(x))||
           index.consumed.some(x=>!/^[a-f0-9]{32}$/.test(x)))return finish(422);
        if(inboxKey()&&index.pub!==inboxKey())return finish(409);
        if(!Array.isArray(grants)||grants.length>1000||grants.some(r=>
             !/^[a-f0-9]{64}$/.test(r.site)||!/^[a-f0-9]{32}$/.test(r.binding)||
             !/^[A-Za-z0-9+/]{100,14000}={0,2}$/.test(r.sealed)))return finish(422);
        bytes=buffer.subarray(4+length);
        if(bytes.length>cap)return finish(413);
      }else{
        if(req.headers['content-type']!=='application/octet-stream')return finish(415);
        bytes=await body(req,cap);
      }
      if(!sessions.has(id)||Date.now()>sessions.get(id))return finish(401);
      if(bytes.length<256||!bytes.subarray(0,8).equals(signature)||bytes.readUInt16LE(10)!==4)return finish(422);
      const rev=digest(bytes);
      const expected=req.headers['if-match'];
      db.exec('BEGIN IMMEDIATE');
      try{
      const written=req.headers['if-none-match']==='*'
        ? db.prepare('INSERT OR IGNORE INTO vault VALUES(1,?,?)').run(rev,bytes)
        : db.prepare('UPDATE vault SET rev=?,data=? WHERE id=1 AND rev=?').run(rev,bytes,/^"[a-f0-9]{64}"$/.test(expected||'')?expected.slice(1,-1):'');
      if(!written.changes){db.exec('ROLLBACK');return finish(412)}
      db.exec('DELETE FROM access; DELETE FROM job_cv');
      const put=db.prepare('INSERT INTO access VALUES(?,?,?)');
      for(const grant of grants)put.run(grant.site,grant.binding,grant.sealed);
      if(index){
        db.prepare("INSERT OR IGNORE INTO receiving VALUES(1,?)").run(index.pub);
        db.exec("DELETE FROM registered");
        const register=db.prepare("INSERT OR IGNORE INTO registered VALUES(?)");
        for(const site of index.sites)register.run(site);
        for(const id of index.consumed){
          const record=db.prepare("SELECT site,state FROM intake WHERE binding=?").get(id);
          if(record&&record.state!=='pending'&&index.sites.includes(record.site)){
            db.prepare("DELETE FROM intake WHERE binding=?").run(id);
          }
        }
      }
      db.exec('COMMIT');
      }catch(e){db.exec('ROLLBACK');throw e}
      res.setHeader('ETag','"'+rev+'"');
      return finish(204);
    }catch(e){
      if(!res.headersSent)finish(e.message==='limit'?413:400);
    }
  });
  server.on('close',()=>{clearInterval(sweep);local?.close();db.close()});
  return server;
}

if(process.argv[1]===fileURLToPath(import.meta.url)){
  process.umask(0o077);
  const origin=process.env.Q_PUBLIC_ORIGIN;
  if (!origin?.startsWith('https://') || new URL(origin).origin !== origin) throw Error('Invalid Q_PUBLIC_ORIGIN');
  const browserKey=readFileSync('/etc/q-signin.pub','utf8').trim();
  if(Buffer.from(browserKey,'base64').length!==32)throw Error('Invalid sign-in configuration');
  vaultServer({browserKey,grantSocket:process.env.RUNTIME_DIRECTORY+'/grant.sock',bot:process.env.Q_BOT,owner:process.env.Q_OWNER,origin:process.env.Q_PUBLIC_ORIGIN,
    dbPath:process.env.STATE_DIRECTORY+'/vault.sqlite'}).listen(18785,'127.0.0.1');
}
