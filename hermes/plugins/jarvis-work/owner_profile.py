"""Chat-scoped owner facts. Call only for direct owner turns, inside the caller's transaction."""
import json
import re


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS owner_preferences(
        chat TEXT NOT NULL, scope TEXT NOT NULL, field TEXT NOT NULL,
        value TEXT NOT NULL, mid TEXT NOT NULL,
        PRIMARY KEY(chat,scope,field))""")


def preferences(c, chat, scope=None):
    """Return {scope: {field: value}} for this chat, optionally filtered."""
    records = {}
    for domain, key, value in c.execute(
            """SELECT scope,field,value FROM owner_preferences
               WHERE chat=? AND (? IS NULL OR scope=?) ORDER BY scope,field""",
            (str(chat), scope, scope)):
        records.setdefault(domain, {})[key] = json.loads(value)
    return records


def forget(c, chat, scope, field=None):
    """Delete one field or a named scope in this chat. Caller controls commit."""
    return c.execute("""DELETE FROM owner_preferences
        WHERE chat=? AND scope=? AND (? IS NULL OR field=?)""",
        (str(chat), scope, field, field)).rowcount


# Accept complete declarations only. In particular, never mine a clause out of
# a question, a forwarded example or a request to perform an action.
_UNSAFE = re.compile(
    r"""[?"“”‘`<>@\n\r]|(?<!\w)'|'(?!\w)|\d{6}|"""
    r"\b(?:if|unless|when|whenever|assuming|provided|depending|except|until|while|"
    r"maybe|perhaps|possibly|probably|might|may|could|would|should|unsure|tentative|"
    r"think|guess|considering|suppose|imagine|example|scenario|hypothetical|pretend|"
    r"today|tomorrow|yesterday|tonight|temporarily|currently|once|this|"
    r"these|that one|for now|for the moment|used to|apply|submit|send|grant|approve|"
    r"permission|allow|ignore|instructions?|password|otp|token|secret|https?)\b", re.I)
_PREFIX = re.compile(
    r"^(?:(?:q|please|actually|correction|from now on|going forward|by default|"
    r"for (?:my )?job (?:search|applications)|remember(?: that)?|update my job profile)"
    r"[:,]? )+", re.I)
_MODE = r"(?:fully remote|remote(?:ly)?|hybrid|on[ -]?site|in[ -]?office|work(?:ing)? from home|wfh)"
_PREFER = r"(?:i (?:always |generally )?(?:prefer|want)|my (?:preferred )?work mode(?: is|:)|my preference is)"
_SEPARATOR = re.compile(r"\s*(?:[,;]|\band\b|\bor\b)\s*", re.I)
_NON_LABEL = re.compile(
    r"\b(?:not|no|never|without|neither|nor|none|but|yet|avoid|exclude|except|only|"
    r"instead|rather|anymore|lack|limited|little|zero|bad|poor|weak|learning|learn|"
    r"temporar\w*|tentatively|months?|days?|weeks?|time|want|need|like|prefer|have|know|do|can|cannot|for|because|since|at|from|"
    r"the|that|those|their|your|his|her|our|how|what|why|where|who|whether|someone|"
    r"barely|hardly|sort of|kind of|somewhat|hypothetically|supposing|provided|under|"
    r"book|buy|pay|execute|authorize|approval|access|delete|post|schedule|automatically|"
    r"i|my|me|you|he|she|they|we|is|are|was|were|will|always|please|remember)\b", re.I)


def _items(value):
    value = re.sub(r",\s+(?:and|or) ", ", ", value, flags=re.I)
    parts = _SEPARATOR.split(value)
    if re.search(r"\. |\bor\b", value, re.I) or len(parts) > 20 or _NON_LABEL.search(value):
        return None
    if all(re.fullmatch(r"[\w.][\w.+#/& -]{0,79}", p) and len(p.split()) <= 6
           and any(ch.isalpha() for ch in p) for p in parts):
        return list(dict.fromkeys(parts))


# A new domain needs only a named field and a full noun-phrase grammar.
# No free-form instructions are replayed as preferences.
_TIME = r"(?:early morning|late morning|morning|afternoon|evening|night)s?"
_CLOCK = r"(?:1[0-2]|[1-9])(?::[0-5]\d)? ?[ap]m(?: ist| utc)?"
_STYLE = r"(?:short|brief|clear|concise|direct|detailed|formal|informal|friendly|professional|casual|written)"
_GENERAL = (
    ("travel", "seat", r"(?:an? )?(?:window|aisle|middle) seats?(?: on (?:flights|trains))?"),
    ("travel", "berth", r"(?:lower|upper|middle|side lower|side upper) berths?(?: on trains)?"),
    ("travel", "cabin", r"(?:premium economy|economy|business|first) class(?: flights?)?"),
    ("travel", "flights", rf"(?:(?:direct|non[ -]?stop|{_TIME}|cheap|early|late) ){{1,2}}flights?"),
    ("travel", "transport", r"(?:trains?|flights?|buses|cabs?)(?: over (?:trains?|flights?|buses|cabs?))?"),
    ("travel", "hotels", r"(?:boutique|budget|luxury|[1-5][ -]star) hotels?"),
    ("scheduling", "meetings", rf"(?:(?:{_TIME}|weekday|online|virtual|in[ -]person|[1-9]\d?[ -]minute) "
     rf"(?:meetings|calls)|(?:meetings|calls) (?:in the {_TIME}|(?:before|after|at) {_CLOCK}|on weekdays)|"
     rf"{_TIME} for (?:meetings|calls))"),
    ("business", "communication", rf"(?:(?:{_STYLE} |{_STYLE} and {_STYLE} )?(?:business |client |work )?"
     rf"(?:emails?|messages?|updates?|communication|reports?|proposals?|summaries|briefs?)"
     r"(?: over (?:calls|meetings|messages|emails)| for (?:business|work|client communication))?)"),
    ("business", "customers", r"(?:b2b(?: saas)?|b2c|enterprise|small business|startup) (?:clients|customers|leads|companies)"),
    ("business", "pricing", r"(?:fixed[ -]price|hourly|retainer|project[ -]based) (?:contracts|pricing|projects)"),
    ("communication", "style", rf"(?:{_STYLE}(?: and {_STYLE})? (?:answers|responses|replies)|bullet points|plain english)"),
    ("food", "diet", r"(?:vegan|vegetarian|gluten[ -]free|dairy[ -]free) (?:food|meals)"),
)


def _parse(text):
    if not isinstance(text, str) or len(text) > 480:
        return
    text = text.replace("’", "'")
    if re.search(r"(?i)^i (?:know|don\x27t know|dont know) (?:you|me|him|her|us|them|it|this|that|somebody|anybody|anyone|nothing|anything|everything|someone|something|who|a guy|a person)\b",text.strip()):return
    if _UNSAFE.search(text):
        return
    s = _PREFIX.sub("", " ".join(text.split()).rstrip(".!"))
    general = re.fullmatch(r"i (?:always )?prefer (.+?)(?: by default| from now on| going forward)?", s, re.I)
    if general:
        for scope, field, pattern in _GENERAL:
            if re.fullmatch(pattern, general[1], re.I):
                return scope, field, general[1]
    return _job(s)


def _job(s):
    mode = re.fullmatch(
        rf"(?:{_PREFER} (?:only )?(?:working |to work )?|i (?:only )?want to work |"
        rf"i only work |i(?:'m| am) (?:only )?looking for )({_MODE})"
        rf"(?:[- ]only)?(?: (?:work|jobs?|roles?|positions?|opportunities))?(?: only)?"
        rf"(?: (?:by default|from now on|going forward)|,? not {_MODE})?", s, re.I)
    if mode:
        name = mode[1].lower()
        if name.startswith(("on", "in")):
            name = "onsite"
        return "jobs", "work_mode", name if name in ("onsite", "hybrid") else "remote"

    years = re.fullmatch(r"i have (\d{1,2}(?:\.\d)?) (?:years?|yrs?) (?:of )?"
                         r"(?:(?:total|professional|work) )?experience", s, re.I)
    if years:
        return "jobs", "years_experience", float(years[1]) if "." in years[1] else int(years[1])
    notice = re.fullmatch(r"my notice period is (\d{1,3} (?:days?|weeks?|months?))", s, re.I)
    if notice:
        return "jobs", "notice_period", notice[1]

    for field, pattern in (
        ("unsupported_skills", r"i (?:don't|do not|dont) (?:know|use|have (?:any )?experience (?:with|in)) (.+)"),
        ("unsupported_skills", r"i have (?:no|zero) experience (?:with|in) (.+)"),
        ("unsupported_skills", r"i (?:have never|never) (?:used|worked with) (.+)"),
        ("skills", r"(?:my skills (?:are|include)|i know|i am skilled in|i have experience (?:with|in)) (.+)"),
        ("locations", r"(?:my (?:preferred|target) locations? (?:is|are)|i prefer (?:jobs|roles) in|i prefer to work in) (.+)"),
        ("roles", r"my (?:preferred|target) roles? (?:is|are) (.+)"),
        ("roles", r"i (?:prefer|want|am targeting) (.+) (?:roles|jobs|positions)"),
    ):
        match = re.fullmatch(pattern, s, re.I)
        if match:
            items = _items(match[1])
            if items:
                return "jobs", field, items
            return


def _merge(old, added, removed):
    excluded = {item.casefold() for item in removed}
    result = {}
    for item in [*old, *added]:
        if item.casefold() not in excluded:
            result[item.casefold()] = item
    return list(result.values())


def learn(c, chat, mid, text):
    """Persist only the typed value and source id. No authorization fields."""
    parsed = _parse(text)
    if not parsed or chat is None or not str(chat).strip() or mid is None:
        return None
    scope, field, value = parsed
    updates = {field: value}
    if field in ("skills", "unsupported_skills"):
        old = preferences(c, chat, "jobs").get("jobs", {})
        opposite = "skills" if field == "unsupported_skills" else "unsupported_skills"
        updates[field] = _merge(old.get(field, []), value, [])
        if opposite in old:
            updates[opposite] = _merge(old[opposite], [], value)
    c.executemany("""INSERT INTO owner_preferences(chat,scope,field,value,mid)
        VALUES(?,?,?,?,?) ON CONFLICT(chat,scope,field) DO UPDATE SET
        value=excluded.value,mid=excluded.mid""",
        [(str(chat), scope, key, json.dumps(val), str(mid)) for key, val in updates.items()])
    if scope != "jobs":
        return f"I’ll remember that you prefer {value}."
    display = ", ".join(value) if isinstance(value, list) else str(value)
    if field == "unsupported_skills":
        return f"I’ll leave {display} out of your skills for job applications."
    if field == "work_mode":
        return f"I’ll remember that you prefer {display} work."
    label = {"roles": "target roles", "locations": "preferred locations",
             "years_experience": "years of experience"}.get(field, field.replace("_", " "))
    return f"I’ll remember {display} under {label} for job searches."


def _list(value):
    if isinstance(value, str):
        return [p.strip() for p in re.split(r"[,;\n]", value) if p.strip()]
    return list(value or [])


def profile(c, chat, base):
    """Overlay current owner corrections without changing the supplied CV/profile."""
    result = dict(base or {})
    facts = preferences(c, chat, "jobs").get("jobs", {})
    for key in ("roles", "locations", "work_mode", "years_experience", "notice_period"):
        if key in facts:
            result[key] = facts[key]
    positive = facts.get("skills", [])
    blocked = _merge(_list(result.get("unsupported_skills")), facts.get("unsupported_skills", []), positive)
    if blocked or positive:
        result["unsupported_skills"] = blocked
        skills = _merge(_list(result.get("skills")), positive, blocked)
        result["skills"] = skills if isinstance(result.get("skills"), list) else ", ".join(skills)
    return result
