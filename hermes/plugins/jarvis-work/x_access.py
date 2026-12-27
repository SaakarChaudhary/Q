"""Bounded public X reads via Q's existing Composio session.

Tool schemas: https://docs.composio.dev/toolkits/twitter.md
Timeline semantics: https://docs.x.com/x-api/users/get-posts
Both accepted profile forms include replies. Only link() starts authorization.
"""
import importlib.util
import json
from pathlib import Path
import re


_PROFILE = re.compile(r"https://x\.com/([A-Za-z0-9_]{1,15})(?:/with_replies)?")
_RESERVED = {"home", "explore", "search", "i", "messages", "notifications",
             "settings", "intent", "compose", "login", "logout", "signup", "share"}
_LINK = re.compile(r"https://(?:[a-z0-9-]+\.)*composio\.(?:dev|app)/[^\s<>\\\x00-\x1f\x7f]+")
_LIMIT = 20


def _router():
    # Hermes loads work components by file path without installing a package.
    path = Path(__file__).with_name("app_connections.py")
    spec = importlib.util.spec_from_file_location("app_connections", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Router()


def _state(router):
    info = router.info("twitter")
    if info.get("slug", "twitter") != "twitter":
        return "unavailable"
    if info.get("enabled") is False:
        return "setup"
    account = info.get("connected_account")
    if account is not None and not isinstance(account.get("status"), str):
        return "unavailable"
    account = account or {}
    if account.get("status") == "ACTIVE":
        return "ok"
    if account and not account.get("status"):
        return "unavailable"
    # A new account has no nested auth_config yet. Check the session's
    # explicit override before initiating OAuth. Twitter has no managed app.
    auth = account.get("auth_config") or {}
    if auth.get("id") and not auth.get("is_composio_managed"):
        return "login"
    config = router.request(router.path)["config"]
    override = (config.get("auth_configs") or {}).get("twitter")
    return "login" if isinstance(override, str) and override.strip() else "setup"


def status(router=None):
    """Check connection readiness only, without reading X or starting OAuth."""
    try:
        return _state(_router() if router is None else router)
    except Exception:
        return "unavailable"


def link(router=None):
    """For explicit owner handoff only. Never return account metadata."""
    try:
        router = _router() if router is None else router
        if _state(router) == "login":
            url, _ = router.link("twitter")
            if _LINK.fullmatch(url):
                return url
    except Exception:
        pass
    return None


def _execute(router, slug, **arguments):
    result = router.request(router.path + "/execute", "POST",
                            {"tool_slug": slug, "arguments": arguments})
    if (result.get("error") or result.get("successful") is False
            or result.get("result_type") not in (None, "completed")):
        raise ValueError("Tool failed")
    payload = result["data"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    if payload.get("errors") or payload.get("error") or payload.get("successful") is False:
        raise ValueError("Incomplete X response")
    if "data" not in payload and payload.get("meta", {}).get("result_count") == 0:
        return []
    return payload["data"]


def _numeric(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value)


def read(url, router=None):
    """Return a recent sample, never proof of complete monitor coverage."""
    result = {"status": "unavailable", "posts": [], "complete": False}
    match = _PROFILE.fullmatch(url) if isinstance(url, str) else None
    if not match or match[1].lower() in _RESERVED:
        return result
    handle = match[1]
    try:
        router = _router() if router is None else router
        state = _state(router)
        if state != "ok":
            return dict(result, status=state)
        user = _execute(router, "TWITTER_USER_LOOKUP_BY_USERNAME",
                        username=handle, user_fields=["protected"])
        if (user["protected"] is not False or user["username"].lower() != handle.lower()
                or not _numeric(user["id"])):
            return result
        rows = _execute(router, "TWITTER_GET_USER_POSTS", id=user["id"],
                        max_results=_LIMIT, exclude=["retweets"],
                        tweet_fields=["author_id", "created_at", "in_reply_to_user_id"])
        if not isinstance(rows, list):
            return result
        posts = []
        for row in rows[:_LIMIT]:
            if (row["author_id"] != user["id"] or not _numeric(row["id"])
                    or not isinstance(row["created_at"], str) or not row["created_at"]
                    or not isinstance(row["text"], str) or not row["text"].strip()):
                return result
            posts.append({
                "id": row["id"],
                "url": f"https://x.com/{handle}/status/{row['id']}",
                "text": row["text"][:4000],
                "created_at": row["created_at"][:40],
                "is_reply": bool(row.get("in_reply_to_user_id")),
            })
        return dict(result, status="ok", posts=posts)
    except Exception:
        # Transport errors and provider diagnostics may include private data.
        return result
