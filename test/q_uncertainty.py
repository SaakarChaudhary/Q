"""Offline, synthetic Telegram turns in a disposable owner database."""
from pathlib import Path
from unittest.mock import patch
import tempfile
import time

from jarvis_work_audit import PLUGIN, load


def exercise(root):
    h=root/".hermes"
    (h/"profiles/q").mkdir(parents=True)
    (h/"profiles/q/config.yaml").touch()
    (h/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    w=load("uncertainty_work",PLUGIN/"work.py")
    q=w.conversation
    with w.db() as c:
        def turn(mid,body,reply=None,**kw):
            q.observe(c,"777",mid,reply,body,**kw)
            return q.snapshot(c,"777",mid,body).get("uncertainty",[])

        def labels(*args,**kw):
            return [item["wording"] for item in turn(*args,**kw)]

        assert labels(1,"Suppose I have a workshop meeting at noon")==["hypothetical"]
        q.link_output(c,"777",2,1)
        assert not turn(3,"Explain tidal forces")
        assert labels(4,"Plan my afternoon")==["hypothetical"]
        assert labels(5,"That was only hypothetical",2)==["retracted"]
        assert labels(6,"Can I fit in a walk?")==["retracted"]
        assert labels(7,"What about this?",2)==["retracted"]
        assert q.uncertainty(c,"777",4,"Plan my afternoon")[0]["wording"]=="hypothetical"
        assert not q.uncertainty(c,"888",7,"Plan my afternoon")
        assert not q.uncertainty(c,"777",7,"Plan my afternoon",999)
        print("PASS Scenario, retraction, old quote, chat isolation and as-of ordering")

        assert labels(10,"Five guests are confirmed")==["confirmed"]
        assert labels(11,"Another visitor might join")==["tentative","confirmed"]
        q.link_output(c,"777",12,11)
        assert not turn(13,"Describe a constellation")
        assert labels(14,"Back to dinner, change the menu")==["tentative","confirmed"]
        assert labels(15,"Is that confirmed?",12)==["tentative"]
        assert labels(16,"They are definitely coming",12)==["confirmed"]
        assert labels(17,"Split the bill per person")==["confirmed","confirmed"]
        assert labels(18,"They won't come",12)==["retracted"]
        assert labels(19,"How many guests?")==["retracted","confirmed"]
        assert all(item["turn"]!=20 for item in turn(20,"Maybe a private meeting",remember_words=False))
        assert all(item["turn"]!=21 for item in turn(21,"Maybe a private meeting",partial=True))
        assert not c.execute("SELECT 1 FROM conversation_words WHERE anchor IN (20,21) AND word LIKE 'cue:%'").fetchone()
        assert not c.execute("SELECT 1 FROM conversation_words WHERE word LIKE '%visitor%'").fetchone()
        print("PASS Confirmed baseline, tentative addition, menu change, confirmation, withdrawal and privacy")

        for mid in range(22,28):
            assert len(turn(mid,"Maybe another guest"))<=3
        with patch.object(q.time,"time",return_value=time.time()+7*3600):
            assert not q.uncertainty(c,"777",29,"How many guests?")
        for mid in range(30,63):
            q.observe(c,"777",mid,None,"New subject")
        assert not turn(63,"How many guests?")
        now=int(time.time())
        c.execute("""INSERT INTO work(id,origin,worker,source,title,goal,status,kind,chat,revision,changed,expires,due)
            VALUES ('expired','q','q','fixture','Expired pottery reminder','sample','waiting','reminder','777',1,?,?,?)""",
            (now-300,now-10,now-60))
        turn(64,"Any pottery reminder?")
        view=q.snapshot(c,"777",64,"Any pottery reminder?")
        assert not view["work"] and not view["focus"]
        print("PASS Bounded hints, expiry and stale scheduler exclusion")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as directory,patch.object(Path,"home",return_value=Path(directory)), \
            patch("socket.socket.connect",side_effect=AssertionError),patch("subprocess.Popen",side_effect=AssertionError):
        exercise(Path(directory))
