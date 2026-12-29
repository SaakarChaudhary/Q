"""Authenticated upcoming notices are independent of settled transactions."""
import base64
import copy
import unittest
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'deploy'))
import q_renewals as q

ADDRESS='owner@example.invalid'
SUBJECT='You will be charged for your iCloud+ plan in 2 days'
NOW=datetime(2030,12,28,tzinfo=timezone.utc)


def message():
    text=("Dear Customer,\r\nThis is a reminder that your 50\u00a0GB storage plan automatically renews "
          "monthly for ₹\u00a075 starting 2030-12-30 12:33:28 America/Los_Angeles until cancelled. "
          "The iCloud Team").encode()
    headers={'From':'Store <'+q.SENDER+'>','To':ADDRESS,'Delivered-To':ADDRESS,'Subject':SUBJECT,
      'Authentication-Results':'mx.google.com; dkim=pass header.i=@email.apple.com; dmarc=pass header.from=email.apple.com'}
    return dict(messageId='sample',messageTimestamp='2030-12-28T00:00:00Z',labelIds=['INBOX'],subject=SUBJECT,
       payload=dict(mimeType='multipart/alternative',headers=[dict(name=k,value=v) for k,v in headers.items()],
          parts=[dict(mimeType='text/plain',body=dict(size=len(text),data=base64.urlsafe_b64encode(text).decode()))]))


class Renewal(unittest.TestCase):
    def setUp(self):
        self.item=q.notice(message(),'sample',ADDRESS,NOW)
        self.state={'subscriptions':[{'name':'Existing'}],'other':123}

    def test_zone_and_identity(self):
        self.assertEqual(self.item['row'],dict(name='iCloud+ 50 GB',currency='INR',amount='75',date='2030-12-31',cycle='monthly'))
        self.assertNotIn(ADDRESS,str(self.item))
        self.assertIsNone(q.notice(message(),'sample',ADDRESS,datetime(2031,1,1,tzinfo=timezone.utc)))

    def test_trust(self):
        for mutate in (lambda x:x.update(labelIds=['SPAM']),lambda x:x.update(truncated=True),
              lambda x:x['payload']['headers'][0].update(value='Somebody <other@example.org>'),
              lambda x:x['payload']['headers'][-1].update(value='mx.google.com; dkim=fail; dmarc=pass'),
              lambda x:x['payload']['parts'].append(x['payload']['parts'][0]),
              lambda x:x['payload']['parts'][0]['body'].update(size=0)):
            x=message()
            mutate(x)
            with self.assertRaises(ValueError):q.notice(x,'sample',ADDRESS,NOW)
        with self.assertRaises(ValueError):q.notice(message(),'sample','other@example.invalid',NOW)

    def test_replay_update_manual(self):
        old=dict(self.item,issued=self.item['issued']-200,source='older')
        merged=q.merge(self.state,[old,self.item])
        self.assertEqual(merged,q.merge(merged,[self.item,old]))
        self.assertEqual(len(merged['subscriptions']),2)
        self.assertEqual(merged['other'],123)
        self.assertEqual(self.state['subscriptions'],merged['subscriptions'][:1])
        nextone=dict(self.item,source='later',issued=self.item['issued']+400,row=dict(self.item['row'],amount='99'))
        self.assertEqual(q.merge(merged,[nextone])['subscriptions'][1]['amount'],'99')
        for user in [dict(name='my storage'),None]:
            changed=copy.deepcopy(merged)
            changed['subscriptions'].pop()
            if user:changed['subscriptions'].append(user)
            self.assertEqual(q.merge(changed,[nextone]),changed)
        manual={'subscriptions':[dict(name='Apple iCloud+ storage')]}
        self.assertEqual(q.merge(manual,[self.item])['subscriptions'],manual['subscriptions'])

    def test_service_format(self):
        x=message()
        x['sender']='billing@spotify.com'
        x['subject']='Your subscription renewal reminder'
        for h in x['payload']['headers']:
            h['value']=h['value'].replace(SUBJECT,x['subject']).replace(q.SENDER,x['sender']).replace('email.apple.com','spotify.com')
        def parse(text):
            b=text.encode()
            x['payload']['parts'][0]['body']=dict(size=len(b),data=base64.urlsafe_b64encode(b).decode())
            return q.notice(x,'sample',ADDRESS,NOW)
        line='Your Spotify Premium monthly subscription will renew on January 4, 2031 for INR 149.'
        event=parse(line)
        self.assertEqual(event['row']['date'],'2031-01-04')
        self.assertEqual(event['row']['name'],'Spotify Premium')
        mixed=q.merge(self.state,[event,self.item])
        self.assertEqual(len(mixed['subscriptions']),3)
        self.assertEqual(mixed,q.merge(mixed,[event]))
        for invalid in (line+' Trial expired.',line+' '+line,line.replace('Spotify','Another'),
                       line.replace('monthly','weekly'),line.replace('INR','$')):
            with self.assertRaises(ValueError):parse(invalid)
        x['sender']='billing@spotify.com.example.org'
        with self.assertRaises(ValueError):parse(line)

    def test_page(self):
        client=Mock(accounts=['mine'])
        client.address.return_value=ADDRESS
        client.run.return_value=message()
        page={'messages':[dict(messageId='sample')],'nextPageToken':''}
        client.multi.return_value=dict(results=[dict(response=dict(successful=True,data=page))])
        self.assertEqual(q.collect(client,NOW,q.key('mine')),([self.item],0))
        page['nextPageToken']='more'
        with self.assertRaises(ValueError):q.collect(client,NOW,q.key('mine'))

if __name__=='__main__':unittest.main()
