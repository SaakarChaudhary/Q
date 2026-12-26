"""Offline test of shortcut scope, prompt noise, decision handling and public failures."""
from pathlib import Path
import json,sys,tempfile,shutil,time
from types import SimpleNamespace as Obj
from unittest.mock import patch,AsyncMock,Mock
import asyncio,sqlite3
from datetime import datetime,timezone
from jarvis_work_audit import PLUGIN,load

def exercise(home):
    h=home/".hermes"
    shutil.copytree(PLUGIN,h/"jarvis-work")
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    plugin=load("fixture",PLUGIN/"__init__.py")
    w=plugin.work
    with patch.dict(sys.modules,{"work":w}):
        runner=load("runner",PLUGIN/"runner.py")
    source=Obj(platform=Obj(value="telegram"),chat_type="dm",chat_id="777",user_id="777",profile="q",is_bot=False)
    gateway=Obj(_is_user_authorized_for_source=lambda *a,**k:True)
    gateway._compose_busy_ack_message=Mock(return_value="Routine notice")
    gateway._send_busy_ack_reply=original=AsyncMock()
    sent={"777:40":{"ts":int(time.time())-100,"t":"Here are five openings.\n"+"\n".join(
        f"- Firm {i} — Data Engineer, City: 2–4 years. [View listing](https://firm{i}.example/job)" for i in range(5))}}
    plugin.sent=lambda origin:sent
    def event(mid,msg,reply=None,**kw):
        return plugin.incoming(Obj(source=source,internal=False,message_id=str(mid),reply_to_message_id=reply,
            reply_to_is_own_message=bool(reply),text=msg,**kw),gateway)
    def works():
        return w.manage("q","777","a",dict(action="list"))
    assert not event(41,"apply",raw_message=Obj(forward_origin=True))
    assert not event(41,"Apply?",edit_revision=1)
    assert not works()
    result=event(41,"apply")
    assert result["action"]=="rewrite" and "5 unique" in result["text"]
    assert event(41,"apply")["action"]=="rewrite" and len(works())==1
    t=works()[0]["id"]
    job=w.claim(t)
    assert len(job["details"]["reviews"])==5
    with w.db() as c:
        assert not c.execute("SELECT 1 FROM approvals").fetchone()
        assert not c.execute("SELECT 1 FROM job_runs").fetchone()
    print("PASS Bare apply starts five specific reviews once, without inferring permission")
    def review(prompt):
        items=json.loads(prompt.splitlines()[-1])["assigned"]
        return dict(reviews=[dict(identity=x["identity"],state="eligible",detail="fixture") for x in items])
    w.finish(job,w.shortlist.run(w,job,3,review))
    with w.db() as c:
        assert len(w.goals.ledger(c,t))==5
        c.execute("UPDATE work SET due=0 WHERE id=?",(t,))
    with patch.object(runner,"examine",side_effect=AssertionError("unrequested search")):
        runner.run(t)
    with w.db() as c:assert len(w.goals.ledger(c,t))==5
    print("PASS No replacements or submissions outside the displayed list")
    with patch.object(w.connected,"mailbox",return_value=(None,"fixture")):
        res=w.campaign.handle(w,dict(action="job_profile",account="fixture@gmail.com",resume="https://files.example/cv",
               name="Fixture",message="Fixture",roles=["Data Engineer"],locations=["City"],task=t,target=5),"41")
        assert all("Firm "+str(i) in res["show_exactly"] for i in range(5))
        with w.db() as c:assert w.operations.confirm(w,c,"q",res["show_exactly"],"50","approve")
        w.operations.process(w)
        with w.db() as c:assert w.campaign.live(c,t,time.time())
    screen=w.component("opportunities")
    when=datetime.now(timezone.utc)
    with w.db() as c:
        c.execute("""INSERT INTO job_cases(id,task,employer,source,stage,stamp)
                     VALUES('sample',?,'firm0','https://firm0.example/job','submitted',?)""",
                  (t,int(when.timestamp())-30))
        deliveries=c.execute("SELECT count(*) FROM deliveries").fetchone()[0]
    mail=Mock()
    mail.run.return_value=dict(messages=[dict(messageId="synthetic",subject="Interview invitation",
        sender="reply@firm0.example",messageTimestamp=when.isoformat(),preview="private preview")])
    with patch.object(screen,"agenda_sources",side_effect=lambda w:(when,{},[],[],[],{})),patch.object(
            w.connected,"mailbox",return_value=(mail,"fixture")),patch.object(
            w.continuity,"replies",return_value=({},"inactive")):
        _,status,records=screen.collect(w)
        assert len(records)==1 and "private preview" not in str(records)
        # A diagnostic pass never calls store. Retry with the provider unavailable.
        w.close_db()
        mail.run.side_effect=TimeoutError
        _,status,recovered=screen.collect(w)
        assert status["employer_mail"]=="unavailable" and recovered==records
        with w.db() as c:
            c.execute("CREATE TABLE screening_log(stamp INTEGER PRIMARY KEY,coverage TEXT,detected INTEGER,fresh INTEGER)")
            c.execute("""CREATE TRIGGER fail_store BEFORE INSERT ON screening_log
                         BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        try:screen.store(w,when,status,recovered)
        except sqlite3.IntegrityError:pass
        else:raise AssertionError("Expected rollback")
        with w.db() as c:
            c.execute("DROP TRIGGER fail_store")
            assert not c.execute("SELECT 1 FROM opportunity").fetchone()
        _,status,recovered=screen.collect(w)
        assert recovered==records
        result=screen.store(w,when,status,recovered)["untrusted_candidates"]
        assert len(result)==1 and result[0]["first_seen"] and result[0]["kind"]=="job_reply"
        assert not screen.store(w,when,status,records)["untrusted_candidates"]
        assert not screen.collect(w)[2]
        with w.db() as c:
            profile=w.campaign.scope(c)['id']
            for i in range(19):
                ref=w.key("overflow",i)
                c.execute("INSERT INTO job_responses VALUES(?,?,?,?)",(ref,'sample','interview',int(when.timestamp())))
                c.execute("INSERT INTO job_pending_alerts VALUES(?,?)",(ref,profile))
        batch=screen.store(w,when,status,screen.collect(w)[2])
        assert len(batch['untrusted_candidates'])==18 and batch['remaining']==1
        second=screen.store(w,when,status,screen.collect(w)[2])['untrusted_candidates']
        assert len(second)==1 and second[0]['first_seen']
        assert second[0]['id'] not in {x['id'] for x in batch['untrusted_candidates']}
        assert not screen.collect(w)[2]
        print("PASS Nineteenth employer reply survives the brief limit exactly once")
        with w.db() as c:
            assert c.execute("SELECT count(*) FROM deliveries").fetchone()[0]==deliveries
            c.execute("DELETE FROM job_cases WHERE id='sample'")
    print("PASS Employer alert survives diagnostics, restart, unavailable mail and store rollback exactly once")
    assert event(52,"apply to 1 and 3",reply="40")["action"]=="rewrite"
    with w.db() as c:
        assert {r[0] for r in c.execute("SELECT identity FROM shortlist WHERE task!=?",(t,))}=={"firm0","firm2"}
    print("PASS One approval attaches the list, explicit subset narrows it")
    sent["777:53"]={"ts":time.time(),"t":"Unrelated conversation"}
    assert not event(54,"apply")
    assert len(works())==2
    params={"code":"from hermes_tools import web_search\nprint(web_search('public birth date', limit=3))"}
    flag=h/"profiles/q/owner-script-runs"
    env={"HERMES_SESSION_PLATFORM":"telegram","HERMES_SESSION_PROFILE":"q","HERMES_SESSION_CHAT_TYPE":"dm",
         "HERMES_SESSION_ACTOR_ID":"777","HERMES_SESSION_USER_ID":"777","HERMES_SESSION_CHAT_ID":"777",
         "HERMES_SESSION_MESSAGE_ID":"52"}
    context=Obj(get_session_env=lambda key:env.get(key,""))
    with patch.dict(sys.modules,{"gateway.session_context":context,"hermes_constants":Obj(get_hermes_home=lambda:h/"profiles/q")}):
        assert plugin.guard("execute_code",params)["action"]=="approve"
        flag.write_text("777")
        assert plugin.guard("execute_code",params) is None
        assert plugin.guard("terminal",dict(command="python3 report.py")) is None
        assert plugin.guard("tool_call",dict(calls=[dict(name="execute_code",arguments=params)])) is None
        assert plugin.guard("mcp_call",dict(name="terminal",arguments=dict(command="bash report.sh"))) is None
        assert plugin.guard("send_email",{})["action"]=="block"
        assert plugin.guard("tool_call",dict(calls=[dict(name="execute_code",arguments=params),dict(name="send_email",arguments={})]))["action"]=="block"
        for script,args in [("execute_code",{"code":"create_account()"}),("terminal",{"command":"python3 sign_up.py"})]:
            decision=plugin.guard(script,args)
            assert decision["action"]=="approve" and "account" in decision["message"]
        for field,value in (("HERMES_SESSION_ACTOR_ID","888"),("HERMES_SESSION_PROFILE","other"),
                            ("HERMES_SESSION_CHAT_TYPE","group"),("HERMES_SESSION_MESSAGE_ID","")):
            with patch.dict(env,{field:value}):assert plugin.guard("execute_code",params)["action"]=="approve"
        with patch.dict(env,{"HERMES_CRON_SESSION":"true"}):
            assert plugin.guard("execute_code",params)["action"]=="block"
        flag.write_text("888")
        assert plugin.guard("execute_code",params)["action"]=="approve"
        flag.unlink()
    print("PASS Owner script preference honors authenticated private turns, signup prompts, nested tools and scheduler boundaries")
    assert plugin.policy("clarify",{})["action"]=="block"
    assert not plugin.policy("terminal",dict(command="date '+%Y-%m-%dT%H:%M:%S%:z %Z'",timeout=10))
    for fmt in ("--iso-8601=seconds","--iso-8601","-Iseconds","--rfc-3339=seconds"):
        assert not plugin.policy("terminal",dict(command="date "+fmt))
    for command in ("date --iso-8601=seconds -s tomorrow","date --rfc-3339=seconds; id","date -s tomorrow","date; whoami","date +%s && echo more","date $(whoami)"):
        assert plugin.policy("terminal",dict(command=command))["action"]=="approve"
    assert plugin.policy("terminal",dict(command="date"),cron=True)["action"]=="block"
    print("PASS Simple clock reads need no prompt. Compound commands and clock changes remain gated")
    assert plugin.policy("tool_call",dict(calls=[dict(name="browser_exec",arguments=dict(code="print(page_info())"))]))["action"]=="block"
    assert plugin.policy("browser_exec",dict(code="submit()"))["action"]=="approve"
    print("PASS No stale topic reuse, question cards or generic page inspection approvals")
    bad="https://careers.example/job/1"
    item=w.create("q",dict(title="Apply to job",source_id="other",instructions="Check the job",
                  links=[dict(kind="site",id=bad)]),"777","88")
    with patch.object(w.site,"browser_page",side_effect=ValueError),patch.object(w.site,"request",return_value={"status":500}),patch.object(w.site,"inspect",side_effect=AssertionError()):
        job=w.claim(item["id"])
        data=w.coord.linked_context(w,job)
        assert data[0]["http_status"]==500 and job["job_recheck"]
        assert w.site.public_page(bad)["login_required"] is False
    print("PASS A server error is not a missing login")
    with w.db() as c:
        c.execute("UPDATE work SET status='waiting',claim=NULL WHERE id=?",(item["id"],))
    def blocked(row):
        w.coord.linked_context(w,row)
        return dict(state="blocked",signal="missing",summary="Ask to sign in",evidence="500",plan=dict(step="ask"))
    with patch.object(w.site,"browser_page",side_effect=ValueError),patch.object(w.site,"request",return_value={"status":500}),patch.object(runner,"examine",side_effect=blocked):
        runner.run(item["id"])
    result=w.manage("q","777","91",dict(action="get",id=item["id"]))
    assert result["status"]=="waiting" and result["due"] and not result["deliveries"]
    assert not result["outcome"]["actions"]
    print("PASS A temporary failure retries without sending a login request or submitting a form")
    async def reactions():
        adapter=Obj(_set_reaction=AsyncMock(return_value=True))
        ev=Obj(source=source,internal=False,message_id="472")
        async def ack(incoming):
            msg=gateway._compose_busy_ack_message(incoming,is_redirect_mode=True)
            await gateway._send_busy_ack_reply(incoming,adapter,msg)
        await ack(ev)
        adapter._set_reaction.assert_awaited_once_with("777","472","👍")
        adapter._set_reaction.side_effect=TimeoutError
        await ack(ev)
        original.assert_not_awaited()
        await gateway._send_busy_ack_reply(ev,adapter,"Real stall warning")
        original.assert_awaited_once_with(ev,adapter,"Real stall warning")
        for change in (dict(profile="other"),dict(chat_type="group"),dict(user_id="111"),dict(is_bot=True)):
            await ack(Obj(source=Obj(**{**vars(source),**change}),internal=False,message_id="10"))
        assert original.await_count==5 and adapter._set_reaction.await_count==2
        panel=AsyncMock()
        adapter=Obj(_send_exec_approval_prompt=panel,_send_prompt=AsyncMock(),_reply_to_mode="first",
                    _metadata_thread_id=lambda data:data["thread_id"])
        gateway._delivery_adapter_for=lambda src:adapter
        event(92,"Check the saved settings")
        prompt=Obj(chat_id="777",metadata={"thread_id":"42"},choices=["once","session","always","deny"],
                   command="<execute_code> (plugin approval rule)",description=plugin.policy("execute_code",{"code":"pass"})["message"])
        await adapter._send_exec_approval_prompt(prompt)
        text,keyboard,callback=adapter._send_prompt.await_args.args[3]()
        assert text.startswith("Can I ") and "Python" in text and "plugin" not in text
        assert keyboard is None and callback is None and not panel.called
        assert adapter._send_prompt.await_args.kwargs["thread_id"]=="42"
        prompt.choices=["deny"]
        assert "?" not in plugin.approval_question(prompt)
        prompt.chat_id="888"
        await adapter._send_exec_approval_prompt(prompt)
        panel.assert_awaited_once_with(prompt)
    asyncio.run(reactions())
    print("PASS Private busy notices use one native reaction. Failed reactions stay quiet and other notices pass through")
    print("PASS Q renders required approvals in plain text. Other chats keep their original approval path")

with tempfile.TemporaryDirectory() as tmp,patch.object(Path,"home",return_value=Path(tmp)),patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
    exercise(Path(tmp))
