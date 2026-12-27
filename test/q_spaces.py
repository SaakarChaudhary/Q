"""Exercise a library lifecycle without any real Telegram messages or owner files."""
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
from jarvis_work_audit import PLUGIN,load


def check(root):
    h=root/'.hermes'
    q=h/'profiles/q'
    (q/'state').mkdir(parents=True)
    (q/'config.yaml').touch()
    (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    (q/'.env').write_text('TELEGRAM_BOT_TOKEN=1234:dummy\n')
    w=load('fixture',PLUGIN/'work.py')
    spaces=w.component('spaces')
    widgets=w.component('widgets')
    real=w.component
    def owner():return 'q','777','111'
    def call(action,**args):
        return json.loads(spaces.handle(w,owner,dict(action=action,**args)))
    calls=[]
    def send(token,method,data):
        body=json.loads(data)
        assert method=='sendMessage' and body['chat_id']=='777'
        calls.append(body)
        return dict(ok=True,result=dict(message_id=len(calls),chat=dict(id=777,type='private'),
            text=body['text'],reply_markup=body['reply_markup'],**{'from':dict(id=1234,is_bot=True)}))
    with patch.object(w,'component',side_effect=lambda name:widgets if name=='widgets' else real(name)), \
            patch.object(widgets,'_post',side_effect=send),patch.object(spaces,'check_page') as check:
        assert 'error' in json.loads(spaces.handle(w,lambda:('q','888','100'),dict(action='open')))
        assert 'error' in call('source',id='../bad')
        assert call('list')==[]
        assert call('design',pattern='game',chapter='games')['chapter'][0]=='Play'
        assert 'palette' not in call('design',style='custom')
        assert 'Liquid Glass' in call('design',pattern='calendar')['classes']
        for pattern in ('tracker','settings','finance','dashboard','productivity'):
            kit=call('design',pattern=pattern)
            assert 'starter' in kit['index'] and len(kit['skills'])==4
            sample=call('design',pattern=pattern,chapter='starter')['html']
            assert 'data-example-action' in sample
            assert 'Replace the sample' in call('publish',pattern=pattern,html=sample,title='Sample')['error']
        suggestion=w.space_links.suggest(w,'Create a subscription tracker','777')
        assert 'receipts' in suggestion['next_step']
        assert not w.space_links.suggest(w,'Create a subscription tracker','888')
        with patch.object(w.space_links,'catalog',side_effect=AssertionError('unexpected catalog read')):
            for text in ('How do I build a tracker?', 'Create a game, no suggestions'):
                assert not w.space_links.suggest(w,text,'777')
        with patch.object(w,'recent_activity',side_effect=AssertionError('unexpected activity read')):
            for text in ('Track fitness','Track expenses manually'):
                assert w.space_links.suggest(w,text,'777')['purpose']
        args=dict(title='Reading list',html='<main>Hello</main>')
        blocked=call('publish',**args)
        assert blocked['published'] is False and not calls and not call('list')
        assert 'flow' in blocked['review']['functional']['error']
        check.return_value=dict(passed=True)
        spaces.FLOW['check']=lambda *args:dict(passed=True,steps=4,saves=1,restored=True)
        initial=call('publish',**args)
        assert initial['verification']['restored']
        assert initial['delivery']['status']=='accepted',initial
        key=initial['id']
        assert call('publish',**args)['delivery']['duplicate']
        assert len(calls)==1
        buttons=calls[0]['reply_markup']['inline_keyboard']
        assert buttons[0][0]['web_app']['url']==spaces.BASE+key
        assert buttons[1][0]['web_app']['url']==spaces.BASE+'spaces'
        assert call('list')[0]['id']==key
        assert call('source',id=key)['html']==args['html']
        draft=call('checkout',id=key)
        assert draft['workspace']=='spaces' and not draft['resumed_existing_draft']
        assert call('checkout',id=key)['resumed_existing_draft']
        assert 'error' in call('checkout',id=key,workspace='../bad')
        assert call('publish',title=args['title'],**draft)['version']==initial['version']
        state=q/'space-state'
        state.mkdir()
        entries=state/(key+'.json')
        entries.write_text('{"entries":[1,2,3]}')
        updated=call('publish',id=key,version=initial['version'],title=args['title'],html='<main>Updated</main>')
        assert updated['id']==key and updated['version']!=initial['version']
        backup=q/'spaces'/(key+'.previous')
        assert json.loads(backup.read_text())['version']==initial['version']
        assert 'error' in call('publish',id=key,version=initial['version'],**args)
        assert len(call('list'))==1 and json.loads(entries.read_text())['entries']==[1,2,3]
        assert call('open')['status']=='accepted'
        custom=call('publish',title='Arcade',html=args['html'],style='custom',pattern='game')
        prior=call('source',id=custom['id'])
        for collision in ('READING LIST','VaUlT'):
            assert 'error' in call('publish',id=custom['id'],version=prior['version'],title=collision,html=args['html'])
        assert call('source',id=custom['id'])['title']=='Arcade'
        assert 'error' in call('publish',title='Vault',html=args['html'])
        assert prior['style']=='custom' and prior['pattern']=='game'
        assert 'data-q-design' not in (q/'spaces'/(custom['id']+'.json')).read_text()
        assert 'data-q-design' in (q/'spaces'/(key+'.json')).read_text()
        change=call('publish',id=custom['id'],version=prior['version'],html='<main>Changed</main>')
        assert change['style']=='custom'
        check.return_value={'passed':False,'screens':[]}
        assert not call('review',html=args['html'])['passed']
        assert not call('publish',html=args['html'],title='Overflow')['published']
        check.side_effect=ValueError('Preview failed')
        assert 'error' in call('publish',title='Broken',html='bad')
        assert len(call('list'))==2
        item=next(x for x in call('list') if x['id']==key)
        assert 'error' in call('delete',**item)
        spaces.resolve(w,owner,'Delete the Reading list Space')
        assert 'error' in call('delete',**dict(item,version='wrong'))
        assert call('delete',**item)['changed']
        assert call('delete',**item)['duplicate']
        assert 'error' in call('restore',**item)
        assert 'error' in call('delete',**call('list')[0])
        assert 'error' in call('delete',**dict(item,version='different'))
        assert call('deleted')==[item] and len(call('list'))==1
        def restore(mid):
            identity=lambda:('q','777',mid)
            spaces.resolve(w,identity,'Restore Reading list')
            return spaces.dispatch(w,identity,dict(action='restore',**item))
        with patch.object(spaces,'MAX_SPACES',1):
            try:restore('512')
            except ValueError as exc:assert 'Library full' in str(exc)
            else:raise AssertionError('Restore exceeded active library capacity')
            assert call('deleted')==[item]
        assert restore('513')['active']
        assert json.loads(entries.read_text())['entries']==[1,2,3]
    folder=q/'spaces'
    links=w.space_links
    key='a'*32
    path=folder/(key+'.json')
    with patch('time.time',return_value=100) as clock:
        app=dict(id=key,title='First',expires=101,html='private')
        links.atomic(folder,path,app)
        def titles():return [x['title'] for x in links.catalog(w)]
        assert 'First' in titles() and 'html' not in links.metadata(path)
        with patch('builtins.open',side_effect=AssertionError('warm catalog reopened HTML')):
            assert 'First' in titles()
            clock.return_value=101
            assert 'First' not in titles()
        links.atomic(folder,path,dict(app,title='Other',expires=102))
        assert 'Other' in titles()
        path.unlink()
        path.symlink_to(entries)
        assert 'Other' not in titles()
        path.unlink()
        links.connect(w,'777')
        snapshot=folder/'.reminders'
        con=w._connection(False)
        with patch.object(w,'owner',return_value='777'), patch.object(Path,'read_text',side_effect=AssertionError('unchanged snapshot read')):
            links.sync(w,con)
        w.continuity.save_reminders(w,'777','907',[(600,'Fixture')])
        with w.db() as c:
            c.execute("UPDATE work SET title='Updated' WHERE kind='reminder'")
        assert json.loads(snapshot.read_text())['items'][0]['title']=='Updated'
        try:
            with w.db() as c:
                c.execute("UPDATE work SET title='Rollback' WHERE kind='reminder'")
                raise RuntimeError('abort fixture')
        except RuntimeError as exc:assert str(exc)=='abort fixture'
        links.sync(w,con)
        assert json.loads(snapshot.read_text())['items'][0]['title']=='Updated'
        snapshot.write_text('broken')
        links.sync(w,con)
        assert json.loads(snapshot.read_text())['asOf']==101
        clock.return_value=191
        links.sync(w,con)
        assert json.loads(snapshot.read_text())['asOf']==191
    w.close_db()


with tempfile.TemporaryDirectory() as tmp, patch.object(Path,'home',return_value=Path(tmp)):
    check(Path(tmp))
print('Spaces library, ownership, version guards, state retention, launch receipts and failed preview passed')
