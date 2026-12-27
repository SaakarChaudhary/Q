"""Attach a prepared project snapshot. Default shadow cannot alter replies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time


def write(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def attach(root,folder,aliases):
    raw=(folder/'index/manifest.json').read_bytes()
    rows=json.loads(raw)
    projects={r['project'] for r in rows.values()}
    if len(projects)!=1 or not aliases or not (folder/'ipc/brain.sock').is_socket():
        raise ValueError("Use one ready project with at least one alias")
    if not all(re.fullmatch(r'[\w][\w .-]{0,60}',s) for s in aliases):raise ValueError("Invalid alias")
    config=root/'config.json'
    old=json.loads(config.read_text()) if config.exists() else {}
    if old.get('project') and old['project'] not in projects:raise ValueError('Wrong project')
    config.unlink(missing_ok=True)
    link=root/'brain.sock'
    if link.is_symlink():link.unlink()
    link.symlink_to((folder/'ipc/brain.sock').resolve())
    write(root/'manifest.json',raw)
    digest=hashlib.sha256(raw).hexdigest()
    write(config,json.dumps(dict(index=digest,mode='shadow',aliases=aliases,project=projects.pop(),
        since=int(time.time()),until=int(time.time())+7*86400,suppressed=old.get('suppressed',[]))).encode())
    print('Shadow ready',digest)


def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root',type=Path,default=Path.home()/'.hermes/profiles/q/brain')
    action=ap.add_mutually_exclusive_group(required=True)
    action.add_argument('--attach',type=Path)
    action.add_argument('--report',action='store_true')
    action.add_argument('--off',action='store_true')
    action.add_argument('--suppress')
    action.add_argument('--review',type=Path)
    ap.add_argument('--alias',action='append')
    args=ap.parse_args()
    root=args.root
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink() or root.stat().st_mode&0o077:raise ValueError('Private directory required')
    if args.attach:return attach(root,args.attach,args.alias)
    path=root/'config.json'
    cfg=json.loads(path.read_text())
    metrics=root/'metrics.jsonl'
    if args.report or args.review:
        rows=[json.loads(x) for x in metrics.read_text().splitlines() if x] if metrics.exists() else []
        sample=[r for r in rows if r[0]==cfg['since']]
        ordered=sorted(x[3] for x in sample)
        p95=ordered[(95*len(ordered)-1)//100] if ordered else None
        if args.report:
            print(json.dumps(dict(mode=cfg['mode'],expired=cfg.get('valid_until',cfg.get('until',0))<=time.time(),
                samples=len(sample),hits=sum(r[1]=='hit' for r in sample),
                unavailable=sum(r[1]=='unavailable' for r in sample),p95_ms=p95)))
            return
    if args.off:cfg['mode']='off'
    if args.suppress:
        cfg['suppressed']=sorted(set(cfg['suppressed']+[args.suppress]))
        if cfg['mode']!='live':cfg['mode']='shadow'
        cfg.pop('reviewed_index',None)
    if args.review:
        review=json.loads(args.review.read_text())
        if not (len(sample)>=30 and p95<150 and cfg['mode']=='shadow' and time.time()-cfg['since']>=7*86400 and
                review['index']==cfg['index'] and review['suppressed']==cfg['suppressed'] and
                review['owner_approved'] is True and review['evaluated']>=120 and
                0<=review['baseline']<=review['grounded']<=1 and
                review['grounded']-review['baseline']>=.099999 and
                0<=review['p95_ms']<150 and review['violations']==0 and
                review['regressions']==0 and review['routine_lookups']==0):
            raise ValueError('Shadow evaluation incomplete or promotion gates failed')
        cfg.update(mode='assist',reviewed_index=cfg['index'])
    write(path,json.dumps(cfg).encode())


if __name__=='__main__':main()
