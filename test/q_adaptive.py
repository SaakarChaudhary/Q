"""Exercise Telegram effort selection and request isolation with no network calls."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from jarvis_work_audit import load,PLUGIN

adaptive=load("adaptive",PLUGIN/"adaptive.py")
cases=[
 ("Thanks!", "none"),("Hey Q","none"),("What time is it?", "low"),
 ("How many emails today?", "low"),("Show tomorrow’s meetings","low"),
 ("Check my train","low"),("Do it","medium"),("Go ahead","medium"),
 ("Move my meeting to Thursday and then tell me what overlaps","medium"),
 ("Audit it","high"),("Should I sign this contract?","high"),
 ("Compare my options, answer in one sentence","high"),
 ("Think harder about this","high"),("Debug why my worker is stuck","high"),
 ("Write a detailed report on why our costs doubled","medium"),
 ("Wassup","none"), ("What's up?", "none"), ("Yo, what’s up bro?", "none"),
 ("sup Q", "none"), ("How's it going?", "none"), ("How are you doing?", "none"),
 ("What's up with my application?", "low"), ("Hey, any updates?", "low"),
 ("Wassup, apply to the first one", "high"),
]
for text,level in cases:
    actual=adaptive.choose(text)[0]
    assert actual==level,(text,level,actual)
print("PASS",len(cases),"effort choices")
def depth_checks():
    cases=[
        ("Any update?", "low", "direct"),
        ("Give me the quick version", "low", "brief"),
        ("Quickly compare the quotes, one sentence", "high", "brief"),
        ("Should we renew? Just the answer.", "high", "brief"),
        ("Urgent, should I sign this agreement?", "high", "brief"),
        ("Compare the two offers and recommend one", "high", "insight"),
        ("Why did conversions fall?", "medium", "insight"),
        ("What am I missing?", "high", "insight"),
        ("How does caching work?", "medium", "insight"),
        ("Walk me through it", "medium", "detail"),
        ("Go deeper", "high", "detail"),
        ("Can you elaborate?", "medium", "detail"),
        ("Give me a quick verdict then a detailed breakdown", "medium", "detail"),
        ("No rush, which option is worth it?", "high", "insight"),
        ("Submit the approved form", "high", "direct"),
        ("Did you submit it?", "low", "direct"),
        ("Did you apply? If not, apply now", "high", "direct"),
        ("Recommend one song for a rainy evening", "low", "direct"),
        ("Give me a launch plan", "medium", "insight"),
        ("Send it", "medium", "direct"),
        ("Tell me the time", "low", "direct"),
        ("Simplify this sentence", "low", "direct"),
        ("Wassup", "none", "social"),
    ]
    for msg,effort,mode in cases:
        assert adaptive.choose(msg)==(effort,mode in ("detail","insight")),msg
        assert adaptive.response_mode(msg)==mode,msg
    def guide(msg):
        return adaptive.before_turn(user_message=msg,platform="telegram",session_id="q",turn_id=msg)["context"]
    assert "trade-off" in guide("Should we renew?") and "one or two" not in guide("Audit this")
    assert "one sentence" in guide("Quickly compare these in one sentence")
    assert "example" in guide("Walk me through it")
    assert guide("Any update?")!=guide("Go deeper")
    print("PASS",len(cases),"independent speed and depth choices including urgent decisions and follow-ups")

depth_checks()
def check(before,apply):
    base=dict(platform="telegram",session_id="test",model="gpt-6-luna",api_mode="codex_responses")
    request={"reasoning":{"effort":"medium","summary":"auto"},"input":[{"role":"user","content":"example"}],"tools":[]}
    for i,(text,_) in enumerate(cases):
        before(user_message=text,turn_id=str(i),**base)
    def level(i,call=1,**opts):
        params=dict(base,**opts)
        value=apply(request=params.pop("request",request),turn_id=str(i),api_call_count=call,**params)
        if value is None:return "medium"
        assert value["request"]["input"]==request["input"] and value["request"]["tools"]==[]
        return value["request"]["reasoning"]["effort"]
    for i,(_,expected) in enumerate(cases):
        assert level(i)==expected,(i,level(i),expected)
    assert level(0,2)=="low" and level(2,3)=="medium" and level(2,5)=="high"
    assert level(0,model="gpt-6-astra")=="low"
    assert level(0,session_id="other")==level(0,platform="cron")==level(0,api_mode="other")=="medium"
    assert level(0,request=dict(request,reasoning={"effort":"high"}))=="medium"  # no replacement
    assert request["reasoning"]=={"effort":"medium","summary":"auto"}
    print("PASS concurrent turns, escalation, explicit overrides and untouched payloads")
    history=[{"role":"developer","content":"Keep private information private."},
             {"role":"user","content":"Check the application."},
             {"role":"assistant","content":"The portal is blocked."}]
    for i,msg in enumerate(("Wassup","Yo","What's up with my application?","Thanks","Any news?")):
        turn="social"+str(i)
        before(user_message=msg,turn_id=turn,**base)
        payload=dict(request,input=history+[{"role":"user","content":msg}])
        result=apply(request=payload,turn_id=turn,api_call_count=1,**base)
        sent=result["request"] if result else payload
        assert sent["input"]==([history[0],payload["input"][-1]] if i<2 else payload["input"])
        assert payload["input"][:-1]==history and len(history)==3
    print("PASS Greeting excludes the old task for one request only. Follow-ups retain it.")
    from copy import deepcopy
    q=dict(base,turn_id="followup",provider="openai-codex")
    before(user_message="What happened with the last draft?",compact_history=True,**q)
    old=[{"type":"reasoning","encrypted_content":"z"*90000},
         {"type":"function_call","name":"list","arguments":"{}","call_id":"a"},
         {"type":"function_call_output","call_id":"a","output":"old result"*6200}]
    answer={"type":"message","role":"assistant","phase":"final_answer","content":"Draft saved, nothing sent."}
    latest=[{"role":"user","content":"Show me the draft"},
            {"type":"reasoning","encrypted_content":"x"*84000},
            {"type":"function_call","name":"read","arguments":"{}","call_id":"b"},
            {"type":"function_call_output","call_id":"b","output":"live draft"*4600}]
    def projected(items,options=None,**overrides):
        payload=dict(request,input=items,**(options or {}))
        prior=deepcopy(payload)
        out=apply(request=payload,api_call_count=2,**dict(q,**overrides))
        assert prior==payload
        return (out or {"request":payload})["request"]["input"]
    trace=history[:2]+old+[answer]+latest
    assert projected(trace)==history[:2]+[answer]+latest
    print("PASS Completed trace shrinks without touching instructions, visible chat or active tools")
    for options in ({"previous_response_id":"r"},{"context_management":[{"type":"compaction"}]},
                    {"reasoning":{"context":"all_turns","effort":"high"}}):
        assert projected(trace,options)==trace
    for overrides in ({"provider":"other"},{"platform":"cron"},{"turn_id":"untracked"},{"session_id":"other"}):
        assert projected(trace,**overrides)==trace
    for uncertain in (old[:2],old+[{"type":"compaction","encrypted_content":"x"}],
                      old+[{"type":"item_reference","id":"kept"}]):
        unchanged=history[:2]+uncertain+[answer]+latest
        assert projected(unchanged)==unchanged
    assert projected(history[:2]+old+latest)==history[:2]+old+latest
    assert projected(history[:2]+old[1:2]+[dict(old[2],output="short"),answer]+latest)==history[:2]+old[1:2]+[dict(old[2],output="short"),answer]+latest
    # A busy owner can redirect after the last tool result. This is a
    # real exchange, even when there is no assistant message at that boundary.
    next_answer=[{"role":"user","content":"New direction"},answer]
    follow=[{"role":"user","content":"Another question"},answer]
    settled=history[:2]+old+next_answer+follow+latest
    expected=history[:2]+old[1:]+next_answer+follow+latest
    prior=history[:2]+[dict(old[1],call_id="earlier"),dict(old[2],call_id="earlier",output="receipt"),answer]
    assert projected(prior+settled[1:])==prior+expected[1:]
    assert projected(settled)==expected
    interrupted=history[:2]+old+next_answer+latest
    assert projected(interrupted)==interrupted
    for bundle in (old[:2],old+[dict(old[-1],call_id="missing")],
                   [dict(old[0],id="paired")]+old[1:],old+[dict(answer,status="in_progress")]):
        incomplete=history[:2]+bundle+next_answer+follow+latest
        assert projected(incomplete)==incomplete
    assert projected(settled,{"previous_response_id":"prior"})==settled
    assert projected(settled,{"reasoning":{"context":"all_turns","effort":"medium"}})==settled
    print("PASS Old redirected turns shed only oversized opaque replay after two later answers, retaining every tool pair")
    print("PASS Stateful requests, other sessions, incomplete traces and small turns retain their inputs")
if "--hermes" in sys.argv:
    from hermes_cli import plugins,lifecycle
    from hermes_cli.middleware import apply_llm_request_middleware
    manager=plugins.PluginManager()
    manager._hooks.setdefault('pre_llm_call',[]).append(adaptive.before_turn)
    manager._middleware.setdefault('llm_request',[]).append(adaptive.adapt)
    def before(**k):return lifecycle.invoke_hook("pre_llm_call",**k)
    def apply(**k):
        res=apply_llm_request_middleware(**k)
        if res.changed:return {"request":res.payload}
    with patch.object(plugins,"_delivery_manager",return_value=manager):
        check(before,apply)
    print("PASS native Hermes request pipeline")
else:
    fake=SimpleNamespace(codex_supported_efforts=lambda m:("low",) if "astra" in m else ("none","low","medium","high"),
                         clamp_effort=lambda requested,supported:requested if requested in supported else supported[0])
    with patch.dict(sys.modules,{"agent.reasoning_effort":fake}):
        check(adaptive.before_turn,adaptive.adapt)

for i,msg in enumerate(("his age?","what's her birthplace","Who founded that company?")):
    turn="lookup"+str(i)
    ctx=adaptive.before_turn(user_message=msg,session_id="owner",turn_id=turn,platform="telegram",compact_history=True)
    assert "web_search" in ctx["context"]
    original=dict(input=[dict(role="user",content=msg)],tools=[dict(type="function",name=k) for k in ("web_search","execute_code","terminal","web_extract")])
    updated=adaptive.adapt(request=original,session_id="owner",turn_id=turn,platform="telegram",api_mode="codex_responses",provider="openai-codex")
    assert [x["name"] for x in updated["request"]["tools"]]==["web_search","web_extract"]
    assert len(original["tools"])==4
    for extra in (dict(tool_choice="required"),dict(tool_choice={"type":"function","name":"terminal"})):
        changed=adaptive.adapt(request=dict(original,**extra),session_id="owner",turn_id=turn,platform="telegram",api_mode="codex_responses",provider="openai-codex")
        assert not changed or len(changed["request"]["tools"])==4
for msg in ("Run the python script","What's her age and run the report?","What does this script do?","What's in my inbox?"):
    adaptive.before_turn(user_message=msg,session_id="owner",turn_id="action",platform="telegram",compact_history=True)
    changed=adaptive.adapt(request=original,session_id="owner",turn_id="action",platform="telegram",api_mode="codex_responses",provider="openai-codex")
    assert not changed or len(changed["request"]["tools"])==4,msg
print("PASS Short factual follow-ups prefer direct web tools while explicit script requests retain their tools")
