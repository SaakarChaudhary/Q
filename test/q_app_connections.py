"""Exercise private Telegram enrollment without an external account."""
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch
from urllib.error import HTTPError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'hermes/plugins/jarvis-work'))
import app_connections as apps


class Session(apps.Router):
    def __init__(self):
        self.path="tool_router/session/test"
        self.enabled=["googlesuper"]
        self.links=0
        self.active=False
        self.conflict=True

    def request(self,path,method="GET",body=None):
        if method=="PATCH":
            if self.conflict:
                self.conflict=False
                self.enabled.append('github')
                raise HTTPError('',409,'Conflict',{},None)
            self.enabled=body["toolkits"]["enable"]
            return {}
        if path.endswith('/link'):
            self.links+=1
            return dict(redirect_url='https://connect.composio.dev/link/example',connected_account_id='selected')
        if '/toolkits?' in path:
            return dict(items=[dict(name='Linear',slug='linear',composio_managed_auth_schemes=['OAUTH2'],
                        connected_account=dict(id='selected',status='ACTIVE') if self.active else None)])
        return dict(config_version=1,config=dict(toolkits=dict(enabled=self.enabled)))


class Checks(unittest.IsolatedAsyncioTestCase):
    def test_repo_lookup(self):
        self.assertEqual(apps.command("ON Q repo whats the last update"), ("commit","Q"))
        self.assertEqual(apps.command("What's the latest commit on team/demo-kit repo?"), ("commit","team/demo-kit"))
        self.assertIsNone(apps.command("What's the latest update on my repo?"))
        self.assertIsNone(apps.command("On Q repo what's the last update and deploy it"))
        router = unittest.mock.Mock()
        router.path = "test"
        router.request.side_effect = [
            {"data":{"login":"owner"}},
            {"data":{"commits":[{"sha":"a"*40,"commit":{"message":"New release","committer":{"date":"2026-12-24T09:00:00Z"}}}]}}
        ]
        self.assertIn("owner/Q/commit/",apps.latest_commit(router,"Q"))
        self.assertEqual(router.request.call_args.args[2]["arguments"],dict(owner="owner",repo="Q",per_page=1))

    def test_commit_subject_boundaries(self):
        router=unittest.mock.Mock(path="test")
        for message in ("", "\nbody", "title\u2028body", "x"*199+"\r\nbody", "x"*201+"\nbody"*10000):
            commit=dict(message=message,committer={"date":"2026-12-24"})
            router.request.return_value={"data":{"commits":[dict(sha="a"*40,commit=commit)]}}
            expected=(message.splitlines() or ["Untitled commit"])[0][:200]
            self.assertEqual(apps.latest_commit(router,"owner/repo").split("\n")[1],expected)

    def test_natural_requests(self):
        for text, name in [
            ("Lets connect github", "github"),
            ("Let's link my Google Drive account", "Google Drive"),
            ("Hey Q, let’s  connect Slack!", "Slack"),
            ("Can we please connect GitHub to Q?", "GitHub"),
            ("I'd like to connect to Linear", "Linear"),
            ("connect me to Figma, please", "Figma"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(apps.command(text), ("connect", name))
        for text in ["Don't connect GitHub", "Let's connect GitHub and Slack",
                     "How do I connect GitHub?", "Set up a meeting for Friday"]:
            self.assertIsNone(apps.command(text))

    async def test_enroll(self):
        client=Session()
        event=Obj(source=Obj(chat_id="777"),message_id="517",text="Find my open Linear issues")
        bot=Obj(send_message=AsyncMock(return_value=Obj(message_id=12)))
        adapter=Obj(send=AsyncMock(),handle_message=AsyncMock(),_bot=bot)
        owner=lambda:"777"
        gate=asyncio.Event()
        async def wait(seconds):
            await gate.wait()
        with patch.object(apps,'Router',return_value=client),patch.object(apps,'directory',return_value={'linear':'linear'}),patch.object(apps,'DIRECTORY',Path(__file__)),patch.object(apps.time,'time',return_value=Path(__file__).stat().st_mtime),patch.object(apps.asyncio,'sleep',wait):
            intent=apps.command(event.text)
            self.assertEqual(intent,("read","linear"))
            self.assertIsNone(apps.command('find my linear issues and delete them'))
            self.assertIsNone(apps.command('show my WhatsApp messages'))
            self.assertIsNone(apps.command('add milk to my shopping list'))
            self.assertEqual(apps.command('connect Linear'),('connect','Linear'))
            self.assertIn('private',await apps.handle(intent,event,adapter,lambda:'888'))
            self.assertEqual(client.links,0)
            records=[]
            def record(*args,**kwargs):
                records.append(args)
            self.assertEqual(await apps.handle(intent,event,adapter,owner,record=record),'')
            self.assertEqual([r[3] for r in records],["requested"])
            self.assertEqual(client.enabled,['googlesuper','github','linear'])
            self.assertIn('waiting',await apps.handle(intent,event,adapter,owner))
            self.assertEqual(client.links,1)
            bot.send_message.assert_awaited_once()
            client.active=True
            gate.set()
            await apps.PENDING['linear']['task']
            adapter.handle_message.assert_awaited_once()
            self.assertEqual([r[3] for r in records],["requested","connected"])
            self.assertEqual(records[0][4],records[1][4])
            self.assertEqual(adapter.handle_message.await_args.args[0].text,event.text)
            self.assertIn('already connected',await apps.handle(('connect','linear'),event,adapter,owner))
            self.assertEqual(client.links,1)

    async def test_expiration(self):
        adapter=Obj(send=AsyncMock(),handle_message=AsyncMock())
        event=Obj(source=Obj(chat_id="777"),message_id="518")
        with patch.object(apps,'time',Obj(monotonic=unittest.mock.Mock(side_effect=[0,601]))):
            await apps.wait_for_link(Session(),'linear','Linear','selected',adapter,event,lambda:'777')
        adapter.handle_message.assert_not_awaited()
        self.assertIn("couldn't confirm",adapter.send.await_args.args[1])

if __name__=='__main__':
    unittest.main()
