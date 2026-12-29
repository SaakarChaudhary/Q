"""Interactive owner-only browser. No draft values leave the local helper."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit
from cryptography.fernet import Fernet

ROOT=Path(__file__).resolve().parent/'drafts'
DENY=re.compile(r'pass(word|code|key)?|credential|secret|token|pin\b|otp|one.time|verification|security|card|cc-|cvv|bank|routing|payment|account|passport|birth|national|ssn|aadhaar|tax|medical|health|signature|consent|agree|authorize|code\b',re.I)
META="""els=>els.map((e,i)=>({i,name:e.name||'',id:e.id||'',type:e.type,ac:e.autocomplete||'',
 label:[...(e.labels||[])].map(l=>l.innerText).join(' ')||e.getAttribute('aria-label')||e.placeholder||e.name||'',
 action:e.form?.action||location.href,method:e.form?.method||'',required:e.required,
 visible:!!e.getClientRects().length&&getComputedStyle(e).visibility==='visible'&&!e.disabled&&!e.readOnly,
 options:e.type==='select-one'?[...e.options].map(o=>o.value):[]}))"""
SELECTOR='input,textarea,select'


def require(ok):
    if not ok:raise ValueError('Page, account, or saved fields changed. Review in the browser.')


def inventory(page,url):
    require(page.url==url and not page.is_closed())
    fields=page.locator(SELECTOR).evaluate_all(META)
    eligible={}
    for f in fields:
        if not f['visible'] or f['type'] not in ('text','email','tel','url','textarea','select-one'):continue
        if not (f['name'] or f['id']) or not f['label'] or DENY.search(' '.join(f[k] for k in ('name','id','ac','label'))):continue
        if urlsplit(f['action']).netloc!=urlsplit(url).netloc or not f['action'].startswith('https://'):continue
        key=hashlib.sha256(json.dumps(f,sort_keys=True).encode()).hexdigest()
        eligible[f['i']]=(key,f)
    return eligible


def location(url,account):
    require(0<len(account.strip())<=128)
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(not ROOT.is_symlink() and not ROOT.stat().st_mode&0o077)
    key=ROOT/'.key'
    if not key.exists():
        with os.fdopen(os.open(key,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600),'wb') as f:f.write(Fernet.generate_key())
    require(not key.is_symlink() and not key.stat().st_mode&0o077)
    name=hashlib.sha256((url+'\0'+account.strip()).encode()).hexdigest()
    file=ROOT/(name+'.draft')
    require(not file.is_symlink())
    return file,Fernet(key.read_bytes())


def save(page,url,account,chosen,expected):
    fields=inventory(page,url)
    require(fields==expected and chosen and len(chosen)<=40 and len(set(chosen))==len(chosen))
    entries=[]
    for i in chosen:
        require(i in fields)
        value=page.locator(SELECTOR).nth(i).input_value(timeout=1500)
        require(value.strip() and len(value)<=4000 and not re.fullmatch(r'[\d -]{4,20}',value)
                and not re.search(r'(?i)bearer |password[:=]|private key|^sk-|^ghp_',value))
        entries.append([i,fields[i][0],value])
    require(inventory(page,url)==fields)
    file,cipher=location(url,account)
    raw=json.dumps([file.stem,entries]).encode()
    require(len(raw)<65536)
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False) as f:f.write(cipher.encrypt(raw))
    os.replace(f.name,file)
    return len(entries)


def restore(page,url,account):
    file,cipher=location(url,account)
    name,entries=json.loads(cipher.decrypt(file.read_bytes(),ttl=7*86400))
    require(name==file.stem)
    fields=inventory(page,url)
    def control(i,fingerprint):
        require(i in fields and fields[i][0]==fingerprint)
        return page.locator(SELECTOR).nth(i)
    for i,fingerprint,value in entries:
        require(control(i,fingerprint).input_value(timeout=1500) in ('',value))
    for i,fingerprint,value in entries:
        require(inventory(page,url)==fields)
        item=control(i,fingerprint)
        if item.input_value(timeout=1500)==value:continue
        require(item.input_value(timeout=1500)=='')
        if fields[i][1]['type']=='select-one':item.select_option(value=value,timeout=1500)
        else:item.fill(value,timeout=1500)
    require(inventory(page,url)==fields)
    require(all(control(i,k).input_value(timeout=1500)==v for i,k,v in entries))
    return len(entries)


def owner_form(url):
    from playwright.sync_api import sync_playwright
    cache=Path.home()/'Library/Caches/ms-playwright'
    choices=sorted(cache.glob('chromium-*/chrome-mac-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(choices[-1]),headless=False)
        ctx=browser.new_context(accept_downloads=False)
        page=ctx.new_page()
        page.goto(url,wait_until='domcontentloaded')
        print('Sign in yourself if needed. Return to the original form. No login is shared with Q.')
        print('Select only ordinary fields. Skip secrets, identifiers, financial or health details. Sites may autosave as fields change.')
        while not page.is_closed():
            choice=input('SAVE selected fields, RESTORE a draft, DELETE a draft or EXIT: ').strip().upper()
            if choice=='EXIT':break
            if choice not in ('SAVE','RESTORE','DELETE'):continue
            try:
                account=input('Verify the account on the page. Enter your local account label (never a password): ').strip()
                if choice=='DELETE':
                    if input('Delete this draft? Type DELETE: ')=='DELETE':
                        location(url,account)[0].unlink(missing_ok=True)
                    continue
                if choice=='SAVE':
                    fields=inventory(page,url)
                    for i,(_,f) in fields.items():print(i+1,ascii(f['label'][:70]))
                    indexes=[int(v)-1 for v in input('Field numbers to save locally, separated by spaces: ').split()]
                    count=save(page,url,account,indexes,fields)
                    print(count,'fields saved locally for up to seven days.')
                elif input('Confirm the destination account and type RESTORE to fill blank fields: ')=='RESTORE':
                    print(restore(page,url,account),'fields verified. Review before submitting.')
            except Exception:print('Could not verify the draft. Check the page before proceeding. No submit was requested.')
        browser.close()


if __name__=='__main__':
    import sys
    os.umask(0o077)
    for item in ROOT.glob('*.draft'):
        if not item.is_symlink() and item.stat().st_mtime<time.time()-7*86400:item.unlink()
    owner_form(sys.argv[1])
