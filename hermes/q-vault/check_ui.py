"""Browser smoke test. Only uses temporary, generated data and disposable launch keys."""
from pathlib import Path
from playwright.sync_api import sync_playwright
from pykeepass import PyKeePass
from tempfile import TemporaryDirectory
import json,subprocess,secrets,socket

here=Path(__file__).resolve().parent
with socket.socket() as sock:
    sock.bind(("127.0.0.1",0))
    port=str(sock.getsockname()[1])
fixture=subprocess.Popen(['node','fixture.mjs','--ui',port],cwd=here,stdout=subprocess.PIPE,text=True)
try:
    urls=json.loads(fixture.stdout.readline())
    with sync_playwright() as pw,TemporaryDirectory() as temp:
        options=sorted((Path.home()/"Library/Caches/ms-playwright").glob("chromium-*/chrome-mac-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
        browser=pw.chromium.launch(executable_path=str(options[-1]) if options else None, headless=True)
        page=browser.new_page(viewport=dict(width=390,height=844))
        page.set_default_timeout(5000)
        # Emulate the Telegram native boundary using generated data only.
        page.add_init_script("""let saved = '';
        window.TelegramWebviewProxy={postEvent(name,data){
          const emit=(name,obj)=>setTimeout(()=>window.Telegram.WebView.receiveEvent(name,obj),5);
          if(name==='web_app_biometry_get_info'||name==='web_app_biometry_request_access'){
            const ok=name==='web_app_biometry_request_access'||!!saved;
            emit('biometry_info_received',{available:true,access_requested:ok,access_granted:ok,token_saved:!!saved,type:'face'});
          }else if(name==='web_app_biometry_update_token'){
            saved=JSON.parse(data).token;
            emit('biometry_token_updated',{status:saved?'updated':'removed'});
          }else if(name==='web_app_biometry_request_auth')emit('biometry_auth_requested',{status:"authorized",token:saved});
        }};""")
        urls=[s.replace('tgWebAppVersion=7.1','tgWebAppVersion=8.0') for s in urls]
        errors=[]
        bodies=[]
        page.on("pageerror",lambda err: errors.append(type(err).__name__+str(err)[:145]))
        page.on('request',lambda req:bodies.append(req.post_data_buffer or b''))
        pw1=secrets.token_hex(18)
        pw2=secrets.token_hex(19)
        login=secrets.token_hex(20)
        blob=secrets.token_bytes(9000)
        def act(sel):
            page.locator('#'+sel).click()
        def fill(sel,text):
            page.locator('#'+sel).fill(text)
        def visible(sel):
            page.locator('#'+sel).wait_for(state='visible')
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        def layout(view):
            for theme in ('dark','light'):
                page.emulate_media(color_scheme=theme)
                for width,height in [(320,520),(390,844),(820,1024),(1280,800)]:
                    page.set_viewport_size(dict(width=width,height=height))
                    assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),(view,theme,width)
                    if view=='editor':
                        before=page.locator('header').bounding_box()
                        page.locator('#editor').evaluate('(el)=>el.scrollTop=el.scrollHeight')
                        assert page.locator('header').bounding_box()==before
                        assert page.locator('#editor').bounding_box()['y']>=before['y']+before['height']-.5
                        for sel in ['lock','cancel','save','editing']:
                            box=page.locator('#'+sel).bounding_box()
                            assert box and box['y']>=0 and box['x']+box['width']<=width
                        if width==390 and theme=='dark':
                            page.screenshot(path='/tmp/q-vault-scrolled.png')
                        page.locator('#editor').evaluate('(el)=>el.scrollTop=0')
                    if width==390 or (view=='shelf' and width==1280):
                        page.screenshot(path=f'/tmp/q-vault-{view}-{width}-{theme}.png')
            page.set_viewport_size(dict(width=390,height=844))
        def unlock(password):
            visible('phrase')
            fill('phrase',password)
            act('enter')
            visible('add')
        def backup():
            with page.expect_download() as result:
                act('backup')
            fname=Path(temp)/'tmp.kdbx'
            result.value.save_as(fname)
            return fname
        try:
            page.goto(urls[0])
            visible("phrase")
            page.screenshot(path="/tmp/q-vault-empty.png")
            fill("repeat",pw1)
            unlock(pw1)
            print("PASS initial encrypted create")
            act("add")
            layout('editor')
            fill("label","Example account")
            fill("website","https://example.org/")
            fill("user","Example login")
            fill("secret",login)
            act('save')
            visible("add")
            act("add")
            page.select_option("#kind","file")
            page.set_input_files("#upload",dict(name="example.txt",mimeType="text/plain",buffer=blob))
            act('save')
            visible('add')
            assert page.locator('.item').count()==2
            page.locator('.item').filter(has_text='example.txt').click()
            assert page.locator('#editing').inner_text()=='Edit item'
            assert page.locator('#editor').evaluate('(el)=>el.scrollTop')==0
            act('cancel')
            visible('add')
            page.screenshot(path="/tmp/q-vault-shelf.png")
            layout('shelf')
            fill('search','example.txt')
            assert page.locator('.item').count()==1 and not page.locator('#settings').is_visible()
            fill('search','')
            assert page.locator('.item').count()==2
            fname=backup()
            db=PyKeePass(str(fname),password=pw1)
            assert db.find_entries(title="Example account",first=True).password==login
            assert db.find_entries(title="example.txt",first=True).attachments[0].data==blob
            print("PASS independent KeePass reader verifies stored login and file bytes")
            page.goto("about:blank")
            page.goto(urls[2])
            visible("phrase")
            fill("phrase","wrong")
            act("enter")
            page.get_by_text("Couldn’t unlock",exact=False).wait_for()
            unlock(pw1)
            print("PASS wrong passphrase rejected, fresh device unlock")
            visible('bioToggle')
            act('bioToggle')
            fill('phrase',pw1)
            act('enter')
            visible('bioOpen')
            assert pw1 not in page.evaluate('JSON.stringify(localStorage)')
            act('bioOpen')
            visible('add')
            act('bioToggle')
            assert 'Remove' not in page.locator('#bioToggle').inner_text()
            page.evaluate("window.Telegram.WebView.receiveEvent('visibility_changed',{is_visible:false})")
            if page.locator('#lock').is_visible():
                act('lock')
            unlock(pw1)
            print("PASS emulated biometric enrollment, unlock and removal")
            act('change')
            fill('old',pw1)
            fill('next',pw2)
            fill('match',pw2)
            act('rotation button[type=submit]')
            visible('add')
            act('lock')
            layout('locked')
            assert not page.input_value('#secret') and not page.input_value('#phrase')
            unlock(pw2)
            page.locator('.item').filter(has_text="Example account").click()
            assert page.input_value('#secret')==login
            fill("label","Changed")
            act("save")
            visible("add")
            page.locator('.item').filter(has_text="Changed").click()
            act("remove")
            act("yes")
            visible("add")
            assert page.locator(".item").count()==1
            assert not any(value in b for b in bodies for value in [pw1.encode(),pw2.encode(),login.encode(),blob,b'Example account',b'example.txt'])
            print("PASS passphrase rotation, edit, delete, no test secrets in network bodies")
            page.goto("about:blank")
            page.goto(urls[0])
            page.get_by_text('Open from Q',exact=True).wait_for()
            print("PASS replay refused")
            assert not errors,errors
        except Exception:
            print("UI errors",errors,"Feedback",page.locator("#feedback").inner_text(),"state",page.locator('#welcome').inner_text())
            raise
        finally:
            browser.close()
finally:
    fixture.terminate()
    fixture.wait()
