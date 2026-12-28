"""Offline owner reads and reminder parsing against a disposable Q ledger."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import shutil

from jarvis_work_audit import PLUGIN, load

with TemporaryDirectory() as tmp, patch.object(Path,"home",return_value=Path(tmp)), \
        patch("socket.socket.connect",side_effect=AssertionError):
    home=Path(tmp)/".hermes"
    shutil.copytree(PLUGIN,home/"jarvis-work")
    (home/".env").write_text("TELEGRAM_HOME_CHANNEL=777\n")
    profile=home/"profiles/q"
    (profile/"cron").mkdir(parents=True)
    (profile/"config.yaml").touch()
    w=load("status_fixture",home/"jarvis-work/work.py")
    api=w.continuity
    received=datetime(2031,12,30,19,0,tzinfo=timezone.utc)
    now=int(received.timestamp())
    (profile/"cron/jobs.json").write_text(json.dumps(dict(jobs=[
        dict(name="Stretch",enabled=True,state="scheduled",deliver="telegram:777",
             next_run_at="2031-12-30T21:00:00Z",schedule=dict(kind="once"))])))
    with patch("time.time",return_value=now):
        for phrase in ("Whats tomorrows date?", "What’s tomorrow’s date", "What date is it tomorrow?",
                       "Q, what day will tomorrow be?", "what's the date for tomorrow"):
            assert "01 January 2032" in api.clock_reply(phrase),phrase
        assert "30 December 2031" in api.clock_reply("What day was yesterday?")
        assert "02 January 2032" in api.clock_reply("What day is the day after tomorrow?")
        for phrase in ("What time is it in Paris?", "What's tomorrow's date and schedule?"):
            assert not api.clock_reply(phrase)
        with w.db() as c:
            for title,status,chat,expires in [
                ("Orchid prices","waiting","777",None),("Stock check","running","777",None),
                ("Order review","blocked","777",None),("Foreign","waiting","888",None),
                ("Ended","waiting","777",now),("Retired","cancelled","777",None)]:
                c.execute("""INSERT INTO work(id,title,goal,source,origin,worker,kind,chat,status,cadence,changed,due,expires)
                          VALUES(?,?,?,?,'q','q','watch',?,?,60,?,?,?)""",
                          (title,title,title,title,chat,status,now,now+3600,expires))
        def ask(text):
            return api.work_reply(w,"777",text)
        for phrase in ("What are you tracking?", "What are you monitoring for me?", "What's still open?",
                       "Show my watches", "What are you tracking?"):
            reply=ask(phrase)
            assert all(x in reply for x in ("Orchid prices","1:30 AM IST","Stock check","Checking now",
                                            "Order review","Blocked")),reply
            assert not any(x in reply for x in ("Foreign","Ended","Retired"))
        named=ask("Is my Orchid watch still active?")
        assert "Orchid prices" in named and "Stock check" not in named
        assert ask("Are you still tracking Orchid?")==named
        assert ask("What’s the status of the Orchid watch?")==named
        assert not api.work_reply(w,"888","What are you tracking?")
        assert not ask("Show my watches and stop the first")
        assert api.reminder_spec(w,"also remind me in 50 mins",received,now+30)==(now+3000,"Reminder")
        for phrase in ("Also remind me in 50 mins to pack","Please remind me to pack in 50 minutes",
                       "Can you remind me after 50min to pack"):
            plan=api.reminder_spec(w,phrase,received,now+30)
            assert plan==(now+3000,"pack"),phrase
        for phrase in ("remind me in 0 mins","remind me in 35 days","remind me in 1 day to pack daily",
                       "remind me in 50 mins to pack and send a note"):
            assert not api.reminder_spec(w,phrase,received,now)
        assert api.save_reminders(w,"777","101",[plan])
        assert not api.save_reminders(w,"777","101",[plan])
        for phrase in ("Show my reminders","What reminders do I have?", "Any active reminders?"):
            reply=ask(phrase)
            assert all(x in reply for x in ("pack","1:20 AM IST","Stretch","2:30 AM IST")),reply
        assert "1:20 AM IST" in api.agenda_reply(w,"777","Show reminders for today")
    w.close_db()
    print("PASS Offline activity, named watches, local dates, quick reminders and list times")
