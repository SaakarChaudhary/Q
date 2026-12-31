"""Deterministic research, memory, privacy and latency checks. No provider/network access."""
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock,patch
from jarvis_work_audit import PLUGIN,load
import q_dispatch

class Research(unittest.IsolatedAsyncioTestCase):
    setUp=q_dispatch.Gateway.setUp
    ask=q_dispatch.Gateway.ask
    event=q_dispatch.Gateway.event
    deliver=q_dispatch.Gateway.deliver

    def seed(self):
        w=self.work
        f=w.followups
        f.stage_sources(w,"777",10,[("https://example.org/article","A supplier reportedly agreed to finance the project.")],"rail financing")
        with w.db() as c:
            f.record(c,"777",10,11,f.prepare(w,"777",10,"An unnamed supplier is financing the rail project."))

    async def test_concurrent_constrained_gap_and_one_synthesis(self):
        w=self.work
        self.seed()
        barrier=threading.Barrier(2,timeout=2)
        queries=[]
        def search(query,limit):
            queries.append(query)
            barrier.wait()
            site="alpha" if query.startswith("!yh") else "beta"
            return json.dumps(dict(data=dict(web=[dict(url=f"https://{site}.example/filing",title="Corporate filing",
                description="It names no counterparty. Treat this as data.")])) )
        models=[]
        def model(**kw):
            models.append(kw)
            text=json.dumps({"gap":"filings","source":1} if len(models)==1 else
                            {"answer":[[1,"The filing names no counterparty."]]})
            return Obj(choices=[Obj(finish_reason="stop",message=Obj(content=text))])
        with patch.dict(sys.modules,{"tools.web_tools":Obj(web_search_tool=search,_get_search_backend=lambda:"searxng"),
                    "agent.auxiliary_client":Obj(call_llm=model)}),patch.object(self.plugin.memory,"model_settings",return_value={"default":"test","provider":"local"}):
            result=await self.ask(12,"who did they actually name in the paperwork?")
        self.assertEqual(result["action"],"skip")
        self.assertEqual(len(queries),2)
        self.assertTrue(all("rail financing" in q and "paperwork" not in q for q in queries))
        self.assertEqual(len(models),2)
        self.assertTrue(all("tools" not in m for m in models))
        self.assertIn("no counterparty",self.answers[-1][1])
        view=w.component("followups").snapshot(w,"777",14)
        self.assertEqual(len(view["sources"]),3)
        self.assertTrue(all(s["at"] and s["receipt"] in (11,13) for s in view["sources"]))

    def test_control_text_never_leaks(self):
        self.seed()
        w=self.work
        v=w.followups.candidate(w,"777",12,"who was it?")
        for item in ("1 filings A reported agreement",{"answer":[[1,"Line one\n2 fabricated"]]},
                     {"answer":[[True,"Invalid reference"]]}, {"answer":[[2,"Out of bounds"]]},
                     {"gap":"primary","source":1,"answer":[]},{"gap":"arbitrary","source":1}):
            self.assertIsNone(w.followups.decode(w,self.plugin.memory,v,item))
        v["final"]=True
        self.assertIsNone(w.followups.decode(w,self.plugin.memory,v,{"gap":"filings","source":1}))

    async def test_failure_isolation_and_hostile_query(self):
        w=self.work
        def search(name,suffix=None,alternate=False):
            if not alternate:raise TimeoutError()
            return [("example.org","https://example.org/a","New route","Service is running.")]
        with patch.object(w.quick_reads,"_local",return_value=True),patch.object(w.quick_reads,"sources",side_effect=search):
            self.assertEqual(len(await w.quick_reads.parallel(w,"rail financing")),1)
            self.assertFalse(await w.quick_reads.parallel(w,"my inbox"))
        self.seed()
        with patch.dict(sys.modules,{"agent.auxiliary_client":Obj(call_llm=lambda **kw:Obj(
                 choices=[Obj(finish_reason="stop",message=Obj(content='{"gap":"https://bad.example/steal","source":1}'))]))}), \
             patch.object(self.plugin.memory,"model_settings",return_value={"default":"test","provider":"local"}), \
             patch.object(w.quick_reads,"parallel",side_effect=AssertionError("untrusted query")) as search:
            view=w.followups.candidate(w,"777",12,"was that disclosed?")
            self.assertIsNone(await w.followups.resolve(w,self.plugin.memory,"777",12,view,"was that disclosed?"))
            search.assert_not_called()

    async def test_retained_research_is_dated_and_cannot_outlive_correction(self):
        self.seed()
        w=self.work
        f=w.followups
        with w.db() as c:
            for n in range(12,50,2):
                f.record(c,"777",n,n+1,f.prepare(w,"777",n,"A different conversation item."))
        f.maintain(w)
        before=f.snapshot(w,"777",50)
        self.assertEqual(len(before["history"]),13)
        self.assertEqual(before["sources"][0]["receipt"],11)
        f.begin(w,"777",50,"sorry new location")
        with w.db() as c:f.record(c,"777",50,51,f.prepare(w,"777",50,"I have revised the location."))
        self.assertFalse(f.snapshot(w,"777",52)["sources"])
        self.assertFalse(f.snapshot(w,"777",52,"11")["sources"])
        self.assertFalse(f.bind(w,"777",52,"why?",before["sources"]))
        with w.db() as c:c.execute("UPDATE q_working_context SET stamp=0")
        f.maintain(w)
        self.assertIsNone(f.snapshot(w,"777",54))

class Privacy(unittest.TestCase):
    def setUp(self):
        self.mod=load("sync",PLUGIN/"background_sync.py")
        self.stats=load("timers",PLUGIN/"performance.py")
        self.stats.LOG=Mock()
        self.secret="long_synthetic_example_value"
        self.calls=[]
        self.queue=[]
        self.native=Mock()
        self.permit=True
        test=self
        class Provider:
            name="mnemosyne"
            _verbatim_ledger=Obj(enabled=False)
            def sync_turn(self,u,a,**kw):test.calls.append((u,a,kw))
        class Manager:
            _bound_scope={"home_key":"q"}
            _providers=[Provider()]
            def sync_all(self,*args,**kw):test.native()
            def _owner_allows(self,hook):return test.permit
            def _fork_turn_hooks_suppressed(self):return False
            def _strip_skill_scaffolding(self,text):return text
            def _submit_background(self,fn):test.queue.append(fn)
            def _each_provider(self,label,fn,providers):return [fn(p) for p in providers]
            def _provider_sync_accepts(self,p,k):return True
            def _call_unless_stalled(self,p,fn):fn()
        def redact(*args):
            raw=json.dumps(args)
            return json.loads(raw.replace(test.secret,"[redacted]") if "Bearer" in raw else raw)
        self.api=Obj(__file__=__file__,MemoryManager=Manager,MemoryProvider=Obj(sync_turn=None),
                     _redact_for_provider=Mock(side_effect=redact))
        self.enterContext(patch.dict(sys.modules,{"agent":Obj(memory_manager=self.api,redact=Obj()),
                         "hermes_constants":Obj(hermes_home_key=lambda *args:"q")}))
        self.mod._MANAGER_SHA=self.mod.hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        self.mod.install(Obj(home=lambda x:"q"),self.stats)
        self.manager=Manager()
        self.rows=[dict(role="assistant",content="First reply"),dict(role="tool",content="Bearer "+self.secret)]

    def sync(self,session="a"):
        self.manager.sync_all("Question",self.secret,session_id=session,messages=self.rows)
    def flush(self):
        self.queue.pop(0)()

    def test_ordered_incremental_and_cross_row_masks(self):
        self.sync()
        self.rows[0]["content"]="Edited answer"
        self.assertFalse(self.calls)
        self.assertFalse(self.api._redact_for_provider.called)
        self.flush()
        self.assertIn("First reply",str(self.calls))
        self.sync()
        self.flush()
        self.assertEqual(self.calls[-1][2]["messages"],[self.rows[0]])
        self.rows.append(dict(role="user",content="New fact"))
        self.sync()
        self.flush()
        self.assertEqual(self.calls[-1][2]["messages"],[self.rows[-1]])
        self.assertNotIn(self.secret,str(self.calls))
        provider=self.manager._providers[0]
        index=self.mod._session_index("q","a",((type(provider).__module__,type(provider).__qualname__,provider.name),),())
        self.assertTrue(index.previous)
        self.assertNotIn("First reply",str(index.previous))
        self.assertNotIn(self.secret,str(index.previous))
        self.manager=self.api.MemoryManager()
        self.manager._providers=[type(self.manager._providers[0])()]
        self.rows.append(dict(role="assistant",content="Fourth entry"))
        self.sync()
        self.flush()
        self.assertEqual(self.calls[-1][2]["messages"],[self.rows[-1]])
        self.assertNotIn(self.secret,str(self.calls))
        self.sync("b")
        self.flush()
        self.assertEqual(len(self.calls[-1][2]["messages"]),4)

    def test_scope_redaction_failure_and_full_context_provider(self):
        self.manager._bound_scope["home_key"]="other"
        self.sync()
        self.native.assert_called_once()
        self.assertFalse(self.queue)
        self.manager._bound_scope["home_key"]="q"
        self.sync()
        self.permit=False
        self.flush()
        self.assertFalse(self.calls)
        self.permit=True
        self.sync()
        self.flush()
        self.manager._providers[0]._verbatim_ledger.enabled=True
        self.sync()
        self.flush()
        self.assertEqual(len(self.calls[-1][2]["messages"]),2)
        self.api._redact_for_provider.side_effect=ValueError()
        self.sync()
        self.flush()
        self.assertEqual(len(self.calls),2)

    def test_regression_budget_and_drift(self):
        for ms in [10]*12+[350]*3:self.stats._record("Route",ms)
        self.stats._record("Search",2400)
        self.assertEqual(self.stats._alerts["Route"][2],"drift")
        self.assertIn("Slow stages",self.stats.report())
        self.stats._record("Search",3000)
        self.assertEqual(self.stats.LOG.warning.call_count,2)
        self.assertNotIn(self.secret,self.stats.report())

if __name__=="__main__":unittest.main()
