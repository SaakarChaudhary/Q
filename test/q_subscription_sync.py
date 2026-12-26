"""Offline synthetic provider and owner fixtures. Run python3 -B test/q_subscription_sync.py."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hermes/plugins/jarvis-work"))
import subscription_sync as sync


def payment(month=1, year=2022, months=1, **fields):
    start = sync.date(year, month, 1)
    row = dict(merchant="Fixture", account="alias-1", currency="USD", amount="12.50",
               transaction_id="provider-" + str(start), status="paid", event_date=start.isoformat(),
               period_start=start.isoformat(), period_end=sync.shift(start, months).isoformat())
    row.update(fields)
    return row


def feed(*rows):
    return io.BytesIO(json.dumps(rows).encode())


def merge(*rows, value=None):
    return sync.reconcile(value, sync.read_feed(feed(*rows)))[0]


class Receipts(unittest.TestCase):
    def test_disabled_before_read_or_open(self):
        stream, store = Mock(), Mock()
        with self.assertRaises(ValueError):
            sync.sync(store, stream, apply=True)
        stream.read.assert_not_called()
        store.open.assert_not_called()

    def test_invalid_batch_never_opens(self):
        store = Mock()
        for fields in (dict(amount=1), dict(amount="0"), dict(currency="XYZ"), dict(currency="JPY"),
                       dict(period_end="2022-02-30"), dict(plan="annual"), dict(status="sent"),
                       dict(event_date="9999-12-31"), dict(account=""), dict(value={"subscriptions": []}),
                       dict(transaction_id=""), dict(merchant="bad\nname"), dict(plan=["monthly"])):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                sync.sync(store, feed(payment(), payment(**fields)), opt_in=True, apply=True)
        with self.assertRaises(ValueError):
            sync.read_feed(io.BytesIO(b'[{"status":"paid","status":"pending"}]'))
        store.open.assert_not_called()

    def test_preview_distinguishes_evidence_from_predictions(self):
        store = Mock()
        store.open.return_value = (None, None)
        preview = sync.sync(store, feed(payment(), payment(2), payment(3, status="pending")), opt_in=True)
        self.assertEqual(preview["statuses"], {"paid": 2, "pending": 1})
        self.assertEqual(preview["predictions"], [dict(cycle="monthly", renewal="2022-03-01",
                                                       evidence="history")])
        self.assertTrue(preview["changed"])
        store._save.assert_not_called()

    def test_history(self):
        first = merge(payment(), payment())
        self.assertEqual(first["subscriptions"], [])
        self.assertEqual(merge(payment(3), value=first)["subscriptions"], [])
        monthly = merge(payment(2), value=first)
        self.assertEqual(monthly["subscriptions"][0]["date"], "2022-03-01")
        self.assertEqual(monthly["subscriptions"][0]["cycle"], "monthly")
        self.assertNotIn("alias-1", json.dumps(monthly))
        self.assertNotIn("provider-", json.dumps(monthly))
        years = [payment(year=y, months=12) for y in range(2020, 2023)]
        self.assertFalse(merge(*years[:2])["subscriptions"])
        self.assertEqual(merge(*reversed(years))["subscriptions"][0]["cycle"], "annual")
        self.assertEqual(merge(dict(years[0], plan="annual"))["subscriptions"][0]["date"], "2021-01-01")

    def test_identity_and_conflicts(self):
        row = payment(plan="monthly")
        self.assertEqual(len(merge(row, dict(row, account="alias-2"), dict(row, currency="EUR"),
                                   dict(row, merchant="Other"))["subscriptions"]), 4)
        with self.assertRaises(ValueError):
            merge(row, dict(row, amount="77"))
        self.assertEqual(len(merge(payment(), payment(2, transaction_id=row["transaction_id"]))
                             ["subscriptions"]), 1)

    def test_lifecycle_and_manual_deletion(self):
        pending = merge(payment(status="pending"))
        self.assertFalse(pending["subscriptions"])
        paid = merge(payment(plan="monthly"), value=pending)
        for status in ("refunded", "cancelled"):
            event = payment(status=status)
            del event["amount"]
            ended = merge(event, value=paid)
            self.assertFalse(ended["subscriptions"])
            self.assertEqual(ended, merge(payment(plan="monthly"), value=ended))
        paid["subscriptions"].clear()
        self.assertFalse(merge(payment(2), value=paid)["subscriptions"])

    def test_conflicts_bounded_and_size_limit(self):
        store = Mock()
        store.open.return_value = (None, None)
        store._save.return_value = None
        with self.assertRaisesRegex(ValueError, "repeatedly"):
            sync.sync(store, feed(payment()), opt_in=True, apply=True)
        self.assertEqual(store.open.call_count, 3)
        with self.assertRaisesRegex(ValueError, "64 KiB"):
            merge(payment(), value=dict(subscriptions=[], note="x" * 65530))


# Exercise the actual Q Mini session, atomic storage and 409 paths on loopback.
SERVER = """
import {miniServer} from './hermes/q-mini/server.mjs';
import {generateKeyPairSync,sign} from 'node:crypto';
import {once} from 'node:events';
const dir=process.argv[1], {publicKey:key,privateKey}=generateKeyPairSync('ed25519');
const server=miniServer({bot:'123',owner:'456',key,appDir:dir,stateDir:dir+'/data'});
server.listen(0,'127.0.0.1');
await once(server,'listening');
const port=server.address().port;
const data=new URLSearchParams({auth_date:String(Math.floor(Date.now()/1000)),user:'{"id":456}'});
const msg='123:WebAppData\\n'+[...data].map(([k,v])=>k+'='+v).join('\\n');
data.set('signature',sign(null,Buffer.from(msg),privateKey).toString('base64url'));
const r=await fetch('http://127.0.0.1:'+port+'/q-app/session',{method:'POST',
 headers:{Origin:process.env.Q_PUBLIC_ORIGIN,'X-Q-Spaces':'1'},body:data});
console.log(JSON.stringify([port,(await r.json()).token]));
"""


class Storage(unittest.TestCase):
    def test_save_reopen_replay_and_editor_race(self):
        space_id = "a" * 32
        origin = "https://q.example.invalid"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / (space_id + ".json")
            path.write_text(json.dumps(dict(id=space_id, title="Subscriptions", expires=4102444800,
                                            html=(ROOT / "hermes/q-mini/subscriptions.html").read_text())))
            with subprocess.Popen(["node", "--input-type=module", "-e", SERVER, directory],
                                  cwd=ROOT, env={"PATH": os.environ["PATH"], "Q_PUBLIC_ORIGIN": origin},
                                  stdout=subprocess.PIPE, text=True) as proc:
                try:
                    port, token = json.loads(proc.stdout.readline())
                    store = sync.Space(space_id, origin, token, port)
                    row = payment(plan="monthly")
                    self.assertFalse(sync.sync(store, feed(row), opt_in=True)["saved"])
                    self.assertEqual(store.open(), (None, None))
                    saved = sync.sync(store, feed(row), opt_in=True, apply=True)
                    rev, state = store.open()
                    self.assertTrue(saved["saved"])
                    self.assertEqual(saved["revision"], rev)
                    self.assertEqual(state["subscriptions"][0]["date"], "2022-02-01")
                    replay = sync.sync(store, feed(row), opt_in=True, apply=True)
                    self.assertFalse(replay["saved"])
                    self.assertEqual(replay["revision"], rev)
                    write = store._save
                    manual = dict(name="Renamed", amount="19", currency="USD",
                                  cycle="annual", date="2023-02-10")

                    def race(revision, value):
                        if revision == rev:
                            write(rev, dict(state, subscriptions=[manual], note="keep"))
                        return write(revision, value)

                    with patch.object(store, "_save", side_effect=race):
                        result = sync.sync(store, feed(payment(2)), opt_in=True, apply=True)
                    self.assertEqual(result["conflicts"], 1)
                    self.assertEqual(result["manual"], 1)
                    current = store.open()[1]
                    self.assertEqual(current["subscriptions"], [manual])
                    self.assertEqual(current["note"], "keep")
                    self.assertEqual(len(next(iter(current[sync.LEDGER].values()))["events"]), 2)
                finally:
                    proc.terminate()


if __name__ == "__main__":
    unittest.main()
