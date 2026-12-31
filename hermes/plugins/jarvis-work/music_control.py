"""Owner DM → private Unix socket → the signed-in Mac's outbound SSH stream."""
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import sys
import time

ROOT=Path.home()/".local/share/q-music"
OFFLINE="Your Mac music connection is offline. I didn’t queue any playback changes."
UNCERTAIN="I couldn’t verify the result on your Mac. I won’t repeat the command."
_SIMPLE={
    "status":r"(?:what(?:'s| is) playing(?: right now)?|what song is playing|now playing|music status)",
    "library":r"(?:check (?:my )?apple music(?: connection| library)?|is apple music connected)",
    "playlists":r"(?:(?:show|list)(?: me)? (?:my )?(?:apple music )?playlists|what playlists do i have)",
    "outputs":r"(?:list|show)(?: me)? (?:my )?airplay (?:speakers|devices|outputs)",
    "volume":r"(?:what(?:'s| is) (?:the |my )?(?:apple )?music volume|check (?:apple )?music volume)",
    "play":r"(?:play|resume|start|unpause) (?:my )?(?:apple )?music",
    "pause":r"pause (?:my |the )?(?:(?:apple )?music|song|track)",
    "stop":r"stop (?:my |the )?(?:apple )?music",
    "next":r"(?:(?:skip|next)(?: the| this)? (?:song|track)|skip this song)",
    "previous":r"previous (?:song|track)",
}
_NAMED={
    "output":r"(?:switch|set) (?:apple music )?(?:airplay|music output) to (.+)",
    "create":r"create (?:an? )?apple music playlist (?:called |named )?(.+)",
    "add":r"add (?:this|the current) (?:song|track) to (?:my )?(?:apple music )?playlist (.+)",
    "playlist":r"play (?:my |the )?(?:apple music )?playlist (.+)",
    "search":r"(?:find|search(?: for)?) (.+) in (?:my )?(?:apple music|music library)",
}


def parse(text):
    if not isinstance(text,str) or not text.isprintable() or len(text)>200:return
    text=re.sub(r"^(?:please |can you |could you )","",text.strip().replace("’","'"),flags=re.I).rstrip("?.!")
    if re.search(r"(?i)[;|<>]|https?://|\b(?:and then|then|also|and (?:send|post|email|delete|turn|change|play|pause|set|add|share))\b",text):return
    base=re.sub(r" (?:on|in) (?:my )?(?:apple music|mac)$","",text,flags=re.I)
    for op,pattern in _SIMPLE.items():
        if re.fullmatch(pattern,base,re.I):return op,""
    if re.fullmatch(r"(?:rewind|go back) (?:the )?(?:song|track|music)",base,re.I):
        return "rewind","10"
    if base!=text and base.casefold() in ("pause","play","resume","stop","skip","next","previous"):
        return {"resume":"play","skip":"next"}.get(base.casefold(),base.casefold()),""
    m=re.fullmatch(r"(?:rewind|go back) (\d{1,3}) seconds?",base,re.I)
    if m and base!=text and 0<int(m[1])<=600:return "rewind",m[1]
    m=re.fullmatch(r"(?:set )?(?:the )?(?:(?:apple )?music volume|volume(?=.+ on apple music)) (?:to )?(100|[0-9]{1,2})%?(?: on apple music)?",text,re.I)
    if m:return "volume",m[1]
    m=re.fullmatch(r"(?:set |turn )?(?:apple music |music )?(shuffle|repeat) (?:to )?(off|on|all|one)",base,re.I)
    if m and ("music" in text.lower() or base!=text):
        op,value=m[1].lower(),m[2].lower()
        if value in (("on","off") if op=="shuffle" else ("one","all","off")):return op,value
    m=re.fullmatch(r"(?:pause|stop) (?:the |my )?(?:apple )?music in (\d{1,3}) (?:mins?|minutes?)",base,re.I)
    if m and 0<int(m[1])<=180:return "sleep",m[1]
    if re.fullmatch("cancel (?:the |my )?(?:apple )?music sleep timer",base,re.I):return "sleep","0"
    for op,pattern in _NAMED.items():
        m=re.fullmatch(pattern,text if op=="search" else base,re.I)
        if m and 0<len(m[1].strip())<=120:return op,m[1].strip()
    m=re.fullmatch(r"play (.{1,120}?) (?:on|in) (?:my )?apple music",text,re.I)
    if m:return "track",re.sub(" by "," ",m[1],flags=re.I)


def _read(stream):
    line=stream.readline(4097)
    if len(line)>4096 or not line.endswith(b"\n"):raise ValueError("Invalid message")
    obj=json.loads(line)
    if not isinstance(obj,dict):raise ValueError("Invalid message")
    return obj


def _line(obj):
    return (json.dumps(obj,ensure_ascii=False)+"\n").encode()


def request(command,*,root=ROOT):
    request_id=secrets.token_hex(12)
    op,value=command
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(8)
        try:client.connect(str(root/"music.sock"))
        except OSError:return OFFLINE
        try:
            client.sendall(_line(dict(id=request_id,operation=op,argument=value,expires=time.time()+7)))
            with client.makefile('rb') as stream:response=_read(stream)
            text=response.get('text')
            if (response.get('id')==request_id and isinstance(text,str) and 0<len(text)<=1800
                    and not re.search(r"(?i)MEDIA:|https?://|<[^>]*>|\]\(",text)
                    and all(c.isprintable() or c=='\n' for c in text)):
                return text
        except (OSError,ValueError):pass
    return UNCERTAIN


def execute(w,owner,mid,command):
    """Reserve each delivery before an effect, including across gateway restarts."""
    if owner!=w.owner() or not str(mid).isdigit():raise ValueError("Unverified music command")
    op,arg=command
    if op in ("status","library","playlists","outputs","search") or (op=="volume" and not arg):
        return request(command)
    with w.db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS q_music_receipts (event TEXT PRIMARY KEY, stamp INTEGER)")
        c.execute("DELETE FROM q_music_receipts WHERE stamp<?",(int(time.time())-86400*30,))
        if not c.execute("INSERT OR IGNORE INTO q_music_receipts VALUES (?,?)",
                (w.key("music",owner,str(mid)),int(time.time()))).rowcount:
            return "I already handled this music request. I won’t repeat it."
    return request(command)


def bridge(root=ROOT):
    os.umask(0o077)
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink() or root.stat().st_mode & 0o077:raise PermissionError()
    path=root/"music.sock"
    with (root/"lock").open("a") as lock, socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        path.unlink(missing_ok=True)
        server.bind(str(path))
        server.listen(3)
        try:
            while True:
                ready,_,_=select.select([server,sys.stdin.buffer],[],[])
                if sys.stdin.buffer in ready:return
                client,_=server.accept()
                with client:
                    client.settimeout(2)
                    try:
                        with client.makefile('rb') as stream:job=_read(stream)
                        if not 0<job['expires']-time.time()<=8:continue
                    except (KeyError,ValueError,TypeError,OSError):continue
                    sys.stdout.buffer.write(_line(job))
                    sys.stdout.buffer.flush()
                    if not select.select([sys.stdin.buffer],[],[],10)[0]:return
                    result=_read(sys.stdin.buffer)
                    if job['id']!=result.get('id'):return
                    try:client.sendall(_line(result))
                    except OSError:pass
        finally:path.unlink(missing_ok=True)


if __name__=="__main__" and sys.argv[1:]==["--bridge"]:bridge()
