import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
STORE = ROOT / "history_store.mjs"
MCP = ROOT / "history_mcp.py"


class HistoryStoreTests(unittest.TestCase):
    def test_backfill_live_dedup_fts_and_mcp_read(self):
        with tempfile.TemporaryDirectory() as home:
            env = os.environ | {"HERMES_HOME": home}
            js = f'''import {{saveHistorySet,saveLiveBatch,historyStatus,searchMessages}} from {json.dumps(STORE.as_uri())};
const backfill={{key:{{remoteJid:"chat@s.whatsapp.net",id:"m1",fromMe:false}},messageTimestamp:1795130000,pushName:"Contact",message:{{conversation:"Project deadline moved to Friday"}}}};
const long={{low:1795130001,high:0,toNumber(){{return this.low}}}};
const live={{key:{{remoteJid:"chat@s.whatsapp.net",id:"m2",fromMe:true}},messageTimestamp:long,message:{{extendedTextMessage:{{text:"I will confirm the project date"}}}}}};
saveHistorySet({{messages:[backfill],chats:[{{id:"chat@s.whatsapp.net",name:"Contact"}}]}});
saveLiveBatch([backfill,live]);
console.log(JSON.stringify({{status:historyStatus(),search:searchMessages({{query:"deadline"}})}}));'''
            run = subprocess.run(["node", "--input-type=module", "-e", js], env=env, text=True, capture_output=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
            data = json.loads(run.stdout.strip().splitlines()[-1])
            self.assertEqual(data["status"]["messages"], 2)
            self.assertEqual(data["status"]["backfilled"], 1)
            self.assertEqual(data["search"][0]["message_id"], "m1")

            database = Path(home) / "whatsapp" / "history.sqlite3"
            with sqlite3.connect(database) as c:
                sent, arrived = c.execute("SELECT ts,received_at FROM messages WHERE message_id='m1'").fetchone()
                self.assertGreater(arrived, sent)
                c.execute("INSERT OR IGNORE INTO messages(chat_id,message_id,ts,received_at) VALUES(?,?,?,?)",
                          ("chat@s.whatsapp.net","m1",sent,arrived+60))
                self.assertEqual(c.execute("SELECT received_at FROM messages WHERE message_id='m1'").fetchone()[0], arrived)

            request = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"whatsapp_history_status","arguments":{}}}
            result = subprocess.run(["python3", str(MCP)], env=env, input=json.dumps(request)+"\n", text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            reply = json.loads(result.stdout.strip().splitlines()[-1])
            payload = json.loads(reply["result"]["content"][0]["text"])
            self.assertEqual(payload["messages"], 2)


if __name__ == "__main__":
    unittest.main()
