"""Move Q's transcript scrub onto Hermes' ordered memory writer.

This integration is scoped to the reviewed Hermes implementation. Unfamiliar
providers, other profiles and version changes keep the native sync contract.
"""
from copy import deepcopy
from collections import Counter
from functools import lru_cache, wraps
import hashlib
import json
import os
from pathlib import Path
from threading import BoundedSemaphore, Lock
import time

_MANAGER_SHA = "abd9b353ee27c60e22027abd18d7d0ef22d13f107632e2847d0c6a68251e4cfe"
_slots = BoundedSemaphore(3)


class Delta:
    """Session-local fingerprints only. Never save raw text or redaction results."""
    def __init__(self):
        self.salt=os.urandom(32)
        self.previous={}
        self.lock=Lock()

    def split(self, messages):
        changed, guards, keys = [], [], []
        occurrences=Counter()
        for i,row in enumerate(messages):
            data=json.dumps(row,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
            key=hashlib.blake2b(data,key=self.salt,digest_size=24).digest()
            occurrences[key]+=1
            identity=key,occurrences[key]
            keys.append(identity)
            previous=self.previous.get(identity)
            if previous is None:changed.append((i,row))
            elif previous:guards.append(row)
        return changed,guards,keys

    def commit(self,keys,changed,scrubbed):
        # Recheck previously masked rows alongside new text. Hermes propagates
        # a credential identified in one field to bare echoes in other fields.
        saved={key:self.previous.get(key,False) for key in keys}
        for (i,row),clean in zip(changed,scrubbed,strict=True):
            saved[keys[i]]=row!=clean
        self.previous=saved if len(saved)<=8192 else {}


@lru_cache(maxsize=3)
def _session_index(home,session,providers,rules):
    # Hermes can construct a new manager for every turn in the same DM.
    # Keep only fingerprints, never providers, managers, or message payloads.
    return Delta()


def _process(api,manager,providers,session,user,assistant,rows,author,stats,started):
    from agent import redact
    rules=tuple((k,tuple(v)) for k,v in getattr(redact,"_PLUGIN_PREFIX_PATTERNS",{}).items())
    kinds=tuple((type(p).__module__,type(p).__qualname__,p.name) for p in providers)
    delta=_session_index(manager._bound_scope["home_key"],session,kinds,rules)
    with delta.lock:
        stats.elapsed("Memory queue",started)
        if not manager._owner_allows("sync_turn") or manager._fork_turn_hooks_suppressed():return
        if (len(manager._providers)!=len(providers)
                or any(a is not b for a,b in zip(manager._providers,providers))):return
        incremental=bool(session and isinstance(rows,list) and all(
            type(p).sync_turn is api.MemoryProvider.sync_turn or
            (p.name=="mnemosyne" and not getattr(getattr(p,"_verbatim_ledger",None),"enabled",True))
            for p in providers))
        _write(api,manager,providers,session,user,assistant,rows,author,stats,delta,incremental)


def _write(api,manager,providers,session,user,assistant,rows,author,stats,delta,incremental):
    scan=time.monotonic()
    if incremental:
        changed,guards,keys=delta.split(rows)
        payload=[r for _,r in changed]
    else:
        payload,guards=rows,[]
    user,assistant,clean,author,_=api._redact_for_provider(user,assistant,payload,author,guards)
    stats.elapsed("Memory scrub",scan)
    stats.LOG.info("Q memory scan incremental=%s total=%d changed=%d privacy_rechecks=%d",
                   incremental,len(rows or []),len(clean or []),len(guards))
    delivered=0
    def sync(provider):
        nonlocal delivered
        options={"session_id":session}
        for key,value in (("messages",clean),("turn_author",author)):
            if value is not None and manager._provider_sync_accepts(provider,key):
                options[key]=value
        def write():
            nonlocal delivered
            provider.sync_turn(user,assistant,**options)
            delivered+=1
        manager._call_unless_stalled(provider,write)
    write_start=time.monotonic()
    manager._each_provider("sync_turn failed",sync,providers=list(providers))
    if incremental and delivered==len(providers):
        delta.commit(keys,changed,clean)
    else:
        delta.previous.clear()
    stats.elapsed("Memory write",write_start)


def install(w,stats):
    from agent import memory_manager as api
    from hermes_constants import hermes_home_key
    cls=api.MemoryManager
    if getattr(cls.sync_all,"_q_ordered",False):return
    if hashlib.sha256(Path(api.__file__).read_bytes()).hexdigest()!=_MANAGER_SHA:
        stats.LOG.warning("Q memory adapter inactive: unreviewed Hermes version")
        return
    key=hermes_home_key(w.home("q"))
    original=cls.sync_all

    @wraps(original)
    def submit(self,user_content,assistant_content,*,session_id="",messages=None,turn_author=None):
        def native():
            return original(self,user_content,assistant_content,session_id=session_id,
                            messages=messages,turn_author=turn_author)
        if (not messages or (self._bound_scope or {}).get("home_key")!=key
                or hermes_home_key()!=key or not any(p.name=="mnemosyne" for p in self._providers)):
            return native()
        if self._fork_turn_hooks_suppressed() or not self._owner_allows("sync_turn"):return
        user=self._strip_skill_scaffolding(user_content)
        if not user:return
        if not _slots.acquire(blocking=False):
            stats.LOG.warning("Q memory backlog: native privacy processing")
            return native()
        start=time.monotonic()
        try:
            # The gateway may mutate the list as soon as this hook returns.
            rows,author=deepcopy((messages,turn_author))
            providers=tuple(self._providers)
        except Exception:
            _slots.release()
            return native()
        def run():
            try:
                _process(api,self,providers,session_id,user,assistant_content,rows,author,stats,queued)
            except Exception as exc:
                # Never forward an unredacted or partially processed snapshot.
                stats.LOG.warning("Q memory processing failed (%s)",type(exc).__name__)
            finally:
                _slots.release()
        queued=time.monotonic()
        self._submit_background(run)
        stats.elapsed("Memory enqueue",start)
    submit._q_ordered=True
    cls.sync_all=submit
    stats.LOG.info("Q ordered memory adapter active")
