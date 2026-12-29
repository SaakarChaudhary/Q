"""Private saved data operations with an isolated server receipt."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from jarvis_work_audit import PLUGIN, load


with TemporaryDirectory() as tmp, patch.object(Path,'home',return_value=Path(tmp)):
    w=load('fixture',PLUGIN/'work.py')
    h=w.home('q')
    (h/'spaces').mkdir(parents=True)
    (h/'space-state').mkdir()
    (w.ROOT/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
    key='b'*32
    app=h/'spaces'/(key+'.json')
    state=h/'space-state'/(key+'.json')
    spaces=w.component('spaces')
    tool=w.space_entries
    def publish(title):
        app.write_text(json.dumps(dict(id=key,title=title,html='subscriptions',expires=4102444800,updated=100,version='1'*64)))
    def call(action,**args):
        return json.loads(spaces.handle(w,lambda:('q','777','1'),dict(id=key,action=action,**args)))
    def broker(delay):
        pending=state.parent/'.entry.pending'
        request=json.loads(pending.read_text())
        assert request['revision']==tool.snapshot(state)[0]
        revision='c'*32 if request['revision']!='c'*32 else 'd'*32
        state.write_text(json.dumps(dict(revision=revision,value=request['value'])))
        (state.parent/'.entry.result').write_text(json.dumps(dict(value=dict(
            nonce=request['nonce'],status='saved',revision=revision))))
        pending.unlink()
    publish('Subscriptions')
    original=dict(subscriptions=[dict(name='Original',amount='5',currency='USD',cycle='monthly',
                                       date='2027-03-04',receiptSeries='internal')],
                  renewalNoticesV1={'private':123})
    state.write_text(json.dumps(dict(revision='a'*32,value=original)))
    data=dict(name='Music',amount='9',currency='USD',cycle='monthly',date='2027-04-04')
    assert tool.lookup("show my subscriptions and add Prime") is None
    assert tool.lookup("when does my plan renew and cancel it") is None
    ask=tool.lookup("what does my subscriptions space show for Original now?")
    view=tool.subscription_view(w,'777','19',ask)
    assert 'Original' in view and 'internal' not in view and 'private' not in view
    assert not tool.subscription_view(w,'777','19',('item','orig'))
    with patch.object(tool.time,'sleep',broker):
        def turn(text):
            tool.remember('777','1',text)
            page=call('entries')
            assert 'internal' not in str(page) and 'private' not in str(page)
            return dict(revision=page['revision'],entry=page['entries'][-1]['entry'])
        a=turn('can you add Music to my subscriptions space')
        assert 'error' in call('entry_add',fields=json.dumps(dict(data,date='invalid')),**a)
        assert call('entry_add',fields=json.dumps(data),**a)['verified']
        assert 'error' in call('entry_add',fields=json.dumps(data),**turn('add Music to subscriptions'))
        a=turn('change Music in subscriptions to 10')
        assert 'error' in call('entry_update',fields='{"amount":"10"}',entry=a['entry'],revision='a'*32)
        assert call('entry_update',fields='{"amount":"10"}',**a)['verified']
        assert 'error' in call('entry_delete',**turn('do not remove Music from subscriptions'))
        assert 'error' in call('entry_delete',**turn('delete Original from subscriptions'))
        assert call('entry_delete',**turn('remove Music from my subscriptions space'))['verified']
        assert tool.snapshot(state)[1]==original
        original['subscriptions']=[dict(data,name='Cedar Music'),dict(data,name='Music')]
        state.write_text(json.dumps(dict(revision='a'*32,value=original)))
        assert 'error' in call('entry_delete',**turn('remove Cedar Music from my subscriptions space'))
        assert 'error' in call('entry_update',fields='{"amount":"10"}',**turn('change Cedar Music in subscriptions to 10'))
        assert tool.snapshot(state)[1]==original
        tool.begin('777','1')
        a=turn('change Music in subscriptions to 10')
        assert call('entry_update',fields='{"amount":"10"}',**a)['verified']
        tool.delivered('777','1','2','Updated Music to 10')
        tool.remember('777','3','actually make that 12')
        request=tool.continuation('777','3','actually make that 12')
        assert request and 'USD 12' in tool.correct(w,'777','3',request)
        assert tool.snapshot(state)[1]['subscriptions'][0]['amount']=='9'
        assert 'couldn’t' in tool.correct(w,'777','3',request)
        assert tool.continuation('777','4','make it annual') is None
        assert tool.matches_notice('Music USD 9 monthly next renewal 2027-04-04',data)
        assert not tool.matches_notice('Music USD 8 monthly next renewal 2027-04-04',data)
        assert tool.matches_notice('Music is USD 9 monthly, renews on 4 April 2027. whats that over a year?',data)
        assert not tool.matches_notice('Music is USD 9 monthly or annual, renews on 4 April 2027',data)
        assert not tool.matches_notice('Music is USD 9 yearly, renews on 4 April 2027. whats that per month?',data)
        tool.remember('777','5','Audio Club is USD 9 monthly, renews on 4 April 2027. whats that over a year?')
        tool.begin('777','5')
        msg='add this to my subscriptions space'
        tool.remember('777','6',msg)
        tool.continuation('777','6',msg)
        row=tool.stated_plan('777','6')
        assert row==dict(data,name='Audio Club')
        assert 'Added' in tool.save_stated(w,'777','6',row)
        assert 'Already saved' in tool.save_stated(w,'777','6',row)
        publish('Packing')
        state.write_text(json.dumps(dict(revision='e'*32,value=dict(trip=dict(items=['Hat'])))))
        assert call('entry_add',fields='{"value":"Boots"}',**turn('add boots to packing'))['verified']
        assert tool.snapshot(state)[1]['trip']['items']==['Hat','Boots']
        publish('Vault')
        assert 'error' in call('entries')
print('Saved Space rows, scoped authority, stale reads and metadata preservation passed')
