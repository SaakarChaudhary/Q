"""One standard website login in a disposable browser, with a fixed HTTPS destination."""
import json
import re
import sys
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

def same_origin(url,site):
    return url.startswith(site+"/") and urlsplit(url).netloc==urlsplit(site).netloc


def ready(page,site):
    if not same_origin(page.url,site):
        raise ValueError()
    if page.locator('input[autocomplete=one-time-code]:visible, iframe[src*="captcha" i]:visible, [data-sitekey]:visible').count():
        raise ValueError()
    if re.search(r"verify you are human|complete the security check|enter (?:the )?(?:code|otp)|two.factor authentication|authenticator app",
                 page.locator("body").inner_text(),re.I):
        raise ValueError()


def verifier(method):
    print(json.dumps({"challenge":method}),flush=True)
    response=json.loads(sys.stdin.readline())
    return response["verification"]


def verify_signin(page,site,method,request,arm):
    """Only the sign-in that initiated the session may continue once."""
    if method not in ("email","totp") or not same_origin(page.url,site):raise ValueError()
    if page.locator('iframe[src*="captcha" i]:visible,[data-sitekey]:visible,input[type=password]:visible').count():
        raise ValueError()
    text=page.locator("body").inner_text()
    if re.search(r"verify you are human|complete the security check|captcha|payment|purchase|transfer|recovery code|banking|password reset|change password|authorize app|approve on|sms|text message",text,re.I):
        raise ValueError()
    email=bool(re.search(r"\be-?mail\b|\binbox\b",text,re.I))
    auth=bool(re.search(r"authenticator|authentication app|time.based code|totp",text,re.I))
    if email==auth or email!=(method=="email"):raise ValueError()
    field=page.locator('input[autocomplete=one-time-code]:visible')
    if field.count()!=1:raise ValueError()
    form=field.locator("xpath=ancestor::form[1]")
    if form.count()!=1 or form.evaluate("f=>f.method")!="post":raise ValueError()
    destination=form.evaluate("f=>f.action")
    if not same_origin(destination,site) or re.search(r"reset|recover|register|change|delete|payment|checkout",destination,re.I):
        raise ValueError()
    pin=request(method)
    if not re.fullmatch(r"[0-9]{6}",pin) or not same_origin(page.url,site):
        raise ValueError()
    if form.evaluate("f=>f.action")!=destination or form.evaluate("f=>f.method")!="post":
        raise ValueError()
    arm(destination,pin)
    with page.expect_response(lambda r:r.request.method=="POST" and r.url==destination,timeout=10000) as reply:
        field.fill(pin)
        if same_origin(page.url,site) and form.count() and form.evaluate("f=>f.checkValidity()"):
            form.evaluate("f=>f.requestSubmit()")
    if not 200<=reply.value.status<400:raise ValueError()
    page.wait_for_timeout(1100)
    page.wait_for_load_state("domcontentloaded")


def signup(ctx,item,request=verifier):
    """One ordinary first-party registration for a confirmed job. No terms, attestations or opt-ins."""
    site="https://"+urlsplit(item["url"]).netloc
    url=item["signup"]
    if not same_origin(url,site):raise ValueError()
    page=ctx.new_page()
    page.set_default_timeout(6500)
    pending=[None]
    second=[None]
    def limit(route):
        r=route.request
        if not same_origin(r.url,site) or r.resource_type in ("image","media","font"):
            return route.abort()
        if r.method=="GET" and item["password"] not in r.url and not (second[0] and second[0] in r.url):
            return route.fallback()
        if r.method!="POST" or not pending[0] or pending[0]!=r.url:
            return route.abort()
        pending[0]=None
        return route.fallback()
    ctx.route("**/*",limit)
    ctx.route_web_socket("**/*",lambda ws:ws.close())
    page.goto(url,wait_until="domcontentloaded",timeout=16000)
    ready(page,site)
    if page.url!=url:raise ValueError()
    form=page.locator('form:has(input[type=password]:visible)')
    if form.count()!=1 or form.evaluate('f=>f.method')!="post":raise ValueError()
    target=form.evaluate("f=>f.action")
    if (not same_origin(target,site) or urlsplit(target).query or urlsplit(target).fragment
        or not re.search(r"(?i)(?:^|/)(?:signup|sign-up|register|registration|create[-_]?account)(?:/|$)",urlsplit(target).path)
        or not re.search(r"(?i)create (?:an? )?(?:candidate )?account|sign up|register",form.inner_text())):
        raise ValueError()
    if form.locator("input[type=checkbox], input[type=radio], textarea, select, input[type=file]").count():
        raise ValueError()
    if re.search(r"(?i)terms|consent|subscribe|purchase|payment|confirm that|agree|attest|reset password",form.inner_text()):
        raise ValueError()
    email=form.locator('input[type=email]:visible,input[autocomplete=email]:visible,input[autocomplete=username]:visible')
    new=form.locator('input[type=password]:visible')
    if (form.locator('input[autocomplete="current-password"]').count() or
        form.locator('input:visible:not([type=submit]):not([type=button])').count()!=new.count()+1):
        raise ValueError()
    if email.count()!=1 or new.count() not in (1,2) or new.count()!=form.locator("input[type=password]").count():
        raise ValueError()
    email.fill(item["user"])
    for f in new.all():f.fill(item["password"])
    if not form.evaluate("f=>f.checkValidity()") or form.evaluate("f=>f.action")!=target:raise ValueError()
    if item.get("confirm_signup"):
        print(json.dumps({"ready":"signup"}),flush=True)
        if json.loads(sys.stdin.readline())!={"continue_signup":True}:raise ValueError()
    pending[0]=target
    with page.expect_response(lambda r:r.request.method=="POST" and r.url==target,timeout=10000) as result:
        form.evaluate("f=>f.requestSubmit()")
    if pending[0] or not 200<=result.value.status<400:raise ValueError()
    page.wait_for_timeout(1100)
    if page.locator('input[autocomplete=one-time-code]:visible').count():
        if item.get("method")!="email":raise ValueError()
        def allow(destination,code):
            if pending[0] or not same_origin(destination,site):raise ValueError()
            second[0]=code
            pending[0]=destination
        verify_signin(page,site,"email",request,allow)
        if pending[0]:raise ValueError()
    ready(page,site)
    body=page.locator("body").inner_text()
    if (page.locator("input[type=password]:visible").count() or
        not re.search(r"(?i)\b(account created|registration complete|account verified|welcome to your account)\b",body)
        or item["user"].casefold() not in body.casefold()):
        raise ValueError()
    cookies=[c for c in ctx.cookies() if c.get("secure") and c.get("httpOnly")]
    if not cookies:raise ValueError()
    return {"cookies":cookies,"origins":[],"registered":True}


def authenticate(ctx,item,request=verifier):
    url=item["url"]
    site="https://"+urlsplit(url).netloc
    page=ctx.new_page()
    page.set_default_timeout(6500)
    submitted=False
    second=[None]
    def arm(destination,code):
        nonlocal submitted
        if not submitted or second[0] is not None:raise ValueError()
        second[0]=code
        armed[0]=destination
        submitted=False
    def limit(route):
        nonlocal submitted
        req=route.request
        if not same_origin(req.url,site) or req.resource_type in ("media","image","font"):
            return route.abort()
        if req.method=="GET":
            if item["password"] in req.url or (second[0] and second[0] in req.url):
                return route.abort()
            return route.fallback()
        if req.method!="POST" or not armed[0] or submitted or req.url!=armed[0]:
            return route.abort()
        submitted=True
        return route.fallback()
    armed=[None]
    ctx.route("**/*",limit)
    ctx.route_web_socket("**/*",lambda ws:ws.close())
    page.goto(url,wait_until="domcontentloaded",timeout=15000)
    page.wait_for_timeout(350)
    ready(page,site)
    selector='input[type=password]:visible'
    if not page.locator(selector).count():
        link=page.get_by_role("link",name=re.compile(r"^(sign in|log in|login)$",re.I))
        if link.count()!=1:raise ValueError()
        href=link.evaluate("a=>a.href")
        if not same_origin(href,site):raise ValueError()
        page.goto(href,wait_until="domcontentloaded")
        page.wait_for_timeout(350)
        ready(page,site)
    if page.locator(selector).count()!=1:raise ValueError()
    pwd=page.locator(selector)
    if pwd.get_attribute("autocomplete")=="new-password":raise ValueError()
    form=pwd.locator("xpath=ancestor::form[1]")
    if form.count()!=1 or form.locator('input[type=password]').count()!=1:
        raise ValueError()
    identity=form.locator('input[autocomplete=username]:visible, input[type=email]:visible')
    if not identity.count():
        identity=form.locator('input[type=text]:visible, input:not([type]):visible')
    if identity.count()!=1:raise ValueError()
    destination=form.evaluate("f=>f.action")
    if not same_origin(destination,site) or form.evaluate("f=>f.method")!="post":
        raise ValueError()
    if re.search(r"signup|register|reset|forgot|change.password|create.account|new.password",
                 destination+" "+form.inner_text(),re.I) and not re.search(
                 r"\b(sign in|log in|login)\b",form.inner_text(),re.I):
        raise ValueError()
    if re.search(r"(?:register|sign.?up|reset|password/(?:change|reset)|delete)",urlsplit(destination).path,re.I):
        raise ValueError()
    first={c['name']:c['value'] for c in ctx.cookies()}
    identity.fill(item["user"])
    pwd.fill(item["password"])
    ready(page,site)
    if form.evaluate("f=>f.action")!=destination or not form.evaluate("f=>f.checkValidity()"):
        raise ValueError()
    armed[0]=destination
    with page.expect_response(lambda r:r.request.method=="POST" and r.url==destination,timeout=12000) as r:
        form.evaluate("f=>f.requestSubmit()")
    if not submitted or not 200<=r.value.status<400:raise ValueError()
    page.wait_for_timeout(1200)
    page.wait_for_load_state("domcontentloaded")
    if page.locator('input[autocomplete=one-time-code]:visible').count():
        verify_signin(page,site,item.get("method","manual"),request,arm)
        if not submitted:raise ValueError()
    ready(page,site)
    if page.locator(selector).count():raise ValueError()
    state=ctx.storage_state()
    # Never retain form data or login fields, only the authenticated cookie jar.
    cookies=[c for c in state['cookies'] if c.get("secure") and c["value"]!=item["password"]]
    if not any(c.get("httpOnly") and first.get(c["name"])!=c["value"] for c in cookies):
        raise ValueError()
    if not page.locator('[href*="logout" i],[href*="signout" i],[data-testid*="avatar" i],[aria-label*="account menu" i]').count() and not re.search(
            r"\b(log out|sign out|my account|logout|signout)\b",page.locator("body").inner_text(),re.I):
        raise ValueError()
    return {"cookies":cookies,"origins":[]}


def main():
    import socketserver
    import socket
    import threading
    import selectors
    item=json.loads(sys.stdin.readline())
    host=urlsplit(item['url']).hostname
    class Tunnel(socketserver.StreamRequestHandler):
        def handle(self):
            head=self.rfile.readline(4096)
            if head.split()[:2]!=[b"CONNECT",(host+":443").encode("ascii")]:
                return
            for _ in range(60):
                if self.rfile.readline(4096)==b"\r\n":break
            else:return
            with socket.socket(socket.AF_UNIX) as dest, selectors.DefaultSelector() as selector:
                dest.connect("/link/site")
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                selector.register(dest,selectors.EVENT_READ,self.connection)
                selector.register(self.connection,selectors.EVENT_READ,dest)
                while True:
                    events=selector.select(12)
                    if not events:return
                    for key,_ in events:
                        chunk=key.fileobj.recv(65536)
                        if not chunk:return
                        key.data.sendall(chunk)
    server=socketserver.ThreadingTCPServer(("127.0.0.1",0),Tunnel)
    server.daemon_threads=True
    threading.Thread(target=server.serve_forever,daemon=True).start()
    with sync_playwright() as pw:
        chrome=pw.chromium.launch(headless=True,proxy={"server":"http://127.0.0.1:"+str(server.server_address[1])},
             args=["--disable-background-networking","--disable-quic"])
        ctx=chrome.new_context(service_workers="block",accept_downloads=False)
        result=signup(ctx,item) if "signup" in item else authenticate(ctx,item)
        chrome.close()
    print(json.dumps(result))


if __name__=="__main__":
    try:main()
    except Exception:sys.exit(1)
