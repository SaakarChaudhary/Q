from types import SimpleNamespace
import base64,json,re
from jarvis_work_audit import PLUGIN,load
m=load('desktop_fixture',PLUGIN/'desktop.py')
commands=[]
def vm(w,identity,a):
    commands.append(a)
    image=base64.b64encode(b'\x89PNG\r\n\x1a\n').decode()
    return json.dumps(dict(guest=dict(exit=0,output='a'*64+' '+str(len(image))+' '+image)))
w=SimpleNamespace(SECRET=re.compile('secret'),owner=lambda:'1',component=lambda n:SimpleNamespace(vm=vm))
who=lambda:('q','1','23')
def bad(args):
    assert 'error' in json.loads(m.handle(w,who,args))
bad(dict(action='type',text='secret'))
bad(dict(action='key',key='Return'))
bad(dict(action='click',x=-1,y=5))
assert not commands
view=m.handle(w,who,dict(action='look'))
assert view['_multimodal'] and len(commands)==1
token=m._last['1'][1]
assert m.handle(w,who,dict(action='click',x=40,y=80,frame=token))['_multimodal']
bad(dict(action='click',x=40,y=80,frame=token))
assert len(commands)==2
print('PASS desktop owner, frame expiry and input constraints')
