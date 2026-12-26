"""Read one explicitly trusted Gmail receipt format. No defaults or discovery of templates.

Create an operator-owned 0600 JSON file outside the checkout, for example
{
  "mailbox":"owner@example.invalid", "sender":"billing@vendor.invalid",
  "merchant":"Vendor", "account":"vendor-account-1", "status":"paid",
  "subject":"Your invoice",
  "body":"Customer A1\\nInvoice {transaction_id}\\nDate {event_date}\\nPeriod {period_start} to {period_end}\\nTotal {currency} {amount}\\nPlan {plan}"
}

Use only independently checked, provider-controlled formats and a unique account
alias. Pin the customer identifier as literal text when a mailbox has multiple
accounts. Match the entire plain text (LF separators, optional final newline).
Dates are YYYY-MM-DD, period end exclusive. Omit the plan line if absent.
For pending omit plan. For refunded/cancelled omit amount and plan and require
the original transaction and period. Never configure arbitrary user-written mail.

    set -o pipefail
    python3 deploy/q_receipt_feed.py --opt-in --account owner@example.invalid \\
      --template /private/vendor.json --days 30 | \\
      python3 hermes/plugins/jarvis-work/subscription_sync.py --space "$SPACE_ID" --opt-in

Uses existing Google Super configuration and the importer session environment.
Review preview before adding --apply to the importer. Narrow --days if over
25 candidates. Incomplete or unverifiable results abort the whole feed.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work"))
from google_super import GoogleSuper
from subscription_sync import Receipt, unique


ADDRESS = r"[a-z0-9][a-z0-9._+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)+"
DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
FIELDS = dict(transaction_id=r"[A-Za-z0-9_.:-]{1,128}", event_date=DATE,
              period_start=DATE, period_end=DATE, currency=r"[A-Z]{3}",
              amount=r"[0-9]{1,12}(?:\.[0-9]{1,3})?", plan=r"monthly|annual")


def check(condition):
    if not condition:
        raise ValueError("unverified input")


def load_template(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
              and not info.st_mode & 0o077 and info.st_nlink == 1)
        data = f.read(16385)
        check(len(data) <= 16384)
        return json.loads(data, object_pairs_hook=unique)


def compile_template(cfg, account):
    check(isinstance(cfg, dict) and set(cfg) == {
        "mailbox", "sender", "merchant", "account", "subject", "status", "body"})
    check(all(isinstance(v, str) and v for v in cfg.values()))
    check(account == cfg["mailbox"] and re.fullmatch(ADDRESS, account)
          and re.fullmatch(ADDRESS, cfg["sender"]) and cfg["sender"] != account)
    check(re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", cfg["account"]))
    check(cfg["merchant"].isprintable() and cfg["merchant"].strip() == cfg["merchant"]
          and len(cfg["merchant"].encode("utf-16-le")) <= 140)
    check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .,!#_()-]{0,149}", cfg["subject"]))
    check(cfg["status"] in ("paid", "pending", "refunded", "cancelled"))
    required = set(FIELDS) - {"plan", "amount"}
    if cfg["status"] in ("paid", "pending"):
        required.add("amount")
    body = cfg["body"].removesuffix("\n")
    check("\r" not in body and "}{" not in body)
    chunks = re.split(r"\{([a-z_]+)\}", body)
    names = chunks[1::2]
    if cfg["status"] == "paid" and "plan" in names:
        required.add("plan")
    check(set(names) == required and len(names) == len(required))
    # Only literal operator text and bounded, non-executable typed captures.
    pattern = re.escape(chunks[0])
    for name, literal in zip(names, chunks[2::2]):
        pattern += f"(?P<{name}>{FIELDS[name]})" + re.escape(literal)
    return re.compile(pattern)


def authenticate(headers, cfg):
    values = {}
    check(isinstance(headers, list) and len(headers) <= 250)
    for header in headers:
        name = header["name"].lower()
        check(re.fullmatch(r"[!-9;-~]+", name))
        check(not name.startswith(("resent-", "x-forwarded-")))
        if name in ("from", "to", "delivered-to", "subject", "authentication-results"):
            check(name not in values)
            value = re.sub(r"\r?\n[ \t]+", " ", header["value"])
            check(len(value) <= 4096 and "\n" not in value and "\r" not in value)
            values[name] = value.strip()
    check(len(values) == 5)
    for name, expected in (("from", cfg["sender"]), ("to", cfg["mailbox"])):
        check(re.fullmatch(r"(?:[^<>@,;:\r\n]+<" + re.escape(expected) + ">|"
                           + re.escape(expected) + ")", values[name].lower()))
    check(values["delivered-to"].lower() == cfg["mailbox"] and values["subject"] == cfg["subject"])
    # Only Gmail's unique Authentication-Results, never ARC, previews or body text.
    auth = values["authentication-results"].lower()
    check(auth.isascii() and len(auth) <= 4096)
    parts = [part.strip() for part in auth.split(";")]
    check(parts[0] == "mx.google.com")
    domain = cfg["sender"].split("@")[1]
    for method, fields in (("dkim", ("header.i", "header.d")), ("dmarc", ("header.from",))):
        results = [part for part in parts[1:] if part.startswith(method + "=")]
        check(len(results) == 1)
        result = re.sub(r"\([^()]*\)", " ", results[0])
        check("(" not in result and ")" not in result and result.split()[0] == method + "=pass")
        aligned = []
        for token in result.split()[1:]:
            key, _, value = token.partition("=")
            if key in fields:
                if key == "header.i":
                    check(value.count("@") == 1)
                    value = value.split("@")[1]
                aligned.append(value)
        check(aligned and all(item == domain for item in aligned))


def message_id(row):
    ident = row.get("messageId", row.get("id"))
    check(isinstance(ident, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", ident)
          and row.get("id", ident) == ident)
    return ident


def parse(data, ident, cfg, pattern):
    check(not any(data.get(k) for k in ("partial", "truncated", "nextPageToken", "next_page_token")))
    rows = data.get("messages", [data])
    check(isinstance(rows, list) and len(rows) == 1)
    row = rows[0]
    check(message_id(row) == ident and not row.get("truncated") and not row.get("partial"))
    labels = row["labelIds"]
    check(isinstance(labels, list) and not set(labels).intersection({"SPAM", "TRASH", "DRAFT", "SENT"}))
    payload = row["payload"]
    authenticate(payload["headers"], cfg)
    check(payload["mimeType"] == "text/plain" and not payload.get("filename")
          and not payload.get("parts") and not payload["body"].get("attachmentId"))
    encoded = payload["body"]["data"]
    check(isinstance(encoded, str) and len(encoded) <= 32768)
    raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
    check(payload["body"]["size"] == len(raw))
    match = pattern.fullmatch(raw.decode("utf8").replace("\r\n", "\n").removesuffix("\n"))
    check(match)
    receipt = Receipt(merchant=cfg["merchant"], account=cfg["account"],
                      status=cfg["status"], **match.groupdict())
    return {k: v for k, v in vars(receipt).items() if v is not None}


def collect(account, template, days=30, *, opt_in=False):
    check(opt_in is True and type(days) is int and 1 <= days <= 365)
    cfg = load_template(template)
    pattern = compile_template(cfg, account)
    mail = GoogleSuper(cache_profiles=True)
    acct = mail.select(account)
    query = (f'from:{cfg["sender"]} to:{account} subject:"{cfg["subject"]}" '
             f'newer_than:{days}d -in:sent -in:drafts -in:spam -in:trash')
    page = mail.run(acct, "FETCH_EMAILS", user_id="me", query=query, max_results=25,
                    include_payload=False, verbose=False)
    check(not any(page.get(k) for k in ("partial", "truncated", "nextPageToken", "next_page_token")))
    check(isinstance(page["messages"], list) and len(page["messages"]) <= 25)
    result = []
    for candidate in page["messages"]:
        ident = message_id(candidate)
        data = mail.run(acct, "FETCH_MESSAGE_BY_MESSAGE_ID", user_id="me", message_id=ident)
        receipt = parse(data, ident, cfg, pattern)
        if receipt not in result:
            result.append(receipt)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--opt-in", required=True, action="store_true")
    parser.add_argument("--account", required=True)
    parser.add_argument("--template", required=True)
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    try:
        rows = collect(args.account, args.template, args.days, opt_in=args.opt_in)
    except Exception:
        # Provider errors may include private message data or credentials.
        parser.error("receipt feed refused; check template, account, coverage and authenticated Gmail payload")
    print(json.dumps(rows))


if __name__ == "__main__":
    main()
