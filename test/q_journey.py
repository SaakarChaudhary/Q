"""Offline behavior cases. No service clients or credentials."""
from jarvis_work_audit import PLUGIN,load
import sqlite3
import time
from types import SimpleNamespace

j=load('journey',PLUGIN/'journey.py')
plus=load('plus_one',PLUGIN/'plus_one.py')
steps=load('next_step',PLUGIN/'next_step.py')
c=sqlite3.connect(':memory:')
c.row_factory=sqlite3.Row
j.schema(c)
now=int(time.time())
cases=[
 ('Track my flight','pickup'),('Check my train','connections'),('Plan our itinerary','delays'),
 ('Monitor my travel','confirmed delays'),('Compare fares to the coast','fees'),
 ('Review calendar availability','overlaps'),('Arrange a meeting','time zone'),
 ('Reschedule a booking','conflicts'),('Check time slots','overlaps'),('Reserve a table','proposed times'),
 ('Find suppliers','decision-makers'),('Shortlist vendors','uncertain roles'),
 ('Research prospects','public evidence'),('Investigate companies','decision-makers'),
 ('Compare laptops','source evidence'),('Find discounts','currency'),('Check prices','fees'),
 ('Track renewals','dates'),('Review subscriptions','receipt'),('Monitor application deadlines','deduplicated'),
 ('Thanks',''),('How are you?',''),('What is an itinerary?',''),('Sure',''),('Good night',''),
 ('Find suppliers, no follow ups',''),('Compare laptops, nothing else',''),("Review meetings, don't suggest anything",''),
 ('Check my flight without tracking',''),('Track prices, no suggestions','')]
changes=c.total_changes
for i,(prompt,expected) in enumerate(cases):
    hint=steps.suggest(prompt,['calendar'])
    if expected:assert expected in hint and hint.endswith('No external actions authorized.'),(prompt,hint)
    else:assert not hint and not steps.plan(prompt)['next_step'],(prompt,hint)
    if i>=25:assert plus.SKIP.search(prompt)
assert len(cases)==30 and c.total_changes==changes
plus.remember('owner',1,'Get the boarding passes for both passengers')
plus.remember('owner',2,'Check prices, nothing else')
assert plus.travel_question('owner',1) and not plus.travel_question('owner',2)
assert plus.scope('owner',2)[0] and not plus.scope('owner',1)[0]
shadow={'hidden':dict(response_type='screening',submission_ref='private',rank=1,interrupt=True),
        'silent':dict(response_type='receipt',submission_ref='private',interrupt=False),
        'later':dict(rank=4,at=now+30)}
for _ in range(2):j.rank(c,shadow,now,plus)
assert c.execute('SELECT count(*) FROM q_shadow').fetchone()[0]==1
for name in ('lookup','attachment','batch','space'):
    for _ in range(2):
        j.record(c,'private',name,1,name,'accepted','deliver','receipt','private',now)
        j.candidate(c,'private',name,1,name,'review','confirmed',now)
assert c.execute('SELECT count(distinct parent), count(*) FROM q_journey WHERE receipt IS NOT NULL').fetchone()[:]==(1,4)
assert 'private' not in str([tuple(x) for x in c.execute('SELECT * FROM q_journey')])
j.candidate(c,'private','late',1,'space','review','confirmed',now+j.WEEK)
assert c.execute('SELECT count(*) FROM q_shadow').fetchone()[0]==5
assert not j.report(c,now)['review_due'] and j.report(c,now+j.WEEK)['review_due']
assert not j.report(c,now+j.WEEK)['automatic_promotion']
print("PASS 30 advisory cases including 10 no-ops, concurrent scopes, opaque receipts and passive observation")
c.execute("INSERT INTO q_observation_pause VALUES('space')")
j.candidate(c,'private','paused',1,'space','review','confirmed',now)
assert j.report(c,now)['paused']==['space']
assert c.execute('SELECT count(*) FROM q_shadow').fetchone()[0]==5
