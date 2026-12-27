import {Kdbx,Credentials,Consts,CryptoEngine,Int64,ProtectedValue,VarDictionary} from "kdbxweb/lib/index.ts";
import {argon2id} from "hash-wasm";
import {TOTP,Secret,URI} from "otpauth";
const sodium=require("libsodium-wrappers");

CryptoEngine.setArgon2Impl(async (pass,salt,memory,iterations,hashLength,parallelism,type,version)=>{
  if(type!==2||version!==19||memory!==65536||parallelism!==4||iterations!==3||hashLength!==32) throw Error();
  const bytes=await argon2id({password:new Uint8Array(pass),salt:new Uint8Array(salt),
    memorySize:memory,iterations,hashLength,parallelism,outputType:"binary"});
  return bytes.slice().buffer;
});
const $=id=>document.getElementById(id);
const tg=window.Telegram.WebApp;
const bio=tg.BiometricManager;
const wrapKey='qvault.wrap.v1';
const MB=1024*1024;
let token, rev, vault, selected, activity, epoch=0, busy=false, tab='all';
const msg=s=>{$('feedback').textContent=s};
const hide=(id,flag=true)=>{$(id).hidden=flag};
const show=id=>{
  for(const section of ['gate','shelf','editor','rotate'])hide(section,id!==section);
  hide('lock',id==='gate');
  hide('add',id!=='shelf');
  hide('vaultTitle',id!=='shelf');
  for(const name of ['cancel','editing','save'])hide(name,id!=='editor');
  document.body.dataset.view=id;
  msg('');
  scrollTo(0,0);
  if(id==='editor')$('editor').scrollTop=0;
};
let codeTimer,approvedHost='';
function clearCode(){
  clearInterval(codeTimer);
  $('code').textContent='';
  hide('code');
  $('previewCode').textContent='Show setup code';
}
function clearForm(){
  clearCode();
  $('secret').type='password';
  $('reveal').textContent='Show';
  $('entry').reset();
  $('rotation').reset();
  $('unlock').reset();
  $('search').value='';
  $('download').textContent='Save file to device';
  selected=null;
  approvedHost='';
  hide('confirm');
}
function resetClock(){
  clearTimeout(activity);
  if(vault)activity=setTimeout(()=>lock(),90000);
}
function lock(message=''){
  epoch++;
  vault=null;
  clearForm();
  $('items').replaceChildren();
  $('accessCount').textContent='0';
  $('scope').textContent='';
  hide('cvActive');
  $('cvFile').textContent='';
  show('gate');
  submit('unlock',age=>unlock($('phrase').value,age));
  $('welcome').textContent=rev?'Vault':'Create Vault';
  $('info').textContent=rev?'':
      'Use at least 14 characters. Keep a copy somewhere safe. Q can’t reset it.';
  hide('unlock',!token);
  hide('again',!!rev);
  $('repeat').required=!rev;
  $('phrase').autocomplete=rev?'current-password':'new-password';
  $('enter').textContent=rev?'Unlock':'Create Vault';
  bioButtons();
  msg(message);
}
function alive(age){
  if(epoch!==age || !token)throw Error();
}
async function action(fn){
  if(busy)return;
  busy=true;
  const age=epoch;
  document.querySelectorAll('button:not(#lock)').forEach(el=>el.disabled=true);
  $('q-wait').hidden=false;
  msg('');
  try{await fn(age)}
  catch{if(age===epoch)msg("Couldn’t complete that. Check the details and try again.")}
  finally{
    $('q-wait').hidden=true;
    busy=false;
    document.querySelectorAll('button:not(#lock)').forEach(el=>el.disabled=false);
    resetClock();
  }
}
async function api(path,method='GET',body,extra={}){
  const headers={'X-Q-Vault':'1',...extra};
  if(token)headers.Authorization='Bearer '+token;
  const response=await fetch('./'+path,{method,body,headers,credentials:'omit',cache:'no-store',redirect:'error',signal:AbortSignal.timeout(30000)});
  if(response.status===401||response.status===403){
    token=null;
    lock("Session ended. Close this window and reopen Vault in Q.");
    throw Error();
  }
  if(!response.ok)throw Error(String(response.status));
  return response;
}
const secret=str=>ProtectedValue.fromString(str);
const creds=pass=>new Credentials(secret(pass));
const value=(entry,key)=>{
  const v=entry.fields.get(key);
  return v instanceof ProtectedValue?v.getText():v||'';
};
const attachment=e=>e?.binaries.entries().next().value;
const displayName=e=>value(e,'Title')||'Untitled';
const digest=async buffer=>Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",buffer)),n=>n.toString(16).padStart(2,'0')).join('');

function loginPage(raw){
  try{
    const u=new URL(raw);
    if(u.protocol!=='https:'||u.port||u.username||u.password||u.search||u.hash||
       !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(u.hostname)||u.origin===location.origin||
       !/^\/[a-z0-9_.~/-]*$/i.test(u.pathname))return null;
    return u;
  }catch{return null}
}
const granted=e=>!!e&&!attachment(e)&&value(e,'QAccess')==='automatic';
function grantHint(){
  const host=loginPage($('website').value)?.hostname;
  const toggle=$('autologin');
  if(host!==approvedHost)toggle.checked=false;
  toggle.disabled=!host;
  $('scope').textContent=host||'Enter an exact HTTPS sign-in page to enable access.';
  $('grantHelp').textContent=toggle.checked
    ?'Saving allows repeat sign-ins on this host only. Other actions keep their approval rules.'
    :granted(selected)?'Save to revoke future sign-ins. This won’t log out existing sessions.'
    :'Private. Q can’t use this login for sign-in.';
}
function totpFor(raw){
  const input=raw.trim();
  const t=/^otpauth:\/\//i.test(input)?URI.parse(input):new TOTP({secret:Secret.fromBase32(input.replace(/[\s-]/g,'').toUpperCase())});
  if(!(t instanceof TOTP)||t.period!==30||t.digits!==6||t.algorithm!=='SHA1'||t.secret.bytes.length<16||t.secret.bytes.length>64)throw Error('setup');
  return t;
}
function factorOf(entry){
  const kind=value(entry,'QFactor')||'manual';
  if(kind==='email')return {kind,sender:value(entry,'QSender')};
  if(kind==='totp')return {kind,seed:value(entry,'QSeed')};
  return {kind:'manual'};
}
function renderFactor(){
  clearCode();
  const kind=$('method').value;
  const login=$('kind').value==='login';
  const auto=$('autologin').checked;
  hide('authFields',kind!=='totp');
  hide('mailFields',kind!=='email');
  $('seed').disabled=!login||kind!=='totp';
  $('sender').disabled=!login||kind!=='email';
  $('sender').required=login&&kind==='email';
  hide('factorHint',kind==='manual');
  $('factorHint').textContent=!auto?'Private only. Q cannot use this entry.':
    'Saving authorizes Q to handle this second step on this site for future sign-ins. It never approves other actions.';
}
$('previewCode').onclick=()=>{
  if(!$('code').hidden){clearCode();return}
  try{
    const t=totpFor($('seed').value);
    const stop=Date.now()+30000;
    const tick=()=>{
      if(Date.now()>=stop){clearCode();return}
      $('code').textContent=t.generate()+' · '+Math.ceil(t.remaining()/1000)+'s';
    };
    tick();
    hide('code',false);
    $('previewCode').textContent='Hide code';
    codeTimer=setInterval(tick,500);
  }catch{msg('Enter a valid 6-digit, 30-second SHA-1 setup key, not the current code.')}
};
$('method').onchange=renderFactor;
$('seed').oninput=clearCode;
function setGrant(entry,enabled){
  entry.fields.set('QAccess',enabled?'automatic':'private');
  entry.fields.set('QBinding',enabled?crypto.randomUUID().replaceAll('-',''):'');
}
async function receiveKey(db){
  await sodium.ready;
  const name='Q.Intake.v1';
  let field=db.meta.customData.get(name);
  if(!field){
    const pair=sodium.crypto_box_keypair();
    field={value:JSON.stringify([b64(pair.publicKey),b64(pair.privateKey)])};
    db.meta.customData.set(name,field);
    sodium.memzero(pair.privateKey);
  }
  return JSON.parse(field.value);
}
async function importLogins(db,age){
  const pending=await (await api('inbox')).json();
  if(!pending.length)return 0;
  const [pub,key]=await receiveKey(db);
  const privateBytes=un64(key);
  let count=0;
  try{
    for(const rec of pending){
      const raw=sodium.crypto_box_seal_open(un64(rec.box),un64(pub),privateBytes);
      if(!raw)throw Error();
      let item;
      try{item=JSON.parse(new TextDecoder().decode(raw))}finally{sodium.memzero(raw)}
      const url=loginPage(item.url);
      if(!url||rec.binding!==item.binding||rec.site!==await digest(new TextEncoder().encode(url.origin)))throw Error();
      alive(age);
      const entries=db.getDefaultGroup().entries;
      if(entries.some(e=>value(e,'QRegistration')===rec.binding))continue;
      const existing=entries.some(e=>loginPage(value(e,'URL'))?.origin===url.origin);
      const entry=db.createEntry(db.getDefaultGroup());
      const enabled=!existing&&rec.state==='verified';
      const tag=enabled?'':' · Check registration';
      entry.fields.set('Title',url.hostname+tag);
      entry.fields.set('URL',url.href);
      entry.fields.set('UserName',item.user);
      entry.fields.set('Password',secret(item.password));
      entry.fields.set('QRegistration',rec.binding);
      entry.fields.set('QFactor',item.factor?.kind||'manual');
      if(item.factor?.sender)entry.fields.set('QSender',secret(item.factor.sender));
      entry.fields.set('QAccess',enabled?'automatic':'private');
      entry.fields.set('QBinding',enabled?rec.binding:'');
      entry.fields.set('Notes',secret(enabled?'Registration verified by Q.':'Registration unconfirmed. This is a candidate password, not a verified login. Check the site before using it.'));
      entry.times.update();
      count++;
    }
    return count;
  }finally{sodium.memzero(privateBytes)}
}
async function pack(db,bytes){
  const publicKey=un64(await (await api('key')).text());
  await sodium.ready;
  const records=[],sites=[],consumed=[];
  const [pub]=await receiveKey(db);
  for(const entry of db.getDefaultGroup().entries){
    const known=loginPage(value(entry,'URL'));
    if(known&&!attachment(entry)){
      sites.push(await digest(new TextEncoder().encode(known.origin)));
      if(value(entry,'QRegistration'))consumed.push(value(entry,'QRegistration'));
    }
    if(attachment(entry)||value(entry,'QAccess')!=='automatic')continue;
    const u=loginPage(value(entry,'URL'));
    const user=value(entry,'UserName'),password=value(entry,'Password'),binding=value(entry,'QBinding');
    if(!u||!user||!password||!binding)throw Error("login");
    const site=await digest(new TextEncoder().encode(u.origin));
    if(records.some(x=>x.site===site))throw Error("duplicate");
    const data=new TextEncoder().encode(JSON.stringify({url:u.href,user,password,binding,factor:factorOf(entry)}));
    try {
      records.push({site,binding,sealed:b64(sodium.crypto_box_seal(data,publicKey))});
    } finally {data.fill(0)}
  }
  const grants=new TextEncoder().encode(JSON.stringify({grants:records,pub,sites,consumed}));
  if(grants.length>1024*1024)throw Error('size');
  const buffer=new Uint8Array(4+grants.length+bytes.byteLength);
  new DataView(buffer.buffer).setUint32(0,grants.length);
  buffer.set(grants,4);
  buffer.set(new Uint8Array(bytes),4+grants.length);
  return buffer;
}
async function persist(db,age){
  try{
    await receiveKey(db);
    db.cleanup({binaries:true});
    const bytes=await db.save();
    if(bytes.byteLength>24*MB)throw Error("size");
    const expected='"'+await digest(bytes)+'"';
    // Re-open the actual KDBX before replacing the last known good version.
    await Kdbx.load(bytes.slice(0),db.credentials);
    alive(age);
    const payload=await pack(db,bytes);
    alive(age);
    const res=await api('data','PUT',payload,{'Content-Type':'application/x-q-vault',
      ...(rev?{'If-Match':rev}:{'If-None-Match':'*'})});
    const readback=await api('data');
    if(res.headers.get("ETag")!==expected||readback.headers.get("ETag")!==expected||
       '"'+await digest(await readback.arrayBuffer())+'"'!==expected)throw Error();
    rev=expected;
    alive(age);
    vault=db;
    list();
    msg('Saved and verified.');
  }catch(e){
    if(age===epoch)lock(e.message==='412'?'Another device changed the vault. Unlock again to reload.':
      e.message==='duplicate'?'Choose one automatic login per website. Your previous version is unchanged.':
      e.message==='size'?'Vault exceeds 24 MB. Unlock and choose a smaller file.':
      'Couldn’t verify the save. Reopen Vault to check before retrying.');
  }
}
async function unlock(pass,age){
  if(!rev){
    if(pass.trim().length<14||pass!==$('repeat').value){
      msg('Use at least 14 characters and match both entries.');return;
    }
    const db=Kdbx.create(creds(pass),'Q Vault');
    db.setVersion(4);
    db.setKdf(Consts.KdfId.Argon2id);
    const k=db.header.kdfParameters, types=VarDictionary.ValueType;
    k.set('P',types.UInt32,4);
    k.set('I',types.UInt64,new Int64(3));
    k.set('M',types.UInt64,new Int64(64*MB));
    db.meta.recycleBinEnabled=false;
    await persist(db,age);
  }else{
    $('phrase').value='';
    const r=await api('data');
    let db;
    try{db=await Kdbx.load(await r.arrayBuffer(),creds(pass))}
    catch{if(age===epoch)msg("Couldn’t unlock. Check your passphrase or try a device with more free memory.");return}
    alive(age);
    rev=r.headers.get("ETag");
    vault=db;
    const previous=db.getDefaultGroup().entries.filter(e=>!attachment(e)&&!value(e,'QAccess'));
    const firstPairing=!db.meta.customData.has('Q.Intake.v1');
    const imported=await importLogins(db,age);
    alive(age);
    if(previous.length||firstPairing||imported){
      for(const e of previous)setGrant(e,false);
      await persist(db,age);
      if(vault)msg(imported?'Imported '+imported+' registration record(s). Review any marked for checking.':
        'Vault ready. Q can securely save approved registrations.');
    }else list();
  }
}
function list(){
  clearForm();
  show('shelf');
  cvStatus(epoch).catch(()=>{if(vault)msg('Couldn’t check CV access. Reopen Vault to check.')});
  bioButtons();
  render();
}
function render(){
  const root=$('items');
  root.replaceChildren();
  for(const el of document.querySelectorAll('[data-type]'))el.setAttribute('aria-pressed',String(el.dataset.type===tab));
  const query=$('search').value.toLowerCase().trim();
  hide('settings',!!query);
  const entries=vault.getDefaultGroup().entries.slice().sort((a,b)=>displayName(a).localeCompare(displayName(b)));
  $('accessCount').textContent=entries.filter(granted).length;
  hide('accessInfo',tab!=='access');
  for(const e of entries){
    const file=attachment(e),auto=granted(e);
    if(tab==='access'&&!auto)continue;
    if(tab==='file'&&!file||tab==='login'&&file)continue;
    const desc=file?file[0]:value(e,'URL')||'Login';
    if(![displayName(e),desc].join(' ').toLowerCase().includes(query))continue;
    const button=document.createElement('button');
    button.className='item';
    const badge=document.createElement('span'),body=document.createElement('span');
    const title=document.createElement('strong'),sub=document.createElement('small');
    badge.className='symbol';
    if(auto)button.classList.add('enabled');
    badge.setAttribute('aria-hidden','true');
    const ns='http://www.w3.org/2000/svg';
    const glyph=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');
    glyph.setAttribute('viewBox','0 0 24 24');
    path.setAttribute('d',file?'M5 3h9l5 5v13H5zM14 3v6h5M9 13h6M9 17h4':'M14 13a5 5 0 1 0-3-3l-8 8v3h4v-3h3v-3h2zM17 7h.01');
    glyph.append(path);badge.append(glyph);
    title.textContent=displayName(e);
    sub.textContent=file?('File · '+desc):((auto?'Q sign-in':'Private')+(desc==='Login'?'':' · '+(loginPage(desc)?.hostname||desc)));
    body.append(title,sub);
    button.append(badge,body);
    button.onclick=()=>editor(e);
    root.append(button);
  }
  if(!root.children.length){
    const empty=document.createElement('div');
    empty.className='empty';
    empty.textContent=query?'No results':tab==='access'?'No logins enabled for Q':tab==='file'?'No files':tab==='login'?'No logins':'No items yet';
    if(!query&&tab!=='access'){
      const add=document.createElement('button');
      add.textContent=tab==='file'?'Add file':tab==='login'?'Add login':'Add your first item';
      add.onclick=()=>editor(null);
      empty.append(add);
    }
    root.append(empty);
  }
}
function fields(){
  const file=$('kind').value==='file';
  hide('loginFields',file);
  hide('fileFields',!file);
  for(const id of ['user','website','secret'])$(id).disabled=file;
  $('secret').required=!file;
  renderFactor();
  $('upload').required=file&&!selected;
}
function editor(e){
  clearForm();
  selected=e;
  const file=attachment(e);
  $('editing').textContent=e?'Edit item':'New item';
  $('kind').value=file||(!e&&tab==='file')?'file':'login';
  $('kind').disabled=!!e;
  $('autologin').checked=granted(e);
  approvedHost=granted(e)?loginPage(value(e,'URL'))?.hostname:'';
  hide('remove',!e);
  hide('download',!file);
  hide('jobCV',!file||!file[0].toLowerCase().endsWith('.pdf'));
  $('cvFile').textContent=file?file[0]:'';
  if(e){
    $('label').value=displayName(e);
    $('notes').value=value(e,'Notes');
    if(file)$('download').textContent='Save '+file[0];
    else{
      $('user').value=value(e,'UserName');
      $('secret').value=value(e,'Password');
      $('website').value=value(e,'URL');
      const factor=factorOf(e);
      $('method').value=factor.kind;
      $('seed').value=factor.seed||'';
      $('sender').value=factor.sender||'';
    }
  }
  grantHint();
  fields();
  show('editor');
}
const submit=(id,fn)=>{$(id).onsubmit=event=>{event.preventDefault();action(fn)}};
submit('entry',async age=>{
  const upload=$('upload').files[0],file=$('kind').value==='file';
  if(!$('label').value.trim()){msg('Enter a title.');return}
  if(file&&upload&&upload.size>8*MB){msg('Choose a file smaller than 8 MB.');return}
  const db=vault;
  const url=loginPage($('website').value);
  const auto=!file && $('autologin').checked;
  if(auto&&url?.hostname!==approvedHost){msg('Turn on Use for sign-in for this host first.');return}
  if(auto&&(!url||!$('user').value.trim())){msg('Enter the exact HTTPS login page and username, or turn off Use for sign-in.');return}
  if(auto&&db.getDefaultGroup().entries.some(e=>e!==selected&&value(e,'QAccess')==='automatic'&&loginPage(value(e,'URL'))?.origin===url.origin)){
    msg('This site already has an automatic login. Turn off access on the other account first.');return;
  }
  let factor={kind:'manual'};
  if(!file && $('method').value==='totp'){
    try{factor={kind:'totp',seed:totpFor($('seed').value).secret.base32}}
    catch{msg('Enter a 6-digit, 30-second SHA-1 authenticator setup key.');return}
  }
  if(!file && $('method').value==='email'){
    const sender=$('sender').value.trim().toLowerCase();
    const domain=sender.split('@')[1];
    if(!url||!domain||domain==='gmail.com'||!domain.includes('.')||!($('user').value.trim().toLowerCase().endsWith('@gmail.com'))||
       !(url.hostname===domain||url.hostname.endsWith('.'+domain)||domain.endsWith('.'+url.hostname))){
      msg('Use your connected Gmail login and a sender on the website’s domain. Unrelated domains require manual verification.');return;
    }
    factor={kind:'email',sender};
  }
  if(!file && auto && factor.kind!=='manual' && !url){msg('Add the exact sign-in URL first.');return}
  let binary;
  if(file&&upload)binary=await db.createBinary(ProtectedValue.fromBinary(await upload.arrayBuffer()));
  alive(age);
  const entry=selected||db.createEntry(db.getDefaultGroup());
  entry.fields.set('Title',$('label').value.trim());
  entry.fields.set('Notes',secret($('notes').value));
  if(binary){
    entry.binaries.clear();
    entry.binaries.set(upload.name,binary);
  }else if(!file){
    if(!selected||JSON.stringify(factorOf(entry))!==JSON.stringify(factor)||auto!==(value(entry,'QAccess')==='automatic')||['UserName','URL','Password'].some((k,i)=>value(entry,k)!==$(['user','website','secret'][i]).value)){
      setGrant(entry,auto);
    }
    entry.fields.set('QFactor',factor.kind);
    for(const name of ['QSeed','QSender'])entry.fields.delete(name);
    if(factor.seed)entry.fields.set('QSeed',secret(factor.seed));
    if(factor.sender)entry.fields.set('QSender',secret(factor.sender));
    entry.fields.set('UserName',$('user').value);
    entry.fields.set('Password',secret($('secret').value));
    entry.fields.set('URL',$('website').value);
  }
  entry.times.update();
  if(tab!=='access'||!selected)tab='all';
  await persist(db,age);
});
$('upload').onchange=()=>{if(!$('label').value)$('label').value=$('upload').files[0]?.name||''};
$('kind').onchange=fields;
$('website').oninput=()=>{grantHint();renderFactor()};
$('autologin').onchange=()=>{
  approvedHost=$('autologin').checked?loginPage($('website').value)?.hostname:'';
  grantHint();
  renderFactor();
};
$('lock').onclick=()=>lock();
$('add').onclick=()=>editor(null);
$('cancel').onclick=$('back').onclick=list;
$('remove').onclick=()=>hide('confirm',false);
$('no').onclick=()=>hide('confirm');
$('yes').onclick=()=>action(async age=>{
  const db=vault;
  db.move(selected,undefined);
  await persist(db,age);
});
$('search').oninput=render;
for(const b of document.querySelectorAll('[data-type]'))b.onclick=()=>{tab=b.dataset.type;render()};
$('generate').onclick=()=>{
  const alphabet='ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789-_!$%&*+';
  $('secret').value=Array.from(crypto.getRandomValues(new Uint8Array(24)),n=>alphabet[n%alphabet.length]).join('');
  msg('Generated. Save to keep it.');
};
$('copy').onclick=()=>action(async()=>{
  await navigator.clipboard.writeText($('secret').value);
  msg('Copied to the device clipboard. Clear it after use.');
});
$('reveal').onclick=()=>{
  const hidden=$('secret').type==='password';
  $('secret').type=hidden?'text':'password';
  $('reveal').textContent=hidden?'Hide':'Show';
};
async function saveFile(bytes,name){
  const f=new File([bytes],name,{type:'application/octet-stream'});
  if(/iPhone|iPad|Android/i.test(navigator.userAgent)&&navigator.canShare?.({files:[f]})){
    try{await navigator.share({files:[f]});return}
    catch(error){if(error.name==='AbortError')throw error}
  }
  const link=document.createElement('a');
  link.href=URL.createObjectURL(f);
  link.download=name;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}
async function cvStatus(age){
  const r=await api('cv');
  const {expires}=await r.json();
  alive(age);
  hide('cvActive',!expires);
  $('cvStatus').textContent=expires?'Q can use one application CV until '+new Date(expires).toLocaleString()+'.':'';
}
$('stopCV').onclick=()=>action(async age=>{
  await api('cv','DELETE',null,{'If-Match':rev});
  alive(age);
  await cvStatus(age);
  msg('CV access stopped.');
});
$('shareCV').onclick=()=>action(async age=>{
  if(!vault||!selected||!rev)return;
  if($('upload').files.length){msg('Save the replacement first, then open it again.');return}
  const [name,blob]=attachment(selected);
  if(!/^[A-Za-z0-9_ ().+-]{1,180}\.pdf$/i.test(name)){msg('Choose a PDF with a simple filename.');return}
  await sodium.ready;
  const pub=un64(await (await api('key')).text());
  alive(age);
  const bin=blob.value??blob;
  const bytes=bin instanceof ProtectedValue?bin.getBinary():new Uint8Array(bin.slice(0));
  let plain;
  try{
    if(bytes.length<40||bytes.length>5000000||new TextDecoder().decode(bytes.slice(0,5))!=='%PDF-'){
      msg('Choose a PDF no larger than 5 MB.');return;
    }
    const header=new TextEncoder().encode(JSON.stringify({kind:'job_cv_v1',name,rev:rev.slice(1,-1),issued:Date.now()})+'\n');
    plain=new Uint8Array(header.length+bytes.length);
    plain.set(header);plain.set(bytes,header.length);
    const box=sodium.crypto_box_seal(plain,pub);
    alive(age);
    await api('cv','PUT',box,{'If-Match':rev,'Content-Type':'application/octet-stream'});
    alive(age);
    list();
    msg('Q can use this PDF for job applications. Nothing was submitted.');
  }finally{bytes.fill(0);plain?.fill(0)}
});
$('download').onclick=()=>action(async()=>{
  const [name,blob]=attachment(selected);
  const bin=blob.value??blob;
  const bytes=bin instanceof ProtectedValue?bin.getBinary():new Uint8Array(bin.slice(0));
  try{await saveFile(bytes,name);msg('File export requested. The exported copy is unencrypted.')}
  finally{bytes.fill(0)}
});
$('backup').onclick=()=>action(async age=>{
  const res=await api('data');
  const bytes=await res.arrayBuffer();
  alive(age);
  await saveFile(bytes,'Q-Vault.kdbx');
  msg('Encrypted backup requested. Keep your passphrase separately.');
});
$('change').onclick=()=>show('rotate');
submit('rotation',async age=>{
  const fresh=$('next').value;
  if(fresh.trim().length<14||fresh!==$('match').value){msg('Choose a matching passphrase with at least 14 characters.');return}
  const r=await api('data');
  if(r.headers.get('ETag')!==rev){lock('Vault changed. Unlock again.');return}
  let db;
  try{db=await Kdbx.load(await r.arrayBuffer(),creds($('old').value))}
  catch{msg('Check your current passphrase.');return}
  alive(age);
  db.credentials=creds(fresh);
  clearWrap();
  await persist(db,age);
});

// Biometric unlock is opt-in and local to this Telegram client. Only a random wrapping key
// enters native biometric storage. The encrypted envelope stays in this webview.
function hasWrap(){try{return !!localStorage.getItem(wrapKey)}catch{return false}}
function clearWrap(){try{localStorage.removeItem(wrapKey)}catch{}}
function bioButtons(){
  const ok=bio?.isInited&&bio.isBiometricAvailable&&rev;
  hide('bioOpen',!(ok&&hasWrap()&&bio.isBiometricTokenSaved));
  hide('bioToggle',!ok);
  $('bioLabel').textContent=hasWrap()?'Remove biometric unlock':'Enable biometric unlock';
}
const b64=b=>btoa(String.fromCharCode(...new Uint8Array(b)));
const un64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const aes=bytes=>crypto.subtle.importKey('raw',bytes,'AES-GCM',false,['decrypt','encrypt']);
$('bioOpen').onclick=()=>action(async age=>{
  const key=await new Promise(resolve=>bio.authenticate({reason:'Unlock Q Vault'},(ok,s)=>resolve(ok&&s)));
  alive(age);
  if(!key){msg('Use your passphrase instead.');return}
  const {nonce,cipher}=JSON.parse(localStorage.getItem(wrapKey));
  const pass=await crypto.subtle.decrypt({name:'AES-GCM',iv:un64(nonce)},await aes(un64(key)),un64(cipher));
  try{await unlock(new TextDecoder().decode(pass),age)}finally{new Uint8Array(pass).fill(0)}
});
$('bioToggle').onclick=()=>{
  if(hasWrap()){
    clearWrap();bioButtons();
    if(bio.isAccessGranted)bio.updateBiometricToken('',()=>{});
    msg('Biometric unlock removed on this device.');return;
  }
  show('gate');
  hide('lock',false);
  hide('unlock',false); hide('again');
  $('welcome').textContent='Enable biometric unlock';
  $('info').textContent='Confirm your passphrase for this device. Keep it for recovery and other devices.';
  $('enter').textContent='Confirm';
  $('phrase').value='';
  $('unlock').onsubmit=event=>{
    event.preventDefault();
    action(async age=>{
      const pass=$('phrase').value;
      $('phrase').value='';
      const allowed=bio.isAccessGranted||await new Promise(resolve=>bio.requestAccess({reason:'Unlock your vault on this device'},resolve));
      if(!allowed){lock('Biometric access declined.');return}
      const r=await api('data');
      await Kdbx.load(await r.arrayBuffer(),creds(pass));
      alive(age);
      const key=crypto.getRandomValues(new Uint8Array(32)),nonce=crypto.getRandomValues(new Uint8Array(12));
      const cipher=await crypto.subtle.encrypt({name:'AES-GCM',iv:nonce},await aes(key),new TextEncoder().encode(pass));
      const saved=await new Promise(resolve=>bio.updateBiometricToken(b64(key),resolve));
      key.fill(0);
      alive(age);
      if(saved)localStorage.setItem(wrapKey,JSON.stringify({nonce:b64(nonce),cipher:b64(cipher)}));
      lock(saved?'Biometric unlock enabled.':'Use your passphrase instead.');
    });
  };
};
for(const type of ['input','pointerdown','keydown'])document.addEventListener(type,resetClock,{passive:true});
function hideSecrets(){if(token)lock('Locked.')}
document.addEventListener('visibilitychange',()=>{if(document.hidden)hideSecrets()});
window.addEventListener('pagehide',hideSecrets);
tg.onEvent('deactivated',hideSecrets);
async function start(){
  const init=tg.initData;
  history.replaceState(null,'',location.pathname);
  try{sessionStorage.removeItem('__telegram__initParams')}catch{}
  tg.ready();tg.expand();
  if(!init)throw Error();
  token=await (await api('session','POST',init)).text();
  const res=await api('data');
  rev=res.headers.get('ETag');
  lock();
  if(tg.isVersionAtLeast('7.2')&&bio)bio.init(bioButtons);
  setTimeout(()=>{token=null;lock('Session ended. Close and reopen Vault in Q.');},15*60*1000);
}
start().catch(()=>{
  token=null;
  hide('unlock');
  $('welcome').textContent='Open from Q';
  $('info').textContent='Reopen Spaces in Telegram and tap Vault.';
}).finally(()=>{
  document.body.removeAttribute('aria-busy');
  $('q-wait').hidden=true;
});

document.addEventListener('keydown',event=>{
  if(busy||event.defaultPrevented||!vault)return;
  if((event.metaKey||event.ctrlKey)&&event.key.toLowerCase()==='f'&&!$('shelf').hidden){
    event.preventDefault();$('search').focus();$('search').select();
  }
  if(event.key==='Escape'&&!$('confirm').hidden&&!$('editor').hidden){
    event.preventDefault();$('no').click();$('remove').focus();
  }
});
