"""Shared verified Google Super transport. No standalone Workspace or local CLI fallback."""
import os
from pathlib import Path
import json
import re
from urllib.request import Request,urlopen

def read_url(url, headers=None, payload=None, timeout=10):
    body = None if payload is None else json.dumps(payload).encode()
    with urlopen(Request(url, data=body, headers=headers or {}), timeout=timeout) as response:
        return response.headers, response.read(2_000_000).decode()


class GoogleSuper:
    def __init__(self,creds=None):
        managed = (Path(creds) if creds else Path(os.environ.get("Q_GOOGLE_ENV",str(Path.home()/".hermes/profiles/q/google.env")))).read_text()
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
        messages = [raw] if raw.lstrip().startswith("{") else [
            line[5:].strip() for line in raw.splitlines() if line.startswith("data:")
        ]
        for message in messages:
            value = json.loads(message)
            if value.get("id") == 1 and "result" in value:
                return value["result"]
        raise ValueError("Composio returned no result")

    def call(self, name, args):
        result = self.rpc("tools/call", {"name": name, "arguments": args})
        if result.get("isError"):
            raise ValueError("Composio tool failed")
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    def multi(self, name, requests, save=False):
        if not name.startswith("GOOGLESUPER_") or not requests or any(uid not in self.accounts for uid,_ in requests):
            raise ValueError("Choose a verified active Google Super account")
        out = self.call("COMPOSIO_MULTI_EXECUTE_TOOL", {
            "tools": [{"tool_slug": name, "account": account, "arguments": arguments}
                      for account, arguments in requests],
            "sync_response_to_workbench": save, "session_id": self.session,
        })
        return out["data"]

    def run(self,account,slug,**values):
        response=self.multi("GOOGLESUPER_"+slug,[(account,values)])["results"][0]["response"]
        if not response.get("successful") or "data" not in response:
            raise ValueError("Google Super returned incomplete coverage")
        return response["data"]

    def address(self,acct):
        return self.run(acct,"GET_PROFILE",user_id="me")["emailAddress"].casefold()

    def select(self,account):
        matches=[]
        for acct in self.accounts:
            if self.address(acct)==account.strip().casefold():
                matches.append(acct)
        if len(matches)!=1:
            raise ValueError("No unambiguous active Google Super connection for this address")
        return matches[0]
