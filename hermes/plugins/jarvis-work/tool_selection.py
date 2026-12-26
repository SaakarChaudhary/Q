"""Local action ranking and bounded search for private Telegram turns."""
from collections import OrderedDict
from functools import lru_cache
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time

CATALOG = Path(__file__).with_name("composio-actions.json.gz")
PREFERENCES = Path.home()/".hermes/profiles/q/state/preferred-reads.json"
_MAX_PREFERENCES = 128
_TTL = 30*86400
_LOCK = threading.Lock()
_STORE_LOCK = threading.Lock()
_TURNS = OrderedDict()
_RECENT = OrderedDict()
_CONNECTION_TTL = 300
_HISTORY_TTL = 3600
_VERIFIED = {"observed","connected","recovered"}
_PUBLIC = re.compile(r"\b(?:globally|worldwide|publicly|global search|public (?:web|repos?|repositories|projects|search|github|data|issues|posts)|all of github|across (?:all of )?github|search the web|web search)\b", re.I)
_RESOURCE = re.compile(r"\b(?:repo(?:sitory|s|sitories)?|commits?|pull requests?|prs?)\b",re.I)
_LOOKUP = re.compile(r"\b(?:search|find|list|show|get|check|read|latest|last|recent|status|what|which|where|my|our|who|how many|count|look up|fetch|pull up|retrieve|display|unread)\b",re.I)
_WRITE = re.compile(r"\b(?:delete|create|remove|send|post|edit|publish|invite|upload|archive|submit|modify|assign|cancel|pay|transfer|grant|revoke|update the|update my)\b",re.I)
_READ_ACTION = re.compile(r"(?:^|_)(?:GET|LIST|FIND|SEARCH|FETCH|READ|RETRIEVE|DESCRIBE|LOOKUP|QUERY|ENUMERATE|VIEW|COUNT)(?:_|$)")
_SCOPE = re.compile(r"^(?:owner|repo|repository|workspace|team|project|org|organization|tenant|channel|group|folder|board|assignee|user|site|space|parent|account)(?:_?id|_?name|_?slug)?$",re.I)
_PAGE = re.compile(r"^(?:page|cursor|offset|after|before|start_at|page_token|next_page_token|pagetoken|next_cursor|startat)$",re.I)


@lru_cache(maxsize=1)
def catalog():
    try:
        with gzip.open(CATALOG,"rt") as f:
            return json.load(f)
    except (OSError,ValueError):
        return {}


# Keep the read vocabulary positive. LIST, VIEW and READ are also nouns in
# mutation names, so an embedded token alone is never evidence of a read.
_MUTATION = re.compile(
    r"^(?:COMMIT|CONNECT|DUPLICATE|SPLIT|CHANGE|ASSOCIATE|FOLLOW|UNFOLLOW|PIN|UNPIN|CLONE|"
    r"ACCEPT|DECLINE|ATTACH|DETACH|REORDER|DESTROY|APPLY|TOGGLE|MUTE|REPLY|FORWARD|UNARCHIVE)_|"
    r"(?:^|_)(?:CREATE|DELETE|REVOKE|SEND|WRITE|UPDATE|PATCH|PUBLISH|MODIFY|REMOVE|UPSERT|POST|"
    r"INSERT|EXECUTE|INVITE|PURCHASE|SUBMIT|ARCHIVE|TRANSFER|RESET|UPLOAD|CANCEL|ADD|SET|EDIT|"
    r"REPLACE|MARK|MOVE|COPY|MERGE(?!_REQUESTS?(?:_|$))|SHARE|GRANT|PAY|CHARGE|TRASH|RESTORE|SAVE|PUT|CLEAR|APPEND|"
    r"ENABLE|DISABLE|START|STOP|RUN|TRIGGER|SYNC|IMPORT|EXPORT|SUBSCRIBE|UNSUBSCRIBE|WATCH|"
    r"APPROVE|REJECT|JOIN|LEAVE|ACTIVATE|DEACTIVATE|GENERATE|REFRESH|RENAME|ASSIGN|UNASSIGN|"
    r"LOCK|UNLOCK|ROTATE|PASSWORDS?|SECRETS?|CREDENTIALS?|TOKENS?|KEYS?)(?:_|$)")
_IDENTITY = re.compile(r"(?:WHO_?AM_?I|GET_(?:THE_)?(?:CURRENT_USER|AUTHENTICATED_USER|ME|MY_PROFILE|MYSELF|MY_USER))$")
_OPEN_LISTS = {"GITHUB_LIST_REPOSITORIES","GITHUB_LIST_USERS","GITHUB_LIST_ORGANIZATIONS",
               "BITBUCKET_LIST_REPOSITORIES"}
_NOISE = set("a an the in at for on from of all what which where who is are i our my me please can you to get find check read list search show open last latest recent how many count by id with and this there do have".split())
_FILTERS = set("draft assigned starred archived deleted trash scheduled completed unread shared sent pinned watched received closed upcoming recent bulk incremental".split())
_ALIASES = {"repo":"repository","pr":"pull","mr":"merge","dm":"message","doc":"document",
            "mail":"email","inbox":"email","todo":"task","org":"organization"}


def _word(word):
    if word.endswith("ies") and len(word)>3:
        word=word[:-3]+"y"
    elif word.endswith(("ches","shes","xes","sses")):
        word=word[:-2]
    elif len(word)>2 and word.endswith("s") and not word.endswith(("ss","us","is")):
        word=word[:-1]
    return _ALIASES.get(word,word)


def words(text):
    return {_word(w) for w in re.findall(r"[a-z0-9]+",text.lower())}


def _read(core):
    if _IDENTITY.fullmatch(core):
        return True
    verb=_READ_ACTION.search(core)
    if not verb or _MUTATION.search(core):
        return False
    # Some APIs use noun-first paths (EVENTS_LIST, ISSUES_LIST_FOR_...).
    return (verb.start()==0 or verb.end()==len(core) or
            core.startswith(("BATCH_","BULK_","TEAMS_","ISSUES_","FILES_","USERS_","CRM_","GLOBAL_")))


def _broad(action):
    action=action.replace(".","_")
    return (action in _OPEN_LISTS or re.search(r"(?:^|_)(?:PUBLIC|GLOBAL|WORLDWIDE)(?:_|$)",action)
            or action.startswith(("GITHUB_FIND_","GITHUB_SEARCH_")))


def _public(message):
    return bool(_PUBLIC.search(message) and not re.search(
        r"\b(?:my|our|private|internal|assigned to me|do not|don['’]t|without|avoid|never|no|not)\b",message,re.I))


def _intent(slug,message,vocabulary):
    """Resolve synonyms only when the toolkit lacks the user's own noun."""
    text=message.lower()
    if slug=="googlesuper":
        if re.search(r"\bgmail\b",text):
            text=re.sub(r"\b(?:messages|inbox)\b","emails",text)
        if "google calendar" in text and not words(text)&{"meeting","event"}:
            text=text.replace("google calendar","events")
        text=re.sub(r"\bgoogle (?:calendar|drive|workspace)\b","",text)
        text=re.sub(r"\bgmail\b","emails",text)
    if slug=="outlook":
        text=re.sub(r"\be?mail(s?)\b",r"message\1",text.replace("inbox","messages"))
    if slug=="notion":
        text=re.sub(r"\bdoc(?:ument)?(s?)\b",r"page\1",text)
    if slug=="slack":
        text=re.sub(r"\bchannel(s?)\b",r"conversation\1",text)
        if "workspace" in text:
            text=re.sub(r"\bmembers\b","users",text)
        if re.search(r"\bconversation\b|#\w+",text) and not re.search(r"\b(?:search|find|unread|thread)\b",text):
            text=re.sub(r"\bmessages\b","history",text)
    text=re.sub(r"\bpr(s?)\b",r"pull request\1",text)
    text=re.sub(r"\bmr(s?)\b",r"merge request\1",text)
    if "repository" in words(text) and re.search(r"\b(?:latest|last|recent|newest)\b",text):
        text=re.sub(r"\b(?:changes?|updates?)\b","commit",text)
    aliases={"ticket":"issue","issue":"ticket","meeting":"event","event":"meeting",
             "email":"message","message":"email","channel":"conversation",
             "task":"issue","story":"issue","document":"file" if "file" in vocabulary else "page",
             "folder":"directory","server":"guild"}
    terms=words(text)-words(slug)-_NOISE
    if "recent" in text.split():
        terms.add("recent")
    def resolve(word):
        if word in vocabulary:
            return word
        return aliases.get(word,word)
    # The object before "in/from/on..." is the target, the rest can scope it.
    # Preserve word order for compound resources (deal activities, issue comments).
    parts=re.split(r"\b(?:in|from|on|for|of|under|within|about|by|with)\b",text)
    target=None
    for part in parts:
        matches=[w for w in re.findall(r"[a-z0-9]+",part) if _word(w) in terms
                 and resolve(_word(w)) in vocabulary and _word(w) not in _FILTERS]
        if matches:
            target=matches[-1]
            break
    terms={resolve(w) for w in terms} & vocabulary
    if re.search(r"\b(?:how many|count|number of)\b",text):
        mode="count"
    elif re.search(r"\b(?:by id|id[: ]+\w+|[a-z]+-\d+)\b|#\d+",text):
        mode="detail"
    elif re.search(r"\b(?:find|search|look up|matching|containing|named)\b",text):
        mode="search"
    elif re.search(r"\b(?:list|all|latest|recent|last|open|unread|assigned)\b",text) or (
            target and target.endswith("s") and not target.endswith(("ss","us","is"))):
        mode="list"
    else:
        mode="detail"
    return mode,resolve(_word(target)) if target else None,terms


@lru_cache(maxsize=8)
def _read_catalog(slug,public,actions):
    """Cache only catalog metadata, keyed by exact actions and visibility."""
    prefix=slug.upper()+"_"
    app_words=words(slug)
    identities=[]
    reads=[]
    vocabulary=set()
    for action in actions:
        if not action.startswith(prefix):
            continue
        core=action[len(prefix):].replace(".","_")
        if not _read(core) or (not public and _broad(action)):
            continue
        if _IDENTITY.fullmatch(core):
            identities.append(action)
            continue
        tokens=words(core)-app_words-_NOISE
        vocabulary.update(tokens)
        reads.append((action,core,tokens))
    identity=min(identities,key=lambda a:(len(a),a),default=None)
    return reads,identity,vocabulary,app_words|_NOISE|_FILTERS


def _ranked(slug,message,actions):
    """Return scored reads, a separate identity probe, and a query-free intent."""
    reads,identity,vocabulary,ignored=_read_catalog(slug,_public(message),tuple(actions))
    mode,target,terms=_intent(slug,message,vocabulary)
    candidates=[]
    for action,core,tokens in reads:
        if not target or target not in tokens:
            continue
        # Read the head noun, not an incidental parent or a nested attribute.
        head=re.split(r"_(?:FOR|FROM|IN|ON|OF|AT|WITH|BY|UNDER|USING|TO)_",core,maxsplit=1)[0]
        nouns=[w for w in head.lower().split("_") if _word(w) not in ignored
               and w!="paginated" and not _READ_ACTION.fullmatch(w.upper())]
        if not nouns:
            nouns=[w for w in core.lower().split("_") if _word(w) in terms]
        if not nouns:
            continue
        noun=nouns[-1]
        direct=_word(noun)==target
        if not direct and _word(noun) not in terms:
            continue
        search=bool(re.search(r"(?:^|_)(?:SEARCH|FIND|QUERY)(?:_|$)",core))
        listing=bool(re.match(r"(?:[A-Z0-9]+_)?LIST(?:_|$)",core) and not core.startswith("GET_"))
        many=bool(listing or re.search(r"_(?:MULTIPLE|ALL)_",core) or
                  (noun.endswith("s") and not noun.endswith(("ss","us","is"))))
        if "_BY_ID_" in core and core.endswith("_BY_ID_"+noun.upper().rstrip("S")):
            many=False
        count="COUNT" in core.split("_")
        score=20*direct+6*len(tokens & terms)-len(tokens-terms)
        fields=set(core.lower().split("_"))
        score-=9*len((fields-terms) & _FILTERS)
        if mode=="count" and count:
            score+=22
        elif count:
            score-=18
        elif search:
            score+=15 if mode=="search" else (5 if mode=="list" else -4)
        elif mode=="detail":
            score+=10 if not many else -6
        else:
            score+=9 if many else -7
            if listing:
                score+=3
            if core.startswith("GET_"+noun.upper()+"_") and many:
                score+=2
        if {"authenticated","current","my"} & fields:
            score+=6
        if re.search(r"^(?:LIST|GET)_(?:USER|MEMBERS|WORKSPACE)_",core):
            score+=2
        if core.startswith("LIST_ALL_"):
            score-=1
        if core.startswith("GET_ALL_") or core.endswith("_PAGINATED"):
            score+=2
        if "MULTIPLE" in core:
            score+=3
        if "_BY_ID_" in core and core.count("_BY_")>1:
            score-=5
        candidates.append((score,action))
    candidates.sort(key=lambda pair:(-pair[0],len(pair[1]),pair[1]))
    return candidates,identity,(mode,target,sorted(terms))


def _picks(candidates,identity,preferred=None):
    picks=[a for _,a in candidates[:4]]
    if preferred in picks:
        picks.remove(preferred)
        picks.insert(0,preferred)
    return picks+([identity] if identity else [])


def rank(slug,message,actions):
    candidates,identity,_=_ranked(slug,message,actions)
    return _picks(candidates,identity)


def _key(*parts):
    return hashlib.sha256(json.dumps(parts,sort_keys=True).encode()).hexdigest()


def _preferences():
    """Read at most one small file. Never create state just for a lookup."""
    try:
        with PREFERENCES.open("rb") as f:
            raw=f.read(65537)
        if len(raw)>65536:
            return {}
        entries=json.loads(raw)
        now=time.time()
        return {k:v for k,v in entries.items() if re.fullmatch(r"[a-f0-9]{64}",k)
                and isinstance(v,list) and len(v)==2 and isinstance(v[0],str)
                and re.fullmatch(r"[A-Z0-9_.]{1,200}",v[0]) and type(v[1]) is int
                and now-_TTL<v[1]<=now}
    except (OSError,ValueError,AttributeError,RecursionError):
        return {}


def _remember(key,action):
    if not re.fullmatch(r"[A-Z0-9_.]{1,200}",action):
        return False
    with _STORE_LOCK:
        entries=_preferences()
        entries.pop(key,None)
        entries[key]=[action,int(time.time())]
        entries=dict(list(entries.items())[-_MAX_PREFERENCES:])
        tmp=None
        try:
            PREFERENCES.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=PREFERENCES.parent,delete=False,mode="w") as f:
                tmp=Path(f.name)
                json.dump(entries,f,separators=(",",":"))
            os.replace(tmp,PREFERENCES)
            return True
        except OSError:
            if tmp:
                tmp.unlink(missing_ok=True)
            return False


def _binding_hash(chat,app,account):
    # Match work.key exactly. This component also runs standalone, without work.
    return hashlib.sha256(json.dumps((chat,app,account),ensure_ascii=False).encode()).hexdigest()


def connected(chat,app,account=None):
    """Remember verified IDs per chat and app. App-only callbacks cannot renew an ID."""
    key=(str(chat),app)
    with _LOCK:
        now=time.monotonic()
        previous,expiry=_RECENT.get(key,(None,0))
        if account is None and previous is not None and expiry>now:
            return
        _RECENT[key]=(account,now+_CONNECTION_TTL)
        _RECENT.move_to_end(key)
        while len(_RECENT)>256:
            _RECENT.popitem(last=False)


def _recent(chat,history):
    now=time.monotonic()
    with _LOCK:
        local={app:account for (owner,app),(account,expiry) in _RECENT.items()
               if owner==str(chat) and expiry>now}
    now=time.time()
    apps=set()
    bindings={}
    for row in history:
        stamp=row.get("verified_at",row.get("at"))
        if not row.get("app") or type(stamp) not in (int,float) or not 0<=now-stamp<=_HISTORY_TTL:
            continue
        app=row["app"]
        apps.add(app)
        if row.get("kind") in _VERIFIED and "binding_hash" in row:
            digest=row["binding_hash"]
            valid=isinstance(digest,str) and re.fullmatch("[0-9a-f]{64}",digest)
            bindings.setdefault(app,set()).add(digest if valid else None)
    for app,account in local.items():
        if account is not None:
            apps.add(app)
            bindings.setdefault(app,set()).add(_binding_hash(chat,app,account))
    if local and (bindings or not apps):
        apps.add(next(reversed(local)))
    return apps,local,bindings


def _account_hint(account):
    return " Use this verified connection ID for this app: "+str(account)


def begin(chat,anchor,message,*,app=None,account=None,history=()):
    """Preserve the original scope across model rounds. Store no raw query."""
    if not anchor or not isinstance(message,str):
        return ""
    token=(str(chat),str(anchor))
    pinned=None
    with _LOCK:
        old=_TURNS.get(token)
        if old and old["until"]>time.monotonic():
            if not app or old["account"] or (old["app"] and app!=old["app"]) or (
                    not account and (old["app"] or old["private"])):
                return old["hint"]
            if old["app"]:
                # Pin a newly verified connection without reinterpreting the
                # user's original request or resetting its search budget.
                digest=_binding_hash(chat,app,account)
                if old["binding"] and old["binding"]!=digest:
                    return old["hint"]
                old["account"]=account
                old["binding"]=digest
                old["hint"]+=_account_hint(account)
                pinned=old["hint"]
    if app and account is not None:
        connected(chat,app,account)
    if pinned is not None:
        return pinned
    index=catalog()
    public=_public(message)
    ambiguous=False
    relevant,local,bindings=_recent(chat,history)
    names=set(re.findall(r"[a-z][a-z0-9_-]*",message.lower()))
    if not app and (bindings or _LOOKUP.search(message) or _RESOURCE.search(message)):
        matches=(names.intersection(index) | names.intersection(bindings))-COMMON
        # Normalize multiword toolkit names without treating an arbitrary
        # common noun in the question as a service.
        pairs=re.findall(r"\b([a-z]+)\s+(?=([a-z]+)\b)",message.lower())
        for left,right in pairs:
            for alias in (left+"_"+right,left+right):
                if (alias in index or alias in bindings) and alias not in COMMON:
                    matches.difference_update((left,right))
                    matches.add(alias)
        if names.intersection({"gmail","googlesuper","googlecalendar","googledrive","googlesheets","googledocs"}) or re.search(r"\bgoogle (?:drive|docs|calendar|sheets|workspace|tasks|contacts|slides|forms|meet)\b",message,re.I):
            matches={a for a in matches if not a.startswith("google")}
            matches.add("googlesuper")
        if matches-{"threads"}:
            matches.discard("threads")
        followup=re.search(r"\b(there|that app|this app|that workspace)\b",message,re.I)
        if _RESOURCE.search(message) and not matches-{"git"} and "azure" not in names and not followup:
            matches={"github"}
        if len(matches)==1:
            app=matches.pop()
        elif matches.intersection(bindings):
            ambiguous=True
        elif not matches and followup:
            if len(relevant)==1:
                app=next(iter(relevant))
            elif len(relevant)>1:
                ambiguous=bool(bindings) or (not public and not _WRITE.search(message))
    # A fresh verification pins this turn. Inferred references require consensus
    # across the in-process callback and the shared activity ledger.
    expected={_binding_hash(chat,app,account)} if app and account is not None else bindings.get(app,set())
    if len(expected)>1 or None in expected:
        ambiguous=True
        app=None
    # Resolving a reference must not turn a non-lookup into a read-only turn.
    private=bool(app and not public and not _WRITE.search(message)
                 and (account or _RESOURCE.search(message) or _LOOKUP.search(message)))
    if account is None:
        account=local.get(app)
    hint=" Ask which app and account to use before continuing." if ambiguous else ""
    eligible=()
    intent=None
    if private:
        past=[{k:v for k,v in r.items() if k!="binding_hash"} for r in history if r.get("app")==app]
        if past:
            hint="\nRecent verified activity, Unix seconds (historical only, recheck current access and identity): "+json.dumps(past[:3])
        candidates,identity,intent=_ranked(app,message,index.get(app,[]))
        # A preference can only break a close contest between relevant reads.
        # Recheck eligibility against the current catalog on every turn.
        eligible=tuple(a for score,a in candidates[:4] if score>=candidates[0][0]-8)
        preferred=None
        if len(eligible)>1:
            preferred=_preferences().get(_key(str(chat),app,account,intent),[None])[0]
        picks=_picks(candidates,identity,preferred if preferred in eligible else None)
        hint+=("\nConnected app lookup: "+app+". Start inside the authenticated account. "
              "Resolve the current user, then their accessible workspaces or exact resource ID. "
              "Use the requested owner/workspace if supplied. If multiple matches remain ask which one. "
              "Use the exact action through COMPOSIO_MULTI_EXECUTE_TOOL, checking its schema and active account first. "
              "Use scoped listing before keyword search. An empty or failed result is inconclusive. "
              "After two attempts ask for the missing identifier. Keep private searches off the public web. "
              "Candidate slugs to verify: "+(", ".join(picks) or "discover a scoped read for this app."))
    if account and app:
        hint+=_account_hint(account)
    elif expected and app:
        hint+=" Verify the active "+app+" connection and specify its account on each action. Ask if uncertain."
    elif app=="googlesuper" and private:
        hint+=" Select the active mailbox explicitly using tools[i].account for each mail read."
    with _LOCK:
        _TURNS[token]=dict(until=time.monotonic()+900,hint=hint,app=app,private=private or ambiguous,
                           chat=chat,account=account,binding=next(iter(expected),None) if app else None,
                           attempts={},intent=intent,eligible=eligible)
        while len(_TURNS)>256:
            _TURNS.popitem(last=False)
    return hint


# Common English words that also happen to be toolkit names.
COMMON=set("about all google maps docs googlecalendar googlesuper gmail googlemaps googlesheets googledocs googledrive googletasks whatsapp strava hevy obsidian whoop app my me at in on work team tasks mail calendar notes time read open list find search get show check today now home here update latest last email post inbox project click page file code market chat link data box go one monday make new form base tables user people job jobs api".split())


_MULTI="COMPOSIO_MULTI_EXECUTE_TOOL"
_DISCOVERY={"COMPOSIO_SEARCH_TOOLS","COMPOSIO_GET_TOOL_SCHEMAS","COMPOSIO_GET_TOOL_SCHEMA"}
_MAIL_READS={"GOOGLESUPER_"+slug for slug in (
    "FETCH_EMAILS","FETCH_MESSAGE_BY_MESSAGE_ID","FETCH_MESSAGE_BY_THREAD_ID","GET_ATTACHMENT",
    "GET_PROFILE","GET_DRAFT","LIST_DRAFTS","LIST_THREADS","LIST_HISTORY","GET_LABEL","LIST_LABELS",
    "GET_FILTER","LIST_FILTERS","GET_AUTO_FORWARDING","LIST_FORWARDING_ADDRESSES","GET_VACATION_SETTINGS")}
_QUALIFIER=re.compile(r"(?:repo:[\w.-]+/[\w.-]+|(?:org|user|author|assignee):(?:[\w.-]+|@me))",re.I)
_GLOBAL=re.compile(r"(?:^|_)(?:GLOBAL|WORLDWIDE)(?:_|$)")


def _calls(name,args,*,bound=False):
    """Normalize direct actions and batches without mutating the caller's args."""
    action=name.upper().split("__")[-1]
    if not isinstance(args,dict):
        return []
    multi=action.endswith(_MULTI)
    if multi:
        calls=args.get("tools")
        if not isinstance(calls,list) or not 1<=len(calls)<=64:
            return []
    else:
        calls=[dict(tool_slug=action,arguments=args)]
    normalized=[]
    for item in calls:
        if not isinstance(item,dict):
            return []
        slug=item.get("tool_slug")
        params=item.get("arguments",{})
        if not isinstance(slug,str) or not re.fullmatch(r"[A-Za-z0-9_.]+",slug) or not isinstance(params,dict):
            return []
        accounts=[obj[k] for obj in (args,item,params) for k in ("account","connected_account_id")
                  if obj.get(k) is not None]
        if any(not isinstance(a,str) or not a.strip() or a!=accounts[0] for a in accounts):
            return []
        # Only tools[i].account selects the transport for a batched action.
        # Still reject contradictory selectors anywhere in the envelope.
        if bound or slug.upper().replace(".","_") in _MAIL_READS:
            account=(item if multi else args).get("account")
        else:
            account=accounts[0] if accounts else None
        normalized.append((slug.upper(),params,account))
    return normalized


def _qualifiers(params):
    # Only positive, whole filters in the actual query count. A quoted phrase,
    # an OR branch, a page token or an extra owner field cannot confine search.
    query=params.get("q") or params.get("query")
    if not isinstance(query,str) or (params.get("q") and params.get("query")):
        return []
    query=re.sub(r'"[^"]*"'," ",query)
    if re.search(r'["()\\]|\b(?:or|not)\b|\|\|',query,re.I):
        return []
    return sorted({part.lower() for part in query.split() if _QUALIFIER.fullmatch(part)})


def _scope(params):
    return {k.lower().replace("_",""):v for k,v in params.items()
            if isinstance(k,str) and (_SCOPE.fullmatch(k) or _PAGE.fullmatch(k))
            and type(v) in (str,int) and str(v).strip().lower() not in ("","*","all","any","global","public")}


def _check(state,action,params,account):
    """Shared, side-effect-free validation for dispatch and observation."""
    if action in _DISCOVERY:
        return
    action=action.replace(".","_")
    if action in _MAIL_READS and not account:
        return block("Select the active Google mailbox explicitly in each tool's account field.")
    if not state["private"] and not state["binding"]:
        return
    prefix=state["app"].upper()+"_"
    if not action.startswith(prefix):
        return block("This lookup belongs to "+state["app"]+". Use the correct toolkit or ask which app to use.")
    if state["binding"] and (not account or
            state["binding"]!=_binding_hash(state["chat"],state["app"],account)):
        return block("Use the verified connection for this app or confirm the intended account before continuing.")
    if not state["private"]:
        return  # Non-lookup actions still go through the normal approval policy.
    if not _read(action[len(prefix):]):
        return block("Use a verified read action for this lookup. Check its schema first.")
    if _broad(action):
        if action.startswith(("GITHUB_FIND_","GITHUB_SEARCH_")):
            if _qualifiers(params):
                return
        elif _GLOBAL.search(action) and not re.search(r"(?:^|_)PUBLIC(?:_|$)",action):
            if any(_SCOPE.fullmatch(k) and not k.startswith("account") for k in _scope(params)):
                return
        return block("This search would span public resources. Use the signed-in user's list or an exact owner/project filter.")


def guard(chat,anchor,name,args):
    # Hermes dispatches each wrapped tool through pre_tool_call again.
    name=str(name).lower()
    if name in ("tool_call","mcp_call"):
        return
    with _LOCK:
        state=_TURNS.get((str(chat),str(anchor)))
        if not state or state["until"]<=time.monotonic():
            return
        if state["private"] and name.split("__")[-1]=="web_search":
            return block("Use the connected app. Ask for the workspace or exact link if the resource is ambiguous.")
        if "composio" not in name:
            return
        if not state["app"] and state["private"]:
            return block(state["hint"])
        if not state["private"] and not state["binding"]:
            # Even a message with no lookup cues may trigger a private mailbox read.
            tools=args.get("tools") if isinstance(args,dict) else None
            actions=[name.split("__")[-1]]
            if isinstance(tools,list):
                actions.extend(t.get("tool_slug") for t in tools if isinstance(t,dict))
            if not any(str(a).upper().replace(".","_") in _MAIL_READS for a in actions):
                return
        calls=_calls(name,args,bound=bool(state["binding"]))
        if not calls:
            return block("Use explicit connector actions, one connection and structured arguments.")
        attempts=state["attempts"].copy()
        for action,params,account in calls:
            decision=_check(state,action,params,account)
            if decision:
                return decision
            if not state["private"]:
                continue
            if action=="COMPOSIO_SEARCH_TOOLS":
                group=("discovery",state["app"])
            elif re.search(r"_(?:FIND|SEARCH|QUERY|LIST)(?:_|$)",action):
                scope=_scope(params)
                if action.startswith("GITHUB_"):
                    scope["qualifiers"]=_qualifiers(params)
                group=(action if "LIST" in action.split("_") else "search",_key(account,scope))
            else:
                continue
            attempts[group]=attempts.get(group,0)+1
            if attempts[group]>2 or len(attempts)>64:
                return block("Stop repeating this search. Use an exact resource ID or ask one question about the missing account, workspace or resource.")
        state["attempts"]=attempts


_FAILURES=("error","errors","isError","is_error","partial","truncated","unavailable",
           "failed","failed_count","failure_count","has_error","q_recovery")
_FLAGS=("ok","successful","success")
_SUCCESS={"","success","successful","ok","completed","200"}
_METADATA={"count","total","total_count","total_results","next","next_cursor","cursor","page",
           "page_size","next_page_token","has_more","status","status_code","message","metadata",
           "log_id","request_id","session_id","tool_slug","index","account","connected_account_id"}


def _clean(obj):
    return (isinstance(obj,dict) and not any(obj.get(k) for k in _FAILURES)
            and all(obj.get(k,True) is True for k in _FLAGS)
            and str(obj.get("status","")).lower() in _SUCCESS
            and str(obj.get("status_code",200))=="200")


_WRAPPED=re.compile(r"<untrusted_tool_result(?:\s+[^<>]*)?>(.*?)</untrusted_tool_result>",re.S)


def _decode(value):
    """Only peel complete wrappers and JSON values, never search prose for JSON."""
    for _ in range(4):
        if not isinstance(value,str):
            return value
        if len(value)>150000:
            return
        text=value.strip()
        wrapped=_WRAPPED.fullmatch(text)
        value=wrapped[1] if wrapped else json.loads(text)
    return value if not isinstance(value,str) else None


def _envelope(value):
    # Hermes may serialize the MCP result more than once. Traverse only
    # transport fields, checking outer failures before accepting inner success.
    for _ in range(5):
        obj=_decode(value)
        if not _clean(obj):
            return
        if "structuredContent" in obj:
            value=obj["structuredContent"]
        elif "data" in obj or "results" in obj:
            return obj
        elif "result" in obj:
            value=obj["result"]
        elif "content" in obj:
            content=obj["content"]
            if not isinstance(content,list) or len(content)!=1 or not _clean(content[0]):
                return
            value=content[0].get("text")
        else:
            return


def _records(data,depth=0):
    """Require actual rows or a resource identifier, never counts or a success banner."""
    if depth>5:
        return False
    if isinstance(data,list):
        return any(isinstance(row,dict) and _records(row,depth+1) for row in data[:20])
    if (not isinstance(data,dict) or any(data.get(k) for k in _FAILURES)
            or any(data.get(k,True) is not True for k in _FLAGS)
            or str(data.get("status","")).lower() in ("error","failed","denied","partial","truncated")
            or str(data.get("status_code",200))!="200"):
        return False
    if any(type(data.get(k)) in (str,int) and str(data[k]).strip()
           for k in ("id","key","sha","uuid","gid","name","title","url","subject","login","ts")):
        return True
    return any(_records(value,depth+1) for k,value in data.items()
               if k not in _METADATA and isinstance(value,(dict,list)))


def _outcomes(result,multi,calls):
    result=_envelope(result)
    if not result:
        return
    if multi:
        payload=_decode(result.get("data",result))
        if not _clean(payload):
            return
        rows=_decode(payload.get("results"))
        if not isinstance(rows,list) or len(rows)!=len(calls):
            return
    else:
        rows=[result]
    for i,(row,(action,_,account)) in enumerate(zip(rows,calls)):
        if not _clean(row) or row.get("index",i)!=i:
            return
        response=_envelope(row.get("response",row))
        if not _clean(response):
            return
        # Multiple results must identify each action. A singleton may be
        # positional, as in google_super.Google.run.
        if len(rows)>1 and not (row.get("tool_slug") or response.get("tool_slug")):
            return
        for obj in (row,response):
            if str(obj.get("tool_slug",action)).upper()!=action:
                return
            if any(obj.get(k) and obj[k]!=account for k in ("account","connected_account_id")):
                return
        if not any(response.get(k) is True for k in _FLAGS) or not _records(_decode(response.get("data"))):
            return
    return True


def observe(chat,anchor,tool_name,args,result,status=""):
    """Optionally remember a single verified, relevant read. Never execute a tool.

    Call from recovery_hint for the private origin with the original result.
    Returns True only after saving a preference. Ignore the return in the hook.
    """
    if "composio" not in str(tool_name).lower() or str(status).lower() not in _SUCCESS:
        return False
    with _LOCK:
        state=_TURNS.get((str(chat),str(anchor)))
        if not state or state["until"]<=time.monotonic() or not state["private"] or not state["eligible"]:
            return False
    try:
        calls=_calls(tool_name,args,bound=bool(state["binding"]))
        if not calls or any(_check(state,*call) for call in calls):
            return False
        matches=[(a,account) for a,_,account in calls if a in state["eligible"]]
        if len(matches)!=1 or not _outcomes(result,tool_name.upper().endswith(_MULTI),calls):
            return False
        action,account=matches[0]
        return _remember(_key(str(chat),state["app"],account,state["intent"]),action)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return False


def block(message):
    return {"action":"block","message":message}
