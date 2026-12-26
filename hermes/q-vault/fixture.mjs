// Isolated, disposable test service. No live credentials or production keys.
import {generateKeyPairSync,sign,randomBytes} from 'node:crypto';
import {vaultServer} from './server.mjs';
const {publicKey,privateKey}=generateKeyPairSync('ed25519');
export function launch({id=7,when=Date.now(),bot=99}={}){
  const fields={auth_date:Math.floor(when/1000),query_id:randomBytes(10).toString('hex'),user:JSON.stringify({id})};
  const signed=bot+':WebAppData\n'+Object.keys(fields).sort().map(k=>k+'='+fields[k]).join('\n');
  return new URLSearchParams({...fields,signature:sign(null,Buffer.from(signed),privateKey).toString('base64url')}).toString();
}
export function create(origin='http://localhost',options={}){return vaultServer({...options,owner:'7',bot:'99',origin,dbPath:':memory:',key:publicKey})}
if(process.argv.includes('--ui')){
  const port=Number(process.argv[3]);
  const tmp=generateKeyPairSync("x25519").publicKey.export({format:"der",type:"spki"}).subarray(-32);
  const server=create('http://127.0.0.1:'+port,{browserKey:process.env.TEST_VAULT_PUB||tmp.toString('base64'),grantSocket:process.env.TEST_SOCKET});
  server.listen(port,'127.0.0.1',()=>{
    const port=server.address().port;
    console.log(JSON.stringify(Array.from({length:5},()=> 'http://127.0.0.1:'+port+'/q-vault/#'+
       new URLSearchParams({tgWebAppData:launch(),tgWebAppPlatform:'ios',tgWebAppVersion:'7.1'}))));
  });
}
