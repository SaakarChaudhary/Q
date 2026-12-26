"""Offline checks for the hourly reader, including the provider call budget."""
import io
import json
import sys
import unittest
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hermes/plugins/jarvis-work"))
import connected
import google_super
from google_super import GoogleSuper

WINDOW = ('2026-12-24T00:00:00+00:00', '2026-12-25T00:00:00+00:00')


def http_error(status, **headers):
    return HTTPError('https://example.invalid', status, 'synthetic', headers, io.BytesIO())


def result(data):
    return {'data': {'results': [{'response': {'successful': True, 'data': data}}]}}


def page_response(data, *, missing=0):
    message = {'id': 1, 'result': {'structuredContent': result(data)}}
    raw = ('data: ' + json.dumps(message) + '\n\n').encode()
    response = io.BytesIO(raw)
    response.headers = {'Content-Length': str(len(raw) + missing)}
    return response


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.client = GoogleSuper.__new__(GoogleSuper)
        self.client.accounts = ['a']
        self.client.session = 'offline'
        self.client._profile_cache = None
        self.client.call = Mock()
        sleep = patch('time.sleep')
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def test_sse_first_matching_result(self):
        self.client.url = "offline"
        self.client.headers = {}
        raw = ('event: message\r\ndata: {"id":2,"result":0}\r\n'
               'data: {"id":1,"result":42}\n\ndata: invalid')
        with patch.object(google_super, "read_url", return_value=({},raw)):
            self.assertEqual(self.client.rpc("test", {}), 42)

    def test_attachment_limit_still_checks_trailing_parts(self):
        parts = [dict(filename=str(i), body={"attachmentId":"a","size":i}) for i in range(25)]
        data = {"payload":{"parts":[{"parts":parts[:10]}, *parts[10:]]}}
        self.assertEqual(connected.compact(data)[0]["attachments"],
                         [[str(i),None,i] for i in range(20)])
        data["payload"]["parts"].append(None)
        with self.assertRaises(AttributeError):
            connected.compact(data)

    def test_healthy_and_transient_reads(self):
        data = {'messages': [{'messageId': 'm'}]}
        for error in (None, http_error(408), http_error(429), http_error(500),
                      http_error(502), http_error(503), http_error(504),
                      TimeoutError(), URLError(ConnectionResetError()), IncompleteRead(b'')):
            with self.subTest(error=error):
                self.client.call.reset_mock()
                self.client.call.side_effect = ([error] if error else []) + [result(data)]
                self.assertEqual(self.client.run('a', 'FETCH_EMAILS', page_token='p'), data)
                calls = self.client.call.call_args_list
                self.assertEqual(len(calls), 2 if error else 1)
                self.assertEqual(calls[0], calls[-1])

    def test_retry_budget_and_permanent_errors(self):
        for status, attempts in ((400, 1), (401, 1), (403, 1), (404, 1), (503, 2)):
            with self.subTest(status=status):
                self.client.call.reset_mock()
                self.client.call.side_effect = http_error(status)
                self.addCleanup(self.client.call.side_effect.close)
                with self.assertRaises(HTTPError):
                    self.client.address('a')
                self.assertEqual(self.client.call.call_count, attempts)
        self.sleep.assert_called_once()

    def test_long_retry_after_is_deferred(self):
        error = http_error(429, **{'Retry-After': '60'})
        self.addCleanup(error.close)
        self.client.call.side_effect = error
        with self.assertRaises(HTTPError):
            self.client.address('a')
        self.client.call.assert_called_once()
        self.sleep.assert_not_called()

    def test_screening_batch_keeps_each_request_and_rejects_missing_results(self):
        self.client._profile_cache = {}
        self.client.accounts = ['a', 'b']
        requests = [('a', {}), ('b', {})]
        self.client.call.return_value = result({'messages': []})
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            self.client.multi('GOOGLESUPER_FETCH_EMAILS', iter(requests))
        self.client.call.assert_called_once()
        self.assertEqual([t['account'] for t in self.client.call.call_args.args[1]['tools']],
                         ['a', 'b'])

    def test_failed_profile_does_not_hide_other_accounts(self):
        self.client._profile_cache = {}
        self.client.accounts = ['a', 'b']
        def profile(name, params):
            if params['tools'][0]['account'] == 'b':
                raise TimeoutError()
            return result({'emailAddress': 'a@example.org'})
        self.client.call.side_effect = profile
        with patch.object(connected, 'google', return_value=self.client):
            accounts = connected.google_accounts()['accounts']
        self.assertEqual(accounts, [{'account': 'a', 'address': 'a@example.org'}, {'unavailable': True}])
        self.assertEqual(self.client.call.call_count, 3)
        self.sleep.assert_called_once()

    def test_short_http_body_retries_only_the_affected_page(self):
        del self.client.call
        self.client.url, self.client.headers = 'https://example.invalid', {}
        responses = [page_response({'event': {'items': []}, 'nextPageToken': 'p'}),
                     page_response({'items': []}, missing=10),
                     page_response({'items': [{'id': 'last'}]})]
        with patch.object(google_super, 'urlopen', side_effect=responses) as opened:
            page = connected.primary_calendar_window(self.client, 'a', WINDOW)
        self.assertEqual(page, {'events': [{'id': 'last'}], 'partial': False})
        tools = [json.loads(c.args[0].data)['params']['arguments']['tools'][0]
                 for c in opened.call_args_list]
        self.assertEqual([t['arguments'].get('pageToken') for t in tools], [None, 'p', 'p'])
        self.assertEqual(tools[1], tools[2])

    def test_writes_and_unknown_tools_are_single_attempt(self):
        for slug in ('SEND_EMAIL', 'PATCH_EVENT', 'CREATE_EVENT', 'GET_UNKNOWN'):
            with self.subTest(slug=slug):
                self.client.call.reset_mock()
                self.client.call.side_effect = http_error(503)
                self.addCleanup(self.client.call.side_effect.close)
                with self.assertRaises(HTTPError):
                    self.client.run('a', slug)
                self.client.call.assert_called_once()
        self.sleep.assert_not_called()

    def test_bad_profiles_are_not_cached_and_cached_clients_cannot_write(self):
        self.client._profile_cache = {}
        self.client.call.side_effect = [result({'emailAddress': None}),
                                        result({'emailAddress': 'A@example.org'})]
        with self.assertRaises(ValueError):
            self.client.address('a')
        self.assertEqual(self.client.address('a'), 'a@example.org')
        self.assertEqual(self.client.address('a'), 'a@example.org')
        for slug in ('SEND_EMAIL', 'CREATE_EVENT', 'PATCH_EVENT'):
            with self.assertRaisesRegex(ValueError, 'read-only'):
                self.client.run('a', slug)
        self.assertEqual(self.client.call.call_count, 2)

    @patch.object(connected, '_google_class')
    def test_send_uses_fresh_identity_and_retries_only_the_receipt(self, factory):
        cached = Client(cache_profiles=True)
        factory.return_value = Mock(side_effect=[cached, self.client])
        address = 'a@example.org'
        action = dict(account=address, to='b@example.org', subject='Example', body='Text')
        message = dict(messageId='ref', labelIds=['SENT'], to=action['to'],
                       subject=action['subject'], messageText=action['body'])
        self.client.call.side_effect = [result({'emailAddress': address}), result({'id': 'ref'}),
                                        http_error(503), result(message)]
        with connected.screening_reads():
            connected.mailbox(address)
            self.assertEqual(connected.send(action), 'ref')
            self.assertIs(connected.google(), cached)
        self.assertEqual([c.args[1]['tools'][0]['tool_slug'] for c in self.client.call.call_args_list],
                         ['GOOGLESUPER_GET_PROFILE', 'GOOGLESUPER_SEND_EMAIL',
                          'GOOGLESUPER_FETCH_MESSAGE_BY_MESSAGE_ID',
                          'GOOGLESUPER_FETCH_MESSAGE_BY_MESSAGE_ID'])

    @patch.object(connected, '_google_class')
    def test_calendar_write_rechecks_identity_and_does_not_replay(self, factory):
        cached = Client(cache_profiles=True)
        factory.return_value = Mock(side_effect=[cached, self.client])
        address = 'a@example.org'
        self.client.call.side_effect = [result({'emailAddress': address}),
                                        result({'id': address}), TimeoutError()]
        changes = dict(start=WINDOW[0], end=WINDOW[1])
        with connected.screening_reads():
            connected.mailbox(address)
            with self.assertRaises(TimeoutError):
                connected.google_calendar(address, 'abcd', changes)
            self.assertIs(connected.google(), cached)
        self.assertEqual([c.args[1]['tools'][0]['tool_slug'] for c in self.client.call.call_args_list],
                         ['GOOGLESUPER_GET_PROFILE', 'GOOGLESUPER_GET_CALENDAR',
                          'GOOGLESUPER_PATCH_EVENT'])
        self.sleep.assert_not_called()

    def test_malformed_success_is_not_an_empty_inbox(self):
        for output in ({'data': {'results': []}}, result(None), result({}),
                       result({'messages': {}}), result({'messages': [None]}),
                       result({'messages': [{}]}), result({'messages': [], 'partial': True}),
                       result({'messages': [], 'nextPageToken': False})):
            with self.subTest(output=output):
                self.client.call.reset_mock()
                self.client.call.return_value = output
                with self.assertRaises(ValueError):
                    self.client.run('a', 'FETCH_EMAILS')
                self.client.call.assert_called_once()

    def test_preview_without_id_is_formattable_but_not_a_provider_read(self):
        preview = {'subject': 'Update', 'preview': {'body': 'Preview text'}, 'messageText': 'x' * 1700}
        small = connected.compact(preview)[0]
        self.assertEqual(small['preview'], 'Preview text')
        self.assertTrue(small['truncated'])
        self.assertFalse(connected.compact(preview, full_message=True)[0]['truncated'])
        self.client.call.return_value = result(preview)
        with self.assertRaises(ValueError):
            connected.read(self.client, 'a', 'm', thread=False)

    def test_incomplete_threads_and_exports(self):
        for data in (None, {}, {'messages': []}, {'messages': [None]}, {'messages': [{}]},
                     {'messageId': 'm', 'nextPageToken': 'more'},
                     {'messageId': 'm', 'truncated': True}):
            with self.subTest(data=data):
                self.client.call.return_value = result(data)
                with self.assertRaises(ValueError):
                    connected.read(self.client, 'a', 't')
        output = result(None)
        del output['data']['results'][0]['response']['data']
        output['data']['remote_file_info'] = {'file_path': '/mnt/files/mex/response.json'}
        message = {'messageId': 'm', 'threadId': 't', 'messageText': 'text'}
        compact = connected.compact({'messages': [message]})
        self.client.call.side_effect = [output, {'data': {'stdout': '[]'}},
                                        output, {'data': {'stdout': json.dumps(compact)}}]
        with self.assertRaises(ValueError):
            connected.read(self.client, 'a', 't')
        self.assertEqual(connected.read(self.client, 'a', 't'), compact)

    def test_oversized_response_does_not_become_a_valid_prefix(self):
        raw = io.BytesIO(b'{}' + b' ' * 1_999_999)
        raw.headers = {}
        with patch.object(google_super, 'urlopen', return_value=raw) as opened:
            with self.assertRaises(ValueError):
                google_super.read_url('https://example.invalid')
        opened.assert_called_once()


class Client(GoogleSuper):
    def __init__(self, *, cache_profiles=False):
        self.accounts = ['a', 'b']
        self._profile_cache = {} if cache_profiles else None
        self.calls = []

    def run(self, acct, slug, **args):
        self.calls.append((acct, slug))
        if slug == 'GET_PROFILE':
            return {'emailAddress': acct + '@example.org'}
        if slug == 'EVENTS_LIST':
            assert args['calendarId'] == 'primary'
            if 'pageToken' in args:
                return {'items': [{'id': 'second'}]}
            return {'items': [], 'nextPageToken': 'next'}
        if slug == 'GET_CALENDAR':
            return {'id': acct + '@example.org'}
        raise AssertionError(slug)


class ScreeningTest(unittest.TestCase):
    def test_shared_loader_and_uncached_default(self):
        cls = connected._google_class()
        discovery = {'data': {'session': {'id': 'offline'}, 'toolkit_connection_statuses': [
            {'toolkit': 'googlesuper', 'accounts': [{'id': 'a', 'status': 'ACTIVE'}]}]}}
        profile = result({'emailAddress': 'a@example.org'})
        def reply(data):
            return {}, json.dumps({'id': 1, 'result': {'content': [{'text': json.dumps(data)}]}})
        transport = Mock(side_effect=[reply({}), ({}, ''), reply(discovery),
                                      reply(profile), reply(profile)])
        config = 'COMPOSIO_MCP_URL=https://example.invalid\nCOMPOSIO_API_KEY=offline'
        with patch.object(Path, 'read_text', return_value=config), \
                patch.dict(cls.rpc.__globals__, read_url=transport):
            client = cls('synthetic')
            self.assertEqual(client.select('a@example.org'), 'a')
            self.assertEqual(client.select('a@example.org'), 'a')
        self.assertEqual(transport.call_count, 5)

    @patch.object(connected, '_google_class', return_value=Client)
    def test_scoped_reads(self, factory):
        window=WINDOW
        with connected.screening_reads():
            client = connected.google()
            for acct in client.accounts:
                self.assertFalse(connected.primary_calendar_window(client,acct,window)['partial'])
            self.assertEqual(client.calls, [(a,'EVENTS_LIST') for a in client.accounts for _ in range(2)])
            for _ in range(2):
                _, acct = connected.mailbox('a@example.org')
                self.assertEqual(acct, 'a')
            self.assertEqual(client.calls.count(('a','GET_PROFILE')),1)
            self.assertEqual(client.calls.count(('b','GET_PROFILE')),1)
            factory.assert_called_once()
        with connected.screening_reads():
            self.assertIsNot(client, connected.google())
        outside = connected.google()
        self.assertIsNone(outside._profile_cache)
        with self.assertRaisesRegex(ValueError,'identity mismatch'):
            connected.calendar_on(outside,'a','b@example.org',None,window=window)
        self.assertEqual(outside.calls,[('a','GET_CALENDAR')])

    def test_malformed_calendar_pages_never_report_complete(self):
        for data in (None, {}, {'event': None}, {'items': 'oops'}, {'items': {}},
                     {'items': [None]}, {'items': [{}]}, {'items': [{'id': ' '}]},
                     {'items': [], 'nextPageToken': 0}, {'items': [], 'nextPageToken': ' '}):
            with self.subTest(data=data):
                client = Mock()
                client.run.return_value = data
                with self.assertRaises(ValueError):
                    connected.primary_calendar_window(client, 'a', WINDOW)
                client.run.assert_called_once()

    def test_calendar_cycle_and_page_budget(self):
        for tokens in (['x', 'x'], ['x', 'y', 'x'], list('abcde')):
            with self.subTest(tokens=tokens):
                client = Mock()
                client.run.side_effect = [
                    {'event_data': {'items': [{'id': str(i)}], 'nextPageToken': token}}
                    for i, token in enumerate(tokens)]
                page = connected.primary_calendar_window(client, 'a', WINDOW)
                self.assertTrue(page['partial'])
                self.assertEqual(len(page['events']), len(tokens))
                self.assertEqual([c.kwargs.get('pageToken') for c in client.run.call_args_list],
                                 [None] + tokens[:-1])

    def test_overlap_and_explicit_truncation_stay_partial(self):
        client = Mock()
        event = {'id': 'one'}
        client.run.side_effect = [
            {'items': [event], 'nextPageToken': 'next'}, {'items': [event]},
            {'event_data': {'items': [event], 'truncated': True}}]
        for _ in range(2):
            self.assertEqual(connected.primary_calendar_window(client, 'a', WINDOW),
                             {'events': [event], 'partial': True})
        self.assertEqual(client.run.call_count, 3)


if __name__ == '__main__':
    unittest.main()
