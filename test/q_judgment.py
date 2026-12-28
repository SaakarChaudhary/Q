"""Synthetic end-to-end owner decision tests without external traffic."""
import tempfile,shutil,json,time
from pathlib import Path
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load
with tempfile.TemporaryDirectory() as tmp,patch.object(Path,'home',return_value=Path(tmp)),patch('socket.socket.connect',side_effect=AssertionError('network')):
    h=Path(tmp)/'.hermes'
    (h/'profiles/q').mkdir(parents=True)
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    (h/'profiles/q/config.yaml').touch()
    shutil.copytree(PLUGIN,h/'jarvis-work')
    p=load('q_decide',PLUGIN/'__init__.py')
    w=p.work
    j=w.judgment
    chat='777'
    with w.db() as c:
        assert j.direct(w,c,chat,1,'I prefer remote work')
        assert j.direct(w,c,chat,2,'I prefer direct flights')
        assert not j.direct(w,c,chat,3,'If I prefer trains, how does this work?')
        assert j.direct(w,c,chat,4,'I prefer vegetarian food')
        assert 'remote' in j.direct(w,c,chat,5,'show my preferences')
        assert w.owner_profile.preferences(c,'other')=={}
        c.execute("""INSERT INTO work(id,origin,worker,source,kind,title,goal,chat,status)
               VALUES('abc','q','q','m','watch','Find supplier quotes','private','777','waiting')""")
        ctx=j.context(w,c,chat,'https://example.org/list')
        assert ctx['related_goals'][0]['title']=='Find supplier quotes'
        assert ctx['preferences']['travel']['flights']=='direct flights'
        assert 'travel' not in j.context(w,c,chat,'check a client proposal')['preferences']
        out=j.compare(w,c,chat,dict(domain='travel',options=[
            dict(label='A',evidence='Connecting flights',attributes=[dict(field='flights',value='Connecting flights')]),
            dict(label='B',evidence='Direct flights',attributes=[dict(field='flights',value='Direct flights')]),
            dict(label='C',evidence='Unverified',attributes=[dict(field='flights',value='Direct flights')])]))
        assert out['recommended']=='B' and out['options'][1]['check']==['flights'],out
        assert not j.direct(w,c,chat,6,'yes','5')
        assert j.direct(w,c,chat,7,'forget my food preferences')
        assert not w.owner_profile.preferences(c,chat,'food')
    j.track(chat,'8','what time should I leave?')
    msg=j.improve(w,chat,'8','Leave at 8:15 for a 10 minute buffer.')
    assert msg.endswith('?'),msg
    with w.db() as c:
        assert not j.direct(w,c,chat,'10','yes','9')
        j.receipt(c,chat,'8','9',msg)
        assert not j.direct(w,c,chat,'11','yes','8')
        assert not j.direct(w,c,'other','11','yes','9')
        assert not j.context(w,c,chat,'Schedule a meeting')['methods']
        assert j.direct(w,c,chat,'12','yes','9')
        assert j.context(w,c,chat,'Schedule a meeting')['methods']
        assert not j.direct(w,c,chat,'13','yes','9')
        assert not j.suggest(c,chat,14,'time_buffer',int(time.time()))['ask']
    job=dict(employer='Example',title='Data Analyst',description='SQL and Excel dashboards',location='Pune',remote=False,url='https://example.org/roles/1')
    a=dict(action='fit',employer='Example',jobs=[job])
    cv=dict(matching_evidence='Data Analyst. Built SQL and Excel dashboards.',sha256='abc')
    with patch.object(w.cv_facts,'extract',return_value=cv):
        r=j.fit(w,chat,'20',a)
        assert not r['selected'] and r['include_exact_question'],r
        with w.db() as c:
            j.receipt(c,chat,'20','21',r['include_exact_question'])
            assert j.direct(w,c,chat,22,'yes','21')['resume']=='20'
        assert j.fit(w,chat,'22',a)['selected']
        assert not j.fit(w,chat,'22',dict(a,jobs=[dict(job,location='New York')]))['selected']
        assert not j.fit(w,chat,'24',a)['selected']
        with w.db() as c:
            assert w.owner_profile.profile(c,chat,{})['work_mode']=='remote'
            assert not c.execute("SELECT 1 FROM approvals").fetchone()
            assert not c.execute("SELECT 1 FROM job_runs").fetchone()
            j.remember_request(c,chat,'30','Can you apply to roles suitable for me in Example?')
        r=j.fit(w,chat,'30',dict(a,jobs=[dict(job,remote=True,location='Remote')]))
        assert len(r['work'])==1 and not r['work'][0]['approved_profile_bound'],r
        assert not j.fit(w,chat,'30',dict(a,jobs=[dict(job,remote=True,location='Remote')]))['work']
    assert not j.requested_employer('Can you find interesting jobs?')
    assert not j.requested_employer('Apply to these roles only if remote')
    print("PASS shared links, personal preferences, comparative ranking, exact scoped defaults, single-board fit, revalidation, no grants and dedup")
