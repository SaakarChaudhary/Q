"""Bounded gateway measurements. Never retain request data or identifiers."""
from collections import deque
import logging
from statistics import median
from math import ceil
from pathlib import Path
import re
import time
from threading import Lock

LOG=logging.getLogger("q.performance")
# Stage labels are constants. Never key latency metrics by query, account or URL.
_limits={"Route":500,"Context":250,"Evidence model":2200,"Search":1800,"Synthesis":2500,
         "Memory enqueue":150,"Memory queue":3000,"Memory scrub":2000,"Memory write":5000,
         "Finalization":1000,"Telegram":1200,"Research total":3000,"Context total":2000,
         "Agent total":12000,"Local total":2000,"Receipt":200,"Housekeeping":500}
_alerts={}
_finished={}
_first = {}
_samples = deque(maxlen=512)
_lock = Lock()
QUERY = re.compile(r"(?i)(?:show me q['’]?s? performance|how fast are you running|how much ram are you using|how fast are your (?:tools|model calls))[?.!]?")
_TOOLS = frozenset(('jarvis_work','q_spaces','q_browse','tool_search','tool_call','execute_code','web_search','web_extract','terminal'))


def _record(group, value, scale=1):
    if type(value) not in (float, int) or not 0 <= value <= 86400000 / scale:
        return
    with _lock:
        ms=round(value*scale)
        _samples.append((group,ms))
        if group not in _limits:return
        window=[v for name,v in _samples if name==group][-23:]
        prior=median(window[:-3]) if len(window)>=11 else None
        drift=prior is not None and median(window[-3:])>max(prior*1.5,prior+200)
        if ms<=_limits[group] and not drift:return
        now=time.monotonic()
        old=_alerts.get(group)
        if old and now-old[0]<120:return
        _alerts[group]=(now,ms,"drift" if drift else "budget")
    LOG.warning("Q regression stage=%s ms=%d reason=%s",group,ms,"drift" if drift else "budget")


def elapsed(group,start):
    delta=time.monotonic()-start
    _record(group,delta,1000)
    if group in _limits:LOG.info("Q stage=%s ms=%d",group,round(delta*1000))


def output_ready(chat,mid):
    with _lock:
        if len(_finished)>=64:_finished.pop(next(iter(_finished)))
        _finished[hash((str(chat),str(mid)))]=time.monotonic()


def sending(chat,mid):
    with _lock:start=_finished.pop(hash((str(chat),str(mid))),None)
    if start is not None:elapsed("Finalization",start)



def _key(turn, iteration):
    if type(turn) is str and turn and type(iteration) is int:
        return hash((turn, iteration))


def stream(turn_id=None, iteration=None, kind=None, delta=None, **_):
    # Hermes queues this observer off the writer thread. Never copy stream text.
    if kind != "text" or type(delta) is not str or not delta.strip():
        return
    key = _key(turn_id, iteration)
    if key is not None:
        with _lock:
            if key not in _first:
                if len(_first) >= 64:
                    _first.pop(next(iter(_first)))
                _first[key] = time.time()


def provider(api_duration=None, started_at=None, first_chunk_at=None,
             turn_id=None, api_call_count=None, **_):
    with _lock:
        first = _first.pop(_key(turn_id, api_call_count), None)
    if first is not None and type(started_at) in (int,float) and type(api_duration) in (int,float):
        if 0 < started_at < 1e11 and 0 <= first - started_at <= api_duration:
            _record('First text', first - started_at, 1000)
    _record('Model', api_duration, 1000)
    if all(type(t) in (float,int) and abs(t) < 1e11 for t in (started_at, first_chunk_at, api_duration)):
        delay = first_chunk_at - started_at
        if 0 <= delay <= api_duration:
            _record('First chunk', delay, 1000)


def error(api_duration=None, **_):
    _record('Failed request', api_duration, 1000)


def tool(tool_name=None, duration_ms=None, **_):
    name = tool_name if type(tool_name) is str and tool_name in _TOOLS else 'other'
    _record('Tool ' + name, duration_ms)


def ram(path=Path('/proc/self/status')):
    try:
        fields = dict(re.findall(r'^(VmRSS|VmHWM):\s+(\d+) kB$', path.read_text(), re.M))
        return f"Gateway RAM {int(fields['VmRSS'])/1024:.1f} MiB now, {int(fields['VmHWM'])/1024:.1f} MiB peak."
    except (KeyError, OSError, ValueError):
        return "Gateway RAM unavailable."


def report():
    with _lock:
        rows = tuple(_samples)
        flags=dict(_alerts)
    lines = [ram()]
    groups = {}
    for label, value in rows:
        groups.setdefault(label, []).append(value)
    recent=[name for name,(stamp,_,_) in flags.items() if time.monotonic()-stamp<1800]
    if recent:lines.append("Slow stages in the last 30 minutes: "+", ".join(recent))
    if groups:
        lines.append("Recent gateway timings (median / p95)")
    for label, values in groups.items():
        values.sort()
        n = len(values)
        median = (values[(n-1)//2] + values[n//2])/2
        lines.append(f"{label} ({n}) {median/1000:.3f}s / {values[ceil(.95*n)-1]/1000:.3f}s")
    if 'Model' not in groups:
        lines.append("No recent model timings.")
    elif 'First chunk' not in groups:
        lines.append("First chunk timing unavailable.")
    if 'Model' in groups and 'First text' not in groups:
        lines.append("First text timing unavailable.")
    if not any(k.startswith('Tool ') for k in groups):
        lines.append("No recent tool timings.")
    return "\n".join(lines)
