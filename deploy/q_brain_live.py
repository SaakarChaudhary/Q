"""Build immutable projections. Publish only after an offline index and broker check."""
import collections
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
from contextlib import closing
import subprocess
import sys
import time

import q_brain_capture
import q_brain_notes

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home() / '.hermes'
PROFILE = HOME / 'profiles/q/brain'
ALIASES = {'quartermaster': ['Q', 'Quartermaster', 'Jarvis'], 'formula-works': ['Formula Works', 'Formula-Works']}
TOPICS = set('spaces space memory deployment release search website workflow design agent telegram graph recall app testing database automation backend integration dashboard api monitoring review watch'.split())


def outcomes(path, owner, now):
    # Only count validated work that has a corresponding persisted result.
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        rows = db.execute("""SELECT (w.cadence IS NOT NULL AND w.cadence>0), count(*), max(r.created),
                 max(lower(v.report) LIKE '%source%' OR lower(v.report) LIKE '%url%'),
                 max(lower(v.report) LIKE '%time%' OR lower(v.report) LIKE '%date%'),
                 max(lower(v.report) LIKE '%count%' OR lower(v.report) LIKE '%total%')
          FROM validations v JOIN work w ON v.task=w.id
          JOIN results r ON r.task=v.task AND r.slot=v.slot AND r.revision=v.rev
          WHERE v.ok=1 AND w.origin='q' AND w.worker='q' AND w.kind='watch'
          AND w.chat=? AND r.created BETWEEN ? AND ? GROUP BY 1""", (owner, now-2592000, now))
        for recurring, count, stamp, source, dates, totals in rows:
            topics = [term for present,term in ((source,'sources'),(dates,'time or dates'),(totals,'counts or totals')) if present]
            lesson = (' Past review evidence mentioned '+', '.join(topics)+'.') if topics else ''
            label = 'Recurring' if recurring else 'One-time'
            yield dict(id='validated-'+label.lower(), project='quartermaster', revision=int(stamp),
                       source='validator', kind='outcome', expires=int(stamp)+2592000,
                       text=f'{label} watch workflow history. {count} saved results passed independent review in the last 30 days.{lesson} Check the stored result and validation together before reporting success. Delivery is separate.')


def graph(items):
    rows = {}
    for item in items:
        key = hashlib.sha256((item['project']+'/'+item['id']).encode()).hexdigest()[:32]
        rows['notes/'+key] = item
    # Notes with identical topic sets have the same topic-only ranking.
    # Keep four candidates so removing the query note still leaves three.
    groups=collections.defaultdict(list)
    postings=collections.defaultdict(list)
    terms={}
    tags={}
    for k,r in rows.items():
        project=r['project']
        words=set(re.findall('[a-z]+',r['text'].lower()))
        tags[k]=frozenset(TOPICS & words)
        groups[project,tags[k]].append(k)
        terms[k]={w for w in words if len(w)>=5}
        for word in terms[k]:
            postings[project,word].append(k)
    buckets=collections.defaultdict(list)
    for (project,topics),members in groups.items():
        if topics:
            buckets[project].append((topics,sorted(members,reverse=True)[:4]))
    for (project,topics),members in groups.items():
        common=sorted(((len(topics & other),j)
                       for other,peers in buckets[project] if topics & other
                       for j in peers),reverse=True)[:4] if topics else []
        for k in members:
            edges=[e for e in common if e[1]!=k]
            # Count only words shared by at most eight records in this project.
            overlap=collections.Counter()
            for w in terms[k]:
                peers=postings[project,w]
                if 1<len(peers)<=8:overlap.update(peers)
            for j,count in overlap.items():
                if j!=k and count>=3 and not topics & tags[j] and count>=.15*min(len(terms[k]),len(terms[j])):
                    edges.append((count/2,j))
            rows[k]['related']={j:sorted(topics & tags[j]) or ['shared terminology']
                               for _,j in sorted(edges,reverse=True)[:3]}
    return rows


def obsidian():
    return (ROOT/'obsidian.active').is_file()


def snapshot():
    if obsidian():
        q_brain_notes._PROJECTS['q spaces']='quartermaster'
        settings=ROOT/'obsidian-projects.json'
        if settings.is_file() and not settings.is_symlink() and not settings.stat().st_mode & 0o077:
            for slug,names in json.loads(settings.read_text()).items():
                if slug in ALIASES or not re.fullmatch('[a-z][a-z0-9-]{1,55}',slug):continue
                if not names or any(not re.fullmatch('[a-zA-Z0-9 -]{3,60}',n) or n.casefold() in q_brain_notes._PROJECTS or q_brain_notes._blocked(n) for n in names):continue
                ALIASES[slug]=names
                q_brain_notes._PROJECTS.update({n.casefold():slug for n in names})

    owner = re.search(r"""(?m)^TELEGRAM_HOME_CHANNEL=["']?([0-9]+)""", (HOME/'.env').read_text())[1]
    folder = Path(json.loads((ROOT.parent.parent/'obsidian-brain/config.json').read_text())['folder'])
    now = time.time()
    items = list(json.loads((ROOT.parent/'qpublic1/index/manifest.json').read_bytes()).values())
    items.extend(q_brain_notes.collect(folder, now))
    items.extend(q_brain_capture.collect(HOME, owner, now))
    items.extend(outcomes(HOME/'shared-context/work.sqlite3', owner, now))
    print(collections.Counter(r.get('source','baseline') for r in items),flush=True)
    return graph(items)


def prepare(rows, raw):
    gen = ROOT / ('gen-'+os.urandom(8).hex())
    (gen/'pages/notes').mkdir(parents=True)
    (gen/'ipc').mkdir()
    (gen/'manifest.json').write_bytes(raw)
    for key, item in rows.items():
        links = ' '.join('[['+target+']]' for target in item['related'])
        body = re.sub(r'[\[\]<>#\r\n]', ' ', item['text'])
        (gen/'pages'/(key+'.md')).write_text('# '+item['project']+' '+item.get('kind','reference')+'\n\n'+body+'\n\n'+links+'\n')
    subprocess.run(['bash', ROOT/'deploy/q_brain_engine.sh','build',gen.name],check=True)
    return gen


def write(path, data):
    temp = path.with_suffix('.next')
    temp.write_bytes(data)
    temp.replace(path)


def check(gen, digest, rows):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        client.connect(str(gen/'ipc/brain.sock'))
        client.sendall(json.dumps(dict(index=digest, project='quartermaster', terms=['docker'])).encode()+b'\n')
        keys = json.loads(client.makefile('rb').readline(2048))
        return bool(keys) and all(rows[k]['project']=='quartermaster' for k in keys)


def publish(gen, raw, rows, old):
    pointer = ROOT/'current'
    path = PROFILE/'config.json'
    digest = hashlib.sha256(raw).hexdigest()
    previous = pointer.read_bytes() if pointer.exists() else None
    ctl = ['systemctl','--user']
    if previous != gen.name.encode():
        write(pointer, gen.name.encode())
        subprocess.run(ctl+['restart','q-brain-live.service'],check=True)
    try:
        for _ in range(60):
            try:
                if check(gen, digest, rows):
                    break
            except (OSError, ValueError):
                pass
            time.sleep(1)
        else:
            raise RuntimeError('broker unavailable')
        if json.loads(path.read_bytes()) != old:
            raise RuntimeError('configuration changed')
        cfg = dict(index=digest, projects=ALIASES, mode='live', owner_enabled=True,
                   since=old.get('since',int(time.time())), suppressed=old.get('suppressed',[]),
                   valid_until=int(time.time())+3600)
        target = gen/'ipc/brain.sock'
        socket_path = PROFILE/'brain.sock'
        if not socket_path.is_symlink() or os.readlink(socket_path)!=str(target):
            link = PROFILE/'new.sock'
            link.unlink(missing_ok=True)
            link.symlink_to(target)
            link.replace(socket_path)
        # A heartbeat refreshes the config lease, not an unchanged data file.
        manifest=PROFILE/'manifest.json'
        if manifest.is_symlink() or not manifest.is_file() or manifest.read_bytes()!=raw:
            write(manifest,raw)
        write(path,json.dumps(cfg).encode())
    except Exception:
        if previous and previous != gen.name.encode():
            write(pointer,previous)
            subprocess.run(ctl+['restart','q-brain-live.service'],check=True)
        raise
    for stale in ROOT.glob('gen-*'):
        if stale!=gen and re.fullmatch('gen-[a-f0-9]{16}',stale.name):
            shutil.rmtree(stale)
    print('Ready', gen.name, len(rows),flush=True)


def share(rows):
    # A stable keyed record avoids importing the aggregate back as new evidence.
    import runpy
    for r in rows.values():
        if r.get('source')!='validator':
            continue
        key = 'q-validation/'+r['id']+'/'+str(r['revision'])
        marker = ROOT/('last-'+r['id'])
        if marker.exists() and marker.read_text()==key:
            continue
        ledger = runpy.run_path(str(ROOT.parent.parent/'obsidian-brain/brain.py'))
        result = ledger['save']('Jarvis',r['text'],origin='Hermes',key=key,labels=['Workflow review'])
        if result.get('saved') or result.get('duplicate'):
            write(marker,key.encode())


def main(action):
    os.umask(0o077)
    with (ROOT/'sync.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        config = PROFILE/'config.json'
        old = json.loads(config.read_bytes())
        if action=='sync':
            if old.get('mode')!='live' or old.get('owner_enabled') is not True:
                return
        elif action!='enable':
            raise ValueError('choose sync or enable')
        if not (ROOT/'rollback').exists():
            shutil.copytree(PROFILE, ROOT/'rollback',symlinks=True)
        rows = snapshot()
        raw = json.dumps(rows,sort_keys=True).encode()
        for gen in sorted(ROOT.glob('gen-*'),key=lambda d:d.stat().st_mtime,reverse=True):
            ready = gen/'ready.json'
            if (ready.is_file() and time.time()-ready.stat().st_mtime<86400
                    and ((json.loads(ready.read_bytes()).get('engine')=='obsidian-fts5-v1') if obsidian() else json.loads(ready.read_bytes()).get('dream')) and (gen/'manifest.json').read_bytes()==raw):
                break
        else:
            gen = prepare(rows,raw)
        publish(gen,raw,rows,old)
        share(rows)


if __name__=='__main__':
    main(sys.argv[1])
