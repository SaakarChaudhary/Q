"""Offline Mac companion test. All navigation intercepted locally."""
import sys,tempfile,time,importlib.util
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import sync_playwright


def module(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).resolve().parents[1]/'deploy'/(name+'.py'))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


m=module('private_window')
helper=module('connect_mac')
host='portal.example.org'
data=dict(host=host,path='/resume',expires=int(time.time())+500,mode='form')
assert helper.destination(data,time.time())==host
for extra in (dict(path='//other'),dict(path='/logout'),dict(path='/../x'),dict(path='/a?token=0'),dict(expires=0),dict(host='accounts.google.com')):
    assert helper.destination(dict(data,**extra),time.time()) is None
url='https://'+host+'/resume'
html="""<form action="/save"><label>City<input name=city></label><label>Role<textarea name=role></textarea></label>
<input type=password name=password><input name=otp><input name=card><input name=secret type=hidden><button>Submit</button></form>"""
with tempfile.TemporaryDirectory() as tmp,sync_playwright() as pw:
    m.ROOT=Path(tmp)
    binary=next((Path.home()/'Library/Caches/ms-playwright').glob('chromium-*/chrome-mac-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'))
    browser=pw.chromium.launch(executable_path=str(binary),headless=True,args=['--disable-background-networking'])
    ctx=browser.new_context(service_workers='block')
    calls=[]
    def route(r):
        calls.append(r.request.method)
        r.fulfill(status=200,content_type='text/html',body=html)
    ctx.route('**/*',route)
    p=ctx.new_page()
    p.goto(url)
    p.fill('[name=city]','Northfield')
    p.fill('[name=role]','Technical writer')
    fields=m.inventory(p,url)
    assert list(fields)==[0,1]
    assert m.save(p,url,'one',[0,1],fields)==2
    assert b'Northfield' not in m.location(url,'one')[0].read_bytes()
    p.close()
    p=ctx.new_page()
    p.goto(url)
    def held(account):
        try:m.restore(p,url,account)
        except (ValueError,FileNotFoundError):return
        raise AssertionError('unsafe restoration')
    held('two')
    p.fill('[name=role]','Updated')
    held('one')
    assert not p.input_value('[name=city]')
    p.reload()
    p.evaluate("document.querySelector('textarea').name='different'")
    held('one')
    p.reload()
    assert m.restore(p,url,'one')==2 and p.input_value('[name=city]')=='Northfield'
    assert p.input_value('[name=role]')=='Technical writer'
    assert set(calls)=={'GET'}
    browser.close()
print('PASS private draft, restart, account label, stale field, changed schema and zero POST')
