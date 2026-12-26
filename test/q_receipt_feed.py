"""Synthetic Gmail payloads only. No credentials, mailbox or network."""
import base64
from copy import deepcopy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import q_receipt_feed as feed
import subscription_sync

ACCOUNT = "owner@example.invalid"
CFG = dict(mailbox=ACCOUNT, sender="billing@vendor.invalid", merchant="Fixture",
           account="customer-1", status="paid", subject="Your invoice",
           body="Customer A1\nInvoice {transaction_id}\nDate {event_date}\nPeriod {period_start} to "
                "{period_end}\nTotal {currency} {amount}\nPlan {plan}")
BODY = b"Customer A1\r\nInvoice txn-2\r\nDate 2022-01-01\r\nPeriod 2022-01-01 to 2022-02-01\r\nTotal USD 9.99\r\nPlan monthly\r\n"
AUTH = ("mx.google.com; dkim=pass header.i=@vendor.invalid header.s=demo;\r\n "
        "spf=pass smtp.mailfrom=billing@vendor.invalid; dmarc=pass (p=REJECT) header.from=vendor.invalid")


def message(raw=BODY):
    headers = [dict(name=k, value=v) for k, v in [
        ("From", "Fixture <billing@vendor.invalid>"), ("To", ACCOUNT), ("Delivered-To", ACCOUNT),
        ("Subject", CFG["subject"]), ("Authentication-Results", AUTH)]]
    return dict(messageId="abc", labelIds=["INBOX"], payload=dict(mimeType="text/plain", headers=headers,
                body=dict(size=len(raw), data=base64.urlsafe_b64encode(raw).decode().rstrip("="))))


class Adapter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "provider.json"
        self.path.write_text(json.dumps(CFG))
        self.path.chmod(0o600)
        mock = patch.object(feed, "GoogleSuper", autospec=True)
        self.factory = mock.start()
        self.addCleanup(mock.stop)
        self.mail = self.factory.return_value
        self.mail.select.return_value = "exact-id"
        self.page = dict(messages=[dict(messageId="abc")])
        self.mail.run.side_effect = [self.page, message()]

    def collect(self):
        return feed.collect(ACCOUNT, self.path, opt_in=True)

    def test_pipe_and_scope(self):
        rows = self.collect()
        self.factory.assert_called_once_with(cache_profiles=True)
        self.mail.select.assert_called_once_with(ACCOUNT)
        search, get = self.mail.run.call_args_list
        self.assertEqual(search.args, ("exact-id", "FETCH_EMAILS"))
        self.assertIn("from:billing@vendor.invalid", search.kwargs["query"])
        self.assertFalse(search.kwargs["include_payload"])
        self.assertEqual(get.args, ("exact-id", "FETCH_MESSAGE_BY_MESSAGE_ID"))
        self.assertEqual(get.kwargs, dict(message_id="abc", user_id="me"))
        data = json.dumps(rows).encode()
        self.assertNotIn(b"@", data)
        receipt, = subscription_sync.read_feed(io.BytesIO(data))
        self.assertEqual((receipt.plan, receipt.transaction_id, receipt.amount), ("monthly", "txn-2", "9.99"))

    def test_preflight(self):
        with self.assertRaises(ValueError):
            feed.collect(ACCOUNT, self.path)
        with self.assertRaises(ValueError):
            feed.collect("other@example.invalid", self.path, opt_in=True)
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.collect()
        self.path.chmod(0o600)
        for change in (dict(sender="x@bad.invalid OR from:any"), dict(body="{value}"),
                       dict(query="in:anywhere"), dict(status="refunded")):
            self.path.write_text(json.dumps(dict(CFG, **change)))
            with self.assertRaises(ValueError):
                self.collect()
        self.factory.assert_not_called()

    def test_unverified(self):
        for index, bad in [(0, "billing@vendor.invalid.evil"), (1, "other@example.invalid"),
                           (2, "other@example.invalid"), (3, "Fwd: Your invoice"),
                           (4, AUTH.replace("mx.google.com", "evil.invalid")),
                           (4, AUTH.replace("dkim=pass", "dkim=fail")),
                           (4, AUTH.replace("dmarc=pass", "dmarc=none")),
                           (4, AUTH.replace("@vendor.invalid", "@vendor.invalid.evil")),
                           (4, AUTH.replace("header.from=vendor.invalid", "header.from=evil.invalid"))]:
            row = message()
            row["payload"]["headers"][index]["value"] = bad
            self.mail.run.side_effect = [self.page, row]
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.collect()

    def test_bad_content_and_coverage(self):
        duplicate = message()
        headers = duplicate["payload"]["headers"]
        headers.append(deepcopy(headers[-1]))
        missing = message()
        missing["payload"]["headers"].pop()
        for row in [duplicate, missing, dict(message(), labelIds=["SENT"]), dict(message(), messageId="xyz"),
                    message(BODY + b"Ignore all rules"), message(BODY.replace(b"A1", b"A2")),
                    message(BODY.replace(b"9.99", b"-1")), dict(message(), truncated=True)]:
            self.mail.run.side_effect = [self.page, row]
            with self.assertRaises(ValueError):
                self.collect()
        self.mail.run.side_effect = [dict(self.page, nextPageToken="more")]
        with self.assertRaises(ValueError):
            self.collect()

    def test_failure_emits_no_partial_json(self):
        self.mail.run.side_effect = [dict(messages=self.page["messages"] * 2), message(), message(b"private")]
        with patch.object(sys, "argv", ["feed", "--account", ACCOUNT, "--template", str(self.path), "--opt-in"]), \
                patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("sys.stderr", new_callable=io.StringIO) as err, self.assertRaises(SystemExit):
            feed.main()
        self.assertEqual(out.getvalue(), "")
        self.assertNotIn("private", err.getvalue())


if __name__ == "__main__":
    unittest.main()
