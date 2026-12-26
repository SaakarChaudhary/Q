"""Shared verified Google Super transport. No standalone Workspace or local CLI fallback."""
import os
from pathlib import Path
import json
import re
import socket
import time
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError
from urllib.request import Request,urlopen

# MCP uses POST for both reads and mutations. Only retry known provider reads.
_READ_TOOLS = frozenset({
    "GOOGLESUPER_GET_PROFILE", "GOOGLESUPER_FETCH_EMAILS",
    "GOOGLESUPER_FETCH_MESSAGE_BY_MESSAGE_ID", "GOOGLESUPER_FETCH_MESSAGE_BY_THREAD_ID",
    "GOOGLESUPER_GET_CALENDAR", "GOOGLESUPER_EVENTS_LIST", "GOOGLESUPER_EVENTS_GET",
})


def _read_call(call, *args):
    """One retry at most. Defer long rate limits to the next scheduled pass."""
    delay = 0.25
    try:
        return call(*args)
    except HTTPError as exc:  # Also a URLError and an OSError.
        if exc.code not in (408, 429, 500, 502, 503, 504):
            raise
        after = (exc.headers or {}).get("Retry-After")
        if after is not None:
            after = str(after).strip()
            if len(after) > 3 or not after.isdecimal() or int(after) > 2:
                raise
            delay = max(delay, int(after))
        exc.close()
    except (OSError, IncompleteRead) as exc:
        reason = exc.reason if isinstance(exc, URLError) else exc
        if not _transient_connection(reason):
            raise
    time.sleep(delay)
    return call(*args)


def _transient_connection(exc):
    return (isinstance(exc, (TimeoutError, ConnectionError, IncompleteRead))
            or (isinstance(exc, socket.gaierror) and exc.errno == socket.EAI_AGAIN))


def read_url(url, headers=None, payload=None, timeout=10):
    body = None if payload is None else json.dumps(payload).encode()
    with urlopen(Request(url, data=body, headers=headers or {}), timeout=timeout) as response:
        limit = 2_000_000
        try:
            raw = response.read(limit + 1)
        except IncompleteRead as exc:
            raise ConnectionError("Incomplete Google Super response") from exc
        if len(raw) > limit:
            raise ValueError("Google Super response exceeds size limit")
        length = response.headers.get("Content-Length")
        if length is not None and len(raw) < int(length):
            raise ConnectionError("Incomplete Google Super response")
        return response.headers, raw.decode()


class GoogleSuper:
    def __init__(self,creds=None,*,cache_profiles=False):
        self._profile_cache = {} if cache_profiles else None
        managed = (Path(creds) if creds else Path(os.environ.get("Q_GOOGLE_ENV","/etc/hermes/.env"))).read_text()
        config = {k: v.strip().strip("'\042") for k, v in
                  re.findall(r"(?m)^([A-Z][A-Z0-9_]+)=(.*)$", managed)}
        self.url = config["COMPOSIO_MCP_URL"]
        self.headers = {"x-api-key": config["COMPOSIO_API_KEY"],
                        "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                "clientInfo": {"name": "q-google-super", "version": "1"}})
        self.rpc("notifications/initialized", {}, notify=True)
        discovery = self.call("COMPOSIO_SEARCH_TOOLS", {
            "queries": [{"use_case": "Find GOOGLESUPER_FETCH_EMAILS and "
                         "GOOGLESUPER_FETCH_MESSAGE_BY_MESSAGE_ID in the Google Super toolkit"}],
            "session": {"generate_id": True}, "search_strategy": "tool_search",
        })["data"]
        self.session = discovery["session"]["id"]
        self.accounts = list(dict.fromkeys(
            account["id"] for toolkit in discovery["toolkit_connection_statuses"]
            if toolkit["toolkit"] == "googlesuper" for account in toolkit["accounts"]
            if account["status"] == "ACTIVE"
        ))

    def rpc(self, method, params, notify=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            request["id"] = 1
        headers, raw = read_url(self.url, self.headers, request, timeout=22)
        if headers.get("Mcp-Session-Id"):
            self.headers["Mcp-Session-Id"] = headers["Mcp-Session-Id"]
        if notify:
            return None
        # Stop copying SSE payloads once the matching response is found.
        messages = (raw,) if raw.lstrip().startswith("{") else (
            line[5:].strip() for line in raw.splitlines() if line.startswith("data:")
        )
        for message in messages:
            value = json.loads(message)
            if isinstance(value, dict) and value.get("id") == 1 and "result" in value:
                return value["result"]
        raise ValueError("Composio returned no result")

    def call(self, name, args):
        result = self.rpc("tools/call", {"name": name, "arguments": args})
        if not isinstance(result, dict) or result.get("isError"):
            raise ValueError("Composio tool failed")
        if result.get("structuredContent"):
            return result["structuredContent"]
        try:
            return json.loads(result["content"][0]["text"])
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError("Malformed Composio tool output") from exc

    def multi(self, name, requests, save=False):
        # Validate and dispatch the same batch, including one-shot iterators.
        requests = tuple(requests or ())
        if not name.startswith("GOOGLESUPER_") or not requests or any(uid not in self.accounts for uid,_ in requests):
            raise ValueError("Choose a verified active Google Super account")
        if self._profile_cache is not None and name not in _READ_TOOLS:
            raise ValueError("Screening connections are read-only")
        params = {
            "tools": [{"tool_slug": name, "account": account, "arguments": arguments}
                      for account, arguments in requests],
            "sync_response_to_workbench": save, "session_id": self.session,
        }
        if name in _READ_TOOLS:
            out = _read_call(self.call, "COMPOSIO_MULTI_EXECUTE_TOOL", params)
        else:
            out = self.call("COMPOSIO_MULTI_EXECUTE_TOOL", params)
        if not isinstance(out, dict) or not isinstance(out.get("data"), dict):
            raise ValueError("Google Super returned incomplete coverage")
        if self._profile_cache is not None and not save:
            results = out["data"].get("results")
            if not isinstance(results, list) or len(results) != len(requests):
                raise ValueError("Incomplete Google screening batch")
        return out["data"]

    def run(self,account,slug,**values):
        name = "GOOGLESUPER_" + slug
        results = self.multi(name, [(account, values)]).get("results")
        if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
            raise ValueError("Google Super returned incomplete coverage")
        response = results[0].get("response")
        if not isinstance(response, dict) or not response.get("successful") or "data" not in response:
            raise ValueError("Google Super returned incomplete coverage")
        data = response["data"]
        if name in _READ_TOOLS and (response["successful"] is not True
                                    or not isinstance(data, dict) or response.get("error")):
            raise ValueError("Malformed Google Super read")
        if slug == "FETCH_EMAILS":
            rows, token = data.get("messages"), data.get("nextPageToken")
            if (data.get("partial") or data.get("truncated") or not isinstance(rows, list)
                    or (token is not None and (not isinstance(token, str) or not token.strip()))):
                raise ValueError("Malformed inbox page")
            for row in rows:
                ident = (row.get("messageId") or row.get("id")) if isinstance(row, dict) else None
                if not isinstance(ident, str) or not ident.strip():
                    raise ValueError("Malformed inbox message")
        return data

    def address(self,acct):
        if self._profile_cache is not None and acct in self._profile_cache:
            return self._profile_cache[acct]
        address = self.run(acct,"GET_PROFILE",user_id="me").get("emailAddress")
        if not isinstance(address, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+", address):
            raise ValueError("Invalid Google profile address")
        address = address.casefold()
        if self._profile_cache is not None:
            self._profile_cache[acct] = address
        return address

    def select(self,account):
        matches=[]
        for acct in self.accounts:
            if self.address(acct)==account.strip().casefold():
                matches.append(acct)
        if len(matches)!=1:
            raise ValueError("No unambiguous active Google Super connection for this address")
        return matches[0]
