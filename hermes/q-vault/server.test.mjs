import test from 'node:test';
import assert from 'node:assert/strict';
import {launch,create} from './fixture.mjs';

test('Telegram launch, replay, owner isolation, concurrent updates and logout',async t=>{
 const s=create();
 await new Promise(resolve=>s.listen(0,'127.0.0.1',resolve));
 t.after(()=>s.close());
 const request=(path,method,data,headers={})=>fetch('http://127.0.0.1:'+s.address().port+'/q-vault/'+path,
 {method,body:data,headers:{'x-q-vault':'1',...headers}});
 const fresh=launch();
 for(const data of [launch({id:8}),launch({bot:42}),launch({when:Date.now()-400000}),fresh+'&auth_date=1',fresh.replace('query_id=','query_id=00')]){
   assert.equal((await request('session','POST',data)).status,403)
 }
 assert.equal((await request('data','GET')).status,401);
 assert.equal((await request('session','POST',fresh,{origin:'https://example.org'})).status,403);
 const r=await request('session','POST',fresh);
 assert.equal(r.status,200);
 assert.equal((await request('session','POST',fresh)).status,403);
 const headers={authorization:'Bearer '+await r.text(),'Content-Type':'application/octet-stream'};
 assert.equal((await request('data','GET',null,headers)).status,204);
 assert.equal((await request('data','PUT',Buffer.from('not a vault'),headers)).status,422);
 const payload=Buffer.alloc(512);
 Buffer.from('03d9a29a67fb4bb500000400','hex').copy(payload);
 const write=(params)=>request('data','PUT',payload,{...headers,...params});
 const saved=await write({'if-none-match':'*'});
 assert.equal(saved.status,204);
 assert.equal((await write({'if-none-match':'*'})).status,412);
 assert.equal((await write({'if-match':'"stale"'})).status,412);
 const stored=await request('data','GET',null,headers);
 assert.deepEqual(Buffer.from(await stored.arrayBuffer()),payload);
 assert.equal((await write({'if-match':stored.headers.get("ETag")})).status,204);
 assert.equal((await request('session','DELETE',null,headers)).status,204);
 assert.equal((await request('data','GET',null,headers)).status,401);
});

test('CV sharing requires the owner, current Vault revision and an explicit encrypted upload',async t=>{
 const s=create('http://localhost',{browserKey:Buffer.alloc(32,1).toString('base64')});
 await new Promise(resolve=>s.listen(0,'127.0.0.1',resolve));
 t.after(()=>s.close());
 const request=(path,method,data,headers={})=>fetch('http://127.0.0.1:'+s.address().port+'/q-vault/'+path,
 {method,body:data,headers:{'x-q-vault':'1',...headers}});
 const auth={authorization:'Bearer '+await (await request('session','POST',launch())).text()};
 const envelope=Buffer.from(JSON.stringify({grants:[],pub:Buffer.alloc(32,2).toString('base64'),sites:[],consumed:[]}));
 const data=Buffer.concat([Buffer.alloc(4),envelope,Buffer.from('03d9a29a67fb4bb500000400','hex'),Buffer.alloc(512)]);
 data.writeUInt32BE(envelope.length);
 const save=(headers)=>request('data','PUT',data,{...auth,'content-type':'application/x-q-vault',...headers});
 const rev=(await save({'if-none-match':'*'})).headers.get('etag');
 assert.ok(rev);
 const sealed=Buffer.alloc(256,4);
 const headers={...auth,'if-match':rev,'content-type':'application/octet-stream'};
 assert.equal((await request('cv','GET')).status,401);
 assert.equal((await request('cv','PUT',sealed,auth)).status,412);
 assert.equal((await request('cv','PUT',Buffer.alloc(10),headers)).status,422);
 assert.equal((await request('cv','PUT',sealed,headers)).status,204);
 const detail=await (await request('cv','GET',null,auth)).json();
 assert.deepEqual(Object.keys(detail),['expires']);
 assert.ok(detail.expires>Date.now() && detail.expires<=Date.now()+86400000);
 assert.equal((await request('cv','DELETE',null,headers)).status,204);
 assert.deepEqual(await (await request('cv','GET',null,auth)).json(),{});
 assert.equal((await request('cv','PUT',sealed,headers)).status,204);
 data[data.length-1]=1;
 assert.equal((await save({'if-match':rev})).status,204);
 assert.deepEqual(await (await request('cv','GET',null,auth)).json(),{});
 assert.equal((await request('cv','PUT',sealed,headers)).status,412);
});
