"""Offline, advisory follow-through. Callers supply only owner-scoped Space metadata."""
import re


def _words(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold())) if isinstance(value, str) else ""


def _has(pattern, text):
    return re.search(r"\b(?:" + pattern + r")\b", text)


# Each option pairs evidence that the user already covered it with a single offer.
_TOPICS = {
    "subscriptions": (
        r"subscriptions?|subscrib(?:e|ed)|renewals?|recurring (?:payments?|charges?|bills?)|free trials?|monthly bills?|recurring expenses?|recurring costs?|monthly charges?|renewing",
        "Keep recurring charges and renewal dates accurate.",
        [(r"remind\w*|alerts?|notif\w*|heads up|nudge\w*", "Would you like a reminder three days before the next renewal?"),
         (r"annual\w*|yearly", "Would you like to see the yearly cost of each plan side by side?")]),
    "expenses": (
        r"expenses?|spending|spend|paid for|spent|budgets?|purchases?|receipts?|transactions?|expenditure",
        "See where the money goes.",
        [(r"categor\w*|breakdown", "Would you like a breakdown of this month’s spending by category?"),
         (r"compar\w*|last month", "Would you like to see how this month’s total compares with last month’s?")]),
    "jobs": (
        r"jobs?|applications?|interviews?|recruiters?|hiring|careers?|applied|apply for",
        "Keep applications moving through the hiring process.",
        [(r"follow up\w*|followups?|remind\w*|alerts?", "Would you like a follow-up reminder for applications with no reply after a week?"),
         (r"interview prep\w*|questions?", "Would you like two practice interview questions for the next role?")]),
    "travel": (
        r"travel\w*|trips?|flights?|hotels?|itinerar\w*|bookings?|vacations?|holidays?|flying",
        "Keep travel plans and deadlines together.",
        [(r"check in|checkin|remind\w*|alerts?", "Would you like a reminder when online check-in opens for your next flight?"),
         (r"packing|pack", "Would you like a packing checklist based on the length of the trip?")]),
    "fitness": (
        r"fitness|workouts?|gym|exercises?|runs?|running|training|steps|calories|weight|lifting|habits?",
        "Make progress visible across sessions.",
        [(r"weekly|week over week|compar\w*", "Would you like a weekly view comparing completed sessions with your target?"),
         (r"remind\w*|alerts?", "Would you like a reminder before your next planned session?")]),
    "notes": (
        r"notes?|notebook\w*|meeting minutes|journal\w*|ideas?|memos?",
        "Keep useful details easy to revisit.",
        [(r"action items?|tasks?|to dos?|todos?", "Would you like a checklist of action items from these notes for review?"),
         (r"tags?|group\w*", "Would you like to group related notes by topic?")]),
    "projects": (
        r"projects?|milestones?|kanban|sprints?|roadmaps?|launches|launch|deadlines?|boards?",
        "Keep the next milestone on track.",
        [(r"block\w*|dependenc\w*", "Would you like a view of tasks blocking the next milestone?"),
         (r"overdue|past due", "Would you like to flag overdue tasks without an owner?")]),
    "reminders": (
        r"remind\w*|alerts?|notif\w*|nudge\w*|forgetting|forget|tasks?|to dos?|todos?|remember to|ping me",
        "Make sure the task gets done.",
        [(r"follow up|again|second reminder|repeat\w*|recurr\w*|every|daily|weekly|monthly|until|snooz\w*",
          "Would you like a second reminder the next day if the task is still open?"),
         (r"checklist|subtasks?|steps", "Would you like a short checklist of what to have ready for this task?")]),
}

_CUSTOM = {
    "game": "Would you like a personal best to beat on the next round?",
    "calendar": "Would you like a view of the next seven days with overlapping events flagged?",
    "tracker": "Would you like a shortcut to repeat the last entry with today’s date?",
    "utility": "Would you like to save your most-used settings as a reusable preset?",
}
_GENERIC = set("my our the and for with this that new space spaces app apps mini custom dashboard "
               "tracker track tracking manager planner list calendar tool utility game board log".split())


def _topic(text):
    return next((name for name, (pattern, _, _) in _TOPICS.items() if _has(pattern, text)), "")


def _matches(text, spaces, topic):
    terms = set(text.split()) - _GENERIC
    matches = []
    padded = f" {text} "
    for space in spaces:
        if not isinstance(space, dict):
            continue
        key = space.get("id")
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key):
            continue
        title = _words(space.get("title"))
        overlap = terms.intersection(title.split())
        named = bool(overlap and f" {title} " in padded)
        if not topic and not named and not any(len(word) >= 4 for word in overlap):
            continue
        pattern = _words(space.get("pattern"))
        domain = _topic(title) or _topic(_words(space.get("purpose"))) or _topic(pattern)
        same = bool(topic and topic == domain)
        if named or same or not topic:
            matches.append(((named, same, len(overlap)), key, domain, pattern))
    return sorted(matches, key=lambda row: row[0], reverse=True)


def plan(text, spaces=(), connected=(), *, load_spaces=None):
    """Return an optional suggestion. A connection never grants permission to read data."""
    empty = dict(purpose="", next_step="", related=[])
    raw = text
    text = _words(text)
    if not text or _has(r"no suggestions?|nothing else|don t|do not|no follow ups?|no tracking|no extras?|no monitoring|just (?:send|get|give|return|the)|without tracking", text):
        return empty
    request = re.sub(r"^(?:(?:hi|hey|hello|q|please|pls|bro|thanks|can you|could you|would you|"
                     r"can we|could we|help me|i want to|i need to|i d like to|let s|just) )+", "", text)
    if _has(r"give me (?:a definition|facts|an explanation)|(?:list|show|give me) (?:the )?(?:top|best|examples of|types of)|tell me about|what is a|what are the|do not build|don t build", request):
        return empty
    if not re.match(r"^(?:build|built|created?|generate|develop|craft|need|want|let me|make|made|design|set up|setup|put together|give me|"
                    r"i (?:want|need|d like|built|created|made|have|just|m|spent|paid|applied|booked|keep forgetting)|"
                    r"i ve (?:just |already )?(?:built|made|created|booked|applied)|forgetting|don t let me forget|jot|note down|"
                    r"track|group|manage|organize|log|record|add|save|take|write|capture|update|open|show|"
                    r"list|check|find|review|summarize|compare|reconcile|plan|schedule|book|start|"
                    r"remind|remember|don t forget|set|notify|alert|ping|nudge|keep|apply|prepare|"
                    r"turn|convert|put|help|what s next|what next|how much did i spend|when is my|when are my)\b", request):
        return empty

    topic = _topic(text)
    kind = ""
    if not topic:
        words = set(text.split())
        kind = next((k for k in _CUSTOM if k in words), "")
    generic = topic or kind or _has(r"app|space|dashboard|calculator|tool", text)
    if load_spaces is not None:
        # Preserve the chat entry point's narrower gate for custom title matches.
        if not (generic or re.search(r"(?i)\b(?:log|update|add|save|record|build|make|create|track)\b", raw)):
            return empty
        spaces = load_spaces()
    matches = _matches(text, spaces, topic)
    related = list(dict.fromkeys(row[1] for row in matches))[:3]
    if matches:
        (named, _, _), _, domain, _ = matches[0]
        if not topic or (topic == "reminders" and named and domain):
            topic = domain
    if topic:
        _, purpose, options = _TOPICS[topic]
        if topic == "travel" and not _has(r"flights?|flying|airports?|airfare", text):
            options = options[1:] + [(r"cancel\w*|refund\w*", "Would you like to flag the last free cancellation date for each booking?")]
        if topic in ("subscriptions", "expenses"):
            if not _has(r"gmail|inbox|mail|e ?mails?|receipts?|reconcil\w*|match\w*|manual\w*|offline|local only|private|no access|don t connect|do not connect", text) and any(_words(app) == "gmail" for app in connected):
                target = "subscriptions" if topic == "subscriptions" else "expenses"
                offer = f"May I compare Gmail receipts with your {target} and flag mismatches for review?"
                return dict(purpose=purpose, next_step=offer, related=related)
        if topic == "reminders" and _has(r"in \d+ (?:minutes?|seconds?)", text):
            options = [(r"again|snooze|repeat|second reminder", "Would you like a five-minute snooze option for this reminder?")]
        step = next((offer for covered, offer in options if not _has(covered, text)), "")
    else:
        if not (matches or generic):
            return empty
        kind = kind or (matches[0][3] if matches else "utility")
        purpose = "Make the Space easier to use on the next visit."
        step = _CUSTOM.get(kind, _CUSTOM["utility"])
        if _has(r"personal best|high scores?|overlap\w*|repeat|duplicate|presets?|settings", text):
            step = "Would you like a reset button with an undo option?" if "reset" not in text else ""
    return dict(purpose=purpose, next_step=step, related=related)


def suggest(text, available):
    """One advisory planning hint. Capability names never confer permission."""
    request = _words(text)
    if not request or _has(r"no suggestions?|nothing else|no follow ups?|don t|do not|never|"
                           r"without suggestions?|no extra steps?|no tracking|without tracking|no monitoring|just (?:send|get|give|return|the)|only do", request):
        return ""
    if not _has(r"research|investigate|compare|find|identify|shortlist|rank|monitor|watch|track|"
                r"check|review|alert|notify|book|reserve|schedule|reschedule|plan|organize|"
                r"build|make|create|set up|fix|debug|repair|resolve|move|arrange|keep an eye on", request):
        return ""

    if isinstance(available, dict):
        available = [name for name, enabled in available.items() if enabled]
    if isinstance(available, str):
        available = [available]
    tools = {_words(name) for name in available or ()}
    calendar = bool(tools & {"calendar", "googlecalendar", "google calendar", "calendar read"})

    if _has(r"prices?|fares?|discounts?|deals?|costs?|cheapest", request):
        hint = "Compare totals including fees in one currency and flag whether the stated threshold is met."
    elif _has(r"appointments?|reservations?|bookings?|reserve|book|reschedule", request):
        hint = ("Flag calendar conflicts using permitted evidence." if calendar else
                "Outline a calendar entry for review from confirmed details.")
        hint = "Distinguish proposed times from confirmed changes. " + hint
    elif _has(r"calendar|meetings?|time slots?|availability", request):
        hint = "Flag overlaps and time zone conflicts in supplied times before proposing a slot."
    elif _has(r"flights?|trains?|itinerary|travel", request):
        hint = "Flag how confirmed delays affect connections and pickup times."
    elif _has(r"subscriptions?|renewals?|recurring charges?", request):
        hint = "List potential receipt sources for review and flag missing renewal dates."
    elif _has(r"companies|company|firms?|prospects?|vendors?|startups?|suppliers?", request):
        hint = "Identify relevant decision-makers from permitted public evidence and flag uncertain roles."
    elif _has(r"research|investigate|compare|shortlist|rank", request):
        hint = "Tie each recommendation to source evidence and flag the uncertainty most likely to change the decision."
    elif _has(r"bugs?|regressions?|crashes?|defects?|broken", request):
        hint = "Outline a minimal reproduction and a regression test for the original failure."
    elif _has(r"spaces?|apps?|dashboards?|trackers?", request) and _has(r"build|create|make|set up", request):
        hint = "Plan a synthetic test of the primary workflow and persistence after reopening."
    elif _has(r"monitor|watch|track|keep an eye on", request) and _has(
            r"remind\w*|alerts?|notify|announcements?|events?|deadlines?|resets?", request):
        hint = "Verify the trigger, source time zone and local deadline before proposing one deduplicated reminder."
    else:
        return ""
    return "Planning only. " + hint + " No external actions authorized."
