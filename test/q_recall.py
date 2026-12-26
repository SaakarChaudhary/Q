"""Replay unrelated domains, topic changes and cross-session recall offline."""
import json, sqlite3, tempfile, time, shutil
from pathlib import Path
from unittest.mock import patch
from jarvis_work_audit import load, PLUGIN

with tempfile.TemporaryDirectory() as folder, patch.object(Path, 'home',return_value=Path(folder)), \
        patch('socket.socket.connect',side_effect=AssertionError('offline only')), \
        patch('subprocess.Popen',side_effect=AssertionError('no external processes')):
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
    # Repeated lowercase queries reuse only exact snapshot rows. The
    # same source and timestamp with a changed body must still be analyzed.
    with patch.object(r,'similarities',lambda w,q,docs:[0.0]*len(docs)),patch.object(r,'live',return_value=[]):
        query='when was blue finch due?'
        first=find(183,query)
        assert first
        with patch.object(r,'_names',wraps=r._names) as names,patch.object(r,'_fields',wraps=r._fields) as fields:
            assert find(184,query)==first
            archived={d[2] for d in ready['archive']}
            assert all(call.args[0] not in archived for call in names.call_args_list+fields.call_args_list)
        source,stamp,_=max(ready['archive'],key=lambda d:d[1])
        changed=(source,stamp,'Correction: Blue Finch deadline moved to Thursday.')
        with patch.object(r,'live',return_value=[changed]):
            assert changed[2] in str(find(185,query))
        assert find(186,query)==first
    words=['topic'+chr(97+i) for i in range(20)]
    expected=w.conversation.topic_keys('777',' '.join(words[:16]))
    assert len(expected)==16 and expected==w.conversation.topic_keys('777','again '+('topica '*40)+' '.join(words))
    print('PASS Repeated archive lookups reuse analysis, new evidence takes precedence and topic hashes keep their order')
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

    def delivered(stamp,body):
        return "previous Telegram reply",stamp,body
    def misleading(w,query,docs):
        return [.99 if "Nova" in body or "stale" in body else .01 for body in docs]
    people=[delivered(now-90,"Mira Vale was born in Turin. She had a telescope."),
            delivered(now-80,"Mira Nova was born in Dublin. She had a telescope."),
            delivered(now-70,"Soren Vale was born in Oslo. He had a telescope."),
            delivered(now-60,"Mira Vale worked in Bristol."),
            delivered(now-50,"Mira Nova worked in London.")]
    with patch.object(r,'records',return_value=people),patch.object(r,'similarities',side_effect=misleading):
        for i,ask in enumerate(["Where was Mira Vale born?", "Where did she work?", "And her birthplace?",
                                "where was mira vale born?"],300):
            rows=find(i,ask)
            assert rows and all("Mira Vale" in row["text"] for row in rows),(ask,rows)
        assert "Dublin" in str(find(305,"What about Mira Nova?"))
        assert "Turin" not in str(find(306,"Where was she born?"))
        assert not find(307,"What about Mira Stone's birthplace?")
        assert not find(308,"Where was she born?")
        assert "Turin" in str(find(309,"Mira Vale?"))
        assert not find(310,"what about zephyr's birthplace?")
    print("PASS Named and pronoun follow-ups resist misleading semantic hits, shared surnames and unseen switches")

    r.remember('777',320,'What did Mira Vale require?',[])
    r.capture(w,'777',320,'document_lookup',{'data':[
        {'title':'Mira Nova','requirements':'Requires a telescope and tripod'},
        {'title':'Mira Vale','requirements':'Requires a notebook and pencil'}]},'success')
    failed={'title':'Mira Vale','requirements':'Unverified requirements'}
    r.capture(w,'777',320,'document_lookup',failed,'cancelled')
    r.capture(w,'777',320,'document_lookup',dict(failed,success=False),'success')
    assert 'Unverified' not in str(r._related['777','320'])
    assert 'notebook' in str(r._related['777','320']) and 'tripod' not in str(r._related['777','320'])
    with w.db() as c:
        w.conversation.observe(c,'777',320,None,'Mira Vale')
        w.conversation.link_output(c,'777',322,320)
    assert not find(321,'What did she need?',322)
    assert 'notebook' in str(find(323,'What did she need?',322))
    for fn in (r.history,r.records):
        assert not fn(w,'888',330)
    assert not r.archive(w,'888',330,[]) and not r.live(w,'888')
    print("PASS Lookup associations require the complete subject and quoted evidence must predate the owner turn")

    old=[delivered(now-100+i,"Mira Vale needed 5 tickets. stale copy "+str(i)) for i in range(7)]
    corrected=old+[delivered(now-20,"Correction: Mira Vale needed 7 tickets."),
                   ('past chat',now-10,'User: Actually, Mira Vale needed 9 tickets.'),
                   delivered(now-8,"Correction: Mira Nova needed 14 tickets."),
                   delivered(now-6,"Mira Vale's deadline was 13 May.")]
    with patch.object(r,'records',return_value=corrected),patch.object(r,'similarities',side_effect=misleading), \
            patch.object(r,'small_answer',side_effect=AssertionError('no remote correction handling')):
        ask="How many tickets did Mira Vale need?"
        rows=find(330,ask)
        assert "9 tickets" in rows[0]['text'] and all(x not in str(rows) for x in ("stale","7 tickets","14 tickets")),rows
        assert not r.answer(w,ask,rows)
        ask="What was Mira Vale's deadline?"
        assert r.answer(w,ask,find(331,ask))=="The deadline was 13 May."
        assert not r.past_deadline(ask,[dict(source="previous Telegram reply",text="Mira Vale's deadline was 13 May."),
                                        dict(source="past chat",text="User: Correction: Mira Vale's deadline moved.")])
        previously=dict(source='past chat',text="User: Where was Mira Vale born? / Q: Mira Vale was born in Turin.")
        changed=dict(source='past chat',text="User: Correction: Mira Vale was born in Milan.")
        assert not r.answer(w,"Where was Mira Vale born?",[previously,changed])
        assert not r.supported_answer("Where was Mira Vale born?","She was born in Turin.",[previously,changed])
    mixed=[dict(source='past chat',text="User: Where was Mira Vale born? / Q: Mira Vale lived in Turin. Mira Nova was born in Dublin.")]
    assert not r.supported_answer("Where was Mira Vale born?","She was born in Dublin.",mixed)
    assert not r.supported_answer("Where was she born?","She was born in Dublin.",mixed)
    mismatch=[dict(source='past chat',text="User: Where was Mira Vale born? / Q: Mira Nova was born in Dublin.")]
    assert not r.supported_answer("Where was she born?","She was born in Dublin.",mismatch)
    print("PASS Newer scoped corrections supersede stale copies without suppressing other attributes or mixing claims")

    with sqlite3.connect(q/'state.db') as c:
        pair(350,'Which GitHub repositories did we review?', 'GitHub repositories included the fern library.')
        pair(351,'Which Slack channels did we review?', 'Slack channels included trees.')
        pair(352,'What was the Linear backlog?', 'The Linear backlog was empty.')
        pair(353,'What was the GitHub password?', 'EXCLUDED')
        pair(354,'Which GitHub projects did we review?', 'EXCLUDED',2)
    w.record_activity('777','github',350,'connected','opaque-account',started=now-45)
    w.record_activity('777','slack',351,'requested','opaque-account',started=now-45)
    w.record_activity('777','linear',352,'observed','opaque-account')
    with patch.object(r,'similarities',side_effect=lambda w,q,docs,*args:[0.0]*len(docs)) as encoder, \
            patch.object(r,'model_settings',side_effect=AssertionError('no remote warming')):
        prepared=r.refresh(w)
        assert encoder.call_count==1 and encoder.call_args.args[3] is True
        batch=encoder.call_args.args[2]
        questions=[ask for ask,_ in prepared['questions']]
        assert 'Which GitHub repositories did we review?' in questions,questions
        assert all(ask in batch for ask in questions)
        assert not any(bad in str(questions) for bad in ('Slack','Linear','projects','password'))
        assert 'opaque-account' not in str(prepared) and 'EXCLUDED' not in str(batch)
        assert not r.current(w,'777',350)
        assert 'GitHub' not in str(find(360,'What was the Linear backlog?'))
    # Warming an active Space should only promote the owner's matching historical question.
    (q/'space-state').mkdir(exist_ok=True)
    (q/'spaces').mkdir(exist_ok=True)
    sid='d'*32
    marker=q/'space-state'/'.last-interaction'
    app=q/'spaces'/(sid+'.json')
    app.write_text(json.dumps(dict(id=sid,title='Linear',updated=now-10,expires=now+900,html='EXCLUDED')))
    marker.write_text(json.dumps(dict(id=sid,at=now-3,action='open',status=200)))
    assert r._recent_space_topics(w,'777',now)=={'linear':3}
    assert not r._recent_space_topics(w,'888',now)
    assert not r._recent_space_topics(w,'777',now+601)
    with patch.object(r,'similarities',return_value=[]):
        ready=r.refresh(w)
        assert any('Linear' in ask for ask,_ in ready['questions'])
        assert 'EXCLUDED' not in str(ready)
        with patch.object(r,'history',side_effect=AssertionError('unchanged archive read')):
            again=r.refresh(w)
            assert again['index'] is ready['index']
        with patch.object(r,'signature',return_value=('changed',)),patch.object(r,'history',wraps=r.history) as lookup:
            r.refresh(w)
            assert lookup.called
    marker.unlink()
    app.unlink()
    print("PASS local Space activity warms matching questions only, with source invalidation")
    events=[dict(kind='connected',app='future',at=now+1),dict(kind='connected',app='expired',at=now-86401),
            dict(kind='verified_action',action='create_event',at=now-600),
            dict(kind='recovered',app='calendar',at=now-400,verified_at=now-20),
            dict(kind='requested',app='unverified',at=now),dict(kind='observed',app='unconfirmed',at=now)]
    with patch.object(w,'recent_activity',return_value=events) as activity:
        assert set(r._activity_topics(w,'777',now))=={'event','calendar'}
        activity.assert_called_once_with('777',screening=True)
    print("PASS Verified activity warms only prior owner questions in one local batch without exposing ledger payloads")

    similar=[(str(i),(stamp,ask,'Answer')) for i,(stamp,ask) in enumerate([
        (ago(2),'Mira Nova forecast?'),(ago(2)+10,'Travel arrangements?'),
        (ago(1),'Mira Nova forecast?'),(ago(1)+10,'Travel arrangements?'),
        (now-20,'Mira Vale forecast?')])]
    assert not r.followup_weights(w,similar,now)
    assert not r.routines(w,[(mid,(stamp,ask,'')) for mid,(stamp,ask,_) in similar],now)
    predicted=r.anticipate(similar,r.routines(w,similar,now),{row:r.terms(row[2]) for row in [
        delivered(now-2,'Mira Nova forecast'),delivered(now-1,'Mira Vale forecast')]})
    assert predicted and 'Mira Vale' not in str(predicted),predicted
    print("PASS A shared first name and attribute cannot transfer a routine or next-question prediction")

    # An unquoted correction can follow a proactive delivery, without an
    # intervening owner turn to update the in-process task focus.
    notice="Rowan Vale's interview needs confirmation by 12 May."
    prompt="It’s his interview, not mine."
    rich=q/'state/rich_sent_index.json'
    sent_index={'777:403':dict(t=notice,ts=now-40),
                '888:404':dict(t="Another interview",ts=now-30),
                '777:410':dict(t="Future interview",ts=now-10)}
    rich.write_text(json.dumps(sent_index))
    r.remember('777',401,"Review the unrelated Cedar budget",[])
    r.associate(w,'777',401,'past answer','Cedar budget details.')
    with patch.object(r,'similarities',side_effect=AssertionError('never guess from scores')), \
            patch.object(r,'small_answer',side_effect=AssertionError('context only')):
        context=r.context(w,'777',405,prompt,{'focus':'unrelated','reply':None})
        assert notice in context and "disputes" in context and "Cedar" not in context,context
        assert not r.answer(w,prompt,find(405,prompt))
        assert 'not mine' in str(find(406,"When was his interview?"))
        assert not find(407,prompt,'399') and not find(411,prompt)
        assert not find(412,"It's his, not mine.")
        assert not find(413,"It's his budget, not mine.")
        for i,other in enumerate([
            [delivered(now-910,notice)], [delivered(now+10,notice)],
            [delivered(now-5,"Rowan Vale and Mira Nova have an interview.")],
            [delivered(now-5,"Rowan Vale told Mira Nova about an interview.")],
            [('work',now-10,notice)], [('previous lookup',now-10,notice)],
            [delivered(now-5,notice),delivered(now-20,"Mira Nova's interview was at noon.")]]):
            with patch.object(r,'records',return_value=other):
                assert not find(420+i,prompt),other
    print("PASS An ownership correction selects one recent proactive notice, never the unrelated task or an inferred person")

    with sqlite3.connect(q/'state.db') as c:
        pair(405,prompt,'Understood.')
        c.execute("UPDATE messages SET timestamp=? WHERE id IN (810,811)",(now-20,))
    for warm in (False,True):
        if warm:r.refresh(w)
        rows=find(440+warm,"What was Rowan Vale's interview deadline?")
        assert rows[0]['source']=='disputed notice' and prompt in rows[0]['text'],rows
        assert not r.answer(w,"What was Rowan Vale's interview deadline?",rows)
        assert not r.deadline_hints(w,'777',440+warm,local.date().replace(month=5,day=12),
                                    local.date().replace(month=5,day=12))
    assert notice in str(find(404,"Rowan Vale interview?"))
    assert prompt not in str(find(404,"Rowan Vale interview?"))
    print("PASS Rebuilding warm and cold history retains the dispute without changing earlier anchors or replaying the old deadline")

    shared=[delivered(now-10,"Mira Vale's deadline was cancelled."),
            delivered(now-20,"Mira Nova's deadline was 12 May."),
            delivered(now-30,"Mira Vale's deadline was 12 May.")]
    may=local.date().replace(month=5,day=12)
    with patch.object(r,'current',return_value={'archive':shared}):
        hints=r.deadline_hints(w,'777',451,may,may)
        assert len(hints)==1 and "Mira Nova" in hints[0],hints
    with patch.object(r,'records',return_value=people):
        assert not find(452,"Where was Mira born?")
    assert not r.anticipate([('1',(now-20,"Mira Vale tickets?","5 tickets"))],
            [('mira',2),('vale',2)],{row:r.terms(row[2]) for row in corrected})
    print("PASS Corrections discard superseded warm evidence and distinguish names in proactive deadline hints")

    # A newer reply sorting first isn't sufficient: superseded facts must
    # not appear anywhere in the follow-up evidence given to the agent.
    places={
        '777:461':dict(ts=now-90,t='Rin Vale was born in Turin.'),
        '777:462':dict(ts=now-70,t='Correction: Rin Vale was born in Oslo.'),
        '777:463':dict(ts=now-50,t='Rin Dale was born in Kyoto.'),
        '888:462':dict(ts=now-20,t='Rin Vale was born in Bristol.'),
        '777:560':dict(ts=now,t='Rin Vale was born in Bergen.')}
    for mid in (470,480,490,500):
        if mid>=490:places['777:464']=dict(ts=now-30,t='Rin Vale works in the city of Paris.')
        rich.write_text(json.dumps(places))
        # Rebuild the eligible snapshot without the later delivery. Its
        # presence otherwise correctly invalidates the cache for this anchor.
        if mid in (480,500):
            rich.write_text(json.dumps({k:v for k,v in places.items() if k!='777:560'}))
            r.refresh(w)
            assert r.current(w,'777',mid)
        else:assert not r.current(w,'777',mid)
        first=find(mid,"Where was Rin Vale born?")
        assert [row['text'] for row in first]==['Correction: Rin Vale was born in Oslo.'],first
        for offset,ask in enumerate(("and the city?", "Which city?", "city?"),1):
            after=find(mid+offset,ask)
            assert after==first,(ask,after)
            view=r.context(w,'777',mid+offset,ask,{})
            assert "Oslo" in view and all(city not in view for city in ('Turin','Kyoto','Paris','Bristol','Bergen')),view
        if mid>=490:assert 'Paris' in str(find(mid+5,'Which city does Rin Vale work in?'))
        assert 'Kyoto' in str(find(mid+6,'what about rin dale?'))
    print("PASS Short city follow-ups retain only the corrected birthplace in cold and warm agent context")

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
