"""Stateless private calculations. Empty string delegates the entire turn."""
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING, localcontext
import re

NUM = r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,4})?"
COUNT = r"[1-9][0-9]{0,6}"
MIN = r"(?:minutes?|mins?|m)"
CLOCK = (r"(?:midnight|noon|(?:0?[1-9]|1[0-2])(?::[0-5][0-9])? ?[ap]m"
         r"|(?:[01][0-9]|2[0-3]):[0-5][0-9])")
SEP = r"(?:[,.;] ?| +| ?[-–—] )"
DIST = rf"(?P<distance>{NUM}) ?(?:km|kilomet(?:er|re)s?)"
SPEED = rf"(?P<speed>{NUM}) ?(?:km/h|kmph|kph|km per hour)"
START = rf"(?:i )?(?:leave|start|depart|leaving|starting)(?: at)? (?P<start>{CLOCK})"
END = rf"(?:i (?:need|have) to (?:be there|arrive|reach) |arrive |reach )?by (?P<end>{CLOCK})"


def _minutes(clock):
    if clock in ("midnight", "noon"):
        return 0 if clock == "midnight" else 720
    hour, _, minute = clock.rstrip(" apm").partition(":")
    h = int(hour)
    if clock.endswith("m"):
        h = h % 12 + (12 if clock.endswith("pm") else 0)
    return h * 60 + int(minute or 0)


def _clock(minutes):
    day, within = divmod(minutes, 1440)
    h, m = divmod(within, 60)
    suffix = {0: "", 1: " next day", -1: " previous day"}[day]
    return f"{h % 12 or 12}:{m:02d} {'pm' if h >= 12 else 'am'}{suffix}"


def _duration(seconds):
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    parts = [(h, "hour"), (m, "minute"), (s, "second")]
    return " ".join(f"{n} {unit}{'s' if n != 1 else ''}" for n, unit in parts if n) or "0 minutes"


def _gap(a, b):
    # Don't infer an omitted meridiem from the other endpoint.
    if a.endswith(("am", "pm")) and ":" in b and not b.endswith("m"):
        return None
    if b.endswith(("am", "pm")) and ":" in a and not a.endswith("m"):
        return None
    return (_minutes(b) - _minutes(a)) % 1440 or None


def _times(t):
    first = rf"(?P<a>{CLOCK})"
    last = rf"(?P<b>{CLOCK})"
    prefix = r"(?:(?:how (?:long|much time|many minutes)|time|gap)(?: is there)? )?"
    arrival = r"(?:(?:my |first )?flight |i |we )?(?:lands?|arrives?|landing|arriving)(?: at)? "
    departure = r"(?:(?:my |next |second )?(?:flight|connection|train) )?(?:leaves?|departs?|takes? off|is)(?: at)? "
    transfer = rf"(?:if )?{arrival}{first}{SEP}(?:and )?{departure}{last}"
    question = r"(?:how (?:long|much time|many minutes)(?: do (?:i|we) have)?|what(?:'s| is) the (?:gap|layover)|gap|layover)"
    cutoff = rf"boarding closes (?P<cut>{COUNT}) ?{MIN} (?:before departure|early|before)"
    walk = rf"(?P<walk>{COUNT})[ -]?{MIN} walk"
    buffer = re.fullmatch(
        rf"{transfer}{SEP}{cutoff}{SEP}(?:and )?(?:a )?{walk}"
        rf"(?:{SEP}(?:how much (?:time|buffer)(?: do i have)?|buffer|what's left))?", t)
    if buffer:
        gap = _gap(buffer["a"], buffer["b"])
        if not gap or gap > 720 or max(int(buffer["cut"]), int(buffer["walk"])) > 180:
            return ""
        left = gap - int(buffer["cut"]) - int(buffer["walk"])
        amount = _duration(abs(left) * 60)
        return f"{amount} {'left' if left >= 0 else 'short'} after the cutoff and walk, excluding deplaning."
    for pattern in (rf"(?:from )?{first}(?: (?:to|until|till) | ?[-–] ?){last}",
                    rf"between {first} and {last}", transfer):
        match = re.fullmatch(rf"{prefix}{pattern}(?:{SEP}{question})?", t)
        if match:
            a, b = match["a"], match["b"]
            gap = _gap(a, b)
            if gap:
                note = " across midnight" if _minutes(b) < _minutes(a) else ""
                return _duration(gap * 60) + note + "."
            return ""
    match = re.fullmatch(
        rf"(?:what time (?:is|was) )?({COUNT}) ?{MIN} (before|after) ({CLOCK})", t)
    if match and int(match[1]) <= 1440:
        return _clock(_minutes(match[3]) + int(match[1]) * (-1 if match[2] == "before" else 1)) + "."
    return ""


def _travel(t):
    match = re.fullmatch(
        rf"(?:what (?:average )?speed (?:do i need )?(?:for |to cover )?)?{DIST} in "
        rf"(?P<time>{NUM}) ?(?P<unit>{MIN}|hours?|hrs?|h)(?:{SEP}(?:what |average )?speed)?", t)
    if match:
        d, n = Decimal(match["distance"]), Decimal(match["time"])
        if not d or not n:
            return ""
        rate = d * (60 if match["unit"].startswith("m") else 1) / n
        if rate < Decimal(".01"):
            return ""
        return f"Average speed ≈ {_format(rate)} km/h."

    how = r"(?:how long(?: will (?:it|that) take)?|how much time|travel time|when (?:do|will) i (?:arrive|reach)|what time (?:do|will) i (?:arrive|reach)|eta)"
    deadline = r"(?:when (?:should|must|do) i leave|what time should i leave|can i make it|will i make it|how much (?:time|buffer) do i have)"
    pace = rf"(?P<pace>{NUM}) ?(?:mins?|minutes?)(?:/| per )km"
    route = rf"{DIST} (?:at|@|averaging) (?:{SPEED}|{pace})"
    duration_query = r"(?:how long(?: (?:will it take )?to (?:cover|travel|ride|drive))?|travel time) (?:for )?"
    for pattern in (rf"{duration_query}{route}",
                    rf"(?:{START}{SEP}(?:and )?)?(?:ride |drive |travel |cover )?{route}(?:{SEP}{END})?",
                    rf"{route}{SEP}{START}(?:{SEP}{END})?",
                    rf"{START}{SEP}(?:it takes )?(?P<duration>{COUNT}) ?{MIN}(?: (?:drive|ride|trip))?{SEP}{END}",
                    rf"(?P<duration>{COUNT}) ?{MIN} (?:drive|ride|trip){SEP}{END}"):
        m = re.fullmatch(rf"(?:if )?{pattern}(?:{SEP}(?P<ask>{how}|{deadline}))?", t)
        if not m:
            continue
        fields = m.groupdict()
        start, end, ask = fields.get("start"), fields.get("end"), fields.get("ask") or ""
        if re.fullmatch(deadline, ask):
            if not end or ("leave" in ask and start) or ("leave" not in ask and not start):
                return ""
        if ("arrive" in ask or "reach" in ask or ask == "eta") and not start:
            return ""
        if fields.get("duration"):
            seconds = Decimal(fields["duration"]) * 60
        else:
            d = Decimal(fields["distance"])
            rate = Decimal(fields.get("speed") or fields["pace"])
            if not d or not rate:
                return ""
            seconds = d * 3600 / rate if fields.get("speed") else d * rate * 60
        if not 1 <= seconds < 86400:
            return ""
        result = "Travel time ≈ " + _duration(round(seconds)) + "."
        if not (start or end):
            return result
        # Never round a deadline in the optimistic direction.
        minutes = int((seconds / 60).to_integral_value(rounding="ROUND_CEILING"))
        if start:
            result += " Estimated arrival by " + _clock(_minutes(start) + minutes) + "."
        if start and end:
            gap = _gap(start, end)
            if not gap or gap > 720:
                return ""
            spare = gap - minutes
            result += f" {_duration(abs(spare) * 60)} {'late' if spare < 0 else 'to spare'}."
        elif end:
            result += " Leave by " + _clock(_minutes(end) - minutes) + " with no extra buffer."
        return result
    return ""


def _format(value):
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,}".rstrip("0").rstrip(".")


CURRENCY = r"(?:₹|rs\.?|inr|\$|€|£)"
AMOUNT = rf"(?:[1-9][0-9]{{0,2}}(?:,[0-9]{{3}}){{1,2}}(?:\.[0-9]{{1,2}})?|{NUM})"


def _amount(name):
    return rf"(?P<{name}_unit>{CURRENCY})? ?(?P<{name}>{AMOUNT})"


def _price_patterns():
    price, budget = _amount("price"), _amount("budget")
    calls = (rf"(?P<count>{COUNT}) calls(?: per day| a day| daily|/day)"
             rf"(?: for | [x×] )(?P<days>{COUNT}) days")
    volume = rf"(?P<count>{COUNT}) calls(?: per day| a day| daily|/day)(?: for |, ?| [x×] )(?P<days>{COUNT}) days(?: a month| per month)?"
    length = rf"(?P<length>{NUM}) ?{MIN}(?: each| per call|/call)"
    rate = rf"{price}(?: per |/| a ){MIN}"
    cost = r"(?:total cost|cost|how much(?: does it cost)?|what(?:'s| is) the (?:total )?cost)"
    split = rf"(?:split )?{budget} (?:split |budget )?(?:among|between|for|across|/) (?P<people>{COUNT}) (?:people|persons|guests|friends)"
    daily = rf"(?:my )?budget(?: is| of)? {budget} (?:for|over|across) (?P<days>{COUNT}) days"
    spent = rf"(?:my )?budget(?: is| of)? {budget}{SEP}(?:i )?(?:spent|used) {_amount('spent')}"
    remaining = r"(?:how much (?:is )?left|what(?:'s| is) left|balance|remaining)"
    return tuple(re.compile(pattern) for pattern in (
        rf"{split}(?:{SEP}(?:how much (?:per (?:person|head)|each)|per (?:head|person)|each))?",
        rf"{daily}{SEP}(?:how much (?:per|a) day|daily budget)",
        rf"{spent}(?:{SEP}{remaining})?",
        rf"(?:{cost} (?:of |for )?)?{calls}{SEP}{length}{SEP}(?:at |@ |[x×] )?{rate}(?:{SEP}{cost})?",
        rf"(?:{cost} (?:of |for )?)?(?P<length>{NUM}) ?{MIN} (?:at|@|[x×]) {rate}(?:{SEP}{cost})?",
        rf"(?:{cost} (?:of |for )?)?(?P<count>{COUNT}) (?:items|tickets|people|guests|units) (?:at|@) {price} each(?:{SEP}{cost})?",
        rf"cost(?: is)? {price}{SEP}(?P<margin>{NUM})% (?:gross )?margin{SEP}(?:selling price|what (?:price|should i charge))",
        rf"{volume}{SEP}{length}{SEP}(?:at |@ )?{rate}{SEP}(?:what (?:should (?:i|we) (?:quote|charge)|do (?:i|we) quote) (?:for|at) (?:a )?)?(?P<margin>{NUM})% (?:gross )?margin",
    ))


_PRICES = _price_patterns()


def _money(t):
    for pattern in _PRICES:
        m = pattern.fullmatch(t)
        if not m:
            continue
        fields = m.groupdict()
        units = {u if u in ("$", "€", "£") else "₹"
                 for k, u in fields.items() if k.endswith("_unit") and u}
        if len(units) > 1:
            return ""
        symbol = next(iter(units), "")

        def number(key,fields=fields):
            return Decimal(fields.get(key, "1").replace(",", ""))

        if "spent" in fields:
            left = number("budget") - number("spent")
            return symbol + _format(abs(left)) + (" left." if left >= 0 else " over budget.")
        if "days" in fields and "budget" in fields:
            return f"≈ {symbol}{_format(number('budget') / number('days'))} per day."
        if "people" in fields:
            share = number("budget") / number("people")
            return f"≈ {symbol}{_format(share)} per person."
        if "margin" in fields:
            margin = number("margin")
            if margin >= 100 or not number("price"):
                return ""
            if "days" in fields:
                minutes = number("days") * number("count") * number("length")
                if not minutes:return ""
                cost = minutes * number("price")
                quote = (cost * 100 / (100 - margin)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
                return (f"{_format(minutes)} minutes cost {symbol}{_format(cost)}. "
                        f"Quote at least {symbol}{_format(quote)} for a {_format(margin)}% gross margin on call costs, before overhead.")
            return f"Selling price ≈ {symbol}{_format(number('price') * 100 / (100 - margin))}."
        quantity = number("count") * number("days") * number("length")
        usage = f"{_format(quantity)} minutes. " if "days" in fields else ""
        return f"{usage}Total cost ≈ {symbol}{_format(quantity * number('price'))}."
    return ""


def answer(text):
    """Return a local answer only when one grammar accounts for the full input."""
    if not isinstance(text, str) or not text or len(text) > 280 or not text.isprintable() or not re.search("[0-9]|noon|midnight",text,re.I):
        return ""
    t = re.sub(" +", " ", text.strip().lower().replace("’", "'"))
    t = re.sub(r"[?.]$", "", t)
    t = re.sub(r"^how long (?:would|will|does) (\d+(?:[.]\d+)? ?(?:km|kilometres?|kilometers?)) take at ",r"how long to cover \1 at ",t)
    with localcontext() as ctx:
        ctx.prec = 48
        return _times(t) or _travel(t) or _money(t)


FOLLOWUP = re.compile(r"(?i)(?:how much is left|what['’]s left|how much do (?:i|we) keep) after call costs(?: on (?:that|this) quote)?[?.]?")
_AMOUNT = r"(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3}){0,5})(?:\.[0-9]{1,2})?"
_QUOTE = re.compile(
    rf"{_AMOUNT} minutes cost ([₹$€£])({_AMOUNT})\. Quote at least \1({_AMOUNT}) "
    rf"for a {_AMOUNT}% gross margin on call costs, before overhead\."
)


def remainder(text, body):
    """Only subtract the amounts printed in a complete, verified local quote."""
    if not FOLLOWUP.fullmatch(text.strip()):
        return ""
    match = _QUOTE.fullmatch(body)
    if not match:
        return ""
    symbol, cost, price = match.groups()
    left = Decimal(price.replace(",", "")) - Decimal(cost.replace(",", ""))
    if left < 0:
        return ""
    return f"About {symbol}{left:,.2f} left after call costs, before overhead."
