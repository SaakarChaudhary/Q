import {mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import assert from 'node:assert/strict';

export async function compare(page, id, directory, update) {
  const png = await page.screenshot({animations:'disabled',fullPage:true});
  const file = join(directory,id+'.png');
  if (update) {
    mkdirSync(directory,{recursive:true});
    writeFileSync(file,png);
  } else {
    assert(png.equals(readFileSync(file)), 'Rendered Space changed: '+id);
  }
}
