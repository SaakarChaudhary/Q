"""Mac companion for Connect Q. An authenticated tap may offer a local sign-in, never authorize it."""
import ipaddress
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parent


def destination(message,now):
    if not isinstance(message,dict) or set(message) not in ({'host','expires'},{'host','expires','path','mode'}):
        return
    host=message['host']
    if (type(message['expires'])!=int or not now<message['expires']<=now+3600
            or not isinstance(host,str) or len(host)>253 or not re.fullmatch(
                r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',host)):
        return
    if any(host==s or host.endswith('.'+s) for s in ('google.com','googleusercontent.com',
            'apple.com','live.com','microsoftonline.com','twitter.com','x.com','composio.dev',
            'composio.app','t.me','telegram.org','localhost','internal','local','onion','home.arpa')):
        return
    path=message.get('path','/')
    if (message.get('mode','login') not in ('login','form') or not isinstance(path,str)
            or not re.fullmatch(r'/[a-zA-Z0-9_./~-]{0,220}',path) or '//' in path
            or set(path.split('/')) & {'.','..'} or re.search(r'(?i)\b(delete|remove|logout|revoke|confirm|pay|token|reset|password|submit|unsubscribe|secret|checkout)\b',path)):
        return
    return host


def poll():
    config=json.loads((ROOT/'config.json').read_text())
    cmd=['/usr/bin/ssh','-T','-o','UseKeychain=yes','-o','BatchMode=yes','-o',
         'StrictHostKeyChecking=yes','-o','ConnectTimeout=8','-i',config['identity'],
         '--',config['server'],'cd ~/.hermes/jarvis-work && python3 -B handoff.py']
    result=subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,timeout=20,check=True)
    message=json.loads(result.stdout)
    if message is None:return
    host=destination(message,time.time())
    if not host:return
    addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not addresses or not all(ipaddress.ip_address(item[4][0]).is_global for item in addresses):return
    detail=('Open private form ' if message.get('mode')=='form' else 'Take over sign-in at ')+host+message.get('path','/')
    notice=('The draft stays on this Mac. Check the account and page before restoring.' if message.get('mode')=='form'
            else 'Use the website to sign in and confirm any passkey yourself. Connect Q will ask before sharing a session for this site.')
    prompt=('display dialog "'+detail+'. Only continue if you requested this site. '
            +notice+'" buttons {"Cancel","Open Connect Q"} default button "Cancel" '
            'cancel button "Cancel" with title "Connect Q" giving up after 120')
    answer=subprocess.run(['/usr/bin/osascript','-e',prompt],capture_output=True,text=True,timeout=130)
    if (answer.returncode or 'button returned:Open Connect Q' not in answer.stdout
            or not destination(message,time.time())):return
    # Only the validated origin, optional public path and mode reach the local helper. No page
    # content, remote command, query string, credentials or Telegram identity.
    launch(host,message['expires'],message)

def launch(host,expires,message=None):
    import os, tempfile
    with tempfile.NamedTemporaryFile(mode='w',dir=ROOT,delete=False) as f:
        json.dump(message or dict(host=host,expires=expires),f)
    os.replace(f.name,ROOT/'pending.json')
    subprocess.run(['/usr/bin/open','-a','Terminal',str(ROOT/'Connect Q.command')],check=True)


def connect():
    path=ROOT/'pending.json'
    data=json.loads(path.read_text())
    path.unlink()
    host=destination(data,time.time())
    if not host:raise SystemExit('Expired. Request sign-in again in Q.')
    import os
    url="https://"+host+data.get('path','/')
    if data.get('mode')=='form':
        os.execv('/opt/homebrew/bin/uv',['uv','run','--offline','--no-project','--with',
            'playwright==1.56.0','--with','cryptography==51.0.1','--python','3.12',
            str(ROOT/'private_window.py'),url])
    os.execv('/opt/homebrew/bin/uv',['uv','run','--offline','--no-project','--with',
             'playwright==1.56.0','--python','3.12',str(ROOT/'connect-q.py'),url])


if __name__=='__main__':
    if sys.argv[1:]==['connect']:connect()
    elif sys.argv[1:]==['poll']:poll()
    else:raise SystemExit('Choose poll or connect.')
