"""Owner-scoped pricing. Only delivered, locally computed quotes become evidence."""
import re
import time
from decimal import Decimal, ROUND_CEILING, localcontext

PREFIX = re.compile(
    r"(?i)^(?:(?:please|can you) )?(?:what (?:should (?:i|we) (?:charge|quote)|do (?:i|we) charge)|"
    r"how much should (?:i|we) charge|quote|calculate (?:the )?(?:price|quote)) (?:for|on) "
)
CHANGE = re.compile(
    r"(?i)(?:what if (?:it(?:'s| is) |we (?:have|do) )?|(?:actually |now )?make (?:that |it )?|"
    r"(?:change|use|assume|try) (?:it |that )?(?:to )?)"
    r"(?P<count>\d{1,6}) calls (?:a|per) day(?: instead)?(?:[?.!] *(?:keep (?:the rest|everything else) (?:the same|unchanged))?)?[?.!]*"
)
FOLLOW = re.compile(
    r"(?i)(?:what(?:'s| is) (?:the )?(?:difference between )?(?:margin (?:and|vs\.?) markup|markup (?:and|vs\.?) margin)"
    r"|(?:what(?:'s| is) (?:the |my )?|how much (?:is |would (?:i|we) have |do (?:i|we) keep )?)"
    r"(?:left|profit|remainder|gross profit)(?: after (?:call )?costs)?"
    r"|(?:what did we (?:settle on|calculate)|what(?:'s| was| is) (?:the |our )?(?:last|latest|most recent) "
    r"(?:price|quote|pricing)(?: we calculated)?)"
    r"|(?:remind me of|show me) the (?:last|latest) (?:quote|price))"
    r"(?: (?:on|for|at|with) (?:that|this|the|our) (?:quote|price|rate|plan|garage pricing))?"
    r"(?: (?:just now|again))?(?: (?:at|for|with) (?P<count>\d{1,6}) calls (?:a|per) day)?"
    r"(?:,? and how much (?:was|is) left after (?:call )?costs)?[?.!]?"
)
COST = re.compile(r"(?i)what (?:does|would) (\d+(?:\.\d+)? (?:minutes?|mins?) at .{1,30}) cost(?: me| us)?[?.!]?")
ROUND = Decimal("0.01")


def schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS q_quotes(
        owner TEXT,anchor INTEGER,receipt TEXT,stamp INTEGER,volume TEXT,days TEXT,
        duration TEXT,rate TEXT,margin TEXT,currency TEXT,PRIMARY KEY(owner,anchor))""")


def parse(math,text):
    normalized=PREFIX.sub("",text.strip().lower().replace("’","'")).rstrip("?.!")
    m=math._PRICES[-1].fullmatch(re.sub(" +"," ",normalized))
    if not m:return
    fields=m.groupdict()
    parts=[Decimal(fields[k].replace(",","")) for k in ("count","days","length","price","margin")]
    volume,days,duration,rate,margin=parts
    if not all(v>0 for v in parts[:4]) or not 0<=margin<100 or volume>1000000 or days>366:return
    unit=fields["price_unit"] or ""
    return (*parts,unit if unit in ("$","£","€","") else "₹")


def compute(data):
    volume,days,duration,rate,margin,unit=data
    with localcontext() as ctx:
        ctx.prec=48
        minutes=volume*days*duration
        cost=minutes*rate
        minimum=(cost*100/(100-margin)).quantize(ROUND,rounding=ROUND_CEILING)
        return minutes,cost,minimum


def show(math,data):
    minutes,cost,minimum=compute(data)
    unit=data[-1]
    return (f"{math._format(minutes)} minutes cost {unit}{math._format(cost)}. "
            f"Quote at least {unit}{math._format(minimum)} for a {math._format(data[4])}% "
            "gross margin on call costs, before overhead.")


def record(c,owner,anchor,receipt,data,content,math):
    if not str(receipt).isdigit():return
    c.execute("INSERT OR IGNORE INTO conversation_outputs(chat,mid,anchor) VALUES(?,?,?)",
              (owner,str(receipt),int(anchor)))
    if not data or show(math,data)!=content:return
    now=int(time.time())
    c.execute("INSERT OR IGNORE INTO q_quotes VALUES(?,?,?,?,?,?,?,?,?,?)",
              (owner,int(anchor),str(receipt),now,*map(str,data)))
    c.execute("""DELETE FROM q_quotes WHERE owner=? AND (stamp<? OR anchor NOT IN
        (SELECT anchor FROM q_quotes WHERE owner=? ORDER BY anchor DESC LIMIT 48))""",
        (owner,now-86400,owner))


def answer(w,math,owner,mid,text,reply="",quoted=""):
    text=text.strip().replace("’","'")
    change=CHANGE.fullmatch(text)
    follow=FOLLOW.fullmatch(text)
    if not (change or follow):return
    with w.db() as c:
        row=c.execute("""SELECT q.* FROM q_quotes q JOIN conversation_outputs o
            ON o.chat=q.owner AND o.anchor=q.anchor AND o.mid=q.receipt
            WHERE q.owner=? AND q.anchor<? AND q.stamp>? AND (?='' OR q.receipt=?)
            ORDER BY q.anchor DESC LIMIT 1""",(owner,int(mid),time.time()-86400,reply,reply)).fetchone()
    if not row:return
    if not reply and not (follow and follow["count"]) and int(mid)-row["anchor"]>16:
        return
    data=tuple(Decimal(row[k]) for k in ("volume","days","duration","rate","margin"))+(row["currency"],)
    if reply and quoted!=show(math,data):return
    count=(change or follow)["count"]
    if change:
        if not 1<=int(count)<=1000000:return
        data=(Decimal(count),*data[1:])
        return show(math,data),data
    if count and Decimal(count)!=data[0]:
        return "The latest quote uses "+math._format(data[0])+" calls a day. Which quote do you mean?",None
    _,cost,minimum=compute(data)
    unit=data[-1]
    if "markup" in text.lower():
        margin=(minimum-cost)*100/minimum
        markup=(minimum-cost)*100/cost
        return (f"On {unit}{math._format(minimum)} with {unit}{math._format(cost)} in call costs, "
                f"margin is {math._format(margin)}% of the price and markup is {math._format(markup)}% of the cost."),None
    answer=(f"At {math._format(data[0])} calls a day, the minimum quote is {unit}{minimum:,.2f}. "
            f"Call costs are {unit}{math._format(cost)}, leaving {unit}{minimum-cost:,.2f} before overhead.")
    if count and minimum % 100:
        rounded=minimum.quantize(Decimal("1E2"),rounding=ROUND_CEILING)
        answer+=f" At a rounded price of {unit}{rounded:,.0f}, you’d keep {unit}{rounded-cost:,.2f}."
    return answer,None
