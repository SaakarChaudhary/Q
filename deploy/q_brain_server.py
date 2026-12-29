"""Single-project, read-only MCP bridge. Run inside Q's offline memory container."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as SearchTimeout
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socketserver
import subprocess
import time


class Brain:
    def __init__(self):
        self.proc=subprocess.Popen(['/gbrain','serve','--access','read-only','--surface','starter'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        self.counter=0
        self.call('initialize',protocolVersion='2024-11-05',capabilities={},clientInfo={'name':'Q','version':'1'})
        self.call('notifications/initialized',notify=True)
        tools={x['name'] for x in self.call('tools/list')['tools']}
        if 'search' not in tools or tools.intersection({'put_page','delete_page','remember','add_link'}):
            raise RuntimeError("Unexpected memory permissions")

    def call(self,method,notify=False,**params):
        self.counter+=1
        obj=dict(jsonrpc='2.0',method=method,params=params)
        if not notify:obj['id']=self.counter
        print(json.dumps(obj),file=self.proc.stdin,flush=True)
        if notify:return
        while True:
            line=self.proc.stdout.readline(1048576)
            if not line:raise BrokenPipeError
            if line.startswith('{'):
                reply=json.loads(line)
                if reply.get('id')==self.counter:return reply['result']

    def find(self,query):
        result=self.call('tools/call',name='search',arguments=dict(query=query,limit=12,match='keyword'))
        if result.get('isError'):return []
        rows=json.loads(result['content'][0]['text'])
        return list(dict.fromkeys(r['slug'] for r in rows if r.get('source_id')=='default'))


def serve(index=Path('/index'),ipc=Path('/ipc'),hybrid=False,backend=None,embeddings=None):
    os.umask(0o077)
    raw=(index/'manifest.json').read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    records=json.loads(raw)
    if not hybrid and len({x['project'] for x in records.values()})!=1:raise ValueError('One project per index')
    brain=backend or Brain()
    signal.alarm(45)
    brain.find('readiness')
    signal.alarm(0)

    if hybrid:
        import q_brain_vectors
        import numpy as np
        executor=ThreadPoolExecutor(max_workers=1)
        pending=None
        keys=list(records)
        matrix=embeddings if embeddings is not None else np.array(q_brain_vectors.encode([records[k]['text'] for k in keys]),dtype=np.float32)
        memberships=[set(re.findall(r'[\w-]{2,48}',records[k]['text'].casefold())) for k in keys]

    def rank(project,terms):
        nonlocal pending
        # One MCP call at a time. Bound the optional keyword bonus so a
        # slow database never queues a backlog of private search requests.
        future=None
        if pending is None or pending.done():
            pending=future=executor.submit(brain.find,' '.join(terms),*([project] if backend else []))
        hits=[]
        terms=[t for t in terms if t not in {'decide','decided','handle','handled','history','suggest','discuss','happened','project','plan','ideas','previously','changed','recommend'}] or terms

        query=np.array(q_brain_vectors.encode([' '.join(terms)])[0],dtype=np.float32)
        if future:
            try:hits=future.result(timeout=.025)
            except SearchTimeout:pass
        scores={}
        relevance=backend.relevance(project,terms) if backend else None
        for i,sim in enumerate(matrix @ query):
            k=keys[i]
            r=records[k]
            if r['project']!=project or (r['expires'] and r['expires']<=time.time()):continue
            overlap=len(memberships[i].intersection(terms))/len(terms)
            strength,count=relevance(k) if relevance else (0,0)
            if sim<.42 and overlap<.5 and not (count>=2 and strength>=.42):continue
            scores[k]=float(sim)+.86*strength+.32*overlap+(.06 if backend else .15)*(k in hits)+.04*(r.get('kind')=='correction')
        if backend:scores=backend.narrow(project,terms,scores)
        if not scores:return []
        related=records[max(scores,key=scores.get)].get('related',{})
        return sorted(scores,key=lambda k:scores[k]+.06*(k in related),reverse=True)

    class Request(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(.2)
            try:
                data=json.loads(self.rfile.readline(2048))
                terms=data['terms']
                if data['index']!=digest or not isinstance(terms,list) or not 1<=len(terms)<=10:return
                if not all(isinstance(t,str) and re.fullmatch(r'[\w-]{2,48}',t) for t in terms):return
                # Process watchdog is independent of the much shorter caller deadline.
                signal.alarm(5)
                hits=[] if hybrid else brain.find(' '.join(terms))
                active=[k for k in hits if k in records and
                        (records[k]['expires'] is None or records[k]['expires']>time.time())]
                if hybrid:active=rank(data['project'],terms)
                self.wfile.write(json.dumps(active[:3]).encode()+b'\n')
            except (OSError,ValueError,KeyError,TypeError):
                if not backend and brain.proc.poll() is not None:os._exit(1)
            finally:signal.alarm(0)

    path=ipc/'brain.sock'
    path.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(path),Request) as server:
        print('Memory ready',len(records),flush=True)
        server.serve_forever()


if __name__=='__main__':serve()
