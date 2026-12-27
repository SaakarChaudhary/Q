"""Offline X monitor and owner handoff fixtures."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work"))
import x_access as x


class Router:
    path = "session/example"

    def __init__(self):
        self.info_data = {"enabled": True, "connected_account": {"status": "ACTIVE"}}
        self.config = {}
        self.calls = []
        self.redirect = "https://connect.composio.dev/link/example"
        self.user = {"id": "123", "username": "Example", "protected": False}
        self.post = {"id": "456", "author_id": "123", "text": "Hello",
                     "created_at": "2026-01-01T00:00:00Z", "extra": "discard"}
        self.timeline = {"data": [self.post, dict(self.post, id="457", in_reply_to_user_id="9")],
                         "meta": {"next_token": "discard"}}

    def info(self, slug):
        self.calls.append(("info", slug))
        return self.info_data

    def request(self, path, method="GET", body=None):
        self.calls.append((path, method, body))
        if path == self.path:
            return {"config": self.config}
        if body["tool_slug"] == "TWITTER_USER_LOOKUP_BY_USERNAME":
            return {"data": {"data": self.user}}
        return {"data": self.timeline, "error": None}

    def link(self, slug):
        self.calls.append(("link", slug))
        return self.redirect, "discard"


class Access(unittest.TestCase):
    url = "https://x.com/example"

    def setUp(self):
        self.router = Router()

    def test_read_contract(self):
        for suffix in ("", "/with_replies"):
            r = Router()
            result = x.read(self.url + suffix, r)
            self.assertEqual(result["status"], "ok")
            self.assertFalse(result["complete"])
            self.assertEqual([p["is_reply"] for p in result["posts"]], [False, True])
            self.assertEqual(result["posts"][1]["url"], self.url + "/status/457")
            self.assertNotIn("discard", json.dumps(result))
            self.assertEqual(r.calls, [
                ("info", "twitter"),
                (r.path + "/execute", "POST", {"tool_slug": "TWITTER_USER_LOOKUP_BY_USERNAME",
                 "arguments": {"username": "example", "user_fields": ["protected"]}}),
                (r.path + "/execute", "POST", {"tool_slug": "TWITTER_GET_USER_POSTS",
                 "arguments": {"id": "123", "max_results": 20, "exclude": ["retweets"],
                               "tweet_fields": ["author_id", "created_at", "in_reply_to_user_id"]}})])

    def test_exact_profiles(self):
        for bad in (None, "http://x.com/a", "https://x.com.other/a", "https://x.com/home",
                    "https://x.com/@user", "https://x.com/abcdefghijklmnop",
                    *(self.url + s for s in ("/", "?q", "#", "\n", "/status/1", "/with_replies/"))):
            self.assertEqual(x.read(bad, self.router)["status"], "unavailable")
        self.assertFalse(self.router.calls)

    def test_public_only(self):
        for change in ({"protected": True}, {"protected": None}, {"username": "other"}, {"id": "x"}):
            r = Router()
            r.user.update(change)
            self.assertEqual(x.read(self.url, r)["status"], "unavailable")
            self.assertEqual(len(r.calls), 2)

    def test_limits_and_failures(self):
        r = self.router
        r.timeline = {"data": [dict(r.post, text="a"*5000)] * 99}
        posts = x.read(self.url, r)["posts"]
        self.assertEqual((len(posts), len(posts[0]["text"])), (20, 4000))
        r.timeline = {"meta": {"result_count": 0}}
        self.assertEqual(x.read(self.url, r), {"status": "ok", "posts": [], "complete": False})
        for r.timeline in ({}, {"data": [dict(r.post, author_id="999")]},
                           {"errors": ["discard"], "data": []}, {"data": "discard"}):
            self.assertEqual(x.read(self.url, r)["status"], "unavailable")

    def test_owner_only_link(self):
        r = self.router
        self.assertEqual(x.status(r), "ok")
        self.assertIsNone(x.link(r))
        r.info_data["connected_account"] = None
        self.assertEqual(x.read(self.url, r)["status"], "setup")
        self.assertIsNone(x.link(r))
        r.config = {"auth_configs": {"twitter": "example"}}
        self.assertEqual(x.read(self.url, r)["status"], "login")
        self.assertFalse(any("link" in call or "POST" in call for call in r.calls))
        self.assertEqual(x.link(r), r.redirect)
        self.assertEqual(r.calls[-1], ("link", "twitter"))
        r.info_data["enabled"] = False
        self.assertIsNone(x.link(r))

    def test_expired_and_bad_redirects(self):
        r = self.router
        r.info_data["connected_account"] = {"status": "EXPIRED", "auth_config": {"id": "example"}}
        self.assertEqual(x.status(r), "login")
        for r.redirect in ("http://connect.composio.dev/a", "https://composio.dev@other.example/a",
                           "https://composio.dev.other.example/a", "https://composio.dev/a\n"):
            self.assertIsNone(x.link(r))

    def test_uncertain_connection_never_links(self):
        r = self.router
        r.config = {"auth_configs": {"twitter": "example"}}
        for account in ({}, {"status": None}, {"status": []}):
            r.info_data["connected_account"] = account
            self.assertEqual(x.status(r), "unavailable")
            self.assertIsNone(x.link(r))
        self.assertEqual(set(r.calls), {("info", "twitter")})

    def test_tool_error_is_not_an_empty_timeline(self):
        r = self.router
        for failure in ({"error": "discard"}, {"result_type": "blocked"}, {"successful": False}):
            with patch.object(r, "request", side_effect=[
                    {"data": {"data": r.user}}, dict(failure, data={"data": []})]):
                self.assertEqual(x.read(self.url, r),
                                 {"status": "unavailable", "posts": [], "complete": False})

    def test_router_failure(self):
        with patch.object(x, "_router", side_effect=OSError("discard")):
            self.assertEqual(x.status(), "unavailable")
            self.assertIsNone(x.link())
            self.assertEqual(x.read(self.url), {"status": "unavailable", "posts": [], "complete": False})


if __name__ == "__main__":
    unittest.main()
