"""Replay unrelated domains, topic changes and cross-session recall offline."""
import json, sqlite3, tempfile, time, shutil
from pathlib import Path
from unittest.mock import patch
from jarvis_work_audit import load, PLUGIN

with tempfile.TemporaryDirectory() as folder, patch.object(Path, 'home',return_value=Path(folder)):
    h=Path(folder)/'.hermes'
    q=h/'profiles/q'
    q.mkdir(parents=True)
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    shutil.copytree(PLUGIN,h/'jarvis-work')
    plugin=load('isolated',PLUGIN/'__init__.py')
    w=plugin.work
    r=plugin.memory
    now=int(time.time())
    with w.db():pass
    with sqlite3.connect(q/'state.db') as c:
        c.executescript("""
        CREATE TABLE sessions(id,source,profile_name,chat_id,user_id,chat_type,hidden,archived);
        CREATE TABLE messages(session_id,id,role,content,tool_calls,timestamp,platform_message_id,active,compacted,display_kind);
        INSERT INTO sessions VALUES(1,'telegram','q','777','777','dm',0,0),
        (2,'telegram','q','777','777','group',0,0),(3,'telegram','q','888','888','dm',0,0);
        """)
        def pair(i,ask,answer,session=1,active=1,compacted=0):
            for j,(role,body) in enumerate([('user',ask),('assistant',answer)]):
                c.execute('insert into messages values(?,?,?,?,?,?,?,?,?,NULL)',
                          (session,2*i+j,role,body,None,now-2000+2*i+j,str(i) if not j else None,active,compacted))
        pair(1,'What did we pick for Blue Finch?', 'BlueFinch uses a teal cover.',1,0,1)
        pair(2,'When is the printer due?', 'The BlueFinch proofs arrive on Friday.')
        pair(3,'BlueFinch', 'GROUP ONLY',2)
        pair(4,'BlueFinch', 'OTHER OWNER',3)
        pair(5,'BlueFinch', 'password: EXCLUDED')
        pair(6,'BlueFinch', 'ERASED',1,0,0)
        pair(7,'When is the sunrise hike?', 'Meet at the lookout at dawn.')
        pair(8,'When was the orchestra rehearsal?', 'On Sunday in the studio.')
    def find(mid,query,reply=''):
        return r.retrieve(w,'777',str(mid),query,reply)
    result=find(80,'remind me about blue finch')
    body=str(result)
    assert 'teal' in body and 'Friday' in body, body
    assert all(x not in body for x in ('GROUP ONLY','OTHER OWNER','EXCLUDED','ERASED','studio','lookout'))
    assert not r.retrieve(w,'888','80','BlueFinch')
    print('PASS Compact history, spaced names, linked details and owner isolation')
    assert 'teal' in str(find(81,'and the cover?'))
    assert 'lookout' in str(find(82,'the sunrise hike?')) and 'teal' not in str(find(83,'when was the hike?'))
    assert 'studio' not in str(find(84,'what about it?','999'))
    print('PASS Follow-ups retain a subject and switch cleanly, missing quotes prevent guessing')
    with patch.object(r,'similarities',side_effect=lambda w,q,docs:[0.0]*len(docs)):
        assert 'teal' in str(find(85,'what was the Blue Finch cover?'))
        assert 'teal' not in str(find(86,'What about ZephyrWorks?'))
        assert 'Blue Finch' not in r.previous('777',87)[0]
        assert 'teal' in str(find(87,'Blue Finch cover?'))
        assert 'teal' in str(find(88,'what about that?'))
    print('PASS An unseen subject cannot borrow a prior answer and pronoun-only follow-ups still resolve')
    assert not r.can_answer(w,'send it')
    assert not r.can_answer(w,'what was the plan and email it')
    assert not r.can_answer(w,'what is the live status now?')
    assert r.can_answer(w,'What was the colour we picked?')
    print('PASS Retrieval cannot authorize a write or substitute history for a live lookup')
    find(90,'What did we decide on the Nimbus launch?')
    r.capture(w,'777','90','document_search',{'data':[{'title':'Nimbus launch',
              'description':'The backup location is the east atrium.','access_token':'EXCLUDED'},
              {'title':'Gallery opening','description':'Unrelated detail'}]},'success')
    r.associate(w,'777','90','past answer','Nimbus is on Saturday.')
    result=str(find(91,'and the backup location?'))
    assert 'atrium' in result and 'EXCLUDED' not in result and 'Unrelated detail' not in result,result
    print('PASS Related read fields survive a follow-up even if absent from the last reply')
    with patch.object(r,'similarities',side_effect=lambda w,q,docs:[.72 if 'lookout' in d else .08 for d in docs]):
        assert 'dawn' in str(find(92,'outdoor excursion starting point?'))
    print('PASS Semantic retrieval can match records with no shared words')
    from types import SimpleNamespace as Obj
    from unittest.mock import AsyncMock
    import asyncio
    src=Obj(platform=Obj(value="telegram"),chat_type="dm",chat_id="777",user_id="777",profile="q",is_bot=False)
    adapter=Obj(send=AsyncMock(return_value=Obj(success=True,message_id='102')))
    sent=adapter.send
    gateway=Obj(_delivery_adapter_for=lambda source:adapter,_is_user_authorized_for_source=lambda *a,**kw:True)
    def turn(i,text,**kw):
        event=Obj(source=src,internal=False,message_id=str(i),reply_to_message_id=None,reply_to_text='',reply_to_is_own_message=False,text=text,**kw)
        return asyncio.run(plugin.dispatch_turn(event,gateway))
    with patch.object(r,'answer',return_value="We picked teal.") as model:
        assert turn(101,'What was the Blue Finch colour?')['action']=='skip'
        assert 'teal' in str(model.call_args.args[-1])
        assert sent.await_count==1
        assert turn(103,'What was the Blue Finch colour?',media_urls=['file']) is None
        assert turn(104,'What was the Blue Finch colour?',raw_message=Obj(forward_date='x')) is None
        assert model.call_count==1
        model.return_value=None
        assert not turn(105,'Where was the sunrise hike?')
        assert sent.await_count==1
    print('PASS Direct historical read, unresolved handoff, forwarded and media exclusion')
    (q/'state').mkdir(exist_ok=True)
    (q/'state/rich_sent_index.json').write_text(json.dumps({
        '777:110':{'t':'The Juniper Hall rental includes a projector and two microphones.', 'ts':now},
        '888:112':{'t':'Juniper Hall EXCLUDED','ts':now},
        '777:125':{'t':'Juniper Hall later update','ts':now},
        '777:113':{'ts':now}}))
    hits=str(find(120,'What did Juniper Hall include?'))
    assert 'projector' in hits and 'EXCLUDED' not in hits and 'later update' not in hits,hits
    print('PASS Earlier proactive updates are searchable even outside the agent transcript')
    msg='What equipment did Juniper Hall include?'
    items=[dict(source='previous Telegram reply',text='Juniper Hall equipment includes a projector and two microphones.')]
    assert 'projector' in r.excerpt(msg,items)
    assert not r.excerpt(msg,items+[dict(source='previous Telegram reply',text='Juniper Hall equipment includes a speaker and a piano.')])
    assert not r.excerpt(msg,[dict(source='previous Telegram reply',text='Juniper Hall equipment was paid for on Friday.')])
    print('PASS Unique past excerpts only, conflicting or consequential events fall through')
    records=[dict(source='previous Telegram reply',text='At the book fair, Lagoon Press had a new display. There were 14 copies on the stand.')]
    assert '14 copies' in r.answer(w,'How many copies did Lagoon Press have?',records)
    assert r.answer(w,'How many copies did Lagoon Press have?',records)!='It was 15 copies.'
    print('PASS A quantity stays bound to the named subject across adjacent sentences')
    r.remember('777',130,'indigo exhibition',[])
    with w.db() as c:
        w.conversation.observe(c,'777',130,None,'indigo exhibition')
        w.conversation.link_output(c,'777','131','130')
    with patch.object(r,'answer',return_value='The gallery opens late.') as model:
        r.associate(w,'777','130','past answer','The gallery opens late.')
        assert turn(132,'What was that indigo exhibition again?')['action']=='skip' and model.called
        with w.db() as c:
            assert c.execute("SELECT reply FROM conversation_turns WHERE anchor=132").fetchone()[0]=='131'
        print('PASS Automatically inferred earlier topic uses quick recall')
    # Re-open an old message without relying on the live chat window or own-message flag.
    notice="Juniper Hall's deadline was 12 May. The venue had 18 seats."
    index={"777:135":{"t":notice,"ts":now-86000}}
    index.update({f"777:{n}":{"t":"Maple Hall's deadline was 11 June.","ts":now} for n in range(136,151)})
    index["888:134"]={"t":notice,"ts":now}
    def quoted(ask,mid=151,reply=135,body=notice,own=False,**kw):
        event=Obj(source=src,internal=False,message_id=str(mid),reply_to_message_id=str(reply),
                  reply_to_text=body,reply_to_is_own_message=own,text=ask,**kw)
        return asyncio.run(plugin.dispatch_turn(event,gateway))
    with patch.object(plugin,"sent",return_value=index),patch.object(r,"small_answer",return_value=None) as llm:
        ask="What was the deadline again?"
        assert quoted(ask)["action"]=="skip"
        assert "12 May" in sent.await_args.args[1] and sent.await_args.kwargs["reply_to"]=="151"
        assert quoted("How many seats were there?",152,own=True)["action"]=="skip"
        assert "18 seats" in sent.await_args.args[1]
        llm.assert_not_called()
        before=sent.await_count
        for i,kw in enumerate([dict(body="Altered"),dict(reply=134),dict(reply=200),dict(raw_message=Obj(quote="portion")),
                              dict(media_urls=["file"]),dict(raw_message=Obj(forward_date="x"))]):
            assert not quoted(ask,153+i,**kw)
        for i,other in enumerate(["What was Maple's deadline?", "What was the deadline and email the team?",
                                  "What was the deadline? Apply for it", "How many seats were there and book two?"]):
            assert not quoted(other,161+i,own=True)
        # A question with no direct extraction still gets only the requested message.
        view={"reply":"135"}
        scoped=r.context(w,"777","161","What was Maple's deadline?",view)
        assert "12 May" in scoped and "11 June" not in scoped
        assert not r.context(w,"777","161",ask,dict(view,reply_state="partial"))
        for i,body in enumerate([notice+" New date 18 July.",notice+" Maple's deadline was 10 May.",notice+" Actually, it was moved to 15 May.",
                                 notice+" Reply to approve or cancel.",notice+" Your OTP is 123456."]):
            index["777:135"]["t"]=body
            assert not quoted(ask,170+i,body=body)
        assert sent.await_count==before
    print("PASS Native replies recover one earlier fact past 15 newer notices and reject mismatches, conflicts, writes and partial quotes")
    # A bounded read about past results must not consume a request to act.
    compare="Of the venues you already looked at, which two worked best and why? Keep it short, no new search or changes."
    assert r.recap_question(w,compare)
    for other in ("Compare the venues you already checked and book the cheapest",
                  "What were the two venues and then message them?",
                  "Of those you already checked, which one would you buy?",
                  "Which venues did we discuss earlier? Reserve one.",
                  "Compare the earlier legal agreements",
                  "What are the current results from our previous search?",
                  "Compare the places you checked earlier and text Sam",
                  "Which two tickets did we buy last year?"):
        assert not r.recap_question(w,other),other
    replies=[dict(source="previous Telegram reply",text="The venues included Aurora for its skylights."),
             dict(source="past chat",text="User: Send the draft / Q: Cedar had quiet rooms. Both venues offered parking."),
             dict(source="task list",text="Other private venues and tasks"),
             dict(source="past chat",text="User: Send my message about the venues")]
    with patch.object(r,"retrieve",return_value=replies),patch.object(r,"small_answer",return_value="Aurora had skylights. Cedar had quiet rooms.") as short:
        assert turn(135,compare)["action"]=="skip"
        context=short.call_args.args[2]
        assert "skylights" in str(context) and "quiet rooms" in str(context)
        assert "Send" not in str(context) and "private venues" not in str(context)
        short.return_value=None
        assert turn(136,compare) is None
        assert not turn(137,compare,media_urls=["photo"])
        assert not turn(138,compare,raw_message=Obj(forward_date=1))
        assert short.call_count==2
    assert not r.recap_evidence(w,compare,[replies[0]])
    assert not r.recap_evidence(w,"Which two Zephyr locations did we discuss earlier?",replies)
    print("PASS Past comparisons use bounded answer evidence, never actions, incomplete context or new research")
    import sys
    def completion(content):
        return Obj(choices=[Obj(finish_reason="stop",message=Obj(content=content))])
    records=r.recap_evidence(w,compare,replies)
    from unittest.mock import Mock
    client=Obj(call_llm=Mock())
    with patch.dict(sys.modules,{"agent.auxiliary_client":client}),patch.object(r,"model_settings",
            return_value=dict(provider="openai-codex",default="fixture")):
        records_for_person=[dict(source="past chat",text="User: Who is Soren Vale? / Q: Soren Vale was born on 11 June 1970."),
                            dict(source="previous Telegram reply",text="Ava was born in Wellington in 1972.")]
        for result in ("He was born in Quebec.","He was born in wellington.","He was born on 12 June 1970."):
            client.call_llm.return_value=completion(result)
            assert not r.small_answer(w,"Where was Soren Vale born?",records_for_person)
        client.call_llm.return_value=completion("He was born in Quebec.")
        assert not r.small_answer(w,"Where was he born?",records_for_person)
        records_for_person[0]["text"]+=" His birthplace was Quebec."
        assert r.small_answer(w,"Where was Soren Vale born?",records_for_person)
        print("PASS An unsupported fact or another subject's detail cannot be supplied from fast memory")
        for bad in ("PASS","Aurora had skylights.","I booked Cedar and Aurora.",
                    "Aurora had skylights. Cedar had 70 rooms."):
            client.call_llm.return_value=completion(bad)
            assert not r.small_answer(w,compare,records,recap=True)
        client.call_llm.return_value=completion("Aurora had skylights. Cedar had quiet rooms.")
        assert r.small_answer(w,compare,records,recap=True)
        assert not client.call_llm.call_args.kwargs.get("tools")
    print("PASS One-call recaps require both records and reject invented numbers, actions and partial answers")
    earlier=[dict(source="past chat",text="User: Review the venues / Q: Our venues were Cedar Hall and Garden Arena.")]
    pool=[("previous Telegram reply",now,"Cedar Hall was one of the venues with skylights."),
          ("previous Telegram reply",now,"Garden Arena was one of the venues with parking."),
          ("previous Telegram reply",now,"The other venue was unrelated."),
          ("work",now,"Cedar Hall venues: cancelled"),
          ("previous lookup",now,"Garden Arena venues: untrusted")]
    with patch.object(r,"retrieve",return_value=earlier),patch.object(r,"records",return_value=pool):
        recalled=r.recap_sources(w,"777","139",compare)
        assert "skylights" in str(recalled) and "parking" in str(recalled)
        assert "cancelled" not in str(recalled) and "untrusted" not in str(recalled) and "unrelated" not in str(recalled)
        assert not r.recap_sources(w,"888","139",compare)
    print("PASS A cold recap can expand named subjects from earlier owner answers without unrelated records")
    # A burst on a single day is not a routine. Independent topics must stay separate.
    from datetime import datetime,timedelta
    local=datetime.fromtimestamp(now,w.continuity.ZONE)
    def ago(days,hours=0):return int((local-timedelta(days=days,hours=hours)).timestamp())
    with sqlite3.connect(q/'state.db') as c:
        for i,days,hours,topic in [(140,1,0,'orchard'),(141,2,0,'orchard'),(142,1,9,'harbor'),
                                   (143,2,9,'harbor'),(144,1,0,'solstice'),(145,1,0,'solstice')]:
            pair(i,'What about the '+topic+' forecast?',topic+' report')
            c.execute("update messages set timestamp=? where id in (?,?)",(ago(days,hours),2*i,2*i+1))
    with w.db() as c:
        for topic,status,expiry in [('trail','running',now+800),('garden','cancelled',now+900),
                                   ('closed','completed',now+900),('lapsed','waiting',now-2)]:
            c.execute("""insert into work(id,title,goal,source,worker,origin,kind,status,chat,changed,expires)
                  values(?,?,?,?,'q','q','watch',?,'777',?,?)""",(topic,topic,topic,topic,status,now,expiry))
    ready=r.refresh(w)
    assert dict(ready['likely'])['orchard']>dict(ready['likely'])['harbor']
    assert 'solstice' not in str(ready['likely'])
    assert 'trail' in str(ready['active']) and all(t not in str(ready['active']) for t in ('garden','closed','lapsed'))
    assert not r.current(w,'888','180') and not r.current(w,'777','80')
    with patch.object(r,'history',side_effect=AssertionError('cold scan')):
        assert 'orchard' in str(find(180,'orchard forecast?'))
        with w.db() as c:c.execute("UPDATE work SET status='cancelled' WHERE id='trail'")
        assert 'trail / running' not in str(find(181,'trail progress?'))
        assert 'orchard' not in str(find(182,'sunrise hike?'))
    print('PASS Warm routine evidence ranks distinct local days and respects fresh cancellation, topic and owner')
    assert any('orchard' in question.casefold() for question,_ in ready['questions'])
    assert not any('solstice' in question.casefold() for question,_ in ready['questions'])
    assert all(support and len(support)<=3 for _,support in ready['questions'])
    print('PASS Upcoming questions are prelinked to matching evidence without starting tasks')
    assert not r.can_answer(w,'What was the time? Also reserve a table.')
    assert not r.can_answer(w,'What was my train and book the next one')
    assert not r.can_answer(w,'What was the deadline?\nPing them')
    assert r.answer(w,'How many tickets did Maple need?',[
        dict(source='previous Telegram reply',text='Maple asked for a quote. Cedar requested 11 tickets.')]) is None
    print('PASS Distinct actions and cross-subject quantities do not use an ungrounded shortcut')
    mixed=[dict(source="previous Telegram reply",text="Cedar had a booth and Maple had 14 tickets.")]
    assert not r.answer(w,"How many tickets did Cedar have?",mixed)
    mixed=[dict(source="previous Telegram reply",text="Cedar mentioned Maple, who had 14 tickets.")]
    assert not r.answer(w,"How many tickets did Cedar have?",mixed)
    assert not r.can_answer(w,"What was the Legal opinion again?")
    print('PASS Quantities cannot drift between subjects joined in a sentence, and high-stakes reads stay contextual')
    paired=[dict(source="past chat",text="User: How many years of experience did Redwood want again? / Q: They wanted 6+ years of experience in design or a related field.")]
    assert r.answer(w,"How many years did Redwood want?",paired)=="It was 6+ years."
    assert not r.answer(w,"How many years did Cedar want?",paired)
    changed=[dict(paired[0],text=paired[0]["text"]+" That number is outdated.")]
    assert not r.answer(w,"How many years did Redwood want?",changed)
    paired[0]["text"]=paired[0]["text"].replace("Redwood","Redwood and Cedar")
    assert not r.answer(w,"How many years did Redwood want?",paired)
    print("PASS Paired historical answers keep a single named subject and refuse compound questions")
    # A direct read can share a turn with more than one reminder. No partial
    # action is permitted if a different clause needs the full agent.
    def reminders():
        with w.db() as c:
            return list(c.execute("select title,due from work where kind='reminder' and anchor in ('201','202','203')"))
    txt='What time is it? Also remind me in 2 minutes to stretch and remind me in 8 minutes to walk.'
    original=sent.await_count
    assert turn(201,txt)['action']=='skip'
    assert len(reminders())==2 and sent.await_count==original+1
    assert 'stretch' in sent.await_args.args[1] and 'walk' in sent.await_args.args[1]
    assert turn(201,txt)['action']=='skip' and sent.await_count==original+1
    assert not turn(202,'Remind me in 4 minutes to stretch and email the schedule')
    assert len(reminders())==2
    with patch.object(r,'answer',return_value='Teal.'):
        assert turn(203,'What was the Blue Finch colour? Also remind me in 5 minutes to sketch.')['action']=='skip'
    assert len(reminders())==3 and 'Teal.' in sent.await_args.args[1]
    print('PASS Multiple reads and reminders commit once. Unsupported clauses leave the entire request untouched')
    deadlines=[dict(source='previous Telegram reply',text='Juniper needs confirmation by 14 May.')]
    assert '14 May' in r.answer(w,'What was the deadline for Juniper?',deadlines)
    assert not r.answer(w,'What was the deadline for Juniper?',deadlines+[dict(source='previous Telegram reply',text='Juniper needs confirmation by 17 May.')])
    assert not r.answer(w,'What was the deadline for Juniper?',[dict(source='previous Telegram reply',text='Juniper requested a quote. Aspen needs confirmation by 15 March.')])
    print('PASS Prior dates require one subject, one date and no conflicting record')
    assert w.continuity.reminder_spec(w,'remind me in a minute to review',None,10)==(70,'review')
    assert w.continuity.reminder_spec(w,'remind me in an hour to check',None,10)==(3610,'check')
    assert w.continuity.reminder_spec(w,'remind me in half an hour to check',None,10)==(1810,'check')
    assert not w.continuity.reminder_spec(w,'remind me in a little while to check',None,10)
    print('PASS Relative deadlines use the same parser in simple and compound requests')
    sequence=[(str(i),(stamp,text,'')) for i,(stamp,text) in enumerate([
        (ago(2),'What about the workshop?'),(ago(2)+120,'Where is the projector?'),
        (ago(1),'Workshop details?'),(ago(1)+120,'Projector pickup?'),
        (now-30,'Which workshop?')])]
    assert r.followup_weights(w,sequence,now)=={'projector':2}
    assert not r.followup_weights(w,sequence[:-2]+sequence[-1:],now)
    assert not r.followup_weights(w,sequence,now+3600)
    print('PASS Repeated cross-topic sequences anticipate related questions only while the topic is recent')
    same=[dict(source='previous Telegram reply',text='Cobalt needs feedback by 14 May.'),
          dict(source='past chat',text='User: What about Cobalt? / Q: Cobalt needs feedback by May 14.')]
    assert r.past_deadline('What was that Cobalt deadline?',same)=='The deadline was 14 May.'
    assert r.past_deadline('What was that Cobalt deadline?',same+[dict(source='previous Telegram reply',text='Cobalt needs feedback by May 15.')]) is None
    print("PASS Equivalent date orderings agree, distinct dates require clarification")

    # A slow semantic read must not force every later question through cold
    # startup again. Only one reader may consume responses on a given pipe.
    from threading import Event
    import time
    model_dir=q/'recall-encoder'
    model_dir.mkdir()
    (model_dir/'model.onnx').touch()
    resume=Event()
    started=Event()
    def wait(*_):
        started.set()
        resume.wait(3)
        return ([object()],[],[])
    from unittest.mock import MagicMock
    process=MagicMock()
    process.poll.return_value=None
    process.stdout.readline.return_value='[0.82]\n'
    with patch.object(r.subprocess,'Popen',return_value=process) as launch,patch.object(r.select,'select',side_effect=wait):
        assert r.similarities(w,'old',['record'])==[0.0]
        assert started.wait(1)
        assert r.similarities(w,'other',['record'])==[0.0]
        assert launch.call_count==1 and not process.kill.called
        resume.set()
        assert r._enc_lock.acquire(timeout=2)
        r._enc_lock.release()
        assert r.similarities(w,'new',['record'])==[0.82]
        assert launch.call_count==1
    print('PASS Slow semantic loads fall back immediately and retain a single warm worker')
