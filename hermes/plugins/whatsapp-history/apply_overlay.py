#!/usr/bin/env python3
"""Create an upgrade-safe custom Hermes Baileys bridge with local history capture."""
import os, shutil, sys
from pathlib import Path

src=Path(sys.argv[1]).resolve(); dest=Path(sys.argv[2]).resolve()
text=src.read_text()
anchor="} from './bridge_helpers.js';"
if anchor not in text: raise SystemExit('Bridge import anchor changed; preserving prior installed overlay.')
if "whatsapp-history-overlay" in text: raise SystemExit('Refusing to patch an already-patched source file.')
text=text.replace(anchor, anchor+"\nimport { saveHistorySet as saveWhatsAppHistorySet, saveLiveBatch as saveWhatsAppLiveBatch, historyStatus as whatsAppHistoryStatus } from './history_store.mjs';",1)
text=text.replace("syncFullHistory: false,","syncFullHistory: true,",1)
if "syncFullHistory: true," not in text:
    raise SystemExit('Socket configuration anchors changed; preserving prior installed overlay.')
needle="  sock.ev.on('messages.upsert', async ({ messages, type }) => {\n"
replacement="""  sock.ev.on('messaging-history.set', (payload) => {
    try { saveWhatsAppHistorySet(payload); console.log('[history] backfill batch stored'); }
    catch (err) { console.error('[history] failed storing backfill batch:', err?.message || String(err)); }
  });
  sock.ev.on('contacts.upsert', (contacts) => {
    try { saveWhatsAppHistorySet({ contacts }); } catch (err) { console.error('[history] contact metadata write failed:', err?.message || String(err)); }
  });
  sock.ev.on('contacts.update', (contacts) => {
    try { saveWhatsAppHistorySet({ contacts }); } catch (err) { console.error('[history] contact metadata write failed:', err?.message || String(err)); }
  });
  sock.ev.on('chats.upsert', (chats) => {
    try { saveWhatsAppHistorySet({ chats }); } catch (err) { console.error('[history] chat metadata write failed:', err?.message || String(err)); }
  });
  sock.ev.on('chats.update', (chats) => {
    try { saveWhatsAppHistorySet({ chats }); } catch (err) { console.error('[history] chat metadata write failed:', err?.message || String(err)); }
  });

  sock.ev.on('messages.upsert', async ({ messages, type }) => {
    try { saveWhatsAppLiveBatch(messages); }
    catch (err) { console.error('[history] live message write failed:', err?.message || String(err)); }
"""
if needle not in text: raise SystemExit('messages.upsert anchor changed; preserving prior installed overlay.')
text=text.replace(needle,replacement,1)
text=text.replace("capabilities: { outboundMentions: true },","capabilities: { outboundMentions: true, historyStore: true, historySync: true },\n    history: whatsAppHistoryStatus(),",1)
dest.mkdir(parents=True,exist_ok=True,mode=0o700)
for p in src.parent.iterdir():
    if p.is_file() and p.suffix in {'.js','.json'} and p.name not in {'bridge.js'}:
        target=dest/p.name
        if target.exists() or target.is_symlink(): target.unlink()
        target.symlink_to(p)
nm=dest/'node_modules'
if nm.exists() or nm.is_symlink():
    if nm.is_dir() and not nm.is_symlink(): shutil.rmtree(nm)
    else: nm.unlink()
nm.symlink_to(src.parent/'node_modules')
dest.joinpath('history_store.mjs').write_text(Path(__file__).with_name('history_store.mjs').read_text())
dest.joinpath('bridge.js').write_text(text)
os.chmod(dest,0o700)
for f in dest.iterdir():
    if f.is_file() and not f.is_symlink(): os.chmod(f,0o600)
print('WhatsApp history overlay refreshed')
