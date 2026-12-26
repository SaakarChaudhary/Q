"""No dialling. Exercise the owner boundary and one-shot claim with a fake provider."""
import asyncio
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock,patch
from jarvis_work_audit import PLUGIN,load


async def check(root):
    with patch.object(Path,'home',return_value=root),patch('socket.socket.connect',side_effect=AssertionError):
        h=root/'.hermes'
        profile=h/'profiles/q'
        profile.mkdir(parents=True)
        (profile/'config.yaml').touch()
        (h/'.env').write_text('TELEGRAM_HOME_CHANNEL=777\n')
        shutil.copytree(PLUGIN,h/'jarvis-work')
        p=load('fixture',PLUGIN/'__init__.py')
        w=p.work
        provider=p.phone
        number='+919000000001'
        line='+912200000001'
        ident='00000000-0000-4000-8000-000000000001'
        route=dict(agent_id=ident,agent_version_id=ident,caller=line,provider_approved=True,
                   english_disclosure_verified=True,retry_disabled=True,max_seconds=120,paise_per_minute=400)
        cfg=dict(enabled=True,api_key='fixture',owner='777',daily_limit=1,routes={'test':route},
                 destinations={number:dict(purpose='test',authorized=True,valid_until=int(time.time())+600)})
        def configure():
            f=profile/'phone.json'
            f.write_text(json.dumps(cfg))
            f.chmod(0o600)
        def preview(anchor,**overrides):
            args={'action':'preview','number':number,'brief':'Ask about opening hours.'}
            args.update(overrides)
            return json.loads(provider.handle(w,lambda:('q','777',str(anchor)),args))['show_exactly']
        def ref(n):return re.search(r'/dial (\w+)',preview(n))[1]
        assert '/dial' not in preview(1)
        configure()
        assert '/dial' not in preview(1,number='+919000000002')
        assert '/dial' not in preview(1,brief='Ask for an OTP')
        cfg['test_completed']=True
        cfg['routes']['promotion']=route
        cfg['destinations'][number]['purpose']='promotion'
        configure()
        assert '/dial' not in preview(1)
        cfg['destinations'][number]['purpose']='test'
        configure()
        r=ref(1)
        assert r==ref(1) and '₹8.00' in preview(1)
        with patch.object(provider,'api',return_value={'execution_id':ident}) as api:
            def cmd(n,op,r):return provider.command(w,'777',str(n),op,r)
            assert 'Cancelled' in cmd(2,'cancelcall',r)
            assert 'cancelled' in cmd(3,'dial',r)
            r=ref(4)
            with patch('time.time',return_value=time.time()+301):
                assert 'expired' in cmd(5,'dial',r)
            r=ref(6)
            route['caller']='+912200000002'
            configure()
            assert 'changed' in cmd(7,'dial',r)
            r=ref(8)
            assert provider.command(w,'888','9','dial',r)=='Private chat only.'
            assert '/dial' not in preview(8,brief='Different brief')
            adapter=Obj(send=AsyncMock(return_value=Obj(success=True,message_id='15')),_set_reaction=AsyncMock())
            sent=adapter.send
            gateway=Obj(_delivery_adapter_for=lambda _:adapter,_is_user_authorized_for_source=lambda *a,**kw:True)
            src=Obj(platform=Obj(value='telegram'),chat_type='dm',chat_id='777',user_id='777',profile='q',is_bot=False)
            event=Obj(source=src,internal=False,message_id='10',text='/dial '+r,reply_to_message_id=None,
                      reply_to_text='',reply_to_is_own_message=False,raw_message=Obj(forward_origin=True))
            await p.dispatch_turn(event,gateway)
            api.assert_not_called()
            event.raw_message=None
            await p.dispatch_turn(event,gateway)
            api.assert_called_once()
            assert api.call_args.args[2]['recipient_phone_number']==number
            assert 'Submitted' in sent.await_args.args[1]
            assert 'No new attempt' in cmd(11,'dial',r)
            assert 'limit reached' in cmd(13,'dial',ref(12))
            api.assert_called_once()
            api.return_value=dict(status='call-disconnected',summary='Too early')
            assert 'Too early' not in cmd(14,'callstatus',r)
            api.return_value=dict(status='completed',summary='Open at noon')
            assert 'Open at noon' in cmd(15,'callstatus',r)
            cfg['daily_limit']=2
            configure()
            r=ref(16)
            api.side_effect=TimeoutError
            assert 'unconfirmed' in cmd(17,'dial',r)
            assert 'No new attempt' in cmd(18,'dial',r)
            assert api.call_count==4
        w.close_db()


with tempfile.TemporaryDirectory() as tmp:asyncio.run(check(Path(tmp)))
print('PASS phone preview, authorization, expiry, caller pinning, replay, cost limit and status')
