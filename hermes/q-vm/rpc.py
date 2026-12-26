"""Unprivileged host relay to the isolated guest serial port."""
import fcntl,json,socket,sys,uuid
with open('/tmp/rpc.lock','a') as lock:
    # A queued write must never start after the caller has given up.
    try:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps(dict(busy=True,dispatched=False)))
        sys.exit(0)
    req=json.load(sys.stdin)
    req['id']=uuid.uuid4().hex
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(42)
        conn.connect('/tmp/desk.sock')
        conn.sendall(json.dumps(req).encode()+b'\n')
        reader=conn.makefile('rb')
        for i in range(50):
            line=reader.readline(65536)
            if not line:break
            try:reply=json.loads(line)
            except ValueError:continue
            if isinstance(reply,dict) and reply.get('id')==req['id']:
                print(json.dumps(reply['result']))
                break
