"""Owner-operated receipt importer for Q's Subscriptions Space.

Pipe a JSON array from an authorized provider adapter, never a model or email
body. Each item has merchant, account (opaque alias), currency, transaction_id,
period_start, period_end (exclusive), status and event_date (ISO calendar days).
Paid and pending items require a positive decimal string amount. Only paid items
may include plan ("monthly" or "annual") from explicit provider evidence.
A full refund references the original transaction and period. Cancellation is
effective on event_date. Forwarded copies must retain the provider identity.

Set Q_PUBLIC_ORIGIN and Q_SPACES_TOKEN (a current owner session). Run with
--space ID --opt-in for a preview, add --apply to commit. Use a dedicated,
owner-approved Subscriptions Space. The ledger is editable Space data for
display only, never proof of payment or authority for external actions.
"""
import argparse
import calendar
from collections import Counter
import hashlib
import http.client
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import date
from typing import Optional


CURRENCIES = set("INR USD EUR GBP AED AUD CAD JPY SGD CHF CNY HKD KRW KWD BRL NZD ZAR".split())
CYCLES = {"monthly": 1, "annual": 12}
LEDGER = "subscriptionReceiptsV1"
LIMIT = 64 * 1024


def require(ok, message="invalid receipt"):
    if not ok:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


def digest(parts):
    return hashlib.sha256(encode(parts)).hexdigest()[:32]


def day(value):
    require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}", value))
    return date.fromisoformat(value)


def shift(start, months):
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    return date(year, month + 1, min(start.day, calendar.monthrange(year, month + 1)[1]))


def amount_ok(value, currency):
    precision = {"JPY": 0, "KRW": 0, "KWD": 3}.get(currency, 2)
    return (isinstance(value, str) and re.fullmatch(r"[0-9]{1,12}(\.[0-9]+)?", value)
            and len(value.partition(".")[2]) <= precision and re.search("[1-9]", value))


@dataclass(frozen=True)
class Receipt:
    merchant: str
    account: str
    currency: str
    transaction_id: str
    period_start: str
    period_end: str
    status: str
    event_date: str
    amount: Optional[str] = None
    plan: Optional[str] = None

    def __post_init__(self):
        require(all(isinstance(v, str) for v in (self.merchant, self.account, self.currency,
                                                 self.transaction_id, self.status)))
        require(self.merchant.isprintable() and self.merchant.strip() == self.merchant
                and 0 < len(self.merchant.encode("utf-16-le")) <= 140)
        require(all(re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", v)
                    for v in (self.account, self.transaction_id)))
        require(self.currency in CURRENCIES)
        require(self.status in ("pending", "paid", "refunded", "cancelled"))
        start, end = day(self.period_start), day(self.period_end)
        require(start < end and day(self.event_date) <= date.today())
        if self.status in ("pending", "paid"):
            require(amount_ok(self.amount, self.currency))
        else:
            require(self.amount is None)
        if self.plan is not None:
            require(self.status == "paid" and isinstance(self.plan, str) and self.plan in CYCLES)
            require(shift(start, CYCLES[self.plan]) == end, "plan and period disagree")

    def entry(self):
        # Never put account aliases or provider transaction IDs into HTML state.
        series = digest([self.merchant.casefold(), self.account, self.currency])
        tx = digest([series, self.transaction_id, self.period_start, self.period_end])
        return series, Receipt(self.merchant, series, self.currency, tx, self.period_start,
                               self.period_end, self.status, self.event_date, self.amount, self.plan)


def read_feed(stream):
    raw = stream.read(1024 * 1024 + 1)
    require(len(raw) <= 1024 * 1024, "feed too large")
    rows = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(rows, list) and len(rows) <= 1000, "expected receipt array")
    result = []
    for index, row in enumerate(rows):
        try:
            require(isinstance(row, dict))
            result.append(Receipt(**row))
        except (TypeError, ValueError):
            raise ValueError(f"invalid receipt at index {index}") from None
    return result


def prediction(events):
    refunds = {e.transaction_id for e in events if e.status == "refunded"}
    paid = sorted((e for e in events if e.status == "paid" and e.transaction_id not in refunds),
                  key=lambda e: e.period_start)
    if not paid:
        return None
    last = paid[-1]
    if any(e.status == "cancelled" and e.event_date >= min(last.event_date, last.period_start)
           for e in events):
        return None
    if any(e.status == "refunded" and e.period_start >= last.period_start for e in events):
        return None
    # Competing invoices for the same period cannot establish one schedule.
    if len(paid) > 1 and paid[-2].period_end > last.period_start:
        return None
    cycle = last.plan
    if not cycle:
        for candidate, count in (("monthly", 2), ("annual", 3)):
            tail = paid[-count:]
            if (len(tail) == count and all(a.period_end == b.period_start for a, b in zip(tail, tail[1:]))
                    and all(shift(day(e.period_start), CYCLES[candidate]) == day(e.period_end)
                            for e in tail)):
                cycle = candidate
                break
    if cycle:
        return dict(name=last.merchant, currency=last.currency, amount=last.amount,
                    cycle=cycle, date=last.period_end, receiptSeries=last.account)


def reconcile(value, receipts):
    """Pure merge. Only replace a projection still identical to our last write."""
    if value is None:
        value = {}
    require(isinstance(value, dict) and (not value or "subscriptions" in value), "wrong Space schema")
    rows = value.get("subscriptions", [])
    ledger = value.get(LEDGER, {})
    require(isinstance(rows, list) and all(isinstance(r, dict) and isinstance(r.get("name"), str)
                                          for r in rows) and isinstance(ledger, dict), "invalid Space")
    rows, ledger = rows.copy(), ledger.copy()
    groups = {}
    for receipt in receipts:
        require(type(receipt) is Receipt)
        key, event = receipt.entry()
        groups.setdefault(key, []).append(event)
    counts = dict(added=0, duplicates=0, manual=0, projected=0, removed=0,
                  statuses=dict(Counter(r.status for r in receipts)), predictions=[])
    for key, incoming in groups.items():
        prior = ledger.get(key, {})
        require(isinstance(prior, dict) and isinstance(prior.get("events", []), list), "invalid ledger")
        events = {}
        for record in prior.get("events", []):
            event = Receipt(**record)
            require(event.account == key and event.currency == incoming[0].currency
                    and event.merchant.casefold() == incoming[0].merchant.casefold(), "invalid ledger")
            events[event.transaction_id, event.status] = event
        for event in incoming:
            identity = event.transaction_id, event.status
            if identity in events:
                require(events[identity] == event, "conflicting provider evidence")
                counts["duplicates"] += 1
            else:
                events[identity] = event
                counts["added"] += 1
        projected = prediction(list(events.values()))
        matches = [i for i, row in enumerate(rows) if row.get("receiptSeries") == key]
        previous = prior.get("projection")
        manual = prior.get("manual", False)
        if previous is not None or matches:
            manual = manual or len(matches) != 1 or digest(rows[matches[0]]) != previous
        elif projected:
            manual = manual or any(not row.get("receiptSeries") and
                                   row["name"].strip().casefold() == projected["name"].casefold()
                                   and row.get("currency") == projected["currency"] for row in rows)
        if manual:
            counts["manual"] += 1
        elif projected:
            counts["projected"] += 1
            counts["predictions"].append(dict(cycle=projected["cycle"], renewal=projected["date"],
                                              evidence="plan" if any(
                                                  e.status == "paid" and e.plan == projected["cycle"]
                                                  and e.period_end == projected["date"] for e in events.values()
                                              ) else "history"))
            if matches:
                rows[matches[0]] = projected
            else:
                rows.append(projected)
        elif matches:
            rows.pop(matches[0])
            counts["removed"] += 1
        ledger[key] = dict(events=[vars(e) for e in events.values()], manual=bool(manual),
                           projection=digest(projected) if projected and not manual else None)
    result = {**value, "subscriptions": rows, LEDGER: ledger} if groups else value
    require(len(encode(result)) <= LIMIT, "Space exceeds 64 KiB")
    return result, counts


class Space:
    """Use the single Q Mini writer. Never race its rename with a file write."""
    def __init__(self, space, origin, token, port=18786):
        require(re.fullmatch("[a-f0-9]{32}", space), "invalid Space ID")
        require(re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]+)?", origin), "set Q_PUBLIC_ORIGIN")
        require(re.fullmatch(r"[\w-]{43}", token, re.ASCII), "set Q_SPACES_TOKEN")
        self.space, self.port = space, port
        self.headers = {"Origin": origin, "X-Q-Spaces": "1", "Authorization": "Bearer " + token}

    def _post(self, action, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/q-app/" + action + "/" + self.space, body, self.headers)
            response = conn.getresponse()
            if action == "state" and response.status == 409:
                return None
            require(response.status == 200, f"Space returned HTTP {response.status}")
            return json.loads(response.read(4 * 1024 * 1024), object_pairs_hook=unique)
        finally:
            conn.close()

    def open(self):
        data = self._post("open", b"")
        require(data["id"] == self.space and data["title"].strip().casefold() == "subscriptions",
                "expected Subscriptions Space")
        return data["revision"], data["value"]

    def _save(self, revision, value):
        return self._post("state", encode(dict(revision=revision, value=value)))


def sync(space, stream, *, opt_in=False, apply=False):
    require(opt_in is True, "receipt import requires opt-in")
    receipts = read_feed(stream)
    for attempt in range(3):
        revision, value = space.open()
        merged, counts = reconcile(value, receipts)
        counts["changed"] = bool(receipts and merged != value)
        if not counts["changed"] or apply is not True:
            return dict(counts, saved=False, revision=revision, conflicts=attempt)
        saved = space._save(revision, merged)
        if saved is not None:
            return dict(counts, saved=True, revision=saved["revision"], conflicts=attempt)
    raise ValueError("Space changed repeatedly, retry with a fresh preview")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--space", required=True)
    parser.add_argument("--opt-in", action="store_true", required=True)
    parser.add_argument("--apply", action="store_true", help="save changes (default preview)")
    args = parser.parse_args()
    try:
        space = Space(args.space, os.getenv("Q_PUBLIC_ORIGIN", ""), os.getenv("Q_SPACES_TOKEN", ""))
        print(json.dumps(sync(space, sys.stdin.buffer, opt_in=args.opt_in, apply=args.apply)))
    except (ValueError, TypeError, KeyError, OSError, http.client.HTTPException, RecursionError) as exc:
        parser.error(str(exc) if type(exc) is ValueError else "invalid feed, session or Space response")


if __name__ == "__main__":
    main()
