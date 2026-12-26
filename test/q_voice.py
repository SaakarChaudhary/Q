"""No live mail, accounts, scheduler or Telegram."""
from jarvis_work_audit import PLUGIN,load
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sqlite3,sys,tempfile
from datetime import datetime,timezone

v=load('voice',PLUGIN/'voice.py')
with tempfile.TemporaryDirectory() as root:
    p=Path(root)
    now=datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(p/'notepad.db') as c:
        c.execute('CREATE TABLE cron_notepad(job_id,key,value,updated_at,PRIMARY KEY(job_id,key))')
        for i in range(130):
            c.execute('INSERT INTO cron_notepad VALUES(?,?,?,?)',(v.INBOX,'gmail:sample:check:2025-01-01T'+str(i),'x'*900,'2025-01-01'))
        c.execute('INSERT INTO cron_notepad VALUES(?,?,?,?)',(v.INBOX,'whatsapp:decision','keep','2024-01-01'))
        c.execute('INSERT INTO cron_notepad VALUES(?,?,?,?)',(v.INBOX,'gmail:sample:check:recent','new',now))
        c.execute('INSERT INTO cron_notepad VALUES(?,?,?,?)',('other','gmail:a:check:old','other','2024-01-01'))
    v.archive_checks(p)
    v.archive_checks(p)
    with sqlite3.connect(p/'notepad.db') as c:
        assert c.execute('SELECT count(*) FROM q_check_archive').fetchone()[0]==130
        assert {x[0] for x in c.execute("SELECT value FROM cron_notepad")}=={'keep','new','other'}
    print('PASS Old mail check logs archived reversibly. Decisions, fresh records and other jobs untouched')
    with sqlite3.connect(p/'deliveries.db') as c:
        c.execute('CREATE TABLE deliveries(execution_id,status,for_failure,created_at)')
    with sqlite3.connect(p/'executions.db') as c:
        c.execute('CREATE TABLE executions(id,job_id,status,delivery_outcome)')
    def run(i,ids,body):
        with sqlite3.connect(p/'notepad.db') as c:
            c.execute('INSERT OR REPLACE INTO cron_notepad VALUES(?,?,?,?)',(v.INBOX,'q_alerts',ids,now))
        return v.filter_alerts(p,SimpleNamespace(execution_id=str(i),started_at=now),body)
    old="A group post needs your attention."
    again="That group message needs a look."
    fresh="The interview moved to Friday. Does 3 work?"
    assert run(1,'wa-event1',old)==old
    assert run(2,'wa-event1',again)==again
    with sqlite3.connect(p/'deliveries.db') as c:
        c.execute('INSERT INTO deliveries VALUES(?,?,?,?)',('2','delivered',0,now))
    with sqlite3.connect(p/'executions.db') as c:
        c.execute('INSERT INTO executions VALUES(?,?,?,?)',('2',v.INBOX,'completed','delivered'))
    assert run(3,'wa-event1',old)=='[SILENT]'
    assert run(4,'wa-event1 mail-new2',old+'\n\n'+fresh)==fresh
    assert run(5,'wa-event1-changed',again)==again
    assert run(6,'wa-event1',old+'\n\n'+fresh)==old+'\n\n'+fresh
    assert v.filter_alerts(p,SimpleNamespace(execution_id='7',started_at='2099-01-01'),fresh)==fresh
    print('PASS Confirmed repeats suppressed across wording changes, mixed alerts, stale keys and unsent items preserved')
    archive=p/'output'/v.INBOX/(datetime.fromisoformat(now).strftime('%Y-%m-%d_%H-%M-%S.md'))
    archive.parent.mkdir(parents=True)
    hidden="private context\n## Response\n\nnever forward"
    archive.write_text(f'**Prompt Characters:** {len(hidden)}\n## Prompt\n\n{hidden}\n\n**Response Characters:** {len(again)}\n## Response\n\n{again}\n')
    assert v.recent(p)==[dict(at=now,text=again)]
    with sqlite3.connect(p/'notepad.db') as c:
        c.execute("DELETE FROM cron_notepad WHERE key='q_alerts'")
    longer=again+" Please check the current document before Friday."
    archive.write_text(archive.read_text().replace(f"Characters:** {len(again)}\n## Response",f"Characters:** {len(longer)}\n## Response").replace(again,longer))
    run_without_key=SimpleNamespace(execution_id='9',started_at=now)
    assert v.filter_alerts(p,run_without_key,longer)=='[SILENT]'
    assert v.filter_alerts(p,run_without_key,longer+'\n\n'+fresh)==fresh
    assert v.filter_alerts(p,run_without_key,longer.replace('Friday','Thursday')).endswith('Thursday.')
    print("PASS Missing markers still suppress identical delivered updates but keep a changed deadline")
    archive.write_text(archive.read_text()[:-3])
    assert not v.recent(p)
    assert v.transform(platform='telegram',response_text=fresh) is None
    prompt=v.schedule(v.INBOX,"Example. [SILENT]")
    assert v.schedule(v.INBOX,prompt)==prompt and "[SILENT]" in prompt
    assert "Quartermaster" in prompt and "Hinglish" in prompt and "speaker" in prompt
    assert len(v.VOICE)<=420 and len(v.SCHEDULED)<=820
    print("PASS Only intact delivered answers enter hourly context. Direct chat and silence rules unaffected")

    if "--hermes" in sys.argv:
        with sqlite3.connect(p/'notepad.db') as c:
            c.execute('INSERT OR REPLACE INTO cron_notepad VALUES(?,?,?,?)',(v.INBOX,'q_alerts','wa-event1',now))
        from hermes_cli import plugins
        from agent.turn_finalizer import apply_llm_output_transform
        from cron.execution_identity import enter_cron_execution,exit_cron_execution
        manager=plugins.PluginManager()
        manager._hooks.setdefault('transform_llm_output',[]).append(v.transform)
        home=p/'profiles/q'
        home.mkdir(parents=True)
        for f in p.glob('*.db'):
            (home/'cron').mkdir(exist_ok=True)
            f.rename(home/'cron'/f.name)
        token=enter_cron_execution({'id':v.INBOX},'8',{'started_at':now})
        try:
            with patch('hermes_constants.get_hermes_home',return_value=home),patch.object(plugins,'_delivery_manager',return_value=manager):
                agent=SimpleNamespace(session_id='sample',platform='cron',model='fixture')
                assert apply_llm_output_transform(agent,old,turn_id='a')[0]=='[SILENT]'
                assert apply_llm_output_transform(agent,old,turn_id='b',platform='telegram')[0]==old
        finally:
            exit_cron_execution(token)
        print("PASS Native Hermes scheduled transform and Telegram isolation")

sample="A family member says your uncle is in hospital. Check with your family."
other="Your meeting is at noon."
guarded=v.cautious_attribution(sample+"\n\n"+other)
assert "your uncle" not in guarded and "family member" not in guarded
assert "hospital" in guarded and guarded.endswith(other)
assert v.cautious_attribution("Jordan mentioned his uncle is in hospital.")=="Jordan mentioned his uncle is in hospital."
assert v.cautious_attribution("Your sister sent the itinerary.")=="Your sister sent the itinerary."
print("PASS Sensitive inbox alerts avoid assigning kinship and preserve independent updates")

guard=v.cautious_attribution
assert guard(sample)=="The sender says the uncle is in hospital. Check with the family."
assert guard(sample.replace(". ", ".\n"))==guard(sample).replace(". ", ".\n")
assert guard(sample.replace(". ", ".\n\n")).endswith("\n\nCheck with your family.")
assert guard("A family member reported an emergency.")=="The sender reported an emergency."
assert guard("Mira said your aunt’s surgery might be postponed.")=="Mira said the aunt’s surgery might be postponed."
assert guard("Aapke papa ICU mein hain.")=="Message ke mutabik, papa ICU mein hain."
assert guard("Rina ne kaha tumhari mummy ki tabiyat kharab hai.")=="Rina ne kaha mummy ki tabiyat kharab hai."
mixed="Your sister sent the itinerary. Mira said your uncle might be in ICU.\nYour dad sent the tickets."
assert guard(mixed)==mixed.replace("your uncle","the uncle")
for original in (
        "Jordan said his father is in hospital. Your sister sent the itinerary.",
        "Jordan said his uncle, not your uncle, was in hospital.",
        "Lee reports a family member said her uncle is unwell.",
        "Your dad works in hospitality.",
        "Mira wrote “Your uncle is in hospital. Your dad’s here too.”",
        "Mira wrote “Hello.\n\nYour uncle is in hospital.”",
        'Lee wrote "Your father is in ICU." Your sister sent the itinerary.',
        "Mira wrote 'Your dad's out of hospital.'",
        "Rina said ‘Your aunt’s surgery went well.’",
        "> Your uncle is in hospital.\nYour dad called yesterday.",
        "`Your sister is in hospital`",
        "[SILENT]"):
    assert guard(original)==original,original
    combined=original+"\n\n"+sample
    assert guard(combined)==original+"\n\n"+guard(sample)
    assert guard(guard(combined))==guard(combined)
quoted="Jordan said “Your uncle is in hospital.” Mira said your aunt is in ICU."
assert guard(quoted)==quoted.replace("your aunt","the aunt")
print("PASS Sensitive alerts preserve direct quotes, named speakers, uncertainty, recipients and unrelated sentences")

def cron_scope():
    run=SimpleNamespace(job_id=v.INBOX,started_at="fixture")
    identity=SimpleNamespace(current_cron_execution=lambda:run)
    home=SimpleNamespace(get_hermes_home=lambda:Path("/fixture/profiles/q"))
    with patch.dict(sys.modules,{"cron.execution_identity":identity,"hermes_constants":home}), \
            patch.object(v,"filter_alerts",side_effect=sqlite3.OperationalError) as filter_alerts:
        assert v.transform(platform="cron",response_text=sample)==guard(sample)
        filter_alerts.assert_called_once()
        filter_alerts.reset_mock()
        assert v.transform(platform="telegram",response_text=sample) is None
        run.job_id="other"
        assert v.transform(platform="cron",response_text=sample) is None
        run.job_id=v.INBOX
        home.get_hermes_home=lambda:Path("/fixture/profiles/other")
        assert v.transform(platform="cron",response_text=sample) is None
        filter_alerts.assert_not_called()
    print("PASS Missing receipts still allow protected alerts only in Q's scheduled inbox")

cron_scope()
