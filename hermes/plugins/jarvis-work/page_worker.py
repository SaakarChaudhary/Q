"""Run in a networkless browser. All transport is mediated by the host.

For reads only, follow=[absolute_url, ...] selects up to three exact links in
sequence. Each must appear in the preceding settled navigation.links pairs.
The final page retains the existing result keys. navigation.visited includes
the start. Only navigation.links are eligible, never job or mail references.
"""
import base64
import json
import re
import sys
import time
import unicodedata
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout, sync_playwright


class Pause(Exception):
    pass


# A read path is a sequence of exact, visible destinations, never selectors,
# click instructions or URL patterns. Keep this smaller than the host budget.
MAX_HOPS=3
UNSAFE_READ=re.compile(
    r"\b(?:log ?(?:in|out|off)|sign ?(?:in|up|out|off)|register|auth|oauth|session|password|"
    r"reset|token|secret|verify|activate|unsubscribe|subscribe|delete|remove|destroy|erase|"
    r"cancel|withdraw|revoke|disable|enable|toggle|archive|mark|clear|disconnect|"
    r"deactivate|terminate|close account|leave|join|invite|redeem|checkout|transfer|"
    r"payment|billing|cart|order|book|reserve|publish|share|connect|unfollow|follow|"
    r"accept|decline|confirm|approve|reject|authorize|grant|consent|submit|send|apply|"
    r"save|create|add|edit|update|change|upload|download|export|buy|pay|purchase)\b",re.I)


def unsafe_read(text):
    words=re.sub(r"([a-z])([A-Z])",r"\1 \2",text)
    return UNSAFE_READ.search(re.sub("[^a-zA-Z]+"," ",words))


def read_url(site,url,*,docs=False):
    # One canonical spelling. No encoded delimiters, parameters, credentials,
    # fragments, dot segments, scheme-relative paths or signed query strings.
    if not isinstance(url,str) or not site.startswith("https://") or not url.startswith(site+"/") or len(url)>450:
        return False
    path=url[len(site):]
    # On a documentation host the root book directory is a publication.
    # Still check every component beneath it and all visible link labels.
    words=path
    if docs and site.startswith(("https://doc.","https://docs.")) and path.startswith("/book/"):
        words=path[len("/book"):]
    return bool(re.fullmatch(r"/[a-zA-Z0-9_./~-]*",path) and "//" not in path
                and not {".",".."} & set(path.split("/")) and not unsafe_read(words))


def read_path(spec):
    if "follow" not in spec:return []
    steps=spec["follow"]
    if (not isinstance(steps,list) or len(steps)>MAX_HOPS or
            any(spec.get(k) for k in ("post","receipt_only","account_check","application","dynamic"))):
        raise Pause("manual")
    urls=[spec["url"],*steps]
    if steps and (not all(read_url(spec["origin"],url) for url in urls) or len(set(urls))!=len(urls)):
        raise Pause("manual")
    return steps


def visible_frames(page,site):
    for frame in page.frames:
        if frame==page.main_frame:
            yield frame
        elif frame.url.startswith(site+"/") and frame.frame_element().is_visible():
            yield frame


def check_page(page,site):
    if not page.url.startswith(site+"/"):
        raise Pause("login")
    texts=[]
    for frame in visible_frames(page,site):
        if frame.locator('input[type=password]:visible,input[autocomplete=one-time-code]:visible').count():
            raise Pause("login")
        if frame.locator('iframe[src*="captcha" i]:visible,[data-sitekey]:visible,iframe[title*="challenge" i]:visible').count():
            raise Pause("challenge")
        # innerText on the body can omit text rendered inside a web component.
        texts.append(frame.locator("body").inner_text(timeout=3000)+" "+frame.evaluate("""()=>{
            const parts=[];
            function collect(root) {
                for(const node of root.querySelectorAll('*')) {
                    if(!node.shadowRoot)continue;
                    for(const child of node.shadowRoot.children) {
                        if(child.getClientRects().length && getComputedStyle(child).visibility==='visible')
                            parts.push(child.innerText || '');
                    }
                    collect(node.shadowRoot);
                }
            }
            collect(document);
            return parts.join(' ');
        }"""))
        body=(frame.title()+"\n"+texts[-1]).lower()
        if any(x in body for x in ("verify you are human","verify you're human","complete the captcha",
                                   "complete the security check","checking your browser","i'm not a robot",
                                   "security check\n","access denied","just a moment...")):
            raise Pause("challenge")
    return " ".join(" ".join(texts).split())


def open_page(page,site,url):
    page.goto(url,wait_until="domcontentloaded",timeout=16000)
    page.wait_for_timeout(300)
    for _ in range(12):
        summary=check_page(page,site)
        if page.locator("form:visible").count() or (summary and not re.fullmatch(
                r"(?:please wait|loading|loading application)[. …]*",summary,re.I)):
            return summary
        page.wait_for_timeout(150)
    return check_page(page,site)


# Presence of a phrase in page text is not proof of submission. Require a
# standalone, visible result in the relevant frame, with no conflicting state.
ACK=re.compile(r"(?:application (?:was |has been )?(?:received|submitted successfully)|"
               r"(?:we['’]ve|we have) received your application|thank(?:s| you) for applying)[.!]?",re.I)
DENIED=re.compile(r"\b(?:failed|unsuccessful|declined|rejected|invalid|error|cancelled|canceled|"
                  r"nothing was saved|unable to (?:save|submit|process)|try again|could(?:n['’]t| not) "
                  r"(?:save|submit|process)|not (?:been |yet )?(?:received|accepted|submitted|saved|processed)|"
                  r"already (?:applied|submitted)|missing required|submission pending)\b",re.I)
EMPTY=re.compile(r"(?:no (?:applications|records|results|submissions)(?: (?:yet|found|to display))?|"
                 r"you (?:have no applications|haven['’]t applied(?: to any jobs)?(?: yet)?))[.!]?",re.I)
BUSY=re.compile(r"\b(?:loading|please wait|retrieving|fetching|checking status|processing)\b",re.I)


def result_count(frame,pattern):
    nodes=frame.get_by_text(pattern).filter(visible=True)
    return nodes.evaluate_all("""nodes=>nodes.filter(n=>!n.closest(
        'form,nav,footer,aside,details,template,[hidden],[aria-hidden=true],[role=tooltip]'
    ) && getComputedStyle(n).opacity!=='0').length""")


def addresses_in(text):
    return {x.casefold() for x in re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]+",text,re.I)}


def snapshot(page,frame,spec,inline_response=False):
    summary=check_page(page,spec["origin"])
    if not frame.url.startswith(spec["origin"]+"/"):
        raise Pause("manual")
    if not inline_response and page.url!=spec["verify_url"]:
        raise Pause("login")
    if (BUSY.search(summary) or frame.evaluate("document.readyState!=='complete'") or
            frame.locator('[aria-busy=true]:visible,progress:visible,[role=progressbar]:visible').count()):
        return "pending"
    if DENIED.search(summary) or re.search(ACK.pattern+r"\s*\?",summary,re.I):
        return "ambiguous"
    expected=re.escape(" ".join(spec["expected"].split()))
    pattern=expected+"|"+ACK.pattern if inline_response else expected
    hits=result_count(frame,re.compile("^(?:"+pattern+")$",re.I))
    empty=result_count(frame,re.compile("^"+EMPTY.pattern+"$",re.I))
    if hits:
        if hits!=1 or empty or frame.locator("form[method=post i]:visible").count():
            return "ambiguous"
        # A fresh visit to a general application URL cannot reuse the generic
        # thank-you language accepted immediately after a matching form POST.
        if spec.get("application") and not inline_response:
            account=(spec.get("application_account") or "").casefold()
            addresses=addresses_in(frame.locator("body").inner_text())
            if (spec.get("inline") or (account and addresses)) and addresses!={account}:
                return "ambiguous"
        return "confirmed"
    if not inline_response and empty==1:
        if spec["expected"].casefold() in summary.casefold() or re.search(
                r"\b(?:applied|submitted|application received|interview scheduled)\b",summary,re.I):
            return "ambiguous"
        return "empty"
    return "pending"


def wait_for_status(page,spec,*,before=False,submitted_frame=None):
    """Share the same readiness and ambiguity rules across all receipt reads."""
    frame=submitted_frame or page.main_frame
    deadline=time.monotonic()+5
    last=None
    while time.monotonic()<deadline:
        state=snapshot(page,frame,spec,submitted_frame is not None)
        if before and state=="confirmed":raise Pause("existing")
        if state=="ambiguous":break
        if state!=last:
            last=state
            since=time.monotonic()
        if state==("empty" if before else "confirmed") and time.monotonic()-since>=0.8:
            return True
        page.wait_for_timeout(160)
    if before:raise Pause("manual")
    return False


# Fixed read-only helpers. Resolve IDs inside the control's own tree and
# never use a field value or the contents of an editable widget as its name.
READ_LABELS=r"""
    const clean=(s,n=100)=>String(s||'').replace(/\s+/g,' ').trim().slice(0,n);
    const labelText=y=>{
        // A wrapping label also contains its select options or textarea.
        // Read the surrounding words without copying editable contents.
        const omit='input,textarea,select,script,style,[contenteditable],[role=textbox]';
        if(y.matches(omit))return '';
        if(!y.querySelector(omit))return clean(y.innerText||y.textContent);
        const parts=[];
        const walker=document.createTreeWalker(y,NodeFilter.SHOW_TEXT);
        while(walker.nextNode() && parts.length<16) {
            const t=walker.currentNode;
            if(!t.parentElement.closest(omit) && clean(t.data))parts.push(clean(t.data));
        }
        return clean(parts.join(' '));
    };
    const caption=x=>{
        const ids=clean(x.getAttribute('aria-labelledby'),320).split(' ').slice(0,6);
        const refs=ids.map(id=>id && x.getRootNode().getElementById(id))
            .filter(Boolean).map(labelText).join(' ');
        return clean(refs)||clean(x.getAttribute('aria-label'))||
            clean(Array.from(x.labels||[],labelText).join(' '));
    };
    const fieldLabel=x=>caption(x)||clean(x.getAttribute('placeholder')||
        x.getAttribute('aria-placeholder')||x.getAttribute('title'));
    const nameOf=x=>caption(x)||clean(x.innerText)||clean(x.querySelector('img[alt]')?.alt)||
        (x.matches('input[type=submit],input[type=button],input[type=reset]') && clean(x.value))||
        clean(x.getAttribute('title'));
    const visible=x=>{
        if(!x.getClientRects().length || getComputedStyle(x).visibility!=='visible')return false;
        for(let n=x;n;n=n.parentElement||n.getRootNode().host) {
            if(n.matches('[hidden],[inert],[aria-hidden=true]') || getComputedStyle(n).opacity==='0')
                return false;
        }
        return true;
    };
"""


# Playwright's CSS engine traverses open shadow roots. Bind each snapshot to
# its actual frame and form, never an index from a different document.
FORM_INFO="""(forms,reading)=>{"""+READ_LABELS+"""return forms.map(f=>{
    const fields=Array.from(f.elements).filter(x=>x.name &&
        !['hidden','password','file','submit','button','reset','fieldset'].includes(x.type));
    const buttons=Array.from(f.querySelectorAll('button,input[type=submit],input[type=button]'))
        .filter(x=>x.getClientRects().length && getComputedStyle(x).visibility!=='hidden')
        .map(x=>({type:x.type, label:reading ? nameOf(x).slice(0,90) :
                (x.innerText||x.value||x.getAttribute('aria-label')||'').trim().slice(0,90),
            disabled:x.disabled,override:x.hasAttribute('formaction')||x.hasAttribute('formmethod')||x.formNoValidate}));
    const files=Array.from(f.querySelectorAll('input[type=file]'));
    return {action:f.action,method:f.method,enctype:f.enctype,buttons:reading ? buttons.slice(0,30) : buttons,
        files:(reading ? files.slice(0,10) : files).map(x=>({name:x.name,accept:x.accept,multiple:x.multiple})),
        fields:[...new Set(fields.map(x=>x.name))].slice(0,40),
        overflow:fields.length>80||buttons.length>30||(reading && files.length>10),
        controls:fields.slice(0,80).map(x=>({name:x.name,type:x.type,required:x.required||x.getAttribute('aria-required')==='true',
            label:reading ? fieldLabel(x).slice(0,90) :
                (x.labels?.[0]?.innerText||x.getAttribute('aria-label')||x.placeholder||'').trim().slice(0,90)}))
    }
})}"""


def forms(page,site,*,reading=False):
    result=[]
    for frame in visible_frames(page,site):
        nodes=frame.locator("form:visible")
        if nodes.count()+len(result)>20:raise Pause("manual")
        result.extend((frame,nodes.nth(i),meta) for i,meta in enumerate(nodes.evaluate_all(FORM_INFO,reading)))
    return result


NEXT=re.compile(r"^(?:next(?: step)?|continue|save (?:and|&) continue|review(?: application)?|proceed to review)$",re.I)
FINAL=re.compile(r"^(?:apply(?: now)?|submit(?: (?:my |the )?(?:application|form))?|send(?: application)?|confirm (?:and|&) submit|finish)$",re.I)
SENSITIVE=re.compile(r"\b(?:i agree|terms|consent|certify|attest|payment|subscribe|declaration|i acknowledge|i authorize|i accept|signature)\b",re.I)
FIELD=re.compile(r"[A-Za-z][A-Za-z0-9_.\[\]-]{0,79}")


# Keep the source path and any local version labels out of portal uploads.
# The host independently pins this name and the approved PDF digest in matches_pdf.
CV_FILENAME="Resume.pdf"

# Local to the worker. Never add autofilled answers to discovery or read results.
FORM_ANSWERS=r"""f=>{
    const rows=[];
    const add=row=>{
        if(rows.length>=160 || row.label.length>4096 || row.value.length>4096)
            throw Error('unbounded answer');
        rows.push(row);
    };
    for(const x of f.elements){
        if(!x.matches('input,textarea,select') || ['file','submit','reset','button','password'].includes(x.type))continue;
        if(['radio','checkbox'].includes(x.type) && !x.checked)continue;
        const refs=(x.getAttribute('aria-labelledby')||'').split(/\s+/)
            .map(id=>id && x.getRootNode().getElementById(id)?.textContent);
        const label=[x.id,x.placeholder,x.title,x.getAttribute('aria-label'),...refs,
            x.closest('fieldset')?.querySelector('legend')?.textContent,
            ...Array.from(x.labels||[],l=>{
                const copy=l.cloneNode(true);
                copy.querySelectorAll('input,textarea,select').forEach(n=>n.remove());
                return copy.textContent;
            })].join(' ');
        const editable=['text','textarea'].includes(x.type) && !x.readOnly && !x.matches(':disabled') &&
            !x.closest('[hidden],[inert],[aria-disabled=true],[aria-readonly=true],[aria-hidden=true]') &&
            !x.hasAttribute('role') && !x.hasAttribute('list') && f.contains(x) &&
            x.getClientRects().length>0 && getComputedStyle(x).visibility==='visible';
        add({name:x.name,label,value:x.value,editable,required:x.required||x.getAttribute('aria-required')==='true',
            selected:Array.from(x.selectedOptions||[],o=>o.label).join(', ')});
    }
    for(const x of f.querySelectorAll('[contenteditable=true],[aria-selected=true],[aria-checked=true],'+
        '[aria-label^="remove " i],[data-automation-id*="selectedItem" i]')){
        add({name:'',label:'',value:[x.getAttribute('aria-label'),x.textContent].join(' '),editable:false});
    }
    return rows;
}"""

CLAIM=re.compile(r"skill|experience|hands[ -]?on|proficien|expertise|technolog|competenc|years?\b|worked with|used\b")
NEGATIVE=re.compile(r"no|none|false|never|no experience|0(?:\.0+)?(?: years?)?")


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC",text).casefold().split())


def unsupported_skills(spec):
    profile=spec.get("profile") or {}
    raw=spec.get("unsupported_skills",profile.get("unsupported_skills",[]))
    if not isinstance(raw,list) or any(not isinstance(x,str) or not normalized(x) for x in raw):
        raise Pause("manual")
    return {normalized(x) for x in raw}


def check_answers(form,spec,values,*,before_fill=False):
    """Only permit deletion of exact list entries yielding the already authorized value."""
    blocked=unsupported_skills(spec)
    if not (spec.get("application") or spec.get("pdf_field") or blocked):return
    def mentions(text):
        return any(re.search(r"(?<!\w)"+re.escape(skill)+r"(?!\w)",text) for skill in blocked)
    try:
        rows=form.evaluate(FORM_ANSWERS)
    except PlaywrightError:
        raise Pause("manual") from None
    for row in rows:
        name=row["name"]
        label=re.sub(r"([A-Z])([A-Z][a-z])",r"\1 \2",name+" "+row["label"])
        prompt=normalized(re.sub(r"([a-z])([A-Z])",r"\1 \2",label).replace("_"," "))
        current=normalized(row["value"])
        selected=normalized(row.get("selected",""))
        target=values.get(name)
        answer=normalized(target or "")
        question=mentions(prompt) or mentions(normalized(name+" "+row["label"]))
        claim=CLAIM.search(prompt)
        if question and any(v and not NEGATIVE.fullmatch(v) for v in (current,selected,answer)):
            raise Pause("manual")
        if mentions(answer) or mentions(selected):raise Pause("manual")
        if not current:continue
        if mentions(current):
            # fill_one will make the authorized replacement. No guessing at prose,
            # chips, locked controls, or unapproved changes to the POST body.
            items=[normalized(item) for item in re.split(r"[,;\n]",row["value"])]
            kept=[item for item in items if item not in blocked]
            expected=[normalized(x) for x in re.split(r"[,;\n]",target)] if answer else []
            key=re.sub(r"[_ -]","",name.lower())
            if (not before_fill or not re.fullmatch(r"(?:technical|key|my)?skills(?:list)?",key)
                    or not row["editable"] or target is None or (not answer and row["required"]) or
                    sum(r["name"]==name for r in rows)!=1 or len(kept)==len(items) or
                    not all(items) or kept!=expected):
                raise Pause("manual")
        elif claim and current!=answer:
            raise Pause("manual")


def fill_one(frame,field,value):
    kind=field.first.evaluate("e=>e.type")
    if kind=="radio":
        matches=[x for x in field.all() if x.input_value()==value]
        if len(matches)!=1:raise Pause("manual")
        matches[0].check()
        return
    if field.count()!=1:raise Pause("manual")
    if kind=="checkbox":
        if field.input_value()!=value:raise Pause("manual")
        field.check()
        return
    if kind=="select-one":
        field.select_option(value=value,timeout=2400)
    elif field.get_attribute("role")=="combobox":
        if field.is_editable():field.fill(value)
        else:field.click()
        owner=field.get_attribute("aria-controls")
        if owner and not re.fullmatch(r"[\w:.-]+",owner):raise Pause("manual")
        scope=frame.locator(f'[id="{owner}"]') if owner else frame
        choice=scope.get_by_role("option",name=value,exact=True)
        choice.first.wait_for(state="visible",timeout=2400)
        if choice.count()!=1:raise Pause("manual")
        choice.click()
    elif kind in ("text","email","url","tel","textarea","number","date","search","time","month","datetime-local"):
        field.fill(value)
        field.blur()
    else:
        raise Pause("manual")
    if field.input_value()!=value:raise Pause("manual")


def check_identity(page,spec,summary,values):
    if page.url!=spec["url"]:raise Pause("login")
    if not spec.get("application"):return
    title=" ".join(spec["application"].split()).casefold()
    if not title or not re.search(r"(?<!\w)"+re.escape(title)+r"(?!\w)",summary.casefold()):
        raise Pause("manual")
    account=(spec.get("application_account") or values.get("email","")).casefold()
    if SENSITIVE.search(summary) or (not spec.get("public") and (not account or addresses_in(summary)!={account})):
        raise Pause("manual")


def recheck(page,form,spec,site,values,uploaded):
    """Read the actual controls, including prior wizard steps and external form members."""
    check_identity(page,spec,check_page(page,site),values)
    check_answers(form,spec,values)
    if not form.evaluate("""(f,{post,values,file,filename})=>{
        if(f.action!==post || f.method!=='post')return false;
        const controls=Array.from(f.elements);
        for(const [name,value] of Object.entries(values)){
            const group=controls.filter(x=>x.name===name);
            if(!group.length || group.some(x=>x.matches(':disabled')))return false;
            const radio=group.every(x=>x.type==='radio');
            if(!radio && group.length!==1)return false;
            const selected=group.filter(x=>!['radio','checkbox'].includes(x.type)||x.checked);
            if(selected.length!==1 || selected[0].value!==value || selected[0].multiple)return false;
        }
        const uploads=controls.filter(x=>x.type==='file');
        return !file || (uploads.length===1 && uploads[0].name===file &&
            !uploads[0].matches(':disabled') && uploads[0].files.length===1 &&
            uploads[0].files[0].name===filename);
    }""",dict(post=spec["post"],values=values,filename=CV_FILENAME,file=spec.get("pdf_field") if uploaded else None)):
        raise Pause("manual")


def prepare(page,spec,site,receipt,private_fields):
    """Re-discover controls after local changes. Only the last action can arm transport."""
    values=dict(spec["values"])
    done=set()
    visited=set()
    known=set()
    uploaded=False
    deadline=time.monotonic()+24
    initial=True
    last=None
    stable=0
    while time.monotonic()<deadline:
        summary=check_page(page,site)
        if page.url!=spec["url"]:raise Pause("login")
        if spec.get("inline") and (receipt.search(summary) or re.search(r"\balready (?:applied|submitted)\b",summary,re.I)):raise Pause("existing")
        if spec["expected"].casefold() in summary.casefold():raise Pause("existing")
        targets=[item for item in forms(page,site) if item[2]["method"]=="post" and item[2]["action"]==spec["post"]]
        if len(targets)>1:raise Pause("manual")
        if not targets:
            if initial and time.monotonic()>deadline-17:raise Pause("manual")
            page.wait_for_timeout(140)
            continue
        frame,form,meta=targets[0]
        if meta["overflow"]:raise Pause("manual")
        if form.locator("input[type=password],input[autocomplete=one-time-code]").count():raise Pause("login")
        if spec.get("application"):
            check_identity(page,spec,summary,values)
            if (any(SENSITIVE.search(x["label"]) or
                    x["type"] not in {"text","email","url","textarea","tel","select-one"} for x in meta["controls"])
                    or form.locator('input[type=checkbox],input[type=radio],[role=checkbox],[role=radio]').count()):
                raise Pause("manual")
        initial=False
        private_fields[0]=True
        files=meta["files"]
        if spec.get("dynamic") and (set(meta["fields"])-known or (files and not spec.get("pdf_field"))):
            print(json.dumps({"discover":meta}),flush=True)
            update=json.loads(sys.stdin.readline())
            if not update.get("values"):raise Pause("manual")
            if any(k in values and values[k]!=v for k,v in update["values"].items()):raise Pause("manual")
            values.update(update["values"])
            if update.get("pdf_field"):
                spec.update(pdf_field=update["pdf_field"],pdf_bytes=update["pdf_bytes"])
        known.update(meta["fields"])
        if spec.get("application") and not known.issubset(values):raise Pause("manual")
        check_answers(form,spec,values,before_fill=True)
        progress=False
        if files:
            key=spec.get("pdf_field")
            if (not key or not FIELD.fullmatch(key) or len(files)!=1 or files[0]["name"]!=key or
                    files[0]["multiple"] or meta["enctype"]!="multipart/form-data"):
                raise Pause("manual")
            upload=form.locator("input[type=file]")
            if not uploaded and upload.is_enabled():
                upload.set_input_files({"name":CV_FILENAME,"mimeType":"application/pdf",
                                        "buffer":base64.b64decode(spec["pdf_bytes"],validate=True)})
                uploaded=True
                # A CV parser can populate fields immediately after the upload.
                page.wait_for_timeout(110)
                continue
        for name,value in values.items():
            if name not in meta["fields"]:continue
            if not FIELD.fullmatch(name):raise Pause("manual")
            field=form.locator(f'[name="{name}"]:visible:enabled')
            if field.count():
                if name in done:continue
                fill_one(frame,field,value)
                done.add(name)
                progress=True
                if spec.get("application") or spec.get("pdf_field") or spec.get("unsupported_skills"):
                    break  # Reinspect dependent defaults before touching the next answer.
        if progress:
            last=None
            page.wait_for_timeout(110)
            continue
        signature=form.evaluate("""f=>JSON.stringify([...f.querySelectorAll('input,select,textarea,button,h1,h2,h3,legend')]
            .filter(x=>x.getClientRects().length).map(x=>[x.name,x.type,x.disabled,x.innerText?.slice(0,80)]))""")
        if signature!=last:
            last=signature
            stable=time.monotonic()
        if time.monotonic()-stable<0.24:
            page.wait_for_timeout(130)
            continue
        nexts=[b for b in meta["buttons"] if NEXT.fullmatch(b["label"])]
        final=[b for b in meta["buttons"] if FINAL.fullmatch(b["label"])]
        if not spec.get("application") and not nexts and not final and len(meta["buttons"])==1:
            if meta["buttons"][0]["type"]=="submit":final=meta["buttons"]
        if len(nexts)>1 or len(final)>1 or (nexts and final):raise Pause("manual")
        button=(nexts or final or [None])[0]
        if button and button["override"]:raise Pause("manual")
        if button and button["disabled"]:
            page.wait_for_timeout(160)
            continue
        if nexts:
            if signature in visited or len(visited)>=10:
                if time.monotonic()-stable>3:raise Pause("manual")
                page.wait_for_timeout(150)
                continue
            recheck(page,form,spec,site,{k:values[k] for k in done},uploaded)
            visited.add(signature)
            form.get_by_role("button",name=button["label"],exact=True).click(timeout=2400)
            page.wait_for_timeout(180)
            continue
        if set(values)!=done or (spec.get("pdf_field") and not uploaded) or not form.evaluate("f=>f.checkValidity()"):
            if time.monotonic()-stable>3:raise Pause("manual")
            page.wait_for_timeout(140)
            continue
        if not final and (spec.get("application") or meta["buttons"]):
            if time.monotonic()-stable>2:raise Pause("manual")
            page.wait_for_timeout(140)
            continue
        recheck(page,form,spec,site,values,uploaded)
        return frame,form,button,values
    raise Pause("manual")


# Playwright pierces open shadow roots for these fixed CSS selectors.
READ_NODES=(
    'main,nav,article,aside,[role=main],[role=navigation],[role=region],[role=dialog],table,'
    '[data-automation-id=jobPostingPage],'
    'h1,h2,h3,h4,h5,h6,[role=heading],a[href],button,input,select,textarea,'
    '[contenteditable=true],[role=button],[role=combobox],[role=textbox],[role=searchbox],'
    '[role=listbox],[role=radio],[role=checkbox],[role=switch],[role=tab],'
    '[aria-busy=true],progress,[role=progressbar],[role=status],[role=alert]'
)
READ_INFO="""nodes=>{"""+READ_LABELS+r"""
    const headings=[],landmarks=[],controls=[],links=[],actions=[],status=[],tables=[];
    let busy=false,main='',workday=false;
    for(const x of nodes) {
        if(x.matches('[data-automation-id=jobPostingPage]'))workday=true;
        if(!visible(x))continue;
        const role=x.getAttribute('role');
        const disabled=x.matches(':disabled,[aria-disabled=true]')||!!x.closest('[aria-disabled=true]');
        if(x.matches('[aria-busy=true],progress:not([value]),[role=progressbar]:not([aria-valuenow])') ||
            (x.localName==='progress' && x.value<x.max))busy=true;
        if(!main && x.matches('main,[role=main]'))main=clean(x.innerText,1200);
        if(x.localName==='table' && tables.length<4) {
            const headers=Array.from(x.querySelectorAll('th:not([scope=row])')).filter(visible)
                .slice(0,10).map(y=>clean(y.innerText,60));
            if(headers.length)tables.push({label:caption(x)||clean(x.caption?.innerText),headers});
        }
        if(x.matches('[role=status],[role=alert]') && status.length<4 && clean(x.innerText))
            status.push(clean(x.innerText,160));
        if(x.matches('h1,h2,h3,h4,h5,h6,[role=heading]') && headings.length<24) {
            const level=Number(x.getAttribute('aria-level')||x.tagName[1]);
            const text=nameOf(x);
            if(text)headings.push({level:level>=1 && level<=6 ? level : 2,text});
        }
        if(x.matches('main,nav,aside,article,[role=region],[role=navigation],[role=main],[role=dialog]')
            && landmarks.length<12)landmarks.push({role:clean(role||x.localName,30),label:caption(x)});
        const button=x.matches('button,[role=button],input[type=submit],input[type=button],input[type=reset]');
        if(button || x.matches('a[href]')) {
            const label=nameOf(x);
            if(actions.length<10 && /^(apply|apply manually|sign in|create account|next|save and continue|review|submit|submit application)$/i.test(label))
                actions.push(label);
            if(x.matches('a[href]') && !button && !disabled && label && links.length<320 &&
                !x.matches('[download],[ping],[data-method],[data-turbo-method],[rel~=external]') &&
                Array.from(x.getClientRects()).some(r=>r.width && r.height) &&
                x.origin===location.origin && x.href.length<=450 && !x.search && !x.hash &&
                !x.username && !x.password && x.getAttribute('href').trim()) {
                const section=x.closest('article,li,section,tr');
                const context=section?.querySelector('h1,h2,h3,h4,[role=heading],th');
                const generic=/^(here|more|details|click here|read more|learn more|view( details)?)$/i.test(label);
                const title=generic && context ? clean(context.innerText+' — '+label) : label;
                links.push([x.href,title,!!x.closest('main,article,[role=main]'),clean(x.innerText)]);
            }
        }
        if(controls.length>=56 || x.matches('input[type=hidden],input[type=password],input[autocomplete=one-time-code]'))continue;
        if(!button && !x.matches('input,select,textarea,[contenteditable=true],[role=combobox],[role=textbox],'
            +'[role=searchbox],[role=listbox],[role=radio],[role=checkbox],[role=switch],[role=tab]'))continue;
        const type=clean(role||x.type||'textbox',32);
        const field={name:clean(x.getAttribute('data-automation-id')||x.name||x.id,80),type,
            label:(button && !role) || ['button','tab','radio','checkbox','switch'].includes(role) ? nameOf(x) : fieldLabel(x),
            required:x.required===true||x.getAttribute('aria-required')==='true'};
        if(disabled)field.disabled=true;
        if(x.readOnly||x.getAttribute('aria-readonly')==='true')field.readonly=true;
        const group=x.closest('fieldset')?.querySelector('legend');
        if(group)field.group=clean(group.innerText);
        if(x.localName==='select')field.options=Array.from(x.options).slice(0,8).map(y=>clean(y.label,50));
        controls.push(field);
    }
    return {headings,landmarks,controls,links,actions,status,busy,tables,main,workday,
        scripted:!!document.querySelector("iframe,script:not([type='application/ld+json'])")};
}"""


# Preserve the public job reader's broader link pairs (including mailto and
# application references). These are never used to authorize a follow step.
JOB_LINKS="""anchors=>{"""+READ_LABELS+"""
    const pairs=[],seen=new Set();
    for(const x of anchors) {
        if((x.origin!==location.origin && x.protocol!=='mailto:') || !x.href || x.href.length>450 ||
            x.search || x.hash || x.username || x.password || !visible(x) ||
            x.matches('[download],[aria-disabled=true]'))continue;
        const label=clean(x.innerText,90)||nameOf(x).slice(0,90);
        const key=JSON.stringify([x.href,label]);
        if(!label || seen.has(key))continue;
        seen.add(key);
        pairs.push([x.href,label]);
        if(pairs.length===80)break;
    }
    return pairs;
}"""


def read_info(page,site,visited,*,docs=False):
    frames=[f.locator(READ_NODES).evaluate_all(READ_INFO) for f in visible_frames(page,site)]
    def collect(key,limit):
        return [item for frame in frames for item in frame[key]][:limit]
    controls=collect("controls",56)
    actions=collect("actions",10)
    fields=[{k:c[k] for k in ("name","type","label","required")} for c in controls
            if c["type"] not in ("button","submit","reset","tab")][:40]
    workday=site.endswith(".myworkdayjobs.com") or any(f["workday"] for f in frames)
    links={}
    for url,label,_,text in sorted(collect("links",640),key=lambda link:not link[2]):
        if (url not in visited and read_url(site,url,docs=docs) and not unsafe_read(label+" "+text)):
            links.setdefault(url,label)
        if len(links)>=32:break
    info=dict(headings=collect("headings",24),landmarks=collect("landmarks",12),controls=controls,
              status=collect("status",4),navigation=dict(visited=visited,links=list(links.items())))
    if tables:=collect("tables",4):info["tables"]=tables
    if frames[0]["main"]:info["main_text"]=frames[0]["main"]
    if workday or (fields and actions):
        info["workflow"]=dict(platform="workday" if workday else "web",fields=fields,actions=actions)
    return info,any(f["busy"] for f in frames),any(f["scripted"] for f in frames)


def inspect_read(page,site,url,visited,strict,*,navigate=True,docs=False):
    """Wait for hydration and a stable view, including late controls in existing forms."""
    if navigate:page.goto(url,wait_until="domcontentloaded",timeout=16000)
    started=since=time.monotonic()
    previous=None
    while True:
        page.wait_for_timeout(200)
        try:
            summary=check_page(page,site)
            current=page.url
            if strict and current!=url:raise Pause("manual")
            # Do not send query strings or fragments from client-side navigation to callers.
            clean=current.split("?",1)[0].split("#",1)[0][:450]
            info,busy,scripted=read_info(page,site,visited+[clean],docs=docs)
            if current!=page.url:
                if time.monotonic()-started>=6:raise Pause("manual")
                continue
            now=time.monotonic()
            signature=(current,summary[:4200],info)
            if signature!=previous:
                since=now
                previous=signature
            pending=busy or any(BUSY.search(s) for s in info["status"]) or bool(re.search(
                r"\b(?:please wait|loading(?: (?:application|results|data|content))?)[. …]*$",summary,re.I))
            empty=not (summary or info["controls"] or info["headings"] or info["navigation"]["links"])
            # A shell can sit unchanged while timers load the actual form.
            ready=not (pending or empty) and (not scripted or (now-started>=3.2 and now-since>=0.6))
            if ready or now-started>=6:
                found=[meta for _,_,meta in forms(page,site,reading=True)]
                summary=check_page(page,site)
                if current!=page.url:raise Pause("manual")
                if summary[:4200]!=signature[1]:
                    if time.monotonic()-started<6:continue
                    ready=False
                if not ready:info["navigation"]["links"]=[]
                if info.get("main_text","") in summary[:4200]:info.pop("main_text",None)
                info.update(url=clean,title=page.title()[:180],text=summary[:4200],forms=found,
                            settled=ready,truncated=len(summary)>4200)
                return info
        except PlaywrightError:
            # The frame can detach or lose its execution context during hydration.
            if time.monotonic()-started>=6 or page.is_closed():raise
            previous=None


def workday_gate(page,site):
    """Return fixed categories only. Never export page text, values, or credentials."""
    if not page.url.startswith(site+"/"):return "unavailable"
    if page.locator('iframe[src*="captcha" i]:visible,[data-sitekey]:visible,iframe[title*="challenge" i]:visible').count():
        return "challenge"
    if page.locator('input[autocomplete=one-time-code]:visible').count():return "verification"
    passwords=page.locator('input[type=password]:visible').count()
    if passwords==1:return "sign_in"
    if passwords!=2 or page.get_by_role("button",name="Create Account",exact=True).count()!=1:
        return "unknown"
    checks=page.locator('input[type=checkbox],[role=checkbox]:visible')
    if checks.count():
        text=page.locator("body").inner_text(timeout=2000)
        if re.search(r"(?i)consent|agree|privacy|terms",text):return "signup_consent"
        return "signup_review"
    return "signup"


def account_screen(page,site,url):
    """Wait through a dynamic Workday shell without entering or submitting data."""
    page.goto(url,wait_until="domcontentloaded",timeout=16000)
    deadline=time.monotonic()+3
    previous=None
    since=time.monotonic()
    while True:
        try:
            check_page(page,site)
            current="unknown"
        except Pause as pause:
            if str(pause)!="login":raise
            current=workday_gate(page,site)
        now=time.monotonic()
        if current in ("challenge","verification","signup_consent","unavailable"):return current
        if current!=previous:
            since=now
            previous=current
        # A password field can render ahead of consent controls.
        if current!="unknown" and now-since>=1.1:return current
        if now>=deadline:return "unknown"
        page.wait_for_timeout(150)


def main(spec):
    follow=read_path(spec)
    tour=spec.get('tour') is True
    if tour:
        if set(spec)!={'tour','origin','state','public','url'} or not spec['public'] or spec['state']!={'cookies':[],'origins':[]}:
            raise Pause('manual')
        follow=True
    site=spec["origin"]
    destination=None
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,args=["--disable-background-networking"])
        ctx=browser.new_context(storage_state=spec["state"],service_workers="block",accept_downloads=False)
        page=ctx.new_page()
        page.set_default_timeout(6500)
        private_fields=[False]
        submitted_frame=None
        def route(r):
            nonlocal destination
            req=r.request
            if follow:
                # Do not let redirects, popups or a scripted navigation choose
                # the next document. Subresources still use the host broker.
                if (req.method!="GET" or req.post_data_buffer or not read_url(site,req.url,docs=tour)
                    or req.resource_type not in ("document","stylesheet","script","fetch","xhr")):
                    r.abort()
                    return
                try:
                    frame=req.frame
                except PlaywrightError:
                    r.abort()
                    return
                if frame.page!=page or (req.is_navigation_request() and frame==page.main_frame
                                        and req.url!=destination):
                    r.abort()
                    return
                if req.is_navigation_request() and frame==page.main_frame:
                    destination=None
            if (private_fields[0] and req.method=="GET") or (req.method=="POST" and req.frame!=submitted_frame):
                r.abort()
                return
            if req.resource_type in ("media","image","font") or req.method not in ("GET","POST"):
                r.abort()
                return
            print(json.dumps({"request":dict(url=req.url,method=req.method,resource=req.resource_type,
                  main=req.is_navigation_request() and req.frame.parent_frame is None,headers=req.all_headers(),
                  body=base64.b64encode(req.post_data_buffer or b"").decode())}),flush=True)
            response=json.loads(sys.stdin.readline())
            if response.get("deny") or (follow and 300<=response["status"]<400):
                r.abort()
                return
            r.fulfill(status=response["status"],headers=response["headers"],body=base64.b64decode(response["body"]))
        ctx.route("**/*",route)
        if tour:
            target=spec['url']
            previous=None
            query=None
            for _ in range(32):
                if not read_url(site,target,docs=True):raise Pause("manual")
                if previous is not None and page.url!=previous['url']:raise Pause("manual")
                navigating=previous is None or target!=previous['url']
                if previous and navigating:
                    current,busy,_=read_info(page,site,[page.url],docs=True)
                    if (busy or not previous['settled'] or target not in dict(previous['navigation']['links'])
                        or dict(previous['navigation']['links'])[target]!=dict(current['navigation']['links']).get(target)):
                        raise Pause("manual")
                destination=target if navigating else None
                previous=inspect_read(page,site,target,[],True,navigate=navigating,docs=True)
                if query:
                    full=check_page(page,site)
                    if full[:4200]!=previous['text']:raise Pause("manual")
                    hit=re.search(re.escape(query),full,re.I)
                    previous.update(found=bool(hit),truncated=False,
                        text=full[max(0,hit.start()-180):hit.end()+320] if hit else "")
                if page.url!=target:raise Pause("manual")
                print(json.dumps({"result":previous}),flush=True)
                line=sys.stdin.readline()
                if not line:return
                command=json.loads(line)
                if command=={'close':True}:return
                query=command.pop('query',None)
                if query is not None and (not isinstance(query,str) or not 1<=len(query)<=100):raise Pause('manual')
                if set(command)!={'url'}:raise Pause("manual")
                target=command['url']
            return
        inline=bool(spec.get("application") and spec.get("inline"))
        history=None
        if spec.get("receipt_only"):
            open_page(page,site,spec["verify_url"])
            seen=wait_for_status(page,spec)
            print(json.dumps({"result":{"verified":seen},"state":ctx.storage_state()}),flush=True)
            return
        if spec.get("post") and not inline:
            history=ctx.new_page()
            open_page(history,site,spec["verify_url"])
            wait_for_status(history,spec,before=True)
        if spec.get("account_check") and spec.get("public") and not spec.get("post") and site.endswith(".myworkdayjobs.com"):
            gate=account_screen(page,site,spec["url"])
            print(json.dumps({"result":{"gate":gate}}),flush=True)
            browser.close()
            return
        if spec.get("post"):
            open_page(page,site,spec["url"])
            try:
                candidate_frame,form,button,values=prepare(page,spec,site,ACK,private_fields)
                if history and snapshot(history,history.main_frame,spec)!="empty":
                    raise Pause("manual")
            except Pause:
                raise
            except Exception:
                raise Pause("manual")
            # A page cannot send an approved POST on load or during field entry.
            print(json.dumps({"ready":True}),flush=True)
            if not json.loads(sys.stdin.readline()).get("ready"):
                raise Pause("manual")
            recheck(page,form,spec,site,values,bool(spec.get("pdf_field")))
            submitted_frame=candidate_frame
            with page.expect_response(lambda r:r.request.method=="POST" and r.url==spec["post"],timeout=10000) as submission:
                if button:
                    form.get_by_role("button",name=button["label"],exact=True).click(timeout=3500)
                else:
                    form.evaluate("f => f.requestSubmit()")
            private_fields[0]=False
            response=submission.value
            if not 200<=response.status<400:
                raise ValueError()
            if response.status<300:
                response.finished()
            if inline:
                # A JS handler may display its own success copy even when the
                # server declined the request. Require a positive response too.
                if not response.request.is_navigation_request():
                    body=response.text()
                    if DENIED.search(body) or not (ACK.search(body) or spec["expected"] in body):
                        raise ValueError()
                if (response.status not in (200,201) or response.request.frame!=submitted_frame or
                        not wait_for_status(page,spec,submitted_frame=submitted_frame)):
                    raise ValueError()
                print(json.dumps({"result":{"verified":True,"confirmation":"inline"},"state":ctx.storage_state()}),flush=True)
                return
            # Read in a fresh tab without interrupting the form's navigation.
            page=ctx.new_page()
            open_page(page,site,spec["verify_url"])
            if not wait_for_status(page,spec):
                raise ValueError()
            result={"verified":True}
        else:
            visited=[]
            for target in [spec["url"],*follow]:
                if visited and (not result["settled"] or target not in dict(result["navigation"]["links"])):
                    raise Pause("manual")
                destination=target
                try:
                    result=inspect_read(page,site,target,visited,bool(follow))
                except PlaywrightTimeout:
                    raise
                except PlaywrightError:
                    if follow:raise Pause("manual")
                    raise
                visited=result["navigation"]["visited"]
            workflow=result.get("workflow")
            if (workflow and workflow["platform"]=="workday" and not result["text"] and
                    not result["forms"] and not workflow["actions"] and not workflow["fields"]):
                # A public listing may expose the complete posting as JSON-LD even
                # when the interactive shell is unavailable. Never infer a form.
                posting=None
                if spec.get("public") and "/job/" in target and not target.endswith("/apply"):
                    posting=page.evaluate("""()=> {
                        const jobs=[];
                        for (const el of document.querySelectorAll('script[type="application/ld+json"]')) {
                            try {
                                const job=JSON.parse(el.textContent);
                                if(job['@type']!=='JobPosting'||!job.title||!job.description)continue;
                                const id=String(job.identifier?.value||'');
                                const suffix=location.pathname.split('/').pop().toLowerCase();
                                const key='_'+id.toLowerCase();
                                const offset=suffix.lastIndexOf(key);
                                if(!id || offset<0 || !/^(?:-[0-9]+)?$/.test(suffix.slice(offset+key.length)))continue;
                                const template=document.createElement('template');
                                template.innerHTML=String(job.description);
                                jobs.push({title:String(job.title).slice(0,180),text:(id+' '+job.title+' '+template.content.textContent).slice(0,4200)});
                            } catch {}
                        }
                        return jobs.length===1?jobs[0]:null;
                    }""")
                if not posting:raise Pause("manual")
                result.update(posting,read_only=True,listing_only=True)
            result["links"]=result["navigation"]["links"]
            if spec.get("public") or spec.get("job_listing"):
                result["links"]=page.locator("a[href]").evaluate_all(JOB_LINKS)
                # Separate outbound application references from the same-origin
                # controls used by the submitter. Discovery never navigates or posts.
                result["external_application_links"]=page.locator("a[href]:visible").evaluate_all(r"""links=>
                    [...new Set(links.filter(a=>a.origin!==location.origin && a.protocol==="https:"
                    && !a.search && !a.hash && !a.username && !a.password && !a.port
                    && a.href.length<=450 && a.pathname.length>1 &&
                    /^apply(?:\s+(?:now|online|for (?:this )?(?:job|role|position)))?$/i.test(
                        (a.innerText || a.getAttribute("aria-label") || "").trim()))
                    .map(a=>a.href))].slice(0,4)""")
                result["postings"]=page.evaluate("""()=>Array.from(document.querySelectorAll('script[type="application/ld+json"]')).slice(0,12).flatMap(s=>{
                    try {const d=JSON.parse(s.textContent);return (Array.isArray(d)?d:d['@graph']||[d]).filter(r=>r['@type']==='JobPosting')}
                    catch(e){return []}
                }).slice(0,2)""")
            status_links=page.locator("a[href]:visible").evaluate_all("""links => [...new Set(links.filter(a =>
                /^(my applications|view applications|application status|my job applications|candidate home)$/i.test(a.innerText.trim())
                && a.origin === location.origin && !a.search && !a.hash && !a.username && !a.password
            ).map(a=>a.href))]""")
            if len(status_links)==1 and status_links[0].startswith(site+"/"):
                result["application_status"]=status_links[0]
            if follow and page.url!=target:raise Pause("manual")
        print(json.dumps({"result":result,"state":ctx.storage_state()}),flush=True)
        browser.close()


if __name__=="__main__":
    try:
        main(json.loads(sys.stdin.readline()))
    except Pause as ex:
        print(json.dumps({"pause":str(ex)}),flush=True)
    except PlaywrightTimeout:
        print(json.dumps({"error":"timeout"}),flush=True)
    except PlaywrightError:
        print(json.dumps({"error":"navigation"}),flush=True)
    except Exception:
        print(json.dumps({"error":"Page could not be verified"}),flush=True)
