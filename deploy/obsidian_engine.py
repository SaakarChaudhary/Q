"""Offline, rebuildable keyword + semantic index for Q's Obsidian notes."""
import collections
import math
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

# Normalize common changes of tense and vocabulary without changing the
# literal matches or exposing any stored document outside its project.
_CONCEPTS={word:group[0] for group in (
    ('restore','restored','restoring','restoration','recover','recovery','resume','resuming'),
    ('collect','capture','ingest','ingestion','import','importing','collection'),
    ('release','deployment','deployed','deploy','rollout'),
    ('browser','browsing','chromium','playwright'),
    ('website','webpage','site'),
    ('server','host','vps'),
    ('fault','failure','failed','error','errors'),
    ('store','stored','save','saved','persist','persistent','persistence'),
    ('approval','permission','consent','authorization'),
    ('price','pricing','cost','costs'),
    ('removed','remove','deleted','deletion','delete'),
    ('choose','chosen','chose','select','selected','pick','picked'),
    ('original','first','initial'),
    ('event','exhibition','show'),
    ('export','exported','exporting','exports'),
    ('download','downloaded','downloads'),
    ('upload','uploaded','uploads'),
    ('investigation','investigated','audit','audited'),
    ('report','recap','summary','summaries'),
    ('correct','correction','corrected','fix','fixed'),
) for word in group}


def concept(word):
    word=word.lower()
    if word in _CONCEPTS:return _CONCEPTS[word]
    if word.endswith('ies') and len(word)>4:word=word[:-3]+'y'
    elif word.endswith('ed') and len(word)>4:word=word[:-2]
    elif word.endswith('s') and len(word)>4 and not word.endswith(('ss','us','is')):word=word[:-1]
    if len(word)>5 and word.endswith('e'):word=word[:-1]
    return _CONCEPTS.get(word,word)


class Keywords:
    def __init__(self,rows):
        self.vocab={key:{concept(w) for w in re.findall(r'[\w-]{2,48}',r['text'].casefold())+re.findall(r'\w{2,48}',r['text'].casefold())} for key,r in rows.items()}
        counts=collections.Counter(r['project'] for r in rows.values())
        df=collections.Counter((rows[key]['project'],term) for key,words in self.vocab.items() for term in words)
        self.weights={pair:1+math.log((1+counts[pair[0]])/(1+n)) for pair,n in df.items()}
        self.db=sqlite3.connect(':memory:',check_same_thread=False)
        self.db.execute("CREATE VIRTUAL TABLE notes USING fts5(slug UNINDEXED, project UNINDEXED, body)")
        self.db.executemany("INSERT INTO notes VALUES (?,?,?)",
                            ((k,r['project'],r['text']) for k,r in rows.items()))
        self.db.commit()

    def relevance(self,project,terms):
        terms={concept(w) for w in terms if w not in {'find','latest','recent','last','size','did','many','much','long','decisions','decision'}}
        weights={w:self.weights.get((project,w),1.) for w in terms}
        total=sum(weights.values()) or 1.
        def measure(key):
            matches=self.vocab[key].intersection(weights)
            score=sum(weights[w] for w in matches)/total
            return score,len(matches)
        return measure

    def narrow(self,project,terms,scores):
        # Prefer evidence containing every qualifier to a semantic near match.
        # If an unknown qualifier separates otherwise indistinguishable records,
        # keep the ambiguity out of the prompt rather than guessing a subject.
        wanted={concept(w) for w in terms if w not in {'find','latest','recent','last','did','many','much','long','which','was','our','me','remind','decision','asked','size'}}
        if not wanted:return scores
        exact={k:s for k,s in scores.items() if wanted<=self.vocab[k]}
        if exact:
            # Exclude a near-identical alternative that omits a named qualifier.
            # Different supporting evidence can still be useful.
            def collision(candidate):
                a=self.vocab[candidate]
                return any(len(a & self.vocab[j]) >= .6*max(len(a),len(self.vocab[j])) for j in exact)
            return {k:s+(.15 if k in exact else 0) for k,s in scores.items()
                    if k in exact or not collision(k)}
        missing={w for w in wanted if (project,w) not in self.weights}
        known=wanted-missing
        if missing and len(known)>=2 and len(wanted)<=4 and sum(known<=self.vocab[k] for k in scores)>=2:
            return {}
        return scores

    def find(self,query,project=None):
        words=re.findall(r'[\w-]{2,48}',query.casefold())[:10]
        if not words:return []
        expr=' OR '.join('"'+t+'"' for t in words)
        return [r[0] for r in self.db.execute(
            "SELECT slug FROM notes WHERE notes MATCH ? AND (? IS NULL OR project=?) ORDER BY rank LIMIT 12",
            (expr,project,project))]


def main():
    os.umask(0o077)
    base=Path('/brain')
    rows=json.loads((base/'manifest.json').read_bytes())
    if not rows:raise ValueError('Empty projection')
    sys.path.insert(0,str(Path(__file__).parent))
    import q_brain_vectors as vectors
    import q_brain_server as server
    # Use the existing local model directly, with no HTTP listener.
    vectors._encoder=vectors._load('/enc')
    import numpy as np
    if sys.argv[1]=='build':
        edges=0
        for r in rows.values():
            for link in r.get('related',{}):
                if rows[link]['project']!=r['project']:raise ValueError('Unscoped link')
                edges+=1
        index=Keywords(rows)
        if not index.find('docker','quartermaster'):raise ValueError('Keyword verification failed')
        keys=list(rows)
        matrix=np.array([v for i in range(0,len(keys),128)
                         for v in vectors.encode([rows[k]['text'] for k in keys[i:i+128]])],dtype=np.float32)
        if matrix.shape!=(len(keys),384) or not np.isfinite(matrix).all():raise ValueError('Invalid vectors')
        np.save(base/'vectors.npy',matrix,allow_pickle=False)
        stats=dict(engine='obsidian-fts5-v1',page_count=len(rows),embedded_count=len(matrix),
                   links=edges,orphans=sum(not r.get('related') for r in rows.values()),built=int(time.time()))
        (base/'ready.json').write_text(json.dumps(stats))
        print(stats,flush=True)
    elif sys.argv[1]=='serve':
        matrix=np.load(base/'vectors.npy',allow_pickle=False)
        if matrix.shape!=(len(rows),384):raise ValueError('Wrong generation')
        server.serve(base,base/'ipc',hybrid=True,backend=Keywords(rows),embeddings=matrix)
    else:raise ValueError('Unsupported operation')


if __name__=='__main__':main()
