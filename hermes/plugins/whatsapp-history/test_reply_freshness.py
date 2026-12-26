"""Replay a missed reply against an offline per-chat history."""
import io
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parent

class ReplyTests(unittest.TestCase):
    def test_group_speakers(self):
        with patch.object(sys,"stdin",io.StringIO()):
            clean=runpy.run_path(str(ROOT/"history_mcp.py"))["clean_row"]
        row=dict(chat_id="g@g.us",name="Studio",ts=50,from_me=0,is_group=1,
                 sender_id="participant-a",push_name="Riley",kind="text",text="My uncle is away",source="live")
        incoming=clean(row)
        self.assertEqual(incoming["speaker"]["role"],"participant")
        self.assertEqual(incoming["speaker"]["display_name"],"Riley")
        self.assertNotIn("participant-a",json.dumps(incoming))
        self.assertNotEqual(incoming["speaker"]["ref"],clean(dict(row,sender_id="b"))["speaker"]["ref"])
        self.assertEqual(clean(dict(row,from_me=1))["speaker"],{"role":"owner"})
        self.assertEqual(clean(dict(row,push_name=None,sender_id=None))["speaker"],{"role":"participant"})

    def test_old_reply_late_arrival_and_owner_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.sqlite3"
            with sqlite3.connect(path) as c:
                c.executescript("""
                    CREATE TABLE chats(chat_id TEXT, name TEXT);
                    CREATE TABLE messages(chat_id TEXT,message_id TEXT,ts INTEGER,from_me INTEGER,kind TEXT,text TEXT,source TEXT,received_at INTEGER);
                    CREATE VIRTUAL TABLE messages_fts USING fts5(chat_id UNINDEXED,message_id UNINDEXED,text);
                    CREATE TRIGGER idx AFTER INSERT ON messages BEGIN INSERT INTO messages_fts VALUES(new.chat_id,new.message_id,new.text); END;
                    INSERT INTO messages VALUES ('a','1',10,0,'text','account still processing','live',NULL),
                       ('a','2',55,1,'text','account activated?','live',55),
                       ('b','3',60,0,'text','account activated','live',60);
                """)
                with patch.dict(os.environ, WHATSAPP_HISTORY_DB=str(path)), patch.object(sys, "stdin", io.StringIO()):
                    call = runpy.run_path(str(ROOT / "history_mcp.py"))["call"]
                args = dict(chat_id="a", since=20, topic="bank account")
                old = call("whatsapp_check_reply", args)
                self.assertFalse(old["incoming_in_window"])
                self.assertEqual(old["topic_candidates"], [])
                self.assertEqual(old["sync_completeness"], "unknown")
                c.execute("INSERT INTO messages VALUES ('a','4',45,0,'text','account activated','backfill',75)")
                c.commit()
                fresh = call("whatsapp_check_reply", args)
                self.assertTrue(fresh["incoming_in_window"])
                self.assertEqual([r["text"] for r in fresh["topic_candidates"]], ["account activated"])
                self.assertEqual(fresh["recent_incoming"][0]["received_at"], 75)
                self.assertEqual(fresh["recent_incoming"][0]["timestamp"], 45)

if __name__ == "__main__":
    unittest.main()
