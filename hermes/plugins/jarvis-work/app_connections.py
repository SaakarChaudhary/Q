"""Private Telegram app enrollment for Q's existing Composio router session."""
import asyncio
import copy
import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

COMMAND = re.compile(
    r"(?i)(?:hey[, ]+)?(?:q[, ]+)?(?:please )?"
    r"(?:(?:let['’]?s|let us|(?:can|could) (?:we|you)|would you|i (?:want|need) to|i['’]d like to) )?"
    r"(?:please )?(?:connect|link|enable|install|add|set up) "
    r"(?:(?:me )?to |with )?(?:my |the )?([\w .+-]{1,55}?)"
    r"(?: account| toolkit| integration)?(?: (?:to|in|on|via) (?:q|composio))?"
    r"(?:,? (?:please|for me))?[.!?]*"
)
READ = re.compile(r"(?i)(?:please )?(?:can you |could you )?(?:find|show|list|check|get|search|pull up|read)\b")
WORKSPACE = {"gmail","googlecalendar","googlesheets","googledrive","googledocs",
             "googlecontacts","googletasks","googleslides","googleforms","googlemeet","googleworkspace"}
# Keep ordinary chat off the network. Refresh the app directory only for explicit
# enrollment, then reuse its exact app names for subsequent lookup requests.
DIRECTORY = Path.home()/".hermes/profiles/q/state/composio-apps.json"
PENDING = {}
LOCK = asyncio.Lock()
# The scope of an app read is resolved before any model call. Follow-ups use
# verified delivery records, never links copied from an arbitrary chat.
BYLINE = re.compile(r"(?i)[, ]+(?:and |also )?(?:by (?:who|whom)|who (?:made|wrote|authored) (?:it|that|this)(?: commit)?|who (?:was|is) (?:the )?author)[?.! ]*$")
FOLLOW_COMMIT = re.compile(r"(?i)(?:(?:what(?:['’]?s| is| was)|show me|check|get) )?(?:the )?(?:last|latest|most recent) commit(?: (?:on|for|in) (?:it|that|this|that repo|the repo|this repo))?[?.! ]*")
FOLLOW_AUTHOR = re.compile(r"(?i)(?:and )?(?:who (?:made|wrote|authored) (?:that|it|this|the commit|that commit|this commit)|(?:by |and by )(?:whom|who)|who (?:was|is) (?:the )?author)[?.! ]*")
FOLLOW_LINK = re.compile(r"(?i)(?:(?:show|give|send) me )?(?:the )?(?:commit )?(?:link|sha|hash)(?: (?:to|for) (?:it|that|this|the commit))?[?.! ]*")


def followup(text):
    text=" ".join(text.strip().split())
    if FOLLOW_COMMIT.fullmatch(BYLINE.sub("",text)):
        return "latest"
    if FOLLOW_AUTHOR.fullmatch(text):
        return "author"
    if FOLLOW_LINK.fullmatch(text):
        return "reference"


def reference_answer(kind,evidence):
    resource=evidence["resource"]
    version=evidence["version"]
    if kind=="author":
        if not evidence["author"]:
            return
        return f'{resource} · {version[:7]} was authored by @{evidence["author"]}.'
    if kind=="reference":
        return f"{resource} · {version[:7]}\nhttps://github.com/{resource}/commit/{version}"



def key(name):
    return re.sub(r"[^a-z0-9]", "", name.casefold())


def latest_repo(text):
    text = BYLINE.sub("",text)
    repo = r"(?P<repo>(?:[a-z0-9-]+/)?[a-z0-9_][a-z0-9_.-]{0,99})"
    prefix = r"(?:(?:what(?:['’]?s| is| was)|show me|get|check) )?(?:the )?"
    change = r"(?:last|latest|most recent) (?:update|commit|change)"
    article = r"(?:(?:my|the) )?(?:github )?"
    full_ref = r"(?:https://github\.com/)?(?P<slug>[a-z0-9-]+/[a-z0-9_][a-z0-9_.-]{0,99})/?(?:#[a-z0-9_-]+)?"
    direct = re.fullmatch(rf"{prefix}{change} (?:on|in|for|to) {full_ref}",text.rstrip("?.!"),re.I)
    if direct:
        return direct["slug"]
    for pattern in (
        rf"(?:on|in|for) {article}{repo} (?:repo|repository)[, ]+{prefix}{change}",
        rf"{prefix}{change} (?:on|in|for|to) {article}{repo} (?:repo|repository)",
        rf"{prefix}{change} (?:on|in|for|to) {article}(?:repo|repository) {repo}",
    ):
        match = re.fullmatch(pattern, text.rstrip("?.!"), re.I)
        if match and match["repo"].lower() not in {"my","the","a","this","that","github"}:
            return match["repo"]


def latest_commit(router, repo, *, on_verified=None, evidence=None):
    def read(slug, **arguments):
        result = router.request(router.path+"/execute","POST",dict(tool_slug=slug,arguments=arguments))
        if result.get("error"):
            raise ValueError("GitHub read failed")
        return result["data"]
    owner, _, name = repo.rpartition("/")
    if not owner:
        owner = read("GITHUB_GET_THE_AUTHENTICATED_USER")["login"]
    try:
        commits = read("GITHUB_LIST_COMMITS",owner=owner,repo=name,per_page=1)["commits"]
    except (ValueError, HTTPError, KeyError):
        return f"I couldn't read {owner}/{name}. If it's under another owner, send owner/repo."
    if not commits:
        return f"GitHub returned no commits for {owner}/{name}."
    item = commits[0]
    sha = item["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}",sha):
        raise ValueError("Invalid commit ID")
    if not re.fullmatch(r"[A-Za-z0-9-]+",owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+",name):
        raise ValueError("Invalid repository name")
    subject = (item["commit"]["message"][:200].splitlines() or ["Untitled commit"])[0]
    login = (item.get("author") or {}).get("login") or ""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", login):
        login = ""
    if evidence is not None:
        evidence.update(app="github", resource=owner+"/"+name,version=sha,author=login)
    byline=" · @"+login if login else ""
    if on_verified:
        on_verified(owner,name)
    date = item["commit"]["committer"]["date"][:10]
    if not login:
        author_name=(item["commit"].get("author") or {}).get("name") or ""
        if re.fullmatch(r"[\w .’'-]{1,65}",author_name):
            byline=" · "+author_name
    return f"{owner}/{name}{byline} · {date} UTC\n{subject}\nhttps://github.com/{owner}/{name}/commit/{sha}"


_CAPABILITIES = re.compile(
    r"(?i)(?:what can (?:you|q) do (?:with|on|in)|what (?:do you|does q) support (?:in|for)|"
    r"what (?:tools|actions) (?:are available|can you use) (?:in|for|on)|"
    r"what can (?:you|q) use) ([a-z0-9][a-z0-9 _+.-]{1,48})[?!]*")
_ACCOUNT = re.compile(
    r"(?i)(?:which|what|what['’]?s) (?:the |my )?([a-z0-9][a-z0-9 _+.-]{1,48}?) "
    r"(?:account|username|login)(?: (?:is )?(?:connected|linked|signed in|active|are you using))?[?.!/]*")
_READ_PROFILE = ("GET_THE_AUTHENTICATED_USER","GET_CURRENT_USER","GET_MY_PROFILE")
_SAMPLES = (
    ("LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER", "list your repositories"),
    ("LIST_COMMITS","check commits"), ("LIST_PULL_REQUESTS","review pull requests"),
    ("LIST_LINEAR_ISSUES","list issues"), ("SEARCH_ISSUES","find issues"),
    ("LIST_CONVERSATIONS","list channels"), ("SEARCH_MESSAGES","search messages"),
    ("LIST_DEALS","review deals"), ("LIST_INVOICES","check invoices"),
    ("LIST_FILES_IN_FOLDER","list files in a folder"), ("LIST_MESSAGES","list messages"),
    ("LIST_PROJECTS","list projects"), ("GET_MULTIPLE_PROJECTS","review projects"),
    ("LIST_ORDERS","check orders"), ("LIST_CONTACTS","find contacts"),
    ("FETCH_EMAILS","check your inbox"), ("EVENTS_LIST","check calendar events"),
    ("LIST_BOARDS","list boards"), ("GET_PROJECTS_IN_A_TEAM","find team projects"),
    ("GET_FILE","read a file"), ("GET_CURRENT_USER","check the connected account"),
)


def app_question(text):
    for mode,pattern in (("capabilities",_CAPABILITIES),("identity",_ACCOUNT)):
        match=pattern.fullmatch(text)
        if not match:
            continue
        name=key(match[1])
        if name in WORKSPACE:
            return ("capabilities","googlesuper") if mode=="capabilities" else None
        slug=directory().get(name)
        if slug and re.fullmatch(r"[a-z0-9_-]+",slug):
            return mode,slug


def capabilities(slug,actions):
    """Only describe actions present in the local catalog, without claiming access."""
    available=set(actions)
    prefix=slug.upper()+"_"
    examples=[label for action,label in _SAMPLES if prefix+action in available][:3]
    if not examples:
        return
    tasks=examples[0] if len(examples)==1 else ", ".join(examples[:-1])+" and "+examples[-1]
    return f"With {slug.replace('_',' ')} access, I can {tasks}. Which would you like me to check?"


def profile_name(router,slug,actions):
    """Use only a provider's current-user read. Never return the profile payload."""
    action=next((slug.upper()+"_"+suffix for suffix in _READ_PROFILE
                 if slug.upper()+"_"+suffix in actions),None)
    if not action:
        return
    result=router.request(router.path+"/execute","POST",dict(tool_slug=action,arguments={}))
    if result.get("error"):
        return
    profile=result.get("data")
    if not isinstance(profile,dict):
        return
    for field in ("login","username","displayName","name"):
        value=profile.get(field)
        if isinstance(value,str) and re.fullmatch(r"[\w .’'-]{1,65}",value):
            return f"{slug.replace('_',' ')} is connected as {value}."


def command(text):
    text = re.sub(r"[^\S\n]+", " ", text.strip())
    auth=re.fullmatch(r"(?i)(?:please )?(?:connect|link|sign in to|log in to|login to|let me (?:sign|log) in to) (?:my )?(x|twitter|google)(?: account)?[.!]?",text)
    if auth:return "connect","twitter" if auth[1].lower() in ("x","twitter") else "googlesuper"
    question = app_question(text)
    if question:
        return question
    repo = latest_repo(text)
    if repo:
        return "commit",repo
    if re.fullmatch(r"(?i)(?:show |list )?(?:my )?connected (?:apps|toolkits)[?.!]*", text):
        return "list", ""
    cancel = re.fullmatch(r"(?i)cancel (?:connecting |sign-in for )?([\w .+-]+?) (?:connection|sign-in)",text)
    if cancel:
        return "cancel",cancel[1]
    match = COMMAND.fullmatch(text)
    if match:
        name = match[1].strip()
        if re.search(r"(?i)\b(?:and|then|instead of)\b",name):
            return
        if re.search(r"(?i)\b(?:add|install|set up) ",text) and not re.search(
                r"(?i)\b(?:toolkit|integration|composio|to q)\b",text):
            if key(name) not in directory():
                return
        return "connect", name
    if not READ.match(text) or len(text)>350 or re.search(
        r"(?i)[;\n]|\b(?:then|and|send|create|post|delete|update|pay|submit|invite|cancel|edit|remove|publish)\b",text
    ):
        return
    # A narrow, single-app read can wait for consent before its first dispatch.
    match = re.fullmatch(
        r"(?i)(?:my |me |me my |the )?(?:(?:open|recent|latest|assigned|unread|active) )?"
        r"([\w.+-]+) (?:issues|tickets|tasks|projects|notifications|messages|channels|repositories|repos|boards|documents|files|playlists|pull requests|events|orders|contacts|leads|deals|pages|comments|workspaces)[?.!]*",
        text[READ.match(text).end():].strip())
    if not match:
        match=re.search(r"(?i)\b(?:in|on|from) ([\w.+-]+)[?.!]*$",text)
    if match:
        name=key(match[1])
        if name in WORKSPACE or name in {"whatsapp","notion","obsidian","whoop","hevy","strava","googlesuper"}:
            return
        if name in directory() and len(name)>2 and name not in {"today","work","home","mail","calendar","time","now","here","team","tasks","notes","email","inbox"}:
            return "read",name


@lru_cache(maxsize=2)
def _load_directory(path,mtime,size):
    return json.loads(path.read_text())


def directory():
    try:
        info=DIRECTORY.stat()
        return _load_directory(DIRECTORY,info.st_mtime_ns,info.st_size)
    except (OSError,ValueError):
        return {}


class Router:
    def __init__(self):
        conf=Path(os.environ.get("Q_GOOGLE_ENV","/etc/hermes/.env")).read_text()
        values={k:v.strip().strip("'\042") for k,v in re.findall(r"(?m)^(COMPOSIO_(?:API_KEY|MCP_URL))=(.*)$",conf)}
        self.key=values["COMPOSIO_API_KEY"]
        url=urlsplit(values["COMPOSIO_MCP_URL"])
        match=re.fullmatch(r"/tool_router/(?:v3/)?(trs_[\w-]+)/mcp/?",url.path)
        if url.scheme!="https" or url.hostname not in {"backend.composio.dev","app.composio.dev"} or not match:
            raise ValueError("Unsupported Composio endpoint")
        self.path="tool_router/session/"+match[1]

    def request(self,path,method="GET",body=None):
        req=Request("https://backend.composio.dev/api/v3.1/"+path,
                    headers={"x-api-key":self.key,"Content-Type":"application/json"},
                    data=json.dumps(body).encode() if body is not None else None,method=method)
        with urlopen(req,timeout=10) as response:
            return json.load(response)

    def refresh(self):
        from urllib.parse import quote
        import tempfile
        names={}
        path="toolkits?limit=1000"
        while True:
            page=self.request(path)
            for item in page["items"]:
                slug=item["slug"]
                if not re.fullmatch(r"[a-z0-9_-]+",slug) or item.get("is_local_toolkit"):
                    continue
                for name in {key(slug),key(item["name"])}:
                    if name:
                        names[name]=slug if names.get(name,slug)==slug else None
            if not page.get("next_cursor"):
                break
            path="toolkits?limit=1000&cursor="+quote(page["next_cursor"],safe="")
        DIRECTORY.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        with tempfile.NamedTemporaryFile("w",dir=DIRECTORY.parent,delete=False) as f:
            json.dump(names,f)
        os.replace(f.name,DIRECTORY)
        return names

    def enable(self,slug):
        for attempt in range(3):
            session=self.request(self.path)
            config=session["config"].get("toolkits") or {}
            if not config:
                return
            if set(config)!={"enabled"} or not isinstance(config["enabled"],list):
                raise ValueError("Custom access policy")
            if slug in config["enabled"]:
                return
            try:
                self.request(self.path,"PATCH",{
                    "expected_config_version":session["config_version"],
                    "toolkits":{"enable":config["enabled"]+[slug]}})
            except HTTPError as exc:
                exc.close()
                if exc.code==409 and attempt<2:
                    continue
                raise
            updated=self.request(self.path)["config"]["toolkits"]["enabled"]
            if not set(config["enabled"]+[slug]).issubset(updated):
                raise ValueError("Toolkit change unverified")
            return

    def info(self,slug):
        items=self.request(self.path+"/toolkits?toolkits="+slug)["items"]
        return next(t for t in items if t["slug"]==slug)

    def link(self,slug):
        data=self.request(self.path+"/link","POST",{"toolkit":slug})
        url=data["redirect_url"]
        if not re.fullmatch(r"https://(?:[a-z0-9-]+\.)*composio\.(?:dev|app)/[^\s<>]+",url):
            raise ValueError("Unexpected link host")
        return url,data.get("connected_account_id")

    def connected(self):
        from urllib.parse import quote
        path=self.path+"/toolkits"
        names=[]
        while True:
            page=self.request(path)
            for app in page["items"]:
                if (app.get("connected_account") or {}).get("status")=="ACTIVE":
                    names.append(app["name"])
            if not page.get("next_cursor"):
                break
            path=self.path+"/toolkits?cursor="+quote(page["next_cursor"],safe="")
        return sorted(set(names))


async def wait_for_link(router,slug,name,expected,adapter,event,owner,on_connected=None,record=None,requested_at=None):
    chat=str(event.source.chat_id)
    started=time.monotonic()
    delay=5
    while time.monotonic()-started<600:
        await asyncio.sleep(delay)
        delay=min(30,delay+5)
        if owner()!=chat:
            return
        try:
            info=await asyncio.to_thread(router.info,slug)
        except Exception:
            continue
        account=info.get("connected_account") or {}
        if not expected or account.get("status")!="ACTIVE" or account.get("id")!=expected:
            continue
        if record and expected and account.get("id")==expected:
            await asyncio.to_thread(record,chat,slug,event.message_id,"connected",expected,started=requested_at)
        if on_connected:
            on_connected(chat,slug,expected)
        if PENDING[slug]["read"]:
            # The model never saw this request before consent. Submit it once
            # through Hermes so normal permissions and message routing apply.
            followup=copy.copy(PENDING[slug]["read"])
            followup._q_connected_app=slug
            followup._q_account=account.get("id")
            await adapter.handle_message(followup)
            if getattr(followup,"_gateway_accepted",None) is False:
                await adapter.send(chat,f"{name} connected. Check the pending lookup in this chat.",reply_to=str(event.message_id))
        else:
            await adapter.send(chat,f"{name} is connected.",reply_to=str(event.message_id))
        return
    if record:
        await asyncio.to_thread(record,chat,slug,event.message_id,"closed",None)
    await adapter.send(chat,f"I couldn't confirm {name} yet. Say “connect {name}” to check again.",reply_to=str(event.message_id))


async def handle(intent,event,adapter,owner,*,on_connected=None,record=None):
    mode,requested=intent
    chat=str(event.source.chat_id)
    if chat!=owner() or not chat.isdigit() or not str(event.message_id).isdigit():
        return "This needs the owner's private chat."
    router=Router()
    # A long OAuth request must not serialize unrelated read-only queries.
    if mode=="commit":
        def verified(repo_owner, name):
            if record:
                record(chat,"github",event.message_id,"repository",repo_owner,
                       resource=repo_owner+"/"+name)
        evidence={}
        try:
            text=await asyncio.wait_for(asyncio.to_thread(
                latest_commit,router,requested,on_verified=verified,evidence=evidence),timeout=8)
        except (ValueError,OSError,KeyError,TypeError,asyncio.TimeoutError):
            return "I couldn't verify the latest GitHub commit. Check connected apps or say “connect GitHub”."
        if evidence:
            event._q_read_evidence=evidence
        return text
    if mode=="list":
        names=await asyncio.wait_for(asyncio.to_thread(router.connected),timeout=8)
        return "Connected through Composio: "+", ".join(names) if names else "I found no active Composio connections for Q."
    async with LOCK:
        name=key(requested)
        apps=directory()
        if mode=="connect" and name not in ("googlesuper","twitter") and (name not in apps or not DIRECTORY.exists() or time.time()-DIRECTORY.stat().st_mtime>86400):
            apps=await asyncio.to_thread(router.refresh)
        slug=name if name in ("twitter","googlesuper") else "googlesuper" if name in WORKSPACE else apps.get(name)
        if not slug:
            return "I couldn't match that to one Composio app. What's the exact app name?" if mode=="connect" else None
        if mode=="cancel":
            pending=PENDING.pop(slug,None)
            if pending:
                pending["task"].cancel()
                if record:
                    await asyncio.to_thread(record,chat,slug,pending["anchor"],"closed",None)
                return "I stopped waiting for that sign-in. The link may still work until it expires."
            return "There’s no pending sign-in for that app."
        if slug in PENDING:
            if mode=="read":
                if PENDING[slug]["read"] and PENDING[slug]["read"].text!=event.text:
                    return "Finish the first sign-in before starting another lookup for this app."
                PENDING[slug]["read"]=event
            return "I'm still waiting for that sign-in. Use the link I sent above."
        if slug=="twitter":
            info=await asyncio.to_thread(router.info,slug)
            config=(await asyncio.to_thread(router.request,router.path))["config"]
            if (info.get("connected_account") or {}).get("status")!="ACTIVE" and not (config.get("auth_configs") or {}).get("twitter") and not ((info.get("connected_account") or {}).get("auth_config") or {}).get("id"):
                return "X needs a developer app linked to Q in Composio first. Your Google sign-in won’t grant X API access. Public checks can continue."
        await asyncio.to_thread(router.enable,slug)
        info=await asyncio.to_thread(router.info,slug)
        display=info["name"]
        if info.get("is_no_auth") or (info.get("connected_account") or {}).get("status")=="ACTIVE":
            if record and not info.get("is_no_auth"):
                await asyncio.to_thread(record,chat,slug,event.message_id,"observed",info["connected_account"].get("id"))
            if on_connected:
                on_connected(chat,slug,(info.get("connected_account") or {}).get("id"))
            if mode=="read":
                event._q_connected_app=slug
                event._q_account=(info.get("connected_account") or {}).get("id")
                return None
            return f"{display} is available without sign-in." if info.get("is_no_auth") else f"{display} is already connected."
        if slug!="twitter" and not info.get("composio_managed_auth_schemes"):
            return f"{display} needs a custom authorization setup. I couldn't start a managed sign-in."
        if not getattr(adapter,"_bot",None):
            return "I couldn't reach the private Telegram bot. Try again in a moment."
        requested_at=int(time.time())
        url,expected=await asyncio.to_thread(router.link,slug)
        if not isinstance(expected,str) or not expected:
            return "Composio didn't identify the account for this link. I couldn’t verify sign-in."
        # Send the one-time URL directly, outside the model and reply-memory index.
        result=await adapter._bot.send_message(chat_id=int(chat),text=f"Sign in to {display} in your browser. Approve any passkey prompt on your device.",
            reply_markup={"inline_keyboard":[[{"text":"Sign in to "+display,"url":url}]]},
            reply_to_message_id=int(event.message_id),disable_web_page_preview=True)
        if not getattr(result,"message_id",None):
            return "I couldn't confirm delivery of the sign-in link. Ask me to connect again."
        if record and expected:
            await asyncio.to_thread(record,chat,slug,event.message_id,"requested",expected,started=requested_at)
        task=asyncio.create_task(wait_for_link(router,slug,display,expected,adapter,event,owner,on_connected,record,requested_at))
        PENDING[slug]={"task":task,"anchor":event.message_id,"read":event if mode=="read" else None}
        def finished(done):
            if PENDING.get(slug,{}).get("task") is done:
                PENDING.pop(slug,None)
            if not done.cancelled() and done.exception():
                import logging
                logging.getLogger(__name__).warning("App sign-in follow-up failed (%s)",type(done.exception()).__name__)
        task.add_done_callback(finished)
        return ""
