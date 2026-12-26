"""Read-only routing checks, plus an offline sweep of the deployment catalog."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"hermes/plugins/jarvis-work"))
import tool_selection as routes
import work


# Exact first choice, including app inference. Keep this independent of scoring.
CASES = {
    "show my GitHub repos":"GITHUB_LIST_REPOSITORIES_FOR_THE_AUTHENTICATED_USER",
    "find my Jira issues":"JIRA_SEARCH_ISSUES",
    "show my Linear issues":"LINEAR_LIST_LINEAR_ISSUES",
    "show my Slack channels":"SLACK_LIST_CONVERSATIONS",
    "show my Stripe invoices":"STRIPE_LIST_INVOICES",
    "show my HubSpot deals":"HUBSPOT_LIST_DEALS",
    "list my Dropbox files":"DROPBOX_LIST_FILES_IN_FOLDER",
    "list my Asana projects":"ASANA_GET_MULTIPLE_PROJECTS",
    "show my GitLab projects":"GITLAB_LIST_USER_PROJECTS",
    "show my Outlook messages":"OUTLOOK_LIST_MESSAGES",
    "show my Notion pages":"NOTION_SEARCH_NOTION_PAGE",
    "list my Figma projects":"FIGMA_GET_PROJECTS_IN_A_TEAM",
    "show my Salesforce leads":"SALESFORCE_LIST_LEADS",
    "show the latest update in my repo":"GITHUB_LIST_COMMITS",
    "list my open PRs on GitHub":"GITHUB_LIST_PULL_REQUESTS",
    "get GitHub issue #43":"GITHUB_GET_AN_ISSUE",
    "list comments on a GitHub issue":"GITHUB_LIST_ISSUE_COMMENTS",
    "list commits in my GitLab repository":"GITLAB_LIST_REPOSITORY_COMMITS",
    "list my GitLab merge requests":"GITLAB_LIST_MERGE_REQUESTS",
    "show Jira ticket DEV-123":"JIRA_GET_ISSUE",
    "show tickets assigned to me in Jira":"JIRA_SEARCH_ISSUES",
    "search Linear tickets for checkout":"LINEAR_SEARCH_ISSUES",
    "list my Linear project updates":"LINEAR_LIST_PROJECT_UPDATES",
    "show my unread Slack messages":"SLACK_LIST_UNREAD_CHANNEL_MESSAGES",
    "search Slack messages for invoice":"SLACK_SEARCH_MESSAGES",
    "read the Slack channel history":"SLACK_FETCH_CONVERSATION_HISTORY",
    "show my Microsoft Teams channels":"MICROSOFT_TEAMS_TEAMS_LIST_CHANNELS",
    "show my Gmail inbox":"GOOGLESUPER_FETCH_EMAILS",
    "show tomorrow's meetings on my Google Calendar":"GOOGLESUPER_EVENTS_LIST",
    "find a file on Google Drive":"GOOGLESUPER_FIND_FILE",
    "list my Outlook emails":"OUTLOOK_LIST_MESSAGES",
    "how many Outlook messages do I have":"OUTLOOK_COUNT_MESSAGES",
    "get Outlook message by ID":"OUTLOOK_GET_MESSAGE",
    "get Notion page by id":"NOTION_RETRIEVE_PAGE",
    "list files in my Figma project":"FIGMA_GET_FILES_IN_A_PROJECT",
    "list tasks in my Asana project":"ASANA_GET_TASKS_FROM_A_PROJECT",
    "list my ClickUp tasks":"CLICKUP_GET_TASKS",
    "show my Todoist tasks":"TODOIST_GET_ALL_TASKS",
    "show my Trello boards":"TRELLO_GET_MEMBERS_BOARDS_BY_ID_MEMBER",
    "show cards on my Trello board":"TRELLO_GET_BOARDS_CARDS_BY_ID_BOARD",
    "show my Airtable records":"AIRTABLE_LIST_RECORDS",
    "show my Confluence pages":"CONFLUENCE_GET_PAGES",
    "list my Zoom meetings":"ZOOM_LIST_MEETINGS",
    "list my Calendly meetings":"CALENDLY_LIST_SCHEDULED_EVENTS",
    "show my Spotify playlists":"SPOTIFY_GET_CURRENT_USER_S_PLAYLISTS",
    "show my Shopify orders":"SHOPIFY_GET_ORDERS_WITH_FILTERS",
    "list my Zendesk tickets":"ZENDESK_LIST_ZENDESK_TICKETS",
    "list my Freshdesk tickets":"FRESHDESK_GET_TICKETS",
    "show my Intercom contacts":"INTERCOM_LIST_CONTACTS",
    "show my Pipedrive deals":"PIPEDRIVE_LIST_DEALS",
    "list my QuickBooks invoices":"QUICKBOOKS_LIST_INVOICES",
    "search Stripe customers for Alice":"STRIPE_SEARCH_CUSTOMERS",
    "get HubSpot deal by id":"HUBSPOT_GET_DEAL",
    "list my HubSpot deal activities":"HUBSPOT_LIST_DEAL_ACTIVITIES",
    "list GitHub releases":"GITHUB_LIST_RELEASES",
    "get an Airtable record by id":"AIRTABLE_GET_RECORD",
    "show my Notion comments":"NOTION_FETCH_COMMENTS",
    "show my Stripe subscriptions":"STRIPE_LIST_SUBSCRIPTIONS",
    "check my Stripe disputes":"STRIPE_LIST_DISPUTES",
    "list my Zoom webinars":"ZOOM_LIST_WEBINARS",
    "show my GitLab repository branches":"GITLAB_GET_REPOSITORY_BRANCHES",
    "list all Asana workspaces":"ASANA_GET_MULTIPLE_WORKSPACES",
    "show me my ClickUp spaces":"CLICKUP_GET_SPACES",
    "show my Todoist sections":"TODOIST_LIST_SECTIONS",
    "get comments in a Figma file":"FIGMA_GET_COMMENTS_IN_A_FILE",
    "list members in my Slack channel":"SLACK_RETRIEVE_CONVERSATION_MEMBERS_LIST",
    "show my Shopify customers":"SHOPIFY_LIST_CUSTOMERS",
    "list my Intercom conversations":"INTERCOM_LIST_CONVERSATIONS",
    "list Salesforce opportunities":"SALESFORCE_LIST_OPPORTUNITIES",
    "list my Calendly event types":"CALENDLY_LIST_EVENT_TYPES",
    "show my Jira boards":"JIRA_LIST_BOARDS",
    "list my Linear cycles":"LINEAR_LIST_LINEAR_CYCLES",
    "list bills in Zoho Books":"ZOHO_BOOKS_LIST_BILLS",
    "show my Microsoft Teams team members":"MICROSOFT_TEAMS_LIST_TEAM_MEMBERS",
    "list my Gmail threads":"GOOGLESUPER_LIST_THREADS",
}


MULTI="mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL"
DEFAULT="LINEAR_LIST_LINEAR_ISSUES"
PREFERRED="LINEAR_LIST_ISSUES_BY_TEAM_ID"


def batch(action=PREFERRED,account="conn-one"):
    return {"tools":[dict(tool_slug=action,arguments={"team_id":"workspace-value"},account=account)]}


def success(**changes):
    return {"successful":True,"data":{"issues":[{"id":"result-value"}]},**changes}


def outcome(**changes):
    return {"successful":True,"data":{"results":[{"tool_slug":PREFERRED,"response":success(**changes)}]}}


class Routing(unittest.TestCase):
    def setUp(self):
        routes._TURNS.clear()
        routes._RECENT.clear()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"reads.json"
        pref=patch.object(routes,"PREFERENCES",self.path)
        pref.start()
        self.addCleanup(pref.stop)

    def call(self, action, anchor=1, account=None, **args):
        return routes.guard("owner",anchor,"mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL",
                            {"tools":[dict(tool_slug=action,arguments=args,account=account)]})

    def test_scope_before_global_and_independent_turns(self):
        routes.begin("owner",1,"show my GitHub repositories")
        self.assertTrue(self.call("GITHUB_FIND_REPOSITORIES",q="Q"))
        self.assertTrue(self.call("GITHUB_SEARCH_REPOSITORIES",q="Q -user:other"))
        self.assertIsNone(self.call("GITHUB_SEARCH_REPOSITORIES",q="user:owner Q"))
        self.assertTrue(routes.guard("owner",1,"web_search",{}))
        routes.begin("owner",2,"find public repositories on GitHub")
        self.assertIsNone(self.call("GITHUB_SEARCH_REPOSITORIES",2,q="Q"))
        self.assertIsNone(routes.guard("owner",2,"web_search",{}))
        self.assertIsNone(routes.guard("other",1,"web_search",{}))

    def test_multiple_apps_and_pages(self):
        for i,app in enumerate(("jira","linear","newapp"),1):
            routes.begin("owner",i,"find my issues",app=app,account="one")
            search=app.upper()+"_SEARCH_ISSUES"
            self.assertTrue(self.call(search,i,"two",query="issue"))
            self.assertTrue(self.call("OTHER_LIST_PROJECTS",i,"one"))
            for query in ("open","open issues"):
                self.assertIsNone(self.call(search,i,"one",workspace_id="first",query=query))
            self.assertTrue(self.call(search,i,"one",workspace_id="first",query="issues open"))
            self.assertIsNone(self.call(search,i,"one",workspace_id="second"))
            self.assertIsNone(self.call(search,i,"one",workspace_id="first",cursor="next"))
            self.assertIsNone(self.call(app.upper()+"_GET_ISSUE",i,"one",id="original"))

    def test_follow_up_and_limits(self):
        routes.connected("owner","linear")
        hint=routes.begin("owner",1,"show my issues there")
        self.assertIn("lookup: linear",hint)
        self.assertNotIn("lookup: linear",routes.begin("other",1,"show my issues there"))
        for attempt in range(3):
            result=routes.guard("owner",1,"mcp__composio__COMPOSIO_SEARCH_TOOLS",{"queries":[attempt]})
            self.assertEqual(bool(result),attempt==2)
        self.assertEqual(routes.begin("owner",1,"show my issues there"),hint)
        self.assertTrue(routes.guard("owner",1,"mcp__composio__COMPOSIO_SEARCH_TOOLS",{}))

    def test_verified_followup_and_expiry(self):
        routes.connected("owner","linear","connB")
        routes.connected("owner","linear")
        for i,prompt in enumerate(("show my issues there","list my Linear issues"),1):
            self.assertIn("connB",routes.begin("owner",i,prompt))
            self.assertTrue(self.call(DEFAULT,i,"connA"))
            self.assertTrue(self.call(DEFAULT,i))
            self.assertIsNone(self.call(DEFAULT,i,"connB"))
        routes.begin("other",1,"show my Linear issues")
        self.assertIsNone(routes.guard("other",1,MULTI,batch(account="connA")))
        routes.connected("owner","linear","connC")
        routes.begin("owner",3,"show my issues in that app")
        self.assertTrue(self.call(DEFAULT,3,"connB"))
        self.assertIsNone(self.call(DEFAULT,3,"connC"))
        self.assertTrue(self.call(DEFAULT,1,"connC"))
        with patch.object(routes.time,"monotonic",return_value=routes.time.monotonic()+301):
            self.assertNotIn("connC",routes.begin("owner",4,"show my Linear issues"))
            self.assertIsNone(self.call(DEFAULT,4))
        routes.connected("owner","slack","connS")
        self.assertIn("Ask which",routes.begin("owner",5,"archive it there"))
        self.assertTrue(self.call(DEFAULT,5,"connC"))
        routes.begin("owner",6,"show my Linear issues")
        self.assertTrue(self.call(DEFAULT,6,"connS"))
        self.assertIsNone(self.call(DEFAULT,6,"connC"))

    def test_binding_independent_of_intent_and_transport(self):
        prompt="Find messages about the archive in Slack"
        routes.begin("owner",1,prompt,app="slack",account="connB")
        for i,prompt in enumerate((prompt,"archive that channel there","search Slack publicly"),1):
            routes.begin("owner",i,prompt)
            action="SLACK_LIST_CONVERSATIONS"
            self.assertTrue(self.call(action,i,"connA"))
            self.assertTrue(self.call(action,i))
            self.assertTrue(self.call(action,i,connected_account_id="connB"))
            self.assertTrue(self.call(action,i,"connB",connected_account_id="connA"))
            self.assertTrue(self.call(DEFAULT,i,"connB"))
            self.assertIsNone(self.call(action,i,"connB"))
        routes.begin("owner",4,"list my issues",app="linear",account="conn-one")
        inner=dict(tool_slug=PREFERRED,arguments={"account":"conn-one"})
        for args in ({"tools":[inner]},{"tools":[inner],"account":"conn-one"},
                     {"tools":[batch()["tools"][0],inner]}):
            self.assertTrue(routes.guard("owner",4,MULTI,args))
        self.assertFalse(routes.observe("owner",4,MULTI,{"tools":[inner]},outcome()))
        self.assertTrue(self.call("LINEAR_CREATE_ISSUE",4,"conn-one"))
        self.assertIsNone(routes.guard("owner",4,"mcp__composio__COMPOSIO_GET_TOOL_SCHEMAS",{}))
        # Writes still reach the separate approval policy only for the pinned ID.
        routes.begin("owner",5,"Archive this in Slack")
        self.assertTrue(self.call("SLACK_ARCHIVE_CONVERSATION",5,"connA"))
        self.assertIsNone(self.call("SLACK_ARCHIVE_CONVERSATION",5,"connB"))

    def test_shared_bindings_after_restart(self):
        now=routes.time.time()
        account="conn-ø"
        digest=work.key("owner","linear",account)
        for i,kind in enumerate(("observed","connected","recovered"),1):
            row=dict(app="linear",kind=kind,at=now,binding_hash=digest)
            if kind=="recovered":
                row.update(at=now-4000,verified_at=now)
            hint=routes.begin("owner",i,"show my issues there",history=[row])
            self.assertIn("lookup: linear",hint)
            self.assertNotIn("binding_hash",hint)
            self.assertNotIn(digest,hint)
            self.assertTrue(self.call(DEFAULT,i))
            self.assertTrue(self.call(DEFAULT,i,"connA"))
            self.assertIsNone(self.call(DEFAULT,i,account))
        row=dict(app="linear",kind="observed",at=now,binding_hash=digest)
        self.assertNotIn("connA",routes.begin("owner",1,"show my issues",app="linear",account="connA"))
        self.assertTrue(self.call(DEFAULT,1,"connA"))
        self.assertFalse(routes.observe("owner",1,MULTI,batch(account="connA"),outcome()))
        self.assertTrue(routes.observe("owner",1,MULTI,batch(account=account),outcome()))
        other=dict(row,binding_hash=work.key("owner","linear","connA"))
        hint=routes.begin("owner",4,"show my Linear issues",history=[row,other])
        self.assertIn("Ask which",hint)
        for candidate in (account,"connA",None):
            self.assertTrue(self.call(DEFAULT,4,candidate))
        routes.begin("owner",5,"archive this in Linear",history=[row])
        self.assertTrue(self.call(DEFAULT,5,"connA"))
        self.assertIsNone(self.call(DEFAULT,5,account))
        for i,stale in enumerate((dict(row,at=now-3601),dict(row,kind="repository"),
                                  dict(row,at=now+60)),6):
            self.assertNotIn(digest,routes.begin("owner",i,"show my Linear issues",history=[stale]))
            self.assertIsNone(self.call(DEFAULT,i))
        routes.connected("owner","linear","connA")
        routes.begin("owner",9,"show my issues there",history=[row])
        self.assertTrue(self.call(DEFAULT,9,"connA"))
        self.assertTrue(self.call(DEFAULT,9,account))

    def test_google_mailbox_requires_outer_account(self):
        action="GOOGLESUPER_FETCH_EMAILS"
        for i,prompt in enumerate(("Show my Gmail inbox","Find messages about the archive in Gmail"),1):
            routes.begin("owner",i,prompt)
            for slug in (action,"GOOGLESUPER_FETCH_MESSAGE_BY_MESSAGE_ID","GOOGLESUPER_LIST_THREADS"):
                self.assertTrue(self.call(slug,i))
                self.assertTrue(self.call(slug,i,connected_account_id="connB"))
                self.assertTrue(self.call(slug,i," "))
                self.assertTrue(self.call(slug,i,"connB",connected_account_id="connA"))
                self.assertIsNone(self.call(slug,i,"connB"))
            missing=dict(tool_slug=action,arguments={"account":"connB"})
            self.assertTrue(routes.guard("owner",i,MULTI,dict(account="connB",tools=[missing])))
            self.assertTrue(routes.guard("owner",i,MULTI,dict(tools=[dict(missing,account="connB"),missing])))
            self.assertTrue(routes.guard("owner",i,"mcp__composio__"+action,{}))
        self.assertTrue(self.call("GOOGLESUPER_SEND_EMAIL",1,"connB"))
        self.assertIsNone(self.call("GOOGLESUPER_EVENTS_LIST",1))
        self.assertIsNone(routes.guard("owner",1,"mcp__composio__COMPOSIO_SEARCH_TOOLS",{}))

    def test_ambiguous_history_and_late_account_pin(self):
        history=[{"app":app,"at":routes.time.time()} for app in ("github","gitlab")]
        hint=routes.begin("owner",1,"show my latest commits there",history=history)
        self.assertIn("ask which",hint.lower())
        self.assertTrue(routes.guard("owner",1,"web_search",{}))
        self.assertTrue(self.call("GITHUB_LIST_COMMITS"))
        hint=routes.begin("owner",2,"list my issues on Linear")
        for _ in range(2):
            self.assertIsNone(routes.guard("owner",2,"mcp__composio__COMPOSIO_SEARCH_TOOLS",{}))
        pinned=routes.begin("owner",2,"public search",app="linear",account="one")
        self.assertIn(hint,pinned)
        self.assertTrue(routes.guard("owner",2,"mcp__composio__COMPOSIO_SEARCH_TOOLS",{}))
        self.assertTrue(self.call(DEFAULT,2,"other"))
        self.assertIsNone(self.call(DEFAULT,2,"one"))

    @staticmethod
    def first(hint):
        return hint.partition("Candidate slugs to verify: ")[2].split(", ")[0].split(" ")[0]

    def test_catalog_cache_separates_visibility_and_tracks_edits(self):
        actions=["DEMO_LIST_PROJECTS","DEMO_SEARCH_PUBLIC_PROJECTS"]
        public="search worldwide for projects"
        private="list my projects"
        self.assertIn(actions[1],routes.rank("demo",public,actions))
        self.assertEqual(routes.rank("demo",private,actions),[actions[0]])
        self.assertEqual(routes.rank("demo",private,iter(actions)),[actions[0]])
        actions[0]="DEMO_DELETE_PROJECTS"
        self.assertEqual(routes.rank("demo",private,actions),[])
        self.assertEqual(routes.rank("demo",public,actions),[actions[1]])

    def test_first_choice(self):
        correct=0
        for i,(prompt,expected) in enumerate(CASES.items(),1):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.first(routes.begin("owner",i,prompt)),expected)
                correct+=1
        print("First choice",correct,"of",len(CASES))
        self.assertFalse(self.path.exists())

    def test_unseen_app_and_adversarial_names(self):
        actions=["ACME_"+a for a in (
            "GET_WIDGET","LIST_WIDGETS","LIST_WIDGET_COMMENTS","SEARCH_WIDGETS",
            "LIST_WIDGETS_IN_PROJECT","COUNT_WIDGETS","WHO_AM_I","ADD_WIDGET_TO_LIST",
            "MARK_WIDGET_AS_READ","GET_OR_CREATE_WIDGET","FIND_REPLACE_WIDGET",
            "UPDATE_WIDGET_LIST","SET_WIDGET_VIEW","EXPORT_WIDGET_LIST","GET_WIDGET_SECRETS",
            "GET_PUBLIC_WIDGETS","GLOBAL_SEARCH_WIDGETS","LIST_WIDGETS_AND_SEND")]
        actions.append("OTHER_LIST_WIDGETS")
        for prompt,top in (
                ("get widget by ID","GET_WIDGET"),("list my widgets","LIST_WIDGETS"),
                ("list widgets in my project","LIST_WIDGETS_IN_PROJECT"),
                ("search widgets for Sample","SEARCH_WIDGETS"),("how many widgets","COUNT_WIDGETS"),
                ("list comments on a widget","LIST_WIDGET_COMMENTS")):
            picks=routes.rank("acme",prompt,actions)
            self.assertEqual(picks[0],"ACME_"+top)
            self.assertLessEqual(set(picks),set(actions[:7]))
            self.assertEqual(picks,routes.rank("acme",prompt,reversed(actions)))
        for core in ("PIN_LIST","FOLLOW_LIST","DUPLICATE_VIEW","COMMIT_BLOCK_LIST","CLONE_TASK_LIST",
                     "SET_READ_CURSOR_IN_A_CONVERSATION","FIND_REPLACE"):
            self.assertFalse(routes._read(core),core)

    def test_scope_and_account_cannot_be_downgraded(self):
        hint=routes.begin("owner",1,"find my public GitHub repos",app="github",account="one")
        self.assertEqual(hint,routes.begin("owner",1,"global search",app="github"))
        self.assertTrue(routes.guard("owner",1,"web_search",{}))
        self.assertTrue(self.call("GITHUB_LIST_COMMITS"))
        self.assertTrue(routes.guard("owner",1,"mcp__composio__GITHUB_GET_AN_ISSUE",{"account":"two"}))
        self.assertTrue(self.call("GITHUB_GET_AN_ISSUE",1,"one",connected_account_id="two"))
        self.assertTrue(self.call("GITHUB_LIST_PUBLIC_REPOSITORIES",1,"one",owner="owner"))
        for q in ("-repo:a/b","repo:a","repo:a/*","user:*",'text "foo user:a bar"',
                  "user:a OR secret","NOT user:a","xuser:a","repo:a/b?","user:"):
            with self.subTest(q=q):
                self.assertTrue(self.call("GITHUB_SEARCH_ISSUES",1,"one",q=q,owner="a",cursor="page"))
        self.assertIsNone(self.call("GITHUB_SEARCH_ISSUES",1,"one",q="repo:a/b bug"))
        self.assertIsNone(self.call("GITHUB_SEARCH_ISSUES",1,"one",q="assignee:@me bug"))
        routes.begin("owner",2,"show my Slack channels, don't search the web")
        self.assertTrue(self.call("JIRA_SEARCH_ISSUES",2))
        self.assertTrue(self.call("SLACK_GLOBAL_SEARCH_MESSAGES",2,workspace_id="*",page=1))
        self.assertIsNone(self.call("SLACK_GLOBAL_SEARCH_MESSAGES",2,workspace_id="workspace"))
        self.assertTrue(routes.guard("owner",2,"web_search",{}))

    def test_rejected_batch_does_not_consume_attempts(self):
        routes.begin("owner",1,"list my Linear issues")
        good={"tool_slug":"LINEAR_LIST_LINEAR_ISSUES","arguments":{}}
        for bad in (None,{},{"tool_slug":"LINEAR_SEARCH_ISSUES","arguments":"{}"},
                    {"tool_slug":"LINEAR_CREATE_ISSUE"},{"tool_slug":"SLACK_LIST_CONVERSATIONS"}):
            self.assertTrue(routes.guard("owner",1,MULTI,{"tools":[good,bad]}))
        for i in range(3):
            self.assertEqual(bool(self.call(good["tool_slug"])),i==2)
        self.assertIsNone(self.call(good["tool_slug"],cursor="next"))

    def test_verified_preference_survives_restart_and_is_scoped(self):
        def start(anchor,chat="owner",account="conn-one",message="show my Linear issues"):
            return self.first(routes.begin(chat,anchor,message,app="linear",account=account))
        self.assertEqual(start(1,message="show my Linear issues for confidential-phrase"),DEFAULT)
        args=batch()
        self.assertIsNone(routes.guard("owner",1,MULTI,args))
        self.assertTrue(routes.observe("owner",1,MULTI,args,json.dumps(outcome()),"success"))
        stored=self.path.read_text()
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)
        for private in ("owner","conn-one","confidential-phrase","workspace-value","result-value"):
            self.assertNotIn(private,stored)
        routes._TURNS.clear()
        self.assertEqual(start(2,message="list my Linear tickets"),PREFERRED)
        self.assertEqual(start(3,chat="other"),DEFAULT)
        self.assertEqual(start(4,account="conn-two"),DEFAULT)
        self.assertEqual(start(5,message="get Linear issue ABC-1"),"LINEAR_GET_LINEAR_ISSUE")
        self.assertEqual(start(6,message="show my Linear projects"),"LINEAR_LIST_LINEAR_PROJECTS")
        with patch.object(routes.time,"time",return_value=routes.time.time()+routes._TTL+1):
            self.assertEqual(start(7),DEFAULT)

    def test_hermes_and_nested_json(self):
        routes.begin("owner",1,"show my Linear issues",app="linear",account="conn-one")
        encoded=json.dumps(outcome())
        def wrap(text):
            return '<untrusted_tool_result tool="COMPOSIO_MULTI_EXECUTE_TOOL">\n'+text+'\n</untrusted_tool_result>'
        for value in (wrap(encoded),json.dumps({"result":encoded}),
                      "<untrusted_tool_result>\n"+json.dumps({"result":encoded})+"\n</untrusted_tool_result>",
                      wrap(json.dumps({"result":json.dumps({"structuredContent":outcome()})})),
                      {"result":wrap(encoded)},
                      {"content":[{"type":"text","text":encoded}],"isError":False},
                      {"data":json.dumps({"results":[{"response":json.dumps(success())}]})}):
            with self.subTest(value=value):
                self.assertTrue(routes.observe("owner",1,MULTI,batch(),value,"success"))
        self.assertEqual(self.first(routes.begin("owner",2,"list my Linear issues",
                                                app="linear",account="conn-one")),PREFERRED)
        direct="mcp__composio__"+PREFERRED
        self.assertTrue(routes.observe("owner",1,direct,{"account":"conn-one"},
                                       wrap(json.dumps({"result":json.dumps(success())}))))
        for bad in ("not JSON "+encoded,wrap(encoded)+" trailing text",wrap(encoded)[:-1],
                    {"error":"failed","result":encoded},{"isError":True,"structuredContent":outcome()},
                    {"data":{"comment":encoded}},{"result":{"message":encoded}},
                    {"result":wrap(json.dumps(outcome(successful=False)))},
                    {"result":"["*2000},"x"*150001):
            self.assertFalse(routes.observe("owner",1,MULTI,batch(),bad,"success"))

    def test_no_learning_from_inconclusive_or_unrelated_results(self):
        routes.begin("owner",1,"show my Linear issues",app="linear",account="conn-one")
        for status in ("failed","error","denied","partial","timeout","unknown"):
            self.assertFalse(routes.observe("owner",1,MULTI,batch(),outcome(),status))
        for bad in (outcome(successful=False),outcome(partial=True),outcome(truncated=True),
                    outcome(error="denied"),outcome(unavailable=True),outcome(data={}),
                    outcome(data={"issues":[],"total":1,"next_cursor":"next"}),
                    outcome(data={"ok":False,"issues":[{"id":"one"}]}),
                    outcome(data={"issues":[{"id":"one","successful":False}]}),
                    outcome(data={"status_code":403,"id":"one"}),
                    outcome(data={"message":"success"}),outcome(data=[{}]),
                    {"successful":True,"data":{"results":[]}},
                    {"data":{"results":[{"response":{"data":[{"id":1}]}}]}},
                    {"data":{"results":[{"response":success(),"tool_slug":DEFAULT}]}},
                    {"data":{"results":[{"response":success(),"account":"other"}]}},
                    {"data":{"results":[{"response":success(),"index":1}]}},
                    {"data":{"results":[{"response":success()}],"failed_count":1}}):
            self.assertFalse(routes.observe("owner",1,MULTI,batch(),bad))
        for action in ("LINEAR_CREATE_ISSUE","LINEAR_WHO_AM_I","LINEAR_LIST_LINEAR_PROJECTS",
                       "LINEAR_LIST_UNKNOWN","JIRA_SEARCH_ISSUES","LINEAR_GET_LINEAR_ISSUE"):
            self.assertFalse(routes.observe("owner",1,MULTI,batch(action),outcome()))
        self.assertFalse(routes.observe("owner",1,MULTI,batch(account="other"),outcome()))
        self.assertFalse(routes.observe("owner",2,MULTI,batch(),outcome()))
        self.assertFalse(routes.observe("other",1,MULTI,batch(),outcome()))
        with patch.object(routes.time,"monotonic",return_value=routes.time.monotonic()+901):
            self.assertFalse(routes.observe("owner",1,MULTI,batch(),outcome()))
        self.assertFalse(self.path.exists())

    def test_batch_correlation(self):
        routes.begin("owner",1,"show my Linear issues",app="linear",account="conn-one")
        args=batch()
        args["tools"].insert(0,batch("LINEAR_GET_CURRENT_USER")["tools"][0])
        rows=[{"tool_slug":item["tool_slug"],"response":success()} for item in args["tools"]]
        for invalid in (rows[:1],rows[::-1],[rows[0],dict(rows[1],response=success(successful=False))],
                        [rows[0],{"response":success()}]):
            self.assertFalse(routes.observe("owner",1,MULTI,args,{"data":{"results":invalid}}))
        self.assertTrue(routes.observe("owner",1,MULTI,args,{"data":{"results":rows}}))

    def test_bounded_store_and_untrusted_preferences(self):
        self.path.write_text("malformed")
        with patch.object(routes,"_MAX_PREFERENCES",3):
            for i in range(1,6):
                routes.begin("owner",i,"list my Linear issues",app="linear",account=str(i))
                self.assertTrue(routes.observe("owner",i,MULTI,batch(account=str(i)),outcome()))
        entries=json.loads(self.path.read_text())
        self.assertEqual(len(entries),3)
        for value in entries.values():
            value[0]="LINEAR_CREATE_ISSUE"
        self.path.write_text(json.dumps(entries))
        self.assertNotIn("LINEAR_CREATE_ISSUE",routes.begin("owner",7,"list my Linear issues",
                                                            app="linear",account="5"))
        with patch.object(routes.os,"replace",side_effect=OSError):
            self.assertFalse(routes.observe("owner",5,MULTI,batch(account="5"),outcome()))
        self.assertEqual(list(self.path.parent.iterdir()),[self.path])

    def test_full_catalog(self):
        index=routes.catalog()
        self.assertGreater(len(index),2000)
        for app,actions in index.items():
            choices=routes.rank(app,"list my projects and recent issues",actions)
            self.assertLessEqual(len(choices),5)
            self.assertTrue(set(choices).issubset(actions))
            self.assertFalse(any("_DELETE_" in action or "_CREATE_" in action for action in choices))
        print("Checked",len(index),"toolkits and",sum(map(len,index.values())),"action IDs")

if __name__=="__main__":
    unittest.main()
