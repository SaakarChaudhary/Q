"""Ephemeral public careers reader. No application data, user sessions or submit operations."""
import json
import re
import sys
from urllib.parse import urlsplit,parse_qsl

ORIGIN="https://careers.godrejindustries.com"
CDN=frozenset({"cdn.phenompeople.com","cdn-prod-static.phenompeople.com",
               "assets.phenompeople.com","pp-cdn.phenompeople.com","cdn-bot.phenompeople.com"})
# Page hydration uses POST even for public display data. Keep this limited to
# observed configuration and listing reads. No profile, upload or application endpoints.
WIDGETS=frozenset({"dynaData","canvasPxPageWidgetConfig","getCanvasGlobalWdgtInfo",
    "canvasGetWidgetContent","getRegionLocales","getSiteGlobalLabels","getJobStatusListV2",
    "getPiiConsentConfig","getPrivacyConsentsConfig","getCandidateLoginConfig","jobsharewidgetsettings"})
JOB=re.compile(r"/in/en/job/([A-Za-z0-9-]{3,68})(?:/[A-Za-z0-9_-]{1,150})?/?")
APPLY=re.compile(r"/in/en/apply\?jobSeqNo=([A-Za-z0-9_-]{3,90})")


def kind(url):
    if not isinstance(url,str) or not url.startswith(ORIGIN+"/"):
        return None
    suffix=url[len(ORIGIN):]
    if JOB.fullmatch(suffix):return "listing"
    if APPLY.fullmatch(suffix):return "application"
    return None


def same_page(requested,displayed):
    if not kind(requested):return False
    if requested==displayed:return True
    if kind(requested)!="application" or not displayed.startswith(requested+"&"):return False
    suffix=displayed[len(requested)+1:]
    if "#" in suffix or len(suffix)>200:return False
    try:
        pairs=parse_qsl(suffix,keep_blank_values=True,strict_parsing=True)
    except ValueError:
        return False
    return bool(pairs and len(pairs)==len(dict(pairs)) and all(
        key in ("step","stepname") and re.fullmatch(r"[a-zA-Z0-9 _.-]{1,80}",value)
        for key,value in pairs))


def allowed(url,method,resource,payload=None):
    try:
        u=urlsplit(url)
        if (u.scheme!="https" or not u.hostname or u.netloc!=u.hostname
            or "\\" in url or any(ch.isspace() for ch in url)):
            return False
    except ValueError:
        return False
    if method in ("GET","HEAD"):
        if resource=="document":
            return bool(kind(url))
        return (u.hostname in CDN or url.startswith(ORIGIN+"/")) and resource in {
            "script","stylesheet","image","font","xhr","fetch","manifest"}
    return (method=="POST" and resource in ("xhr","fetch") and url==ORIGIN+"/widgets"
            and isinstance(payload,dict) and isinstance(payload.get("ddoKey"),str)
            and payload["ddoKey"] in WIDGETS and payload.get("pageName") in (None,"job","apply")
            and not any(k in payload for k in ("email","password","files","resume","candidate","submission")))


def read(url):
    from playwright.sync_api import sync_playwright,TimeoutError
    view=kind(url)
    if not view:raise ValueError("Unsupported public URL")
    with sync_playwright() as pw:
        browser=pw.webkit.launch(headless=True)
        try:
            ctx=browser.new_context(accept_downloads=False,service_workers="block")
            page=ctx.new_page()
            page.set_default_timeout(5500)
            def guard(route):
                r=route.request
                try:
                    body=r.post_data_json if r.method=="POST" and r.url==ORIGIN+"/widgets" else None
                    if allowed(r.url,r.method,r.resource_type,body) and (r.resource_type!="document" or r.url==url):
                        return route.continue_()
                except Exception:
                    pass
                route.abort()
            ctx.route("**/*",guard)
            ctx.route_web_socket("**/*",lambda socket:socket.close())
            response=page.goto(url,wait_until="domcontentloaded",timeout=23000)
            if not response or not response.ok or not same_page(url,page.url):
                return {"available":False,"status":response.status if response else 0}
            try:
                page.wait_for_function("""view=>view==='listing' ?
                    [...document.links].some(a=>a.pathname==='/in/en/apply' && a.innerText.trim())
                    && !!document.querySelector('script[type="application/ld+json"]') :
                    !!document.querySelector('input[type=file]') &&
                    [...document.querySelectorAll('input[required],select[required],textarea[required]')]
                        .some(x=>x.type!=='hidden' && x.getClientRects().length)
                    && /[A-Z]-[0-9]{4,}/.test(document.body.innerText)""",arg=view,timeout=13500)
            except TimeoutError:
                pass
            page.wait_for_timeout(700)
            text=" ".join(page.locator("body").inner_text().split())
            if (not same_page(url,page.url) or re.search(r"(?i)access denied|verify you are human|complete the captcha|request blocked",text)
                or page.locator('input[type=password]:visible,input[autocomplete=one-time-code]:visible').count()):
                return {"available":False,"status":response.status}
            links=[]
            for href,title in page.evaluate("Array.from(document.links,a=>[a.href,a.innerText.trim()])"):
                if kind(href)=="application" and title and not any(prev[0]==href for prev in links):
                    links.append([href,title[:85]])
            postings=page.evaluate("""() => [...document.querySelectorAll('script[type="application/ld+json"]')].flatMap(s=>{
                try { let item=JSON.parse(s.textContent);return (Array.isArray(item)?item:[item]).filter(x=>x['@type']==='JobPosting') }
                catch{return []}
            }).slice(0,2)""")
            safe=[]
            for obj in postings:
                safe.append({k:obj[k] for k in ("@type","title","identifier","hiringOrganization","jobLocation",
                    "jobLocationType","applicantLocationRequirements","baseSalary","datePosted","validThrough","description") if k in obj})
            controls=page.evaluate("""()=>Array.from(document.querySelectorAll("input,select,textarea"))
                .filter(x=>x.type!=="hidden" && (x.type==="file" || x.getClientRects().length))
                .slice(0,64).map(x=>({type:x.type,required:x.required,
                     label:(x.labels?.[0]?.innerText||x.getAttribute("aria-label")||x.placeholder||x.name||x.id||"").trim().slice(0,100)}))""")
            if view=="listing":
                match=JOB.fullmatch(url[len(ORIGIN):])
                ref=match[1].lower().replace("-","")
                links=[pair for pair in links if ref in pair[0].lower().replace("-","")]
                ready=bool(links and safe and str(safe[0].get('title') or '').strip() and
                           str(safe[0]['title']).strip().casefold() in text.casefold())
            else:
                ref=APPLY.fullmatch(url[len(ORIGIN):])[1].lower()
                ids=re.findall(r"\b[A-Z]-\d{4,}\b",text)
                ready=bool(any(x["type"]=="file" for x in controls) and any(x["required"] for x in controls)
                           and any(x.lower().replace("-","") in ref for x in ids))
            return dict(available=ready,incomplete=not ready,status=response.status,view=view,title=page.title()[:180],
                        text=text[:5100],links=links,postings=safe,fields=controls,forms=[],read_only=True)
        finally:
            browser.close()


if __name__=="__main__":
    try:
        print(json.dumps(read(json.load(sys.stdin)["url"])))
    except Exception:
        print(json.dumps({"available":False,"status":0}))
