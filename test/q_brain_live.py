"""Disposable live-mode integration checks without service credentials."""
import asyncio
import hashlib
import json
from pathlib import Path
import sqlite3
from contextlib import closing
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'deploy'))
sys.path.insert(0,str(ROOT/'hermes/plugins/jarvis-work'))
import q_brain_live as live
import q_brain_engine as engine
import project_memory as memory


class Live(unittest.TestCase):
    def test_skipped_maintenance_is_not_ready(self):
        from types import SimpleNamespace
        def invoke(cmd, **kwargs):
            replies = {'import':dict(errors=0,imported=1),
                       'dream':dict(phases=[dict(phase='backlinks',status='skipped')])}
            return SimpleNamespace(stdout=json.dumps(replies.get(cmd[1],{})))
        with patch.object(engine.subprocess,'run',side_effect=invoke), patch.object(Path,'read_bytes',return_value=b'{"one":1}'):
            with self.assertRaisesRegex(RuntimeError,'incomplete maintenance'):
                engine.build()

    def test_projection(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)/'work.db'
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript("""
                CREATE TABLE work(id,origin,worker,kind,cadence,chat);
                CREATE TABLE results(task,slot,revision,created);
                CREATE TABLE validations(task,slot,rev,ok,report);
                INSERT INTO work VALUES (1,'q','q','watch',10,'1');
                INSERT INTO results VALUES (1,5,3,1000);
                INSERT INTO validations VALUES (1,5,2,1,''),(1,5,3,0,''),(1,6,3,1,'');
                """)
                self.assertFalse(list(live.outcomes(path,'1',2000)))
                db.execute("INSERT INTO validations VALUES (1,5,3,1,'source confidential')")
            self.assertFalse(list(live.outcomes(path,'2',2000)))
            row, = live.outcomes(path,'1',2000)
            self.assertIn('sources',row['text'])
            self.assertNotIn('confidential',row['text'])

    def test_new_subjects(self):
        rows = live.graph([dict(project=p,id=str(i),text='orchard harvest picking rotation')
                           for i,p in enumerate(['A','A','B'])])
        first,second,third = rows.values()
        self.assertEqual(list(first['related'].values()),[['shared terminology']])
        self.assertFalse(third['related'])

    def test_scope(self):
        rows = live.graph([dict(project=p,id=str(i),text='database migration',revision=1,expires=None)
                           for i,p in enumerate(['quartermaster','quartermaster','formula-works'])])
        first,second,third = rows.values()
        self.assertEqual(len(first['related']),1)
        self.assertFalse(third['related'])
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw = json.dumps(rows).encode()
            (root/'manifest.json').write_bytes(raw)
            cfg = dict(mode='live',projects=live.ALIASES,owner_enabled=True,
                       valid_until=time.time()+100,index=hashlib.sha256(raw).hexdigest())
            path = root/'config.json'
            path.write_text(json.dumps(cfg))
            path.chmod(0o600)
            text = 'How did Q handle storage?'
            for invalid in ('What did Q and Formula Works decide?', 'Q password history', 'Hello Q'):
                self.assertFalse(memory.eligible(root,invalid))
            async def run():
                with patch.object(memory,'search',return_value=[first,third]):
                    self.assertTrue(await memory.bind(memory.start(root,text),'1','1'))
                data = memory.context(root,'1','1',text)
                self.assertIn('related',data)
                self.assertNotIn('formula-works',data)
                self.assertFalse(memory.context(root,'2','1',text))
                cfg['valid_until']=0
                path.write_text(json.dumps(cfg))
                self.assertFalse(memory.context(root,'1','1',text))
            asyncio.run(run())


if __name__=='__main__':
    unittest.main()
