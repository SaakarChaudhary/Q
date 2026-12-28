"""Local RAM history for Q on a Linux cgroup v2 host. No messages or process arguments."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time
from datetime import datetime, timezone

MB=1024**2
DAY=86400
ROOT=Path('/sys/fs/cgroup')
UNITS={'gateway':'hermes-gateway','events':'jarvis-events','jobs':'jarvis-work',
       'brain_sync':'q-brain-sync','spaces':'q-spaces'}
MAX_AGE=30*DAY


def read(path,default=''):
    try:return path.read_text().strip()
    except OSError:return default


def fields(path):
    return {parts[0].rstrip(':'):int(parts[1]) for line in read(path).splitlines()
            if len(parts:=line.split())>=2 and parts[1].isdigit()}


def group(path):
    size=read(path/'memory.current')
    if not size.isdigit():return None
    stats=fields(path/'memory.stat')
    return dict(current=int(size)//MB,working=max(0,int(size)-stats.get('inactive_file',0))//MB,
                anon=stats.get('anon',0)//MB,peak=int(read(path/'memory.peak','0') or '0')//MB,
                oom=fields(path/'memory.events').get('oom_kill',0))


def snapshot():
    m=fields(Path('/proc/meminfo'))
    total=m['MemTotal']//1024
    available=m['MemAvailable']//1024
    pressure=read(Path('/proc/pressure/memory'))
    full=next((float(v.split('=')[1]) for l in pressure.splitlines() if l.startswith('full ')
               for v in l.split() if v.startswith('avg60=')),None)
    result=dict(total=total,available=available,used=total-available,stall60=full,
                host_oom=fields(Path('/proc/vmstat')).get('oom_kill',0),
                swap=(m['SwapTotal']-m['SwapFree'])//1024,swap_total=m['SwapTotal']//1024)
    uid=os.getuid()
    base=ROOT/f'user.slice/user-{uid}.slice/user@{uid}.service/app.slice'
    groups={key:group(base/(name+'.service')) for key,name in UNITS.items()}
    try:
        listing=subprocess.check_output(['docker','ps','--no-trunc','--format','{{.ID}} {{.Names}} {{.Image}}'],
            timeout=4,stderr=subprocess.DEVNULL,text=True)
        for line in listing.splitlines():
            ident,name,image=line.split(maxsplit=2)
            key={'q-machine':'vm','jarvis-reliability-agent':'integrations'}.get(name)
            if image=='q-private-web:1' and not key:key='sandbox_'+ident[:8]
            if key and len(ident)==64 and ident.isalnum():
                groups[key]=group(ROOT/'system.slice'/('docker-'+ident+'.scope'))
    except (OSError,ValueError,subprocess.SubprocessError):
        result['docker_unavailable']=True
    result['groups']={k:v for k,v in groups.items() if v is not None}
    return result


def record(c,now,row):
    c.execute("CREATE TABLE IF NOT EXISTS samples(stamp INTEGER PRIMARY KEY,body TEXT NOT NULL)")
    previous=c.execute("SELECT stamp,body FROM samples ORDER BY stamp DESC LIMIT 2").fetchall()
    c.execute("INSERT OR REPLACE INTO samples VALUES(?,?)",(now,json.dumps(row,separators=(',',':'))))
    c.execute("DELETE FROM samples WHERE stamp<?",(now-MAX_AGE,))
    c.execute("CREATE TABLE IF NOT EXISTS alarm(id INTEGER PRIMARY KEY,state INTEGER)")
    active=c.execute("SELECT state FROM alarm WHERE id=1").fetchone()
    def low(sample):
        return sample['available']<max(512,sample['total']*.12) or (sample['stall60'] or 0)>=1.0
    bad=low(row) and len(previous)==2 and now-previous[-1][0]<=210 and all(low(json.loads(x[1])) for x in previous)
    if previous and row['host_oom']>json.loads(previous[0][1])['host_oom']:
        print("<3>Host recorded a new OOM kill. Check memory events and kernel journal.")
    if active and active[0] and not low(row):print("<5>Host memory pressure recovered.")
    if bad and not (active and active[0]):print("<4>Persistent memory pressure. Run q_ram.py --hours 1.")
    c.execute("INSERT OR REPLACE INTO alarm VALUES(1,?)",(int(bad or bool(active and active[0] and low(row))),))


def report(c,now,hours):
    rows=[(t,json.loads(body)) for t,body in c.execute(
        "SELECT stamp,body FROM samples WHERE stamp>=? ORDER BY stamp",(now-hours*3600,))]
    if not rows:return {'samples':0}
    def stats(vals):
        ordered=sorted(vals)
        return dict(n=len(vals),latest=vals[-1],min=min(vals),median=ordered[len(vals)//2],
                    p95=ordered[(len(vals)*95-1)//100],max=max(vals))
    names=sorted({k for _,r in rows for k in r['groups'] if not k.startswith('sandbox_')})
    buckets={k:stats([r['groups'][k]['working'] for _,r in rows if k in r['groups']]) for k in names}
    buckets['offline_containers']=stats([sum(v['working'] for k,v in r['groups'].items() if k.startswith('sandbox_'))
                                         for _,r in rows if not r.get('docker_unavailable')]) if any(
        not r.get('docker_unavailable') for _,r in rows) else None
    return dict(samples=len(rows),last_utc=datetime.fromtimestamp(rows[-1][0],timezone.utc).isoformat(),
                age_seconds=now-rows[-1][0],available_mib=stats([r['available'] for _,r in rows]),
                working_mib=buckets,host_oom_delta=sum(max(0,b[1]['host_oom']-a[1]['host_oom']) for a,b in zip(rows,rows[1:])),
                latest=rows[-1][1])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--sample',action='store_true')
    parser.add_argument('--hours',type=int,default=24)
    parser.add_argument('--now',action='store_true')
    args=parser.parse_args()
    os.umask(0o077)
    path=Path.home()/'.local/state/q-ram/history.db'
    now=int(time.time())
    if args.now:print(json.dumps(snapshot(),indent=2))
    elif args.sample:
        path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        with sqlite3.connect(path) as c:record(c,now,snapshot())
    else:
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as c:
            print(json.dumps(report(c,now,max(1,min(args.hours,720))),indent=2))
