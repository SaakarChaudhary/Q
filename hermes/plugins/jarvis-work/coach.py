"""Q owns notification policy and delivery. The local provider owns fitness data."""
from datetime import datetime
import fcntl
import re
import time


def enqueue(w,owner,key,text,now):
    if owner!=w.owner():
        raise ValueError('Coaching requires the private owner')
    kind,_,event=key.partition(':')
    bedtime=kind in ('wind-down','before-bed')
    if not event or len(event)>256 or (not bedtime and kind not in ('workout','morning')):
        raise ValueError('Unknown coaching event')
    if not isinstance(text,str) or not text.strip() or len(text)>3500 or w.SECRET.search(text):
        raise ValueError('Invalid coaching message')
    # Both fallbacks for one night share an identity, even after a restart.
    fingerprint=w.key('coach',owner,'bedtime' if bedtime else kind,event)
    quiet=w.reporting.quiet(now)
    if bedtime:
        expiry=now+420
    elif kind=='morning':
        expiry=int(datetime.fromtimestamp(now,w.reporting.ZONE).replace(
            hour=22,minute=0,second=0,microsecond=0).timestamp())
    else:
        expiry=now+12*3600
    with w.db() as c:
        c.execute('DELETE FROM coach_events WHERE created<?',(now-45*86400,))
        old=c.execute('SELECT disposition FROM coach_events WHERE fingerprint=?',(fingerprint,)).fetchone()
        if old:return old[0]
        task=None
        if (bedtime and quiet) or expiry<=now:
            disposition='suppressed'
        else:
            disposition='deferred' if quiet else 'queued'
            task=w.operations.notice(w,c,'q',text,now)
        c.execute('INSERT INTO coach_events VALUES(?,?,?,?,?)',(fingerprint,task,now,expiry,disposition))
        return disposition


def poll(w,provider):
    sync=provider.load_sync()
    with provider.STATE.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        state=sync.read_json(provider.STATE)
        activated=provider.stamp(state.get('activated'))
        owner=str(state.get('chat_id',''))
        if activated is None or not re.fullmatch(r'[1-9]\d*',owner) or owner!=w.owner():
            raise ValueError('Coaching is not active for this owner')
        tick=time.time()
        watermark=provider.event_watermark()
        ready=tick-state.get('last_attempt',0)>=provider.MIN_FETCH_SECONDS
        refresh=ready and (watermark!=state.get('watermark') or
            tick-state.get('last_fetch',0)>=provider.FALLBACK_SECONDS or 'bedtime_minutes_ist' not in state)
        notices=[]
        if refresh:
            state['last_attempt']=tick
            sync.atomic_json(provider.STATE,state)
            notices=provider.refresh_notices(sync,state,activated,datetime.fromtimestamp(tick,provider.TZ))
            state.update(last_fetch=tick,watermark=watermark)
        now=int(time.time())
        if now-state.get('last_fetch',0)<1800:
            notices.extend(provider.bedtime_notices(state.get('bedtime_minutes_ist'),datetime.fromtimestamp(now,provider.TZ)))
        if not refresh and not notices:return
        seen=state.setdefault('seen',{})
        for key,text in notices:
            if key in seen or (key.startswith('before-bed:') and 'wind-down:'+key.partition(':')[2] in seen):
                continue
            # Commit in Q first. A crash before the checkpoint is safe to retry.
            disposition=enqueue(w,owner,key,text,now)
            seen[key]=dict(status=disposition,at=now)
        state['seen']={k:v for k,v in seen.items() if now-v['at']<45*86400}
        sync.atomic_json(provider.STATE,state)


if __name__=='__main__':
    import work
    provider=work.ROOT/'tools/baymax-coach-events.py'
    import runpy
    from types import SimpleNamespace
    try:
        poll(work,SimpleNamespace(**runpy.run_path(str(provider))))
    except Exception as error:
        # Provider exceptions may include private information.
        raise SystemExit('Coaching check failed ('+type(error).__name__+')') from None
