import {build} from 'esbuild';
import {createHash} from "node:crypto";
import {execFileSync} from "node:child_process";
import {mkdir,copyFile,readFile} from 'node:fs/promises';
const file = process.env.Q_TELEGRAM_SDK || 'telegram-web-app.js';
let sdk;
try {
  sdk = await readFile(file);
} catch (error) {
  if (error.code !== 'ENOENT' || process.env.Q_TELEGRAM_SDK) throw error;
  sdk = execFileSync('curl', ['-q','--proto','=https','--fail','--silent','--show-error',
    '--max-time','30','https://telegram.org/js/telegram-web-app.js']);
}
if (createHash('sha256').update(sdk).digest('hex') !== 'baa788a6f686f4238db1b82ce8e76470930af7411b18b521ebb95a2c1480a267')
  throw Error('Telegram SDK checksum mismatch. Supply the reviewed version with Q_TELEGRAM_SDK.');
await copyFile('../plugins/jarvis-work/google_super.py','google_super.py');
await mkdir('public',{recursive:true});
const common={minify:true,drop:['console','debugger'],target:'es2020',legalComments:'eof'};
await build({...common,stdin:{contents:sdk,sourcefile:'telegram-web-app.js'},outfile:'public/telegram.js'});
await build({...common,bundle:true,entryPoints:['vault.js'],outfile:'public/vault.js',
  define:{global:'globalThis'},plugins:[{name:'browser-only',setup(b){
    b.onResolve({filter:/^(crypto|node:fs|node:crypto|node:path|@xmldom\/xmldom)$/},()=>({path:'browser',namespace:'skip'}));
    b.onLoad({filter:/.*/,namespace:'skip'},()=>({contents:'module.exports={}',loader:'js'}));
  }}]});
for(const name of ['index.html','vault.css'])await copyFile(name,'public/'+name);
