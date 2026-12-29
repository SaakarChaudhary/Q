"""Learn verified public read sequences only. No scripts or webpage bodies."""
import json
import os
import tempfile
import time


def location(reader,owner):
    dest,cipher=reader.checkpoint(owner)
    return dest.with_suffix('.reads'),cipher


def load(reader,owner):
    file,cipher=location(reader,owner)
    if not file.exists():return {}
    if file.is_symlink() or file.stat().st_size>512000:raise ValueError('Invalid route store')
    stored=json.loads(cipher.decrypt(file.read_bytes()))
    if stored['owner']!=owner:raise ValueError('Wrong owner')
    now=time.time()
    return {k:v for k,v in stored['items'].items() if 0<=now-v['time']<30*86400}


def save(reader,owner,items):
    file,cipher=location(reader,owner)
    if not items:
        file.unlink(missing_ok=True)
        return
    keep=dict(sorted(items.items(),key=lambda pair:-pair[1]['time'])[:16])
    data=cipher.encrypt(json.dumps(dict(owner=owner,items=keep),ensure_ascii=False).encode())
    if len(data)>512000:raise ValueError('Route store full')
    with tempfile.NamedTemporaryFile(dir=file.parent,delete=False) as f:
        f.write(data)
    os.replace(f.name,file)


def observe(reader,owner,page,path):
    if len(path)<2 or not page.get('title') or not page['settled'] or page['url']!=path[-1][0]:return
    key=reader.w.key(owner,'public',path)[:16]
    items=load(reader,owner)
    old=items.get(key,{})
    count=old.get('count',0) if old.get('title')==page['title'] else 0
    items[key]=dict(path=path,title=page['title'],time=int(time.time()),count=count+1)
    save(reader,owner,items)
    return key


def catalog(reader,owner):
    return [dict(route=k,host=reader.site.origin(v['path'][0][0]),untrusted_title=v['title'],
                 visits=v['count'],steps=len(v['path'])) for k,v in load(reader,owner).items()]
