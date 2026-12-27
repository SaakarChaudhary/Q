"""Synthetic owner turns and crash recovery. Never use a real profile."""
import json
import random
import re
import unittest
from unittest.mock import patch
from types import SimpleNamespace as Obj
import q_dispatch


class Intent(unittest.TestCase):
    event=q_dispatch.Gateway.event
    deliver=q_dispatch.Gateway.deliver
    def setUp(self):
        q_dispatch.Gateway.setUp(self)
        self.key=q_dispatch.Gateway.space_fixture(self,200)
        self.file=self.profile/'spaces'/(self.key+'.json')
        self.state=self.profile/'space-state'/self.file.name
        self.state.write_text('{"value":[42]}')
        self.s=self.work.component('spaces')
        self.item=dict(id=self.key,title='Example Space',version='v1')
        with self.work.db() as c:
            c.execute('CREATE TABLE space_launches(chat TEXT,mid TEXT,space TEXT,version TEXT)')
            c.execute('INSERT INTO space_launches VALUES(?,?,?,?)',('777','900',self.key,'v1'))

    def turn(self,mid,text,reply=None):
        return self.s.management(self.work,lambda:('q','777',str(mid)),text,reply)

    def tool(self,mid,**changes):
        args=dict(self.item,action='delete')
        args.update(changes)
        return json.loads(self.s.handle(self.work,lambda:('q','777',str(mid)),args))

    def library(self,rng):
        names=['Tide Tables','Café Atlas','Seed Bank','Chess 960','Kiln Log',
               'Run & Rest','夜空','Oasis','Oasis Pro',"Ada's Sketchbook"]
        rng.shuffle(names)
        apps=[]
        for i,name in enumerate(names):
            app=dict(id=f'{rng.getrandbits(128):032x}',title=name,version=f'v{i+2}')
            self.file.with_name(app['id']+'.json').write_text(json.dumps(dict(app,updated=i)))
            self.state.with_name(app['id']+'.json').write_text(json.dumps({'score':rng.randrange(500)}))
            apps.append(app)
        return apps

    def snapshot(self):
        return {p:p.read_bytes() for folder in (self.file.parent,self.state.parent)
                for p in folder.rglob('*.json')}

    def test_randomized_exact_moves(self):
        rng=random.Random(6051)
        apps=self.library(rng)
        before=self.snapshot()
        patterns=('delete {}','remove the {} Space','get rid of {}','trash my {}',
                  'move {} to Trash','delete the app called “{}”')
        cases=[(app,pattern) for app in apps for pattern in patterns]
        rng.shuffle(cases)
        for i,(app,pattern) in enumerate(cases):
            name=app['title']
            lead=rng.choice(('', 'Great, ', 'Hey Q, please ', 'Would you ', 'Thanks! Could you please '))
            text=lead+pattern.format(rng.choice((name,name.upper(),name.lower())))+rng.choice(('.', '!', ''))
            mid=1000+2*i
            with self.subTest(mid=mid,text=text):
                result=self.turn(mid,text)
                path=self.file.with_name(app['id']+'.json')
                expected=before.copy()
                expected[path.parent/'.trash'/path.name]=expected.pop(path)
                self.assertEqual(self.snapshot(),expected)
                self.assertIn(name,result)
                self.turn(mid+1,re.search(r'Undo [a-f0-9]+',result).group())
                self.turn(mid,text)
                self.assertEqual(self.snapshot(),before)

    def test_randomized_denials(self):
        rng=random.Random(6052)
        apps=self.library(rng)
        before=self.snapshot()
        patterns=("Don't delete {a}",'Please do not remove {a}','Never trash {a}',
                  'Delete {a}, actually no','He wrote “delete {a}”','Delete {a} and {b}',
                  'Remove the {a} record from {b} Space','Delete {a} from {b}',
                  'Delete it','Remove those','Delete all Spaces','Delete the Vault Space',
                  'Please summarize this:\nDelete {a}','Delete {a} if I say yes')
        for i in range(84):
            app,other=rng.sample(apps,2)
            text=patterns[i%len(patterns)].format(a=app['title'],b=other['title'])
            mid=2000+i
            with self.subTest(mid=mid,text=text):
                self.turn(mid,text,rng.choice((None,'99999')))
                for candidate in (app,other,self.item):
                    self.assertIn('error',self.tool(mid,**candidate))
                self.assertEqual(self.snapshot(),before)

    def test_randomized_uncertain_references(self):
        rng=random.Random(6053)
        apps=self.library(rng)
        before=self.snapshot()
        patterns=('Maybe remove {}?', 'Should we delete {}?', 'Trash {}?',
                  'Remove the Space you just built','Get rid of that game')
        for i in range(30):
            app,other=rng.sample(apps,2)
            mid=3000+4*i
            with self.work.db() as c:
                c.execute('INSERT INTO space_launches VALUES(?,?,?,?)',
                          ('777',str(mid),app['id'],app['version']))
            text=patterns[i%len(patterns)].format(app['title'])
            with self.subTest(mid=mid,text=text):
                prompt=self.turn(mid+1,text)
                self.assertIn(app['title'],prompt)
                code=re.search(r'Confirm ([a-f0-9]+)',prompt)[1]
                self.assertIn('error',self.tool(mid+1,**app))
                self.assertIn('error',self.tool(mid+1,**other))
                self.assertEqual(self.snapshot(),before)
                self.turn(mid+2,'Cancel '+code)
                self.turn(mid+3,'Confirm '+code)
                self.assertEqual(self.snapshot(),before)

    def test_conversation(self):
        for i,text in enumerate(('Great, delete the Example Space.', 'Get rid of Example Space.',
                                 "I don't need that game anymore, remove it.",
                                 'Can you remove the Space you just created?')):
            mid=100+i*2
            result=self.turn(mid,text,'900' if i>=2 else None)
            self.assertIn('Trash',result)
            self.assertFalse(self.file.exists())
            undo=re.search(r'Undo [a-f0-9]+',result).group()
            self.assertIn('restored',self.turn(mid+1,undo))
            self.turn(mid,text)
            self.assertTrue(self.file.exists())
            self.assertEqual(self.state.read_text(),'{"value":[42]}')

    def test_denied(self):
        for i,text in enumerate(("Don't delete Example Space", 'He said delete Example Space',
                                 'Delete the record in Example Space','Delete Example Space, actually no',
                                 'Delete Example Space and Vault','“Delete Example Space”')):
            self.turn(i+1,text,'900')
            self.assertIn('error',self.tool(i+1))
            self.assertTrue(self.file.exists())
        for i,raw in enumerate((Obj(forward_origin=True),Obj(quote=True),Obj(via_bot=True))):
            event=self.event(40+i,'Delete Example Space',raw_message=raw)
            self.plugin.incoming(event,self.gateway)
            self.assertIn('error',self.tool(40+i))
        event=self.event(50,'Delete Example Space')
        event.source.chat_type='group'
        self.plugin.incoming(event,self.gateway)
        self.assertTrue(self.file.exists())

    def test_choice(self):
        def ask(mid):
            result=self.turn(mid,'Maybe delete Example Space?')
            self.assertIn('Example Space',result)
            self.assertIn('Cancel',result)
            self.assertIn('error',self.tool(mid))
            return re.search(r'Confirm ([a-f0-9]+)',result)[1]
        code=ask(70)
        self.turn(71,'Cancel '+code)
        self.turn(72,'Confirm '+code)
        self.assertTrue(self.file.exists())
        code=ask(73)
        self.turn(74,'Confirm '+code)
        self.assertFalse(self.file.exists())
        self.turn(75,'restore Example Space')
        self.turn(76,'Confirm '+code)
        self.assertTrue(self.file.exists())
        code=ask(77)
        self.file.write_text(json.dumps(dict(json.loads(self.file.read_text()),version='v2')))
        self.turn(78,'Confirm '+code)
        self.turn(79,'delete it','900')
        self.assertTrue(self.file.exists())

    def test_gateway_title_and_record(self):
        app=dict(json.loads(self.file.read_text()),title='Orbit')
        self.file.write_text(json.dumps(app))
        def incoming(mid,text):
            return self.plugin.incoming(self.event(mid,text),self.gateway)
        incoming(201,'Delete the Orbit record from the Orbit Space')
        self.assertTrue(self.file.exists())
        prompt=incoming(202,'Maybe remove Orbit?')['text']
        code=re.search(r'Confirm ([a-f0-9]+)',prompt)[1]
        self.assertIn('Trash',incoming(203,'Confirm '+code)['text'])
        self.assertFalse(self.file.exists())
        self.assertIn('restored',incoming(204,'Bring back Orbit')['text'])
        self.assertIn('Trash',incoming(205,'Delete Orbit.')['text'])
        self.assertFalse(self.file.exists())

    def test_replay_after_missing_target_and_failed_move(self):
        saved=self.file.read_bytes()
        self.file.unlink()
        self.turn(82,'Delete Example Space')
        self.file.write_bytes(saved)
        self.turn(82,'Delete Example Space')
        self.assertTrue(self.file.exists())
        with patch.object(self.s.os,'rename',side_effect=OSError('disk')):
            with self.assertRaises(OSError):self.turn(83,'delete Example Space')
        self.s.recover(self.work)
        self.turn(83,'delete Example Space')
        self.assertIn('error',self.tool(83))
        self.assertTrue(self.file.exists())

    def test_state_integrity(self):
        rename=self.s.os.rename
        def changed(*args):
            rename(*args)
            self.state.write_text('{}')
        with patch.object(self.s.os,'rename',side_effect=changed):
            with self.assertRaisesRegex(ValueError,'saved data'):
                self.turn(84,'delete Example Space')
        self.s.recover(self.work)
        self.assertIn('error',self.tool(84))

    def test_implicit_launcher_and_expiry(self):
        prompt=self.turn(85,'Can you remove the Space you just created?')
        code=re.search(r'Confirm ([a-f0-9]+)',prompt)[1]
        with patch('time.time',return_value=self.s.time.time()+601):
            self.turn(86,'Confirm '+code)
        self.assertTrue(self.file.exists())
        self.turn(87,'delete Example Space','901')
        self.assertTrue(self.file.exists())

    def test_crash(self):
        rename=self.s.os.rename
        def crash(*args):
            rename(*args)
            raise RuntimeError('simulated loss')
        with patch.object(self.s.os,'rename',side_effect=crash):
            with self.assertRaises(RuntimeError):
                self.turn(80,'delete Example Space')
        self.work.close_db()
        self.s.recover(self.work)
        self.assertTrue(self.tool(80)['duplicate'])
        result=self.turn(80,'delete Example Space')
        self.turn(81,re.search(r'Undo [a-f0-9]+',result).group())
        self.turn(80,'delete Example Space')
        self.assertTrue(self.file.exists())
        self.assertEqual(self.state.read_text(),'{"value":[42]}')


if __name__=='__main__':
    unittest.main()
