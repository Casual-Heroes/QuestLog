import json
from http.client import IncompleteRead
from pathlib import Path
import tempfile
import unittest

from jsonschema import Draft202012Validator
from .state import Journal, Halt
from .transport import Client, V1


class Response:
    headers = {}

    def __init__(self, raw=None, error=None):
        self.raw = raw
        self.error = error
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def read(self, limit):
        assert limit == 65537
        if self.error:
            raise self.error
        return self.raw


class Opener:
    def __init__(self, response):
        self.response = response
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        return self.response


class Signer:
    def sign(self, message):
        return b'x' * 64


class RecoveryTests(unittest.TestCase):
    def client(self, journal, opener):
        # Exercise the real signed request/response and durable operation path.
        # No network, worker process, owner credentials or authority are used.
        c = Client.__new__(Client)
        c.profile = {'worker_id': '00000000-0000-4000-8000-000000000001'}
        c.signer = Signer()
        c.journal = journal
        c.opener = opener
        c.validators = {V1: Draft202012Validator({
            'type': 'object', 'additionalProperties': False,
            'required': ['version', 'task'],
            'properties': {'version': {'const': V1}, 'task': {'type': 'null'}},
        })}
        return c

    def test_truncated_claim_recovers_same_operation_after_process_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'execution.sqlite3'
            first_response = Response(error=IncompleteRead(b'partial-response-never-authority', 100))
            first = Opener(first_response)
            journal = Journal(path)
            try:
                with self.assertRaisesRegex(Halt, '^dispatcher_offline_reconcile$'):
                    self.client(journal, first).call('durable-claim', 'claim', {})
            finally:
                journal.close()
            self.assertTrue(first_response.closed)
            second = Opener(Response(json.dumps({'version': V1, 'task': None}).encode()))
            journal = Journal(path)
            try:
                result, expiry = self.client(journal, second).call('durable-claim', 'claim', {})
            finally:
                journal.close()
            self.assertIsNone(result['task'])
            self.assertIsNone(expiry)
            self.assertEqual(first.requests[0].data, second.requests[0].data)
            self.assertNotEqual(first.requests[0].headers['X-questlog-request-id'],
                                second.requests[0].headers['X-questlog-request-id'])

    def test_complete_oversized_response_remains_a_hard_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = Journal(Path(directory) / 'journal.sqlite3')
            try:
                with self.assertRaisesRegex(Halt, '^reply_size$'):
                    self.client(journal, Opener(Response(b'x' * 65537))).call('oversized', 'claim', {})
            finally:
                journal.close()

    def test_connection_reset_before_response_is_a_transport_failure(self):
        class ResetOpener:
            def open(self, request, timeout):
                raise ConnectionResetError()
        with tempfile.TemporaryDirectory() as directory:
            journal = Journal(Path(directory) / 'journal.sqlite3')
            try:
                with self.assertRaisesRegex(Halt, '^dispatcher_offline_reconcile$'):
                    self.client(journal, ResetOpener()).call('reset-open', 'claim', {})
            finally:
                journal.close()

    def test_connection_reset_and_timeout_during_read_never_accept_partial_data(self):
        for error in (ConnectionResetError(), TimeoutError()):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as directory:
                journal = Journal(Path(directory) / 'journal.sqlite3')
                response = Response(error=error)
                try:
                    with self.assertRaisesRegex(Halt, '^dispatcher_offline_reconcile$'):
                        self.client(journal, Opener(response)).call('reset-read', 'claim', {})
                    self.assertTrue(response.closed)
                finally:
                    journal.close()

    def test_complete_invalid_json_is_not_reclassified_as_transient(self):
        with tempfile.TemporaryDirectory() as directory:
            journal = Journal(Path(directory) / 'journal.sqlite3')
            try:
                with self.assertRaises(json.JSONDecodeError) as raised:
                    self.client(journal, Opener(Response(b'not-json'))).call('invalid', 'claim', {})
                self.assertNotEqual(str(raised.exception), 'dispatcher_offline_reconcile')
            finally:
                journal.close()

    def test_valid_json_with_invalid_contract_is_not_accepted_or_retried(self):
        from jsonschema import ValidationError
        with tempfile.TemporaryDirectory() as directory:
            journal = Journal(Path(directory) / 'journal.sqlite3')
            try:
                raw = json.dumps({'version': V1, 'task': {'unauthorized': True}}).encode()
                with self.assertRaises(ValidationError):
                    self.client(journal, Opener(Response(raw))).call('bad-contract', 'claim', {})
            finally:
                journal.close()
