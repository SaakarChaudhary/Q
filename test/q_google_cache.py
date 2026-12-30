import json,os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"hermes/plugins/jarvis-work"))
import google_super as g
import connected
class CacheTest(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.env=self.root/'config'
        self.env.write_text('COMPOSIO_MCP_URL=https://example.invalid\nCOMPOSIO_API_KEY=local-test-only')
        self.calls=[]
        self.accounts=['a','b']
        self.expired=False
        self.fail=False
        for fix in [patch.dict(os.environ,Q_GOOGLE_ENV=str(self.env)),patch.object(g,'__file__',str(self.root/'jarvis-work/google_super.py')),patch.object(g,'read_url',self.rpc),patch.object(connected,'_google_class',return_value=g.GoogleSuper)]:
            fix.start()
            self.addCleanup(fix.stop)
    def rpc(self,url,headers,request,timeout):
        name=request['method']
        if name=='notifications/initialized':return {},''
        data={}
        if name=='tools/call':
            args=request['params']
            if args['name']=='COMPOSIO_SEARCH_TOOLS':
                name='search'
                data={'session':{'id':'s'+str(self.calls.count('search'))},'toolkit_connection_statuses':[{'toolkit':'googlesuper','accounts':[{'status':'ACTIVE','id':n} for n in self.accounts]}]}
            else:
                tool=args['arguments']['tools'][0]
                name=tool['tool_slug']
                if self.expired or self.fail:
                    self.calls.append(name)
                    self.expired=False
                    return {},json.dumps({'id':1,'result':{'isError':True}})
                body={'emailAddress':tool['account']+'@example.org'} if name.endswith('PROFILE') else {'items':[]}
                data={'results':[{'response':{'successful':True,'data':body}}]}
        self.calls.append(name)
        return {'Mcp-Session-Id':'fake'},json.dumps({'id':1,'result':{'structuredContent':{'data':data}}})
    def read(self):
        client,account=connected.mailbox('a@example.org')
        return client.run(account,'EVENTS_LIST')
    def test_repeat(self):
        self.read()
        self.calls.clear()
        self.read()
        self.assertEqual(self.calls,['GOOGLESUPER_EVENTS_LIST'])
        self.assertEqual(g.GoogleSuper()._cache.stat().st_mode&0o777,0o600)
        self.assertNotIn('local-test-only',g.GoogleSuper()._cache.read_text())
    def test_expiry(self):
        self.read()
        with patch.object(g.time,'time',return_value=time.time()+181):self.read()
        self.assertEqual(self.calls.count('search'),2)
    def test_refresh(self):
        self.read()
        self.expired=True
        self.read()
        self.assertEqual(self.calls.count('search'),2)
    def test_write(self):
        self.read()
        self.calls.clear()
        c,a=connected._write_mailbox('a@example.org')
        self.assertEqual(self.calls.count('search'),1)
        self.assertEqual(self.calls.count('GOOGLESUPER_GET_PROFILE'),2)
        self.fail=True
        with self.assertRaises(ValueError):c.run(a,'SEND_EMAIL')
        self.assertEqual(self.calls.count('GOOGLESUPER_SEND_EMAIL'),1)
    def test_new_account(self):
        self.read()
        self.accounts.append('c')
        self.assertEqual(connected.mailbox('c@example.org')[1],'c')
    def test_key_rotation(self):
        self.read()
        self.env.write_text('COMPOSIO_MCP_URL=https://example.invalid\nCOMPOSIO_API_KEY=changed')
        self.read()
        self.assertEqual(self.calls.count('search'),2)
unittest.main()
