import {build} from 'esbuild';
import {mkdir,copyFile} from 'node:fs/promises';
await mkdir('public',{recursive:true});
const common={minify:true,drop:['console','debugger'],target:'es2020',legalComments:'eof'};
await build({...common,entryPoints:['telegram-web-app.js'],outfile:'public/telegram.js'});
await build({...common,bundle:true,entryPoints:['vault.js'],outfile:'public/vault.js',
  define:{global:'globalThis'},plugins:[{name:'browser-only',setup(b){
    b.onResolve({filter:/^(crypto|node:fs|node:crypto|node:path|@xmldom\/xmldom)$/},()=>({path:'browser',namespace:'skip'}));
    b.onLoad({filter:/.*/,namespace:'skip'},()=>({contents:'module.exports={}',loader:'js'}));
  }}]});
for(const name of ['index.html','vault.css'])await copyFile(name,'public/'+name);
