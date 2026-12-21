"""Access log severity, stream routing, noise reduction and parameter safety."""
import io
import logging
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.http_logging import configure_http_logging


class HttpLoggingTests(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger('werkzeug')
        original = (self.logger.handlers[:], self.logger.filters[:], self.logger.level, self.logger.propagate)
        def restore():
            self.logger.handlers[:], self.logger.filters[:], self.logger.level, self.logger.propagate = original
        self.addCleanup(restore)
        self.out, self.err = io.StringIO(), io.StringIO()
        for target, value in (('sys.stdout', self.out), ('sys.stderr', self.err)):
            mocker = patch(target, value)
            mocker.start()
            self.addCleanup(mocker.stop)
        self.environment = patch.dict('os.environ', {'LOG_STATIC_REQUESTS': '0'})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        configure_http_logging()

    def access(self, target='/api/stores', status=200):
        self.logger.info('127.0.0.1 - - [23/Oct/2026 15:18:19] "%s" %s -',
                         f'GET {target} HTTP/1.1', status)

    def test_success_is_info_on_stdout_without_error_output(self):
        self.access()
        self.assertIn('INFO', self.out.getvalue())
        self.assertIn('GET    /api/stores  200', self.out.getvalue())
        self.assertEqual('', self.err.getvalue())
        self.assertNotIn('127.0.0.1 - -', self.out.getvalue())

    def test_client_errors_and_server_errors_keep_distinct_severity(self):
        self.access('/api/missing', 404)
        self.access('/api/failure', 500)
        self.assertEqual('', self.out.getvalue())
        self.assertIn('WARNING GET    /api/missing  404', self.err.getvalue())
        self.assertIn('ERROR   GET    /api/failure  500', self.err.getvalue())

    def test_static_success_is_hidden_but_static_failures_remain(self):
        for status in (200, 304):
            self.access('/js/app.js?v=1', status)
        self.assertEqual('', self.out.getvalue())
        self.access('/js/missing.js', 404)
        self.assertIn('/js/missing.js', self.err.getvalue())

    def test_static_requests_can_be_enabled_for_debugging(self):
        with patch.dict('os.environ', {'LOG_STATIC_REQUESTS': '1'}):
            configure_http_logging()
        self.access('/vendor/font.woff2', 200)
        self.assertIn('/vendor/font.woff2', self.out.getvalue())

    def test_empty_queries_are_removed_and_sensitive_values_redacted(self):
        self.access('/api/test?authStatus=&storeId=all&password=do-not-print&api_key=hidden&zero=0&off=false&tag=a&tag=b')
        value = self.out.getvalue()
        self.assertNotIn('authStatus', value)
        self.assertNotIn('do-not-print', value)
        self.assertNotIn('hidden', value)
        for expected in ('storeId=all', 'zero=0', 'off=false', 'tag=a&tag=b'):
            self.assertIn(expected, value)

    def test_ansi_codes_are_removed_and_reconfigure_does_not_duplicate_logs(self):
        configure_http_logging()
        self.logger.info('127.0.0.1 - - [now] "\x1b[31mGET /api/stores HTTP/1.1\x1b[0m" 200 -')
        self.assertNotIn('\x1b', self.out.getvalue())
        self.assertEqual(1, self.out.getvalue().count('/api/stores'))

    def test_non_access_errors_and_tracebacks_are_preserved(self):
        try:
            raise RuntimeError('example failure')
        except RuntimeError:
            self.logger.exception('Server exception')
        self.assertIn('Server exception', self.err.getvalue())
        self.assertIn('RuntimeError: example failure', self.err.getvalue())
        self.assertEqual('', self.out.getvalue())

    def test_malformed_target_cannot_break_response_logging(self):
        self.access('http://[broken', 400)
        self.assertIn('<invalid-target>', self.err.getvalue())


if __name__ == '__main__':
    unittest.main()
