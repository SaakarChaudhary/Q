"""Public vacancy discovery. No credentials, private queries, cookies or submissions."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import html
import re
import time
from urllib.parse import urlsplit

HOSTS={"lever":"api.lever.co","greenhouse":"boards-api.greenhouse.io","ashby":"api.ashbyhq.com"}
UUID=r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
TENANT=r"[A-Za-z0-9][A-Za-z0-9_-]{1,59}"
TTL=3600


def schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS public_boards(
      provider TEXT,tenant TEXT,seen INTEGER,checked INTEGER DEFAULT 0,due INTEGER DEFAULT 0,
      state TEXT DEFAULT 'new',PRIMARY KEY(provider,tenant));
    CREATE TABLE IF NOT EXISTS public_roles(
      provider TEXT,tenant TEXT,url TEXT,title TEXT,location TEXT,salary TEXT,expires INTEGER,
      PRIMARY KEY(provider,tenant,url));
    CREATE TABLE IF NOT EXISTS public_role_details(
      url TEXT PRIMARY KEY,checked INTEGER,state TEXT,signals TEXT);
    CREATE TABLE IF NOT EXISTS board_scans(
      task TEXT PRIMARY KEY,revision INTEGER,checked INTEGER);
    CREATE INDEX IF NOT EXISTS board_scan_time ON board_scans(checked);
    """)


def board(url):
    if not isinstance(url,str) or len(url)>1000:return
    hit=re.fullmatch(r"https://(jobs\.lever\.co|jobs\.ashbyhq\.com|(?:job-)?boards(?:\.eu|\.anz)?\.greenhouse\.io)/("
                     +TENANT+r")(?:/[^?#\s\\]*)?(?:[?#][^\s]*)?",url)
    if not hit or hit[2].lower() in {"img","static","assets","jobs","api","embed"}:return
    provider={"jobs.lever.co":"lever","jobs.ashbyhq.com":"ashby"}.get(hit[1],"greenhouse")
    return provider,hit[2]


def observe(w,links):
    """Remember only the provider and public board slug from a search result URL."""
    boards={key for url in links if (key:=board(url))}
    if not boards:return 0
    with w.db() as c:
        now=int(time.time())
        c.executemany("""INSERT INTO public_boards(provider,tenant,seen) VALUES(?,?,?)
            ON CONFLICT(provider,tenant) DO UPDATE SET seen=excluded.seen""",
            [(*key,now) for key in sorted(boards)[:20]])
    return len(boards)


def salary(provider,j):
    """Preserve published ranges, never guess a missing period or combine tiers."""
    if provider=="greenhouse":
        ranges=j.get("pay_input_ranges") or []
        if len(ranges)!=1 or not isinstance(ranges[0],dict):return
        lo,hi,unit=(ranges[0].get(k) for k in ("min_cents","max_cents","currency_type"))
        if (type(lo)!=int or type(hi)!=int or not 0<lo<=hi<1e13
                or not isinstance(unit,str) or not re.fullmatch("[A-Z]{3}",unit)):return
        return dict(min=lo/100,max=hi/100,currency=unit,period="unverified")
    if provider=="lever":
        band=j.get("salaryRange") or {}
        if band.get("interval") not in ("per-year","year","yearly"):return
        lo,hi,unit=band.get("min"),band.get("max"),band.get("currency")
    elif provider=="ashby":
        ranges=[p for p in (j.get("compensation") or {}).get("summaryComponents",[])
                if p.get("compensationType")=="Salary" and p.get("interval")=="1 YEAR"]
        if len(ranges)!=1:return
        lo,hi,unit=(ranges[0].get(k) for k in ("minValue","maxValue","currencyCode"))
    else:return
    if (type(lo) in (float,int) and type(hi) in (float,int) and 0<lo<=hi<1e11
            and isinstance(unit,str) and re.fullmatch("[A-Z]{3}",unit)):
        return dict(min=lo,max=hi,currency=unit,period="year")


def listing(provider,tenant,j,now):
    if not isinstance(j,dict) or j.get("isListed") is False:return
    if provider=="lever":
        url=j.get("hostedUrl")
        place=(j.get("categories") or {}).get("location")
        title=j.get("text")
    elif provider=="ashby":
        url,place,title=j.get("jobUrl"),j.get("location"),j.get("title")
    else:
        url,place,title=j.get("absolute_url"),(j.get("location") or {}).get("name"),j.get("title")
    if board(url)!=(provider,tenant) or not isinstance(title,str) or not title.strip():return
    path=urlsplit(url).path.rstrip("/")
    suffix=r"jobs/[0-9]{3,16}" if provider=="greenhouse" else UUID
    if not re.fullmatch("/"+re.escape(tenant)+"/"+suffix,path):return
    if provider=="greenhouse" and str(j.get("id"))!=path.rsplit("/",1)[1]:return
    url=url.split("?")[0].split("#")[0].rstrip("/")
    expires=now+TTL
    if j.get("application_deadline"):
        limit=datetime.fromisoformat(j["application_deadline"].replace("Z","+00:00"))
        if not limit.tzinfo or limit.timestamp()<=now:return
        expires=min(expires,int(limit.timestamp()))
    place=" ".join((place or "").split())[:125]
    if j.get("workplaceType","").casefold()=="remote" and "remote" not in place.casefold():
        place+=" · Remote"
    title=" ".join(title.split())[:155]
    if re.search(r"@|://|[\u202a-\u202e\u2066-\u2069]",title+place):return
    return (provider,tenant,url,title,place,json.dumps(salary(provider,j)),expires)


def read(w,key,now):
    provider,tenant=key
    try:
        if not re.fullmatch(TENANT,tenant) or provider not in HOSTS:return key,"invalid",[]
        origin="https://"+HOSTS[provider]
        path={"lever":"/v0/postings/"+tenant+"?mode=json&limit=100",
              "greenhouse":"/v1/boards/"+tenant+"/jobs",
              "ashby":"/posting-api/job-board/"+tenant+"?includeCompensation=true"}[provider]
        response=w.site.request(origin,dict(url=origin+path,headers={},method="GET"),b"")
        if response["status"] in (401,403,404):return key,"denied",[]
        if response["status"]==429:return key,"limited",[]
        if response["status"]!=200:return key,"unavailable",[]
        if "json" not in response["headers"].get("content-type","").lower():return key,"invalid",[]
        data=json.loads(base64.b64decode(response["body"],validate=True))
        jobs=data if provider=="lever" else data["jobs"]
        if not isinstance(jobs,list):return key,"invalid",[]
        rows=[]
        for j in jobs[:1000]:
            try:item=listing(provider,tenant,j,now)
            except (ValueError,TypeError,AttributeError,OverflowError):continue
            if item:rows.append(item)
        partial=(len(jobs)>1000 or (provider=="lever" and len(jobs)>=100) or len(rows)<len(jobs))
        state="partial" if partial else "ok"
        return key,state,rows
    except Exception:
        return key,"unavailable",[]


def refresh(w,now,limit=9):
    with w.db() as c:
        c.execute("DELETE FROM public_boards WHERE seen<?",(now-30*86400,))
        c.execute("DELETE FROM public_roles WHERE expires<=?",(now,))
        c.execute("DELETE FROM public_role_details WHERE checked<=?",(now-86400,))
        batch=list(map(tuple,c.execute("""SELECT provider,tenant FROM public_boards WHERE due<=?
             ORDER BY checked,seen DESC,tenant LIMIT ?""",(now,limit))))
        c.executemany("UPDATE public_boards SET due=? WHERE provider=? AND tenant=?",
                      [(now+90,*key) for key in batch])
    if not batch:return
    with ThreadPoolExecutor(max_workers=3) as pool:
        for key,state,rows in pool.map(lambda k:read(w,k,now),batch):
            delay={"denied":86400,"limited":7200,"unavailable":900,"invalid":7200}.get(state,TTL-300)
            with w.db() as c:
                if not c.execute("""UPDATE public_boards SET state=?,checked=?,due=?
                    WHERE provider=? AND tenant=? AND due=?""",(state,now,now+delay,*key,now+90)).rowcount:
                    continue
                c.execute("DELETE FROM public_roles WHERE provider=? AND tenant=?",key)
                c.executemany("INSERT OR IGNORE INTO public_roles VALUES(?,?,?,?,?,?,?)",rows)


def fresh(state,checked,now):
    ttl={"denied":86400,"limited":7200,"failed":900,"reading":60}.get(state,TTL)
    return checked is not None and 0<=now-checked<ttl


def role_detail(w,item,now):
    """Inspect a few high-ranked public postings for evidence absent from summary feeds."""
    url=item["url"]
    key=board(url)
    if not key or key!=(item["provider"],item["board"]):return {}
    provider,tenant=key
    code=urlsplit(url).path.rsplit("/",1)[-1]
    with w.db() as c:
        board_state=c.execute("SELECT state,due FROM public_boards WHERE provider=? AND tenant=?",key).fetchone()
        if board_state and board_state["state"] in ("denied","limited") and board_state["due"]>now:
            return dict(detail=board_state["state"])
        prior=c.execute("SELECT checked,state,signals FROM public_role_details WHERE url=?",(url,)).fetchone()
        if prior and fresh(prior[1],prior[0],now):
            return dict(detail=prior[1],**json.loads(prior[2]))
        if provider=="greenhouse" and re.fullmatch("[0-9]{3,16}",code):
            path=f"/v1/boards/{tenant}/jobs/{code}?pay_transparency=true"
        elif provider=="lever" and re.fullmatch(UUID,code):
            path=f"/v0/postings/{tenant}/{code}?mode=json"
        else:return {}
        c.execute("INSERT OR REPLACE INTO public_role_details VALUES(?,?,'reading','{}')",(url,now))
    origin="https://"+HOSTS[provider]
    signals={}
    state="failed"
    try:
        resp=w.site.request(origin,dict(url=origin+path,method="GET",headers={}),b"")
        if resp["status"] in (401,403):state="denied"
        elif resp["status"]==429:state="limited"
        elif resp["status"] in (404,410):state="closed"
        elif resp["status"]==200 and "json" in resp["headers"].get("content-type","").lower():
            data=json.loads(base64.b64decode(resp["body"],validate=True))
            row=listing(provider,tenant,data,now)
            if row and row[2]==url and row[3]==item["title"]:
                raw=(data.get("content") or data.get("descriptionPlain") or "")+" "+(data.get("additionalPlain") or "")
                description=" ".join(re.sub(r"<[^>]+>"," ",html.unescape(raw)).split())
                pay=re.findall(r"(?i)(?:₹|INR|Rs\.?)\s*[\d,.]+(?:\s*(?:L|lakhs?))?\s*(?:–|—|-|to)\s*(?:₹|INR|Rs\.?)?\s*[\d,.]+(?:\s*(?:LPA|lakhs?|L|per annum))?|\b\d{1,2}\s*(?:–|—|-|to)\s*\d{1,2}\s*(?:LPA|lakhs?)\b",description)
                years=re.findall(r"(?i)\b\d{1,2}(?:\s*(?:-|–|to)\s*\d{1,2})?\+?\s+years?\b",description)
                if pay:signals["pay_mentions"]=list(dict.fromkeys(pay))[:3]
                if years:signals["experience_mentions"]=list(dict.fromkeys(years))[:3]
                band=json.loads(row[5])
                if band:signals["salary"]=band
                state="ok"
            else:state="mismatch"
    except Exception:
        state="failed"
    with w.db() as c:
        if state in ("limited","denied"):
            c.execute("UPDATE public_boards SET state=?,due=max(due,?) WHERE provider=? AND tenant=?",
                      (state,now+(86400 if state=="denied" else 7200),*key))
        c.execute("UPDATE public_role_details SET state=?,signals=? WHERE url=? AND checked=? AND state='reading'",
                  (state,json.dumps(signals),url,now))
    return dict(detail=state,**signals)


def words(text):
    tokens=set(re.findall(r"[a-z0-9]{2,}",text.casefold()))
    return {re.sub(r"^(engineer|develop|analy|design|manag|consult)\w*$",r"\1",t) for t in tokens}


def markets(query):
    """Narrow public reads when the owner supplied explicit geographic alternatives."""
    marker=query.rfind('{"roles":')
    if marker>=0:
        try:
            locations=json.loads(query[marker:])["locations"]
            if isinstance(locations,list) and all(isinstance(x,str) for x in locations):
                return locations
        except (KeyError,TypeError,ValueError):pass
    match=re.search(r"(?:^|[.;:]\s*|\bin\s+)([\w '-]{2,48}?)\s+or\s+(?:explicitly\s+)?"
                    r"(?:fully\s+)?remote\s+(?:from|in|within)\s+([\w '-]{2,45}?)(?=$|[.,;!?]|\s+(?:and|with|pay|for)\b)",
                    query,re.I)
    if not match:return []
    city=re.split(r"\s+in\s+",match[1],flags=re.I)[-1].strip()
    return [city,"Remote, "+match[2].strip()]


def market_matches(allowed,place):
    if not allowed:return True
    tokens=" ".join(re.findall(r"\w+",place.casefold()))
    def contains(name):
        phrase=" ".join(re.findall(r"\w+",name.casefold()))
        return bool(phrase) and (" "+phrase+" ") in (" "+tokens+" ")
    for area in allowed:
        remote=re.fullmatch(r"(?:fully )?remote(?:[, ]+(?:(?:in|from) )?([^()]+?))?(?: \(fully remote only\))?",area.strip(),re.I)
        if remote:
            if (contains("remote") and not contains("hybrid") and not contains("not remote")
                    and (not remote[1] or contains(remote[1]) or contains("worldwide"))):
                return True
        elif contains(area.partition(",")[0]):return True
    return False


def ranked_roles(w,query,now):
    terms=words(query)-set("the and for with role roles jobs apply have from job work are current your one or applications application employer available only resume personal limited time need hiring".split())
    allowed=markets(query)
    ranked=[]
    with w.db(readonly=True) as c:
        coverage=dict(c.execute("SELECT state,count(*) FROM public_boards GROUP BY state"))
        held=set(map(tuple,c.execute("SELECT provider,tenant FROM public_boards WHERE state IN ('denied','limited') AND due>?",(now,))))
        for row in c.execute("""SELECT r.*,d.checked,d.state,d.signals FROM public_roles r
                LEFT JOIN public_role_details d USING(url) WHERE r.expires>?""",(now,)):
            if (row["provider"],row["tenant"]) in held or not market_matches(allowed,row["location"]):continue
            valid=fresh(row["state"],row["checked"],now)
            if valid and row["state"] in ("closed","mismatch"):continue
            title,where=words(row["title"]),words(row["location"])
            overlap=terms & title
            if not overlap:continue
            if {"data","analy"}<=terms and not (title & {"data","analy","bi","etl","warehouse","sql","databricks"}):continue
            band=json.loads(row["salary"])
            score=len(overlap)*3+len(terms & where)*2+int(bool(band))
            if not (where & terms):score-=3
            if "remote" in terms and "remote" in where and (where-{"remote","only","fully"}):
                if not (where & terms)-{"remote","only","fully"}:score-=7
            if not (title-{"engineer","develop","analyst","senior","lead","manager","associate","specialist","head","principal","staff","ii","iii","intern"}) & terms:
                score-=3
            if score<=0:continue
            detail=dict(detail=row["state"],**json.loads(row["signals"])) if valid else {}
            candidate=dict(board=row["tenant"],provider=row["provider"],url=row["url"],
                           title=row["title"],location=row["location"],salary=band)
            candidate.update(detail)
            ranked.append((score,row["checked"] or 0,candidate))
        shortlist=[]
        for score,checked,item in sorted(ranked,key=lambda x:(-x[0],x[2]["url"])):
            if w.continuity.seen(c,item["url"]) or w.SECRET.search(item["title"]+item["location"]):continue
            shortlist.append((score,checked,item))
            if len(shortlist)>=160:break
    return coverage,shortlist


def inspect_next(w,ranked,now,cap):
    # Share the detail cache across goals. Prefer never-read openings over
    # revisiting the first page. Each tenant gets one slot before its second.
    candidates=[]
    per_board={}
    for score,checked,item in sorted(ranked,key=lambda row:row[1]):
        if item.get("detail") or item["provider"]=="ashby":continue
        key=item["provider"],item["board"]
        turn=per_board.get(key,0)
        per_board[key]=turn+1
        candidates.append((turn,checked,-score,item))
    selected=sorted(candidates,key=lambda x:x[:3])[:cap]
    if selected:
        group=[item for _,_,_,item in selected]
        with ThreadPoolExecutor(max_workers=3) as pool:
            for item,signals in zip(group,pool.map(lambda lead:role_detail(w,lead,now),group)):
                item.update(signals)
    return len(selected)


def search(w,query,*,now=None,inspect=False):
    """Rank locally. Leads require subsequent eligibility and destination checks."""
    now=int(time.time()) if now is None else now
    refresh(w,now)
    coverage,ranked=ranked_roles(w,query,now)
    if inspect:inspect_next(w,ranked,now,6)
    leads=[item for _,_,item in ranked if item.get("detail") not in ("mismatch","closed")]
    leads.sort(key=lambda x:(not bool(x["salary"] or x.get("pay_mentions")),
                             x.get("detail") in ("failed","limited","denied","reading")))
    return dict(coverage=coverage,leads=leads[:12],read_only=True,requires_verification=True)


def prefetch(w,*,now=None):
    """Idle work only. Do not claim a task, initiate a new search or change its schedule."""
    now=int(time.time()) if now is None else now
    with w.db() as c:
        c.execute("DELETE FROM board_scans WHERE checked<?",(now-86400,))
        row=c.execute("""SELECT w.id,w.revision,w.title,w.goal FROM work w JOIN goals g ON g.task=w.id
           JOIN parallel_goals p ON p.task=w.id LEFT JOIN board_scans b ON b.task=w.id
           WHERE w.origin='q' AND w.worker='q' AND w.chat=? AND w.kind='watch'
           AND w.status='waiting' AND w.due>? AND w.expires>? AND g.metric='applications'
           AND g.automatic=1 AND g.passes>0 AND NOT EXISTS(SELECT 1 FROM displayed_lists WHERE task=w.id)
           AND (b.checked IS NULL OR b.revision!=w.revision OR b.checked<=?)
           AND (EXISTS(SELECT 1 FROM public_roles WHERE expires>?) OR EXISTS(SELECT 1 FROM public_boards WHERE due<=?))
           AND (SELECT count(*) FROM goal_items i WHERE i.task=w.id
                AND i.stage IN ('confirmed','uncertain','submitted','sending'))<g.target
           ORDER BY coalesce(b.checked,0),w.due LIMIT 1""",
           (w.owner(),now+60,now+60,now-90,now,now)).fetchone()
        if not row:return 0
        c.execute("INSERT OR REPLACE INTO board_scans VALUES(?,?,?)",(row["id"],row["revision"],now))
    # Recover empty inventories and spread larger refreshes across idle ticks.
    refresh(w,now,limit=3)
    _,ranked=ranked_roles(w,row["title"]+" "+row["goal"],now)
    with w.db(readonly=True) as c:
        if not c.execute("""SELECT 1 FROM work WHERE id=? AND revision=? AND status='waiting'
                            AND due>? AND expires>?""",(row["id"],row["revision"],now+60,now+60)).fetchone():
            return 0
    return inspect_next(w,ranked,now,4)
