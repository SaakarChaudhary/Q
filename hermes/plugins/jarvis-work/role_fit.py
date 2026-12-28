"""Offline shortlist. Preferences narrow the search, never prove qualifications."""
import re
import unicodedata
from urllib.parse import urlsplit


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _norm(value):
    value = unicodedata.normalize("NFKC", _text(value)).casefold()
    for pattern, replacement in (
        (r"\bc\+\+", "cpp"), (r"\bc#", "csharp"), (r"\.net\b", "dotnet"),
        (r"\b(front|back)[ -]end\b", r"\1end"), (r"\bfull[ -]stack\b", "fullstack"),
        (r"\b(react|node|vue)\.?js\b", r"\1"), (r"\bpowerbi\b", "power bi"),
        (r"\b(?:bengaluru|bangalore)\b", "bangalore"), (r"\bgurugram\b", "gurgaon"),
        (r"\b(?:u\.?s\.?a?|united states(?: of america)?)\b", "usa"),
        (r"\b(?:uk|united kingdom)\b", "uk"),
    ):
        value = re.sub(pattern, replacement, value)
    return " ".join(re.findall(r"\w+", value.replace("_", " ")))


def _items(value):
    if isinstance(value, str):
        value = [value]
    return {_norm(x) for item in value or [] for x in re.split(r"[,;|\n]", _text(item))
            if _norm(x)}


def _has(text, term):
    return bool(term) and f" {term} " in f" {text} "


# These groups connect related work across titles. A family match alone scores zero.
_GROUPS = [
    ("data analyst|data analytics|analytics|insights|bi analyst|visualization|business intelligence|reporting analyst|business analyst|insights analyst",
     "sql|excel|tableau|power bi|dashboards|reporting|data analysis|statistics|python|looker"),
    ("data engineer|analytics engineer|etl developer",
     "sql|etl|spark|airflow|dbt|snowflake|data pipelines|python|bigquery"),
    ("data scientist|machine learning|ai engineer|ml engineer|applied scientist",
     "python|machine learning|pytorch|tensorflow|nlp|llms|statistics|deep learning|rag"),
    ("software|developer|backend|frontend|fullstack|web engineer|platform engineer",
     "python|java|javascript|typescript|react|node|django|flask|fastapi|apis|rest|go|rust|cpp|csharp|dotnet|sql|html|css|vue|spring boot|android|swift"),
    ("devops|cloud engineer|site reliability|infrastructure",
     "linux|terraform|kubernetes|docker|aws|azure|gcp|ci cd"),
    ("product manager|product management|product owner|product analyst",
     "roadmap|user research|product strategy|experimentation|a b testing|agile|stakeholder management|product analytics"),
    ("designer|ux|ui design|product design", "figma|prototyping|wireframes|user research|design systems|illustrator|photoshop"),
    ("marketing|growth|social media|content|copywriter|brand|creator partnerships",
     "seo|google ads|meta ads|campaigns|social media|copywriting|content strategy|email marketing|google analytics|video editing|influencer marketing"),
    ("operations|project manager|program manager|business analyst|coordinator",
     "process improvement|stakeholder management|project management|operations|scheduling|reporting|excel|jira|agile|automation"),
    ("sales|account executive|business development|customer success|account manager",
     "crm|salesforce|lead generation|prospecting|hubspot|onboarding|account management|negotiation"),
    ("recruiter|talent acquisition|human resources", "recruitment|sourcing|screening|interviewing|onboarding|hris|payroll"),
    ("video editor|videographer|motion designer", "video editing|premiere pro|after effects|davinci resolve|storyboarding|motion graphics"),
    ("quality assurance|qa engineer|test engineer", "selenium|playwright|test automation|manual testing|api testing|python|java"),
    ("support|customer service|customer success", "zendesk|troubleshooting|ticketing|customer support|onboarding|intercom"),
]
_GROUPS = [(titles.split("|"), set(skills.split("|"))) for titles, skills in _GROUPS]
_KNOWN = set.union(*(skills for _, skills in _GROUPS)) | set(
    "scala kafka mongodb postgresql mysql ruby php angular redis oracle sap hadoop pandas numpy "
    "salesforce matlab kotlin flutter rails golang tableau git shopify wordpress canva jira".split())
_KNOWN.update({"r", "c", "security clearance", "cpa", "pmp", "mba", "phd", "sap hana"})
_GENERIC = set("a an and the in of for with or to at on remote hybrid onsite full time part "
               "junior senior jr sr lead principal staff associate intern internship ii iii i "
               "manager specialist engineer analyst developer executive officer assistant director "
               "coordinator consultant professional team role entry level".split())
_NEG = re.compile(r"\b(?:no|never|without|lack(?:s|ing)?|not|unfamiliar|unsupported|learning|beginner)\b")
_YEARS = re.compile(r"\b(\d{1,2}(?:\.\d+)?)\s*\+?\s*(?:(?:[-–—]|to)\s*\d+\s*)?(?:years?|yrs?)\b", re.I)
_OPTIONAL = re.compile(r"\b(?:preferred|optional|nice to have|bonus|desirable|a plus|not required)\b")
_REQUIRED = re.compile(r"\b(?:must|required|requires?|mandatory|essential|minimum|need to|proficient in|proficiency in)\b")


def _hits(text, terms):
    return {term for term in terms if _has(text, term)}


def _clauses(text):
    return re.split(r"[;\n•!?]|(?<!\d)\.(?=\s|$)|,?\s+but\s+", text, flags=re.I)


def _facts(profile, evidence, vocabulary):
    positive = set()
    negative = _items(profile.get("unsupported_skills"))
    lines = []
    for raw in sorted(_items(profile.get("skills"))):
        (negative if _NEG.search(raw) else positive).update(_hits(raw, vocabulary))
    for raw in _clauses(evidence):
        line = _norm(raw)
        if not line:
            continue
        found = _hits(line, vocabulary)
        if _NEG.search(line):
            negative.update(found)
        else:
            lines.append(line)
            positive.update(found)
    years = profile.get("years_experience")
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\+?(?:\s*(?:years?|yrs?))?", str(years).strip(), re.I)
    totals = {float(match[1])} if match else set()
    for line in _clauses(evidence):
        line = line.casefold().strip()
        if re.search(r"\b(total|overall)\b", line) or re.match(r"^\d+(?:\.\d+)?\+? years? (?:of )?(?:professional |work )?experience\b", line):
            totals.update(float(m[1]) for m in _YEARS.finditer(line))
    return lines, positive, negative, totals


def _location(profile, job, text, exception):
    locations = _items(profile.get("locations"))
    mode = _norm(profile.get("work_mode")) or " ".join(sorted(locations))
    remote_pref = (
        (_has(mode, "remote") or _has(mode, "work from home"))
        and not _has(mode, "no remote")
        and not re.search(r"\b(?:hybrid|onsite|on site|flexible|any|open to all)\b", mode)
    )
    place = _norm(job.get("location"))
    onsite = re.search(r"\b(?:hybrid|on site|onsite|in office|work from office|not remote|no remote|office based)\b", text)
    remote = job.get("remote")
    stated = _has(place, "remote") or (not onsite and _has(text, "remote")) or re.search(r"\b(?:fully remote|100 remote|remote only|work from home|remote position|remote role)\b", text)
    if (remote is True and onsite) or (remote is False and stated) or (onsite and stated):
        return "ask", "Conflicting remote and office information"
    is_remote = remote is True or stated
    if remote_pref and not exception and not is_remote:
        if remote is False or onsite:
            return "skipped", "Does not meet remote preference"
        return "ask", "Remote status unconfirmed"
    if is_remote and re.search(r"\b(?:no remote|(?:on site|onsite|hybrid) only)\b", mode):
        return "skipped", "Work mode conflicts with profile"
    noise = r"\b(?:remote|only|fully|hybrid|on site|onsite|anywhere|worldwide|global|preferred)\b"
    def clean(s):
        return " ".join(re.sub(noise, "", s).split())
    allowed = {clean(x) for x in locations} - {""}
    area = clean(place)
    restriction = re.search(
        r"\b(?:must (?:be based|reside|live) in|remote (?:within|from|in)|restricted to|"
        r"only available in|open only to residents of) ([\w ]{1,40})",
        _norm(job.get("description")),
    )
    region = re.search(r"\b(usa|uk|india|canada|australia|europe) only\b", text)
    if allowed and is_remote and region:
        if not any(_has(x, region[1]) for x in allowed):
            return "skipped", "Remote region outside profile"
    if allowed and restriction and not any(_has(restriction[1], x) for x in allowed):
        return "ask", "Verify geographic eligibility"
    if is_remote and area in {"usa", "uk", "india", "canada", "australia"} and any(_has(x, area) for x in allowed):
        return None, ""
    if allowed and area and not any(_has(area, x) for x in allowed):
        return "skipped", "Location outside profile"
    if allowed and not area and not (is_remote and place):
        return "ask", "Location unconfirmed"
    return None, ""


def _requirements(description, vocabulary, supported, negative, totals):
    issues = []
    required = False
    # Keep required lists together but separate adjacent optional qualifications.
    description = re.sub(r"(?i)\b(required|mandatory|preferred|optional)\s*,", r"\1;", description)
    for raw in _clauses(description):
        line = _norm(raw)
        if not line:
            continue
        if re.match(r"^(?:requirements|qualifications|required skills|must have)\b", line):
            required = True
        if re.match(r"^(?:benefits|responsibilities|preferred|nice to have|about us)\b", line):
            required = False
        if _OPTIONAL.search(line):
            continue
        experience_required = False
        for match in _YEARS.finditer(raw):
            minimum = float(match[1])
            if not re.search(r"experience|exp\b|years? (?:in|of|with)|minimum|at least|required", line) and not required and not re.match(r"^\d+\s*\+?\s*(?:years?|yrs?)", raw.strip(), re.I):
                continue
            experience_required = True
            if len(totals) != 1:
                issues.append(("ask", "Confirm years of experience"))
            elif min(totals) < minimum:
                return "skipped", f"Requires {minimum:g} years, profile shows {min(totals):g}"
        if required or experience_required or _REQUIRED.search(line):
            needs = _hits(line, vocabulary)
            if _has(line, "or") and len(needs) == 2 and not _has(line, "and") and needs & supported:
                continue
            missing = needs - supported
            if missing:
                if missing & negative:
                    return "skipped", "Unsupported required skill: " + sorted(missing & negative)[0]
                issues.append(("ask", "Verify required skill: " + ", ".join(sorted(missing))))
            elif not needs and not _YEARS.search(raw) and line not in {"requirements", "required skills", "qualifications", "must have"}:
                issues.append(("ask", "Verify additional mandatory qualifications"))
    return issues[0] if issues else (None, "")


def rank(profile, evidence, jobs, *, employer='', exception=False, limit=2):
    """Return a stable, JSON-safe partition. Only confirmed fits compete for limit."""
    result = {"selected": [], "ask": [], "skipped": []}
    roles = _items(profile.get("roles"))
    vocabulary = _KNOWN | _items(profile.get("skills")) | _items(profile.get("unsupported_skills"))
    lines, positive, negative, totals = _facts(profile, evidence or "", vocabulary)
    supported = positive - negative
    role_words = set(" ".join(roles).split()) - _GENERIC
    cv_words = set(" ".join(lines).split())
    candidates = []
    blocked = set()
    for job in jobs:
        row = {key: _text(job.get(key)) for key in ("url", "title", "location")}
        title = _norm(row["title"])
        description = job.get("description") or ""
        body = _norm(description)
        text = " ".join((title, body, _norm(row["location"])))
        # Optional tools should not establish role fit on their own.
        substantive = " ".join(line for line in map(_norm, _clauses(description))
                               if not _OPTIONAL.search(line))
        terms = _hits(title + " " + substantive, vocabulary)
        matches = supported & terms
        core = set(title.split()) - _GENERIC
        direct = any(_has(title, role) and set(role.split()) - _GENERIC for role in roles)
        proven = bool(core) and any(_has(line, title) for line in lines)
        families = [skills for names, skills in _GROUPS if _hits(title, names)]
        relevant = matches & set().union(*families)
        # Distinct anchors prevent generic tool overlap from justifying unrelated work.
        anchors = {m for m in matches if not any(m != n and _has(n, m) for n in matches)}
        aligned = bool(core & (role_words | cv_words))
        transferable = len(anchors) >= 2 and (
            bool(relevant & anchors) if families else aligned
        )
        title_gap = _hits(title, vocabulary) - supported - {"reporting", "operations", "social media", "onboarding", "automation", "growth"}
        level = re.search(r"\b(?:senior|sr|lead|staff|principal|director|head|vp|chief)\b", title)
        # A level in a different career is not proof of seniority in this one.
        level_floor = 5 if level and level[0] in ("senior", "sr") else 8
        level_gap = level and not proven and (not totals or min(totals) < level_floor)
        place, why = _location(profile, job, text, exception is True)
        requirement, gap = _requirements(description, vocabulary, supported, negative, totals)
        try:
            link = urlsplit(row["url"])
            valid = link.scheme in ("http", "https") and link.hostname
        except ValueError:
            valid = False
        if employer and _norm(employer) != _norm(job.get("employer")):
            bucket, reason = "skipped", "Employer mismatch or unverified"
        elif not valid or not title:
            bucket, reason = "skipped", "Missing title or invalid job link"
        elif place == "skipped":
            bucket, reason = place, why
        elif terms & positive & negative:
            bucket, reason = "ask", "Conflicting evidence for " + ", ".join(sorted(terms & positive & negative))
        elif requirement or place:
            bucket, reason = (requirement, gap) if requirement else (place, why)
        elif _hits(title, negative):
            bucket, reason = "skipped", "Unsupported title skill: " + sorted(_hits(title, negative))[0]
        elif title_gap and (matches or direct or proven):
            bucket, reason = "ask", "Verify title skill: " + ", ".join(sorted(title_gap))
        elif not (direct or proven or matches or aligned):
            bucket, reason = ("ask", "Need CV evidence") if not lines and not supported else ("skipped", "No matching role or skills")
        elif len(totals) > 1:
            bucket, reason = "ask", "Conflicting experience totals"
        elif level_gap or (level and totals and min(totals) < 2):
            bucket, reason = "ask", "Verify seniority for " + level[0]
        elif not (proven or transferable or (direct and (relevant or (matches and not families)))):
            bucket, reason = "ask", "Insufficient role-specific CV evidence"
        else:
            reason = "CV title match" if proven else "Target role" if direct else "Transferable skills"
            if matches:
                reason += " supported by " + ", ".join(sorted(matches))
            score = (3 * proven + 2 * direct + len(matches) + len(relevant), proven, direct, len(matches))
            candidates.append((score, dict(row, reason=reason)))
            continue
        if not employer or _norm(employer) == _norm(job.get("employer")):
            blocked.add(row["url"])
        result[bucket].append(dict(row, reason=reason))
    seen = set()
    for _, row in sorted(candidates, key=lambda pair: pair[0], reverse=True):
        if row["url"] in blocked:
            result["ask"].append(dict(row, reason="Conflicting listings for the same URL"))
            continue
        if row["url"] in seen:
            continue
        seen.add(row["url"])
        if len(result["selected"]) < limit:
            result["selected"].append(row)
        else:
            result["skipped"].append(dict(row, reason="Below shortlist cutoff. " + row["reason"]))
    return result
