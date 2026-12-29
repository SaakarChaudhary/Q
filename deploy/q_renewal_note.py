"""Authenticated local readback for the existing hourly owner inbox review."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def snapshot(home,space):
    if not re.fullmatch('[a-f0-9]{32}',space):raise ValueError('invalid Space')
    app=json.loads((home/'spaces'/(space+'.json')).read_bytes())
    if app.get('id')!=space or app.get('title')!='Subscriptions':raise ValueError('wrong Space')
    path=home/'space-state'/(space+'.json')
    if not path.is_file():return []
    value=json.loads(path.read_bytes())['value']
    events=value.get('renewalNoticesV1',{})
    now=datetime.now(timezone.utc).timestamp()
    verified=[]
    for row in value.get('subscriptions',[]):
        key=row.get('renewalSeries')
        if not key:continue
        digest=hashlib.sha256(json.dumps([row],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        event=events.get(key,{})
        if (event.get('projection')!=digest or event.get('at',0)<=now or
                not re.fullmatch(r'(?:iCloud\+ [1-9]\d{0,3} (?:GB|TB)|(?:Netflix|Spotify|Adobe|Canva|ChatGPT|Microsoft|Dropbox|Notion|Zoom)(?: [A-Za-z0-9+ -]{1,24})?)',str(row.get('name'))) or
                not re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,3})?',str(row.get('amount'))) or
                not re.fullmatch(r'[A-Z]{3}',str(row.get('currency'))) or
                row.get('cycle') not in ('monthly','annual') or
                not re.fullmatch(r'20\d\d-\d\d-\d\d',str(row.get('date')))):continue
        verified.append({k:row[k] for k in ('name','amount','currency','cycle','date')})
    return verified


if __name__=='__main__':
    home=Path.home()/'.hermes'/'profiles'/'q'
    os.environ['HERMES_HOME']=str(home)
    sys.path.insert(0,str(Path.home()/'.hermes/hermes-agent'))
    from cron import notepad
    if notepad._current_notepad_file().resolve()!=home/'cron/notepad.db':raise ValueError('Wrong notepad')
    status=dict(checked=datetime.now(timezone.utc).isoformat(),space='Subscriptions',
                upcoming_ist=snapshot(home,os.environ['Q_SUBSCRIPTION_SPACE']))
    notepad.set_note(os.environ['Q_RENEWAL_JOB'],'subscription_space_readback',json.dumps(status,ensure_ascii=False))
