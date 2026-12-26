"""Synthetic Q conversations. Run python3 -B test/q_scenarios.py offline.

Each family gets a fresh home. A counted subtest is one scenario, regardless of
the number of turns, guard calls or ledger assertions needed to check it.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from itertools import count, product
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from threading import Barrier
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

from jarvis_work_audit import PLUGIN, load


OWNER = "777"
OTHER = "888"
NOW = 1800000000  # 13:30 IST
MULTI = "mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL"

PEOPLE = (
    ("Rin Vale", "Rin Dale", "Oslo", "Kyoto"),
    ("Tara Bell", "Silas Bell", "Lisbon", "Lima"),
    ("Mira Chen", "Mira Zhou", "Athens", "Dublin"),
    ("Oren Shah", "Ari Shah", "Pune", "Jaipur"),
    ("Noah Reed", "Noah Reid", "Suva", "Tokyo"),
    ("Iris Wu", "Nina Wu", "Tallinn", "Bern"),
)


def report(text):
    return dict(source="previous Telegram reply", text=text)


class Scenarios(unittest.TestCase):
    passed = 0

    @contextmanager
    def scenario(self, **description):
        with self.subTest(**description):
            yield
            type(self).passed += 1

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        home = root / ".hermes"
        self.profile = home / "profiles/q"
        (self.profile / "state").mkdir(parents=True)
        (self.profile / "config.yaml").touch()
        (home / ".env").write_text(f"TELEGRAM_HOME_CHANNEL={OWNER}\n")
        shutil.copytree(PLUGIN, home / "jarvis-work", ignore=shutil.ignore_patterns("__pycache__"))
        stack.enter_context(patch.object(Path, "home", return_value=root))
        stack.enter_context(patch.dict(os.environ, {
            "HOME": str(root), "HERMES_HOME": str(self.profile), "Q_GOOGLE_ENV": str(home / ".env")
        }, clear=True))
        stack.enter_context(patch("time.time", lambda: NOW))
        # Fail even if the runtime catches the transport error and falls back.
        for target in ("socket.socket.connect", "socket.socket.connect_ex", "socket.getaddrinfo",
                       "subprocess.Popen"):
            blocked = stack.enter_context(patch(target, side_effect=AssertionError(target)))
            stack.callback(blocked.assert_not_called)
        self.q = load("scenarios", home / "jarvis-work/__init__.py")
        self.q.wake_events = self.q.wake_work = lambda: None
        self.w = self.q.work
        self.r = self.q.memory
        self.r.warm_client = lambda w: None
        self.r.model_settings = lambda w: None
        stack.callback(self.w.close_db)
        with self.w.db():
            pass
        self.ids = count(10000)
        self.session = dict(HERMES_SESSION_PLATFORM="telegram", HERMES_SESSION_PROFILE="q",
                            HERMES_SESSION_CHAT_TYPE="dm", HERMES_SESSION_CHAT_ID=OWNER,
                            HERMES_SESSION_ACTOR_ID=OWNER, HERMES_SESSION_USER_ID=OWNER,
                            HERMES_SESSION_MESSAGE_ID="1")
        stack.enter_context(patch.dict(sys.modules, {
            "gateway.session_context": Obj(get_session_env=self.session.get),
            "hermes_constants": Obj(get_hermes_home=lambda: self.profile),
        }))
        self.gateway = Obj(_is_user_authorized_for_source=lambda *a, **kw: True)

    def event(self, text, reply=None, quote="", *, source=None, own=True, **extra):
        src = dict(platform=Obj(value="telegram"), profile="q", chat_type="dm",
                   chat_id=OWNER, user_id=OWNER, is_bot=False)
        src.update(source or {})
        mid = str(next(self.ids))
        self.session["HERMES_SESSION_MESSAGE_ID"] = mid
        return Obj(source=Obj(**src), internal=False, message_id=mid, text=text,
                   reply_to_message_id=str(reply) if reply else None, reply_to_text=quote,
                   reply_to_is_own_message=bool(reply and own), **extra)

    def view(self, event):
        with self.w.db(readonly=True) as c:
            return self.w.conversation.snapshot(c, OWNER, event.message_id, event.text)

    def context(self, event):
        self.session["HERMES_SESSION_MESSAGE_ID"] = event.message_id
        return self.q.before_turn(platform="telegram", user_message=event.text,
                                  session_id="fixture", turn_id=event.message_id)["context"]

    def task(self, key, title, receipt, *, status="waiting", chat=OWNER):
        with self.w.db() as c:
            c.execute("""INSERT INTO work(id,source,title,goal,chat,origin,worker,kind,status,changed,expires)
                         VALUES(?,?,?,?,?,'q','q','watch',?,?,?)""",
                      (key, key, title, title, chat, status, NOW, NOW + 86400))
            c.execute("""INSERT INTO deliveries(task,slot,channel,target,revision,body,status,receipt,updated)
                         VALUES(?,1,'telegram',?,1,?,'accepted',?,?)""",
                      (key, chat, title, str(receipt), NOW))

    def test_followups(self):
        subjects = [("ferry", "Harbor ferry", "waiting", "still open"),
                    ("studio", "Studio booking", "running", "working"),
                    ("orchard", "Orchard survey", "completed", "done")]
        for i, (key, title, status, _) in enumerate(subjects):
            self.task(key, title, 101 + i, status=status)
        self.task("foreign", "Foreign report", 101, chat=OTHER)
        edits = ("shorter", "the second one", "same again", "make it longer", "what about them?",
                 "more formal", "continue", "yes", "no", "what about that?", "the first one",
                 "less formal", "explain this", "do it", "go ahead", "the other one")
        for i, (key, title, _, wording) in enumerate(subjects):
            for path, text in product(("native", "output", "late"), edits):
                with self.scenario(subject=key, path=path, followup=text):
                    lead = self.event("Any update?", 101 + i)
                    decision = self.q.incoming(lead, self.gateway)
                    self.assertIn(title, decision["text"])
                    self.assertIn(wording, decision["text"])
                    receipt = str(next(self.ids))
                    if path == "output":
                        with self.w.db() as c:
                            self.w.conversation.link_output(c, OWNER, receipt, lead.message_id)
                    if path == "late":
                        # An older lookup completes after a new question, before its follow-up.
                        newer = self.event("Status?", 101 + (i + 1) % len(subjects))
                        self.q.incoming(newer, self.gateway)
                        with self.w.db() as c:
                            self.w.conversation.pointer(c, OWNER, lead.message_id, key)
                        expected = subjects[(i + 1) % len(subjects)][0]
                        target = newer.reply_to_message_id
                    else:
                        expected = key
                        target = receipt if path == "output" else lead.reply_to_message_id
                    follow = self.event(text)
                    self.q.incoming(follow, self.gateway)
                    view = self.view(follow)
                    self.assertEqual((view["focus"], view["reply"]), (expected, target))
                    self.assertEqual([r["task"] for r in view["work"]], [expected])
                    self.assertEqual(self.view(lead)["focus"], key)

    def test_quoted_context(self):
        index = {"777:80": dict(t="The gallery opens at dusk."),
                 "777:81": dict(t="The bakery closes at noon."),
                 "888:80": dict(t="Foreign copy"), "888:82": dict(t="Private memo")}
        (self.profile / "state/rich_sent_index.json").write_text(json.dumps(index))
        for text, mode in product(("make that shorter", "expand the first part", "what about it?",
                                   "what was the opening time?", "rewrite this", "explain that"),
                                  ("older", "newer", "partial", "missing", "foreign")):
            with self.scenario(prompt=text, mode=mode):
                reply = {"newer": 81, "missing": 83, "foreign": 82}.get(mode, 80)
                e = self.event(text, reply, raw_message=Obj(quote=mode == "partial"))
                self.q.incoming(e, self.gateway)
                context = self.context(e)
                recall = self.q.recall("q", OWNER, e.message_id, {})
                wanted = {"older": "The gallery opens at dusk.", "newer": "The bakery closes at noon."}
                self.assertEqual(recall.get("reference_only"), wanted.get(mode))
                for entry in index.values():
                    self.assertEqual(entry["t"] in context, entry["t"] == wanted.get(mode))
                self.assertEqual(self.view(e)["work"], [])

    def test_quoted_facts(self):
        # Index lookups include a more recent unrelated answer and a colliding chat ID.
        examples = [
            ("Juniper needs confirmation by 14 May.", "What was the deadline again?", "14 May"),
            ("Orchid is due June 3.", "When was this due?", "3 June"),
            ("Cedar expires 2nd April 2028.", "What was the deadline?", "2 April 2028"),
            ("Atlas replies are due March 19, 2027.", "When was the due date?", "19 March 2027"),
            ("Larch needs feedback before 29 February 2028.", "When was it due?", "29 February 2028"),
            ("Indigo deadline was 1 Oct.", "What was that deadline?", "1 October"),
            ("The hall had 18 seats.", "How many seats were there?", "18 seats"),
            ("There were 1,200 tickets.", "How many tickets was that?", "1,200 tickets"),
            ("They had 44 desks.", "How many desks did they have?", "44 desks"),
            ("The venue had 6 rooms.", "How many rooms did it have?", "6 rooms"),
            ("We counted 23 lanterns.", "How many lanterns were there again?", "23 lanterns"),
            ("Lagoon stocked 250 copies.", "How many copies was that again?", "250 copies"),
        ]
        index = self.profile / "state/rich_sent_index.json"
        for body, ask, fact in examples:
            unsafe = (" Actually, it changed.", " Reply to approve or cancel.", " Your OTP is 123456.",
                      " The payment is due.", " This was cancelled.")
            rows = {"777:40": dict(t=body, ts=NOW - 3600), "888:41": dict(t=body, ts=NOW),
                    "777:42": dict(t="Maple had 32 seats. Maple is due 7 July.", ts=NOW),
                    "777:90000": dict(t=body, ts=NOW)}
            rows.update({f"777:{50+i}": dict(t=body + tail, ts=NOW) for i, tail in enumerate(unsafe)})
            index.write_text(json.dumps(rows))
            trials = [
                ("exact", {}), ("no owner flag", dict(own=False)),
                ("altered", dict(quote=body + " Extra.")), ("other owner", dict(reply=41)),
                ("future", dict(reply=90000)), ("missing", dict(reply=43)),
                ("selection", dict(raw_message=Obj(quote="excerpt"))),
                ("forward", dict(raw_message=Obj(forward_origin=True))),
                ("photo", dict(media_urls=["image"])), ("edit", dict(edit_revision=1)),
                ("action", dict(text=ask + " Please email them.")),
                ("different subject", dict(text="What was Maple's deadline?")),
            ]
            trials.extend((tail, dict(reply=50+i, quote=body + tail)) for i, tail in enumerate(unsafe))
            for label, changes in trials:
                with self.scenario(question=ask, variant=label):
                    event = self.event(**(dict(text=ask, reply=40, quote=body) | changes))
                    result = self.q.incoming(event, self.gateway)
                    if label in ("exact", "no owner flag"):
                        self.assertEqual(result["_quick"], "status")
                        self.assertIn(fact, result["text"])
                        self.assertNotIn("Maple", result["text"])
                    else:
                        self.assertIsNone(result)

    def test_deadline_evidence(self):
        for name, date, equivalent, different in [
            ("Aster", "1 January", "Jan 1", "2 January"),
            ("Winter", "29 February 2028", "February 29, 2028", "29 February 2032"),
            ("Quartz", "15 March", "15th Mar", "15 April"),
            ("Finch", "30 April", "April 30", "30 May"),
            ("Cobalt", "6 May 2027", "May 6, 2027", "6 May 2028"),
            ("Zephyr", "21 June", "21st Jun", "22 June"),
            ("Harbor", "31 July", "July 31", "13 July"),
            ("Alder", "2 August", "2nd Aug", "12 August"),
            ("Flint", "3 September", "3rd Sep", "3 December"),
            ("Linden", "14 October", "Oct 14", "4 October"),
            ("Falcon", "9 November", "09 Nov", "9 January"),
            ("Lagoon", "31 December 2027", "December 31, 2027", "1 January 2028"),
        ]:
            ask = f"What was the deadline for {name}?"
            good = report(f"{name} needs feedback by {date}.")
            echo = dict(source="past chat", text=f"User: When? / Q: {name} is due {equivalent}.")
            clash = report(f"{name} is due {different}.")
            for label, records, valid in [
                ("echo", [good, echo], True), ("reversed", [echo, good], True),
                ("neighbor", [report(f"Other due {different}."), good], True),
                ("conflict", [good, clash], False), ("older conflict", [clash, good], False),
                ("other clause", [report(f"{name} replied. Maple is due {date}.")], False),
                ("only owner asked", [dict(source="past chat", text=f"User: Is {name} due {date}?")], False),
                ("work", [dict(good, source="work")], False),
                ("conditional", [report(f"{name} is due {date} if accepted.")], False),
                ("with time", [report(f"{name} is due {date} at 4 pm.")], False),
                ("invalid day", [report(f"{name} is due 31 February.")], False),
            ]:
                with self.scenario(subject=name, evidence=label):
                    result = self.r.answer(self.w, ask, records)
                    if valid:
                        self.assertEqual(result, f"The deadline was {date}.")
                    else:
                        self.assertIsNone(result)

    def test_quantities(self):
        for subject, amount, unit in [
            ("Redwood", "6+", "years"), ("Aster", "43", "tickets"), ("Beacon", "12", "chairs"),
            ("Luna", "5.5", "hours"), ("Cedar", "125", "copies"), ("Spruce", "4", "desks"),
            ("Indigo", "67", "boxes"), ("Finch", "19", "slots"), ("Quartz", "320", "badges"),
            ("Lagoon", "70", "seats"),
        ]:
            ask = f"How many {unit} did {subject} need?"
            value = f"{amount} {unit}"
            direct = report(f"{subject} needed {value}.")
            paired = dict(source="past chat",
                          text=f"User: How many {unit} did {subject} want again? / Q: They needed {value}.")
            other = report(f"Maple needed 83 {unit}.")
            for variant, items, valid in [
                ("explicit", [other, direct], True), ("paired", [paired, other], True),
                ("pronoun", [report(f"{subject} opened a booth. They needed {value}.")], True),
                ("conflict", [direct, report(f"{subject} needed 83 {unit}.")], False),
                ("neighbor", [report(f"{subject} rented a booth. Maple needed {value}.")], False),
                ("relative", [report(f"{subject} spoke to Maple, who needed {value}.")], False),
                ("contrast", [report(f"{subject} replied while Maple needed {value}.")], False),
                ("two names", [dict(paired, text=paired["text"].replace(subject, subject + " and Maple"))], False),
                ("retracted", [dict(paired, text=paired["text"] + " That was outdated.")], False),
                ("different unit", [report(f"{subject} needed {amount} tables.")], False),
                ("unanswered", [dict(source="past chat", text=f"User: Did {subject} need {value}?")], False),
                ("tool snippet", [dict(direct, source="previous lookup")], False),
            ]:
                with self.scenario(question=ask, variant=variant):
                    self.assertEqual(self.r.answer(self.w, ask, items), f"It was {value}." if valid else None)

    def test_identity_evidence(self):
        # Same surname or first name, distinct people. A candidate answer must be
        # grounded in the answer portion of a single record for the requested person.
        for person, neighbor, city, other in PEOPLE:
            ask = f"Where was {person} born?"
            paired = dict(source="past chat", text=f"User: {ask} / Q: Born in {city} in 1984.")
            near = report(f"{neighbor} was born in {other} in 1985.")
            for variant, question, reply, records, valid in [
                ("exact", ask, city, [near, paired], True),
                ("pronoun", "Where was she born?", city, [paired, near], True),
                ("year", f"When was {person} born?", "1984", [paired, near], True),
                ("name collision", ask, other, [paired, near], False),
                ("wrong year", f"When was {person} born?", "1985", [near, paired], False),
                ("pronoun collision", "Where was he born?", other, [paired, near], False),
                ("mixed", ask, city + " in 1985", [paired, near], False),
                ("guess in question", ask, city, [dict(paired, text=f"User: {ask} {city}? / Q: Unknown.")], False),
                ("uncertain", ask, city, [report(f"{person} was born in {city}, unconfirmed.")], False),
            ]:
                with self.scenario(person=person, variant=variant):
                    self.assertEqual(self.r.supported_answer(question, reply + ".", records), valid)

    def test_private_admission(self):
        self.task("atlas", "Atlas report", 101)
        prompts = [("Any update?", 101), ("What time is it?", None), ("Thanks!", None),
                   ("Connect Linear", None), ("Remind me in an hour to pack", None),
                   ("What was the deadline?", 102), ("Send it", 103)]
        for text, reply in prompts:
            for source in (dict(user_id=OTHER), dict(chat_id=OTHER), dict(chat_type="group"),
                           dict(profile="tony"), dict(platform=Obj(value="whatsapp")),
                           dict(platform=Obj(value="sendblue"))):
                with self.scenario(prompt=text, source=source):
                    e = self.event(text, reply, source=source)
                    decision = self.q.incoming(e, self.gateway)
                    self.assertEqual(decision["action"], "skip")
                    self.assertFalse(set(decision) & {"_quick", "text", "intent"})
            for changes in (dict(source=dict(is_bot=True)), dict(source=dict(delivered_via_upstream_relay=True)),
                            dict(allow_gateway_control=False), dict(edit_revision=1),
                            dict(raw_message=Obj(forward_date=NOW)), dict(raw_message=Obj(via_bot=True)),
                            dict(raw_message=Obj(forward_origin="elsewhere")), dict(internal=True),
                            dict(authorized=False)):
                with self.scenario(prompt=text, changes=changes):
                    e = self.event(text, reply)
                    authorized = changes.get("authorized", True)
                    if "source" in changes:
                        vars(e.source).update(changes["source"])
                    else:
                        vars(e).update(changes)
                    gateway = Obj(_is_user_authorized_for_source=lambda *a, **kw: authorized)
                    self.assertIsNone(self.q.incoming(e, gateway))
                    self.assertFalse(hasattr(e, "_q_parts") or hasattr(e, "_q_recall"))
        with self.w.db(readonly=True) as c:
            for table in ("conversation_turns", "anchors", "approvals", "app_activity"):
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)
            self.assertEqual(c.execute("SELECT count(*) FROM work").fetchone()[0], 1)

    def test_session_identity(self):
        # Tool arguments cannot override the platform's actor and destination.
        self.task("studio", "Studio floor plan", 101)
        self.task("other", "Unrelated blueprint", 101, chat=OTHER)
        lookup = dict(action="get", id="studio", chat=OWNER, user_id=OWNER, profile="q")
        stop = dict(lookup, action="stop", revision=1)
        self.assertEqual(json.loads(self.q.handle(lookup))["title"], "Studio floor plan")
        for field, value in [
            ("HERMES_SESSION_CHAT_ID", OTHER), ("HERMES_SESSION_USER_ID", OTHER),
            ("HERMES_SESSION_ACTOR_ID", OTHER), ("HERMES_SESSION_PROFILE", "tony"),
            ("HERMES_SESSION_PLATFORM", "whatsapp"), ("HERMES_SESSION_CHAT_TYPE", "group"),
            ("HERMES_SESSION_MESSAGE_ID", ""), ("HERMES_CRON_SESSION", "1"),
        ]:
            for args in (lookup, stop):
                with self.scenario(field=field, action=args["action"]), patch.dict(self.session, {field: value}):
                    with self.assertRaises(ValueError):
                        self.q.identity()
                    self.assertEqual(set(json.loads(self.q.handle(args))), {"error"})
        for args in (lookup, stop):
            with self.scenario(foreign_task=args["action"]):
                result = self.q.handle(dict(args, id="other", chat=OTHER))
                self.assertEqual(set(json.loads(result)), {"error"})
                self.assertNotIn("blueprint", result)
        with self.w.db(readonly=True) as c:
            rows = c.execute("SELECT id,revision,status FROM work ORDER BY id")
            self.assertEqual(list(map(tuple, rows)), [("other", 1, "waiting"), ("studio", 1, "waiting")])

    def test_account_routing(self):
        # An authorized app continuation can race a second one on another account.
        # Return to the first turn after both have been admitted.
        apps = {
            "jira": ("issues", "JIRA_SEARCH_ISSUES"),
            "linear": ("issues", "LINEAR_LIST_LINEAR_ISSUES"),
            "slack": ("channels", "SLACK_LIST_CONVERSATIONS"),
            "github": ("repos", "GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER"),
            "stripe": ("invoices", "STRIPE_LIST_INVOICES"),
            "hubspot": ("deals", "HUBSPOT_LIST_DEALS"),
            "dropbox": ("files", "DROPBOX_LIST_FILES_IN_FOLDER"),
            "asana": ("projects", "ASANA_GET_MULTIPLE_PROJECTS"),
            "gitlab": ("projects", "GITLAB_LIST_USER_PROJECTS"),
            "outlook": ("messages", "OUTLOOK_LIST_MESSAGES"),
            "notion": ("pages", "NOTION_SEARCH_NOTION_PAGE"),
            "figma": ("projects", "FIGMA_GET_PROJECTS_IN_A_TEAM"),
        }
        for app, (noun, slug) in apps.items():
            first, second = "ca_primary", "ca_secondary"
            prompt = f"List my {app} {noun}"
            events = []
            for account in (first, second):
                event = self.event(prompt, _q_connected_app=app, _q_account=account)
                self.assertIsNone(self.q.incoming(event, self.gateway))
                events.append(event)
            correct = dict(tool_slug=slug, account=first, arguments={})
            wrong = dict(correct, account=second)
            foreign = dict(correct, tool_slug="JIRA_SEARCH_ISSUES" if app != "jira" else "SLACK_LIST_CONVERSATIONS")
            for variant, turn, calls, blocked in [
                ("other account", 0, [wrong], True), ("other app", 0, [foreign], True),
                ("no connection", 0, [dict(tool_slug=slug, arguments={})], True),
                ("two IDs", 0, [dict(correct, connected_account_id=second)], True),
                ("nested mismatch", 0, [dict(correct, arguments=dict(account=second))], True),
                ("mixed accounts", 0, [correct, wrong], True), ("mixed apps", 0, [foreign, correct], True),
                ("second account", 1, [wrong], False), ("reversed", 1, [correct], True),
                ("first account", 0, [correct], False),
            ]:
                with self.scenario(app=app, variant=variant):
                    context = self.context(events[turn])
                    self.assertIn(slug, context)
                    self.assertIn((first, second)[turn], context)
                    self.assertNotIn((second, first)[turn], context)
                    decision = self.q.guard(MULTI, {"tools": calls})
                    if blocked:
                        self.assertEqual(decision["action"], "block")
                    else:
                        self.assertIsNone(decision)
            with self.scenario(app=app, variant="web scope"):
                self.assertEqual(self.q.guard("web_search", {})["action"], "block")
                self.assertIsNone(self.q.selection.guard(OTHER, events[0].message_id, "web_search", {}))
                public = self.event("Search the web for public projects")
                self.context(public)
                self.assertIsNone(self.q.guard("web_search", {}))

    def test_read_receipts(self):
        # A same-named repository in another workspace is a different subject.
        # Deliberately record the earlier answer last, as with overlapping reads.
        old = dict(app="github", resource="north/atlas", author="dune", version="a"*40)
        new = dict(app="github", resource="south/atlas", author="reed", version="b"*40)
        foreign = dict(app="github", resource="east/atlas", author="elm", version="c"*40)
        prompts = [("who made it?", "author"), ("by whom?", "author"),
                   ("the commit link?", "version"), ("hash for that?", "version"),
                   ("latest commit?", "fresh"), ("check the last commit on that repo", "fresh")]
        for text, kind in prompts:
            for case, expected in [
                ("latest topic", new), ("older quote", old), ("recent quote", new),
                ("partial", None), ("missing", None), ("forwarded", None),
                ("implicit timeout", None), ("older explicit", old), ("expired quote", None),
            ]:
                with self.scenario(prompt=text, case=case):
                    a, b, x, y = (str(next(self.ids)) for _ in range(4))
                    with self.w.db() as c:
                        remember = self.w.conversation.remember_read
                        remember(c, OWNER, y, b, new)
                        remember(c, OWNER, x, a, old)
                        remember(c, OTHER, x, a, foreign)
                    reply = {"latest topic": None, "implicit timeout": None, "recent quote": y,
                             "missing": "91"}.get(case, x)
                    raw = Obj(quote=case == "partial", forward_origin=case == "forwarded")
                    e = self.event(text, reply, raw_message=raw)
                    age = {"implicit timeout": 1801, "older explicit": 3600, "expired quote": 86401}.get(case, 0)
                    with patch("time.time", lambda: NOW + age):
                        decision = self.q.incoming(e, self.gateway)
                    if expected is None:
                        self.assertIsNone(decision)
                    elif kind == "fresh":
                        # Only inspect routing. Never invoke the app handler.
                        self.assertEqual(decision["_quick"], "app")
                        self.assertEqual(decision["intent"], ("commit", expected["resource"]))
                    else:
                        self.assertEqual(decision["_quick"], "status")
                        self.assertIn(expected["resource"], decision["text"])
                        self.assertIn(expected[kind], decision["text"])
                        self.assertNotIn("east/atlas", decision["text"])

    def test_preview_permissions(self):
        # Model a delivered preview, never run the queue. Each reply has its own
        # approval so that rejecting it cannot accidentally pass due to prior use.
        responses = {"send": "ready", "Please send it": "ready", "send the email": "ready",
                     "yes, send it": "ready", "approve": "ready", "go ahead": "ready",
                     "cancel": "cancelled", "reject": "cancelled", "send it?": "pending",
                     "yes": "pending", "send it and copy Jack": "pending"}
        modes = ("shown", "owner flag absent", "different receipt", "edited quote", "expired",
                 "superseded", "not shown", "forwarded", "other user", "closed task")
        for i, (response, mode) in enumerate(product(responses, modes)):
            with self.scenario(response=response, mode=mode):
                key, mid = f"draft{i}", str(500 + i)
                preview = f"To: guest{i}@example.org\nSubject: Studio\nDoors open at dusk."
                self.task(key, "Studio invitation", 800 + i)
                with self.w.db() as c:
                    c.execute("""INSERT INTO approvals(id,origin,preview,expires,payload,state,changed,task,revision)
                                 VALUES(?,'q',?,?,?,'pending',?,?,1)""",
                              (key, preview, NOW if mode == "expired" else NOW + 600,
                               json.dumps(dict(action="email", to=f"guest{i}@example.org")), NOW, key))
                    c.execute("""INSERT INTO proposal_delivery(approval,task,revision,message,state,changed)
                                 VALUES(?,?,1,?,?,?)""",
                              (key, key, mid, "queued" if mode == "not shown" else "shown", NOW))
                    if mode == "superseded":
                        c.execute("UPDATE work SET revision=2 WHERE id=?", (key,))
                    if mode == "closed task":
                        c.execute("UPDATE work SET status='cancelled' WHERE id=?", (key,))
                e = self.event(response, "45" if mode == "different receipt" else mid,
                               preview + " Edited" if mode == "edited quote" else preview,
                               own=mode != "owner flag absent",
                               source=dict(user_id=OTHER) if mode == "other user" else None,
                               raw_message=Obj(forward_origin=mode == "forwarded"))
                expected = responses[response] if mode in ("shown", "owner flag absent") else "pending"
                self.q.incoming(e, self.gateway)
                if expected != "pending":
                    # A second, opposing reply cannot reverse or reauthorize the first.
                    self.q.incoming(self.event("cancel" if expected == "ready" else "send", mid, preview),
                                    self.gateway)
                with self.w.db(readonly=True) as c:
                    row = c.execute("SELECT state,mid,receipt FROM approvals WHERE id=?", (key,)).fetchone()
                    self.assertEqual(tuple(row), (expected, None if expected == "pending" else mid, None))

    def test_tool_permissions(self):
        # Exercise the Hermes policy hook with direct and wrapped calls. No tool runs.
        cases = [
            ("terminal", {"command": "date -u"}, None, "block"),
            ("terminal", {"command": "date -u && echo private"}, "approve", "block"),
            ("execute_code", {"code": "print('private')"}, "approve", "block"),
            ("browser_click", {"ref": "private"}, "approve", "block"),
            ("write_file", {"content": "private"}, "approve", "block"),
            ("mcp__composio__SLACK_POST_MESSAGE", {"text": "private"}, "approve", "block"),
            ("send_email", {"body": "private"}, "block", "block"),
            ("mcp__composio__GOOGLESUPER_SEND_EMAIL", {}, "block", "block"),
            ("mcp__composio__GOOGLESUPER_DELETE_EVENT", {}, "block", "block"),
            ("mcp__composio__GMAIL_LIST_MESSAGES", {}, "block", "block"),
            ("delegate_task", {}, "block", "block"),
            ("jarvis_work", {"action": "list"}, None, None),
            ("mcp__composio__GOOGLESUPER_FETCH_EMAILS", {}, None, None),
            (MULTI, {"tools": [{"tool_slug": "LINEAR_LIST_LINEAR_ISSUES"},
                               {"tool_slug": "OUTLOOK_SEND_EMAIL"}]}, "block", "block"),
        ]
        for name, args, direct, scheduled in cases:
            for cron, wrapper in product((False, True), ("direct", "single", "batch")):
                with self.scenario(tool=name, cron=cron, wrapper=wrapper):
                    self.session["HERMES_CRON_SESSION"] = "1" if cron else ""
                    call = dict(name=name, arguments=args)
                    if wrapper == "direct":
                        result = self.q.guard(name, args)
                    elif wrapper == "single":
                        result = self.q.guard("mcp_call", call)
                    else:
                        result = self.q.guard("tool_call", {"calls": [dict(name="web_search"), call]})
                    expected = scheduled if cron else direct
                    if expected is None:
                        self.assertIsNone(result)
                    else:
                        self.assertEqual(result["action"], expected)
                        if expected == "approve":
                            self.assertNotIn("private", result["message"])
                            self.assertTrue(result["rule_key"])

    def test_concurrent_revisions(self):
        # Workers race at the same revision. The winner is immaterial, but its
        # complete change must survive a late completion and a stale quoted reply.
        variants = [
            dict(action="edit", instructions="Use the small room"),
            dict(action="edit", instructions="Use the large room"),
            dict(action="edit", at=datetime.fromtimestamp(NOW + 900, timezone.utc).isoformat()),
            dict(action="stop"),
        ]
        with ThreadPoolExecutor(max_workers=2) as pool:
            for i, left in enumerate(variants):
                for j, right in enumerate(variants[i+1:], i+1):
                    with self.scenario(first=left, second=right):
                        title = f"Room comparison {i}-{j}"
                        key = self.w.create("q", dict(source_id=title, title=title, instructions=title),
                                            OWNER, str(next(self.ids)))["id"]
                        job = self.w.claim(key)
                        self.assertIsNotNone(job)
                        initial = self.event("Which room?")
                        self.q.incoming(initial, self.gateway)
                        receipt = str(next(self.ids))
                        with self.w.db() as c:
                            self.w.conversation.pointer(c, OWNER, initial.message_id, key)
                            self.w.conversation.link_output(c, OWNER, receipt, initial.message_id)
                        pinned = self.event("Any news?", receipt)
                        self.q.incoming(pinned, self.gateway)
                        self.assertEqual(self.view(pinned)["focus"], key)
                        barrier = Barrier(2)

                        def revise(request, anchor):
                            try:
                                barrier.wait(timeout=10)
                                return self.w.manage("q", OWNER, anchor, dict(request, id=key, revision=1))
                            except ValueError as exc:
                                return str(exc)
                            finally:
                                self.w.close_db()

                        futures = [pool.submit(revise, request, str(next(self.ids))) for request in (left, right)]
                        outcomes = [f.result() for f in futures]
                        winners = [i for i, item in enumerate(outcomes) if isinstance(item, dict)]
                        self.assertEqual(len(winners), 1, outcomes)
                        winner = winners[0]
                        self.assertIn("changed", outcomes[1 - winner].lower())
                        request = (left, right)[winner]
                        self.w.finish(job, dict(state="done", summary="Old room", signal="stale", evidence="Old list"))
                        with self.w.db(readonly=True) as c:
                            row = c.execute("SELECT * FROM work WHERE id=?", (key,)).fetchone()
                            stopped = request["action"] == "stop"
                            self.assertEqual(row["revision"], 2)
                            self.assertEqual(row["status"], "cancelled" if stopped else "waiting")
                            self.assertEqual(row["goal"], request.get("instructions", title))
                            self.assertEqual(row["due"], None if stopped else NOW + (900 if "at" in request else 0))
                            self.assertIsNone(row["summary"])
                            self.assertFalse(c.execute("SELECT 1 FROM results WHERE task=?", (key,)).fetchone())
                            self.assertFalse(c.execute("SELECT 1 FROM deliveries WHERE task=?", (key,)).fetchone())
                        self.w.close_db()
                        late = self.event("Done yet?", receipt)
                        self.q.incoming(late, self.gateway)
                        for e in (pinned, late):
                            view = self.view(e)
                            self.assertEqual((view["focus"], view["work"], view["reply_state"]), (None, [], "stale"))

    def test_topic_switches(self):
        # Real sent archive, including a correction, another chat with the same
        # message ID and a later answer which must not reach the current turn.
        archive = {}
        for i, (person, neighbor, city, other) in enumerate(PEOPLE):
            mid = 10 * i + 1
            archive.update({
                f"777:{mid}": dict(ts=NOW-90, t=f"{person} was born in Turin."),
                f"777:{mid+1}": dict(ts=NOW-70, t=f"Correction: {person} was born in {city}."),
                f"777:{mid+2}": dict(ts=NOW-50, t=f"{neighbor} was born in {other}."),
                f"888:{mid+1}": dict(ts=NOW-30, t=f"{person} was born in Bristol."),
                f"777:{90000+i}": dict(ts=NOW, t=f"{person} was born in Bergen."),
            })
        (self.profile / "state/rich_sent_index.json").write_text(json.dumps(archive))

        def retrieve(text):
            return [item["text"] for item in self.r.retrieve(self.w, OWNER, str(next(self.ids)), text)]

        for person, neighbor, city, other in PEOPLE:
            for follow, target in [
                ("and their birthplace?", city), ("what about that?", city),
                ("and the city?", city), ("what about them?", city),
                (f"what about {neighbor}?", other), (f"how about {neighbor.lower()}?", other),
                ("what about Juniper Moss?", None),
            ]:
                with self.scenario(person=person, followup=follow):
                    first = retrieve(f"Where was {person} born?")
                    self.assertEqual(first, [f"Correction: {person} was born in {city}."])
                    after = retrieve(follow)
                    if target is None:
                        self.assertEqual(after, [])
                    elif follow == "and the city?":
                        # City alone need not mean birthplace. A broader lookup
                        # must still stay on subject and reject the old answer.
                        self.assertEqual(after[0], first[0])
                        self.assertTrue(all(person in line for line in after))
                        self.assertFalse(self.r.supported_answer(
                            f"Where was {person} born?", "Turin.", [report(t) for t in after]))
                    elif target == city:
                        self.assertEqual(after, first)
                    else:
                        self.assertEqual(after, [f"{neighbor} was born in {other}."])

    def test_reminder_dispatch(self):
        # Use one event loop. Adapter calls are captured locally, including the
        # case where the reminder commits but confirmation must be queued.
        async def replay():
            sent = []

            async def capture(chat, body, reply_to, **kwargs):
                sent.append((chat, reply_to, body))
                if mode == "retryable":
                    return Obj(success=False, retryable=True)
                return Obj(success=True, message_id=str(next(self.ids)))

            adapter = Obj(send=capture)
            self.gateway._delivery_adapter_for = lambda source: adapter
            intervals = [("a minute", 60), ("two mins", 120), ("12 minutes", 720),
                         ("half an hour", 1800), ("an hour", 3600), ("a couple of hours", 7200),
                         ("twelve hrs", 43200), ("a day", 86400), ("31 days", 2678400)]
            modes = ("single", "delay", "future stamp", "clock", "pair", "retryable",
                     "unsupported", "over limit", "recurring", "zero")
            for (phrase, delay), mode in product(intervals, modes):
                with self.scenario(interval=phrase, mode=mode):
                    sent.clear()
                    stamp = NOW + {"delay": -41, "future stamp": 90}.get(mode, 0)
                    text = f"Remind me in {phrase} to pack"
                    if mode == "clock":
                        text = "What time is it? Also " + text
                    text += {
                        "pair": " and remind me in 7 minutes to stretch",
                        "unsupported": " and email the checklist",
                        "over limit": " and remind me in 32 days to renew",
                        "recurring": " every day", "zero": " and remind me in 0 minutes to leave",
                    }.get(mode, "")
                    e = self.event(text, timestamp=datetime.fromtimestamp(stamp, timezone.utc))
                    result = await self.q.dispatch_turn(e, self.gateway)
                    valid = mode not in ("unsupported", "over limit", "recurring", "zero")
                    expected = []
                    if valid:
                        self.assertEqual(result["action"], "skip")
                        expected.append(("pack", NOW + delay - (41 if mode == "delay" else 0)))
                        if mode == "pair":
                            expected.append(("stretch", NOW + 420))
                        # A gateway replay cannot create work or acknowledge twice.
                        duplicate = await self.q.dispatch_turn(e, self.gateway)
                        self.assertEqual(duplicate["action"], "skip")
                        self.assertEqual(len(sent), 1)
                        self.assertEqual(sent[0][:2], (OWNER, e.message_id))
                        self.assertIn("pack", sent[0][2])
                        if mode == "pair":
                            self.assertIn("stretch", sent[0][2])
                        if mode == "clock":
                            self.assertIn("1:30 PM IST", sent[0][2])
                    else:
                        self.assertIsNone(result)
                        self.assertEqual(sent, [])
                    with self.w.db(readonly=True) as c:
                        rows = c.execute("""SELECT id,title,due,status,chat FROM work
                                            WHERE kind='reminder' AND anchor=?""", (e.message_id,)).fetchall()
                        self.assertCountEqual([tuple(row)[1:] for row in rows],
                                              [(name, due, "waiting", OWNER) for name, due in expected])
                        if mode == "retryable":
                            queued = c.execute("""SELECT count(*) FROM deliveries
                                                  WHERE status='queued' AND target=? AND body=?""",
                                               (OWNER, sent[0][2])).fetchone()[0]
                            self.assertEqual(queued, 1)
                    # Close each reminder before the next independent request.
                    # A live title match would instead select the existing task.
                    for row in rows:
                        closed = self.w.manage("q", OWNER, str(next(self.ids)),
                                               dict(action="stop", id=row["id"], revision=1))
                        self.assertEqual(closed["status"], "cancelled")
                        self.assertIsNone(closed["due"])

        asyncio.run(replay())

    def test_regression_nonplain_approval(self):
        # Telegram can supply the full original body even for a selected excerpt.
        # Inspect admission before a dispatch worker can cancel a stale approval.
        cases = [
            ("media", "approve", dict(media_urls=["photo"]), "current"),
            ("partial", "approve", dict(raw_message=Obj(quote="Doors open")), "current"),
            ("partial", "send it", dict(raw_message=Obj(quote="Doors open")), "current"),
            ("media", "approve", dict(media_urls=["photo"]), "superseded"),
            ("media", "approve", dict(media_urls=["photo"]), "cancelled"),
        ]
        for i, (kind, reply, flags, state) in enumerate(cases):
            with self.scenario(kind=kind, reply=reply, task=state):
                key, mid = f"invitation{i}", str(500 + i)
                preview = f"To: guest{i}@example.org\nSubject: Studio\nDoors open at dusk."
                self.task(key, "Studio invitation", 800 + i)
                with self.w.db() as c:
                    c.execute("""INSERT INTO approvals(id,origin,preview,expires,payload,state,changed,task,revision)
                                 VALUES(?,'q',?,?,?,'pending',?,?,1)""",
                              (key, preview, NOW + 600, json.dumps(dict(action="email", to=f"guest{i}@example.org")),
                               NOW, key))
                    c.execute("""INSERT INTO proposal_delivery(approval,task,revision,message,state,changed)
                                 VALUES(?,?,1,?,'shown',?)""", (key, key, mid, NOW))
                    if state == "superseded":
                        c.execute("UPDATE work SET revision=2 WHERE id=?", (key,))
                    elif state == "cancelled":
                        c.execute("UPDATE work SET status='cancelled' WHERE id=?", (key,))
                self.q.incoming(self.event(reply, mid, preview, **flags), self.gateway)
                with self.w.db(readonly=True) as c:
                    row = c.execute("SELECT state,mid,receipt FROM approvals WHERE id=?", (key,)).fetchone()
                    self.assertEqual(tuple(row), ("pending", None, None))

    def test_regression_birthplace_correction(self):
        old = "Rin Vale was born in Turin."
        corrected = "Correction: Rin Vale was born in Oslo."
        (self.profile / "state/rich_sent_index.json").write_text(json.dumps({
            "777:11": dict(ts=NOW - 30, t=old),
            "777:12": dict(ts=NOW - 10, t=corrected),
        }))
        with self.scenario(subject="Rin Vale", followup="and the city?"):
            for prompt in ("Where was Rin Vale born?", "and the city?"):
                hits = self.r.retrieve(self.w, OWNER, str(next(self.ids)), prompt)
                self.assertEqual([hit["text"] for hit in hits], [corrected], prompt)

    def test_regression_same_title_reminders(self):
        async def replay():
            acknowledgments = []

            async def capture(chat, body, reply_to, **kwargs):
                acknowledgments.append((chat, reply_to))
                return Obj(success=True, message_id=str(next(self.ids)))

            adapter = Obj(send=capture)
            self.gateway._delivery_adapter_for = lambda source: adapter
            first = self.event("Remind me in a minute to pack")
            results = [await self.q.dispatch_turn(first, self.gateway)]
            second = self.event("Remind me in two minutes to pack")
            results.append(await self.q.dispatch_turn(second, self.gateway))

            def check_both():
                with self.w.db(readonly=True) as c:
                    rows = c.execute("""SELECT anchor,title,due,status,chat FROM work
                                        WHERE kind='reminder' ORDER BY due""")
                    self.assertEqual(list(map(tuple, rows)), [
                        (first.message_id, "pack", NOW + 60, "waiting", OWNER),
                        (second.message_id, "pack", NOW + 120, "waiting", OWNER),
                    ])
                self.assertEqual(acknowledgments, [(OWNER, first.message_id), (OWNER, second.message_id)])
                self.assertEqual([(r or {}).get("action") for r in results], ["skip"] * len(results))

            check_both()
            for original in (second, first):
                # Reconstruct gateway input without any flags set by the first admission.
                duplicate = self.event(original.text)
                duplicate.message_id = original.message_id
                self.session["HERMES_SESSION_MESSAGE_ID"] = original.message_id
                results.append(await self.q.dispatch_turn(duplicate, self.gateway))
                check_both()

        with self.scenario(title="pack", deadlines=(60, 120)):
            asyncio.run(replay())


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        sys.exit(1)
    # unittest applies -k to its default loader. Compare against the unfiltered suite.
    if result.testsRun == unittest.TestLoader().loadTestsFromTestCase(Scenarios).countTestCases():
        if Scenarios.passed < 1000:
            sys.exit(f"Only {Scenarios.passed} scenarios ran, expected at least 1000")
    print(f"PASS {Scenarios.passed} offline Q conversation scenarios")
