"""External quotes and scheduler integration use isolated SQLite and mocked HTTP."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from config import Config
from services import exchange_rate_sync_service as sync
from services import scheduler_service as scheduler
from services.exchange_rate_service import get_settings, update_rate
from services.task_cancellation import TaskCancelled, cancellation_scope


def response(payload=None, status=200, headers=None):
    return Mock(status_code=status, headers=headers or {}, json=Mock(return_value=payload))


def quote(rate='13.12345678'):
    return {'code': 200, 'from': 'CNY', 'to': 'RUB', 'money': '10',
            'rate': rate, 'result': 131.2345678}


class ExchangeRateSyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        for patcher in (patch.object(db, 'DB_PATH', str(Path(directory.name) / 'rate.db')),
                        patch.object(scheduler, '_scheduler', None),
                        patch.object(scheduler, '_active_executions', {}),
                        patch.object(Config, 'EXCHANGE_RATE_API_ID', 'test-id'),
                        patch.object(Config, 'EXCHANGE_RATE_API_KEY', 'test-secret')):
            patcher.start()
            self.addCleanup(patcher.stop)
        db.init_db()
        self.http = patch.object(sync.requests, 'get').start()
        self.addCleanup(patch.stopall)
        self.real_wait = sync._wait_before_retry
        self.wait = patch.object(sync, '_wait_before_retry').start()

    def test_success_uses_unit_rate_rounds_and_persists(self):
        before = get_settings()
        reply = response(quote())
        self.http.return_value = reply
        result = sync.sync_exchange_rate()
        self.assertEqual(13.123457, result['rate'])
        self.assertEqual(before['revision'] + 1, result['revision'])
        self.assertEqual(result['rate'], get_settings()['rate'])
        self.http.assert_called_once_with(sync.API_URL, params={
            'id': 'test-id', 'key': 'test-secret', 'from': 'CNY', 'to': 'RUB', 'money': 1,
        }, timeout=(5, 20))
        self.wait.assert_not_called()
        reply.close.assert_called_once()
        db.init_db()
        self.assertEqual(result['rate'], get_settings()['rate'])

    def test_http_and_payload_limits_back_off_then_succeed(self):
        self.http.side_effect = [response(status=429),
                                 response({'code': 400, 'msg': '请求过于频繁，请稍后再试'}),
                                 response(quote('13'))]
        sync.sync_exchange_rate()
        self.assertEqual(13, get_settings()['rate'])
        self.assertEqual([60, 120], [call.args[0] for call in self.wait.call_args_list])
        self.assertEqual(3, self.http.call_count)

    def test_timeouts_stop_after_three_attempts_preserve_rate_and_hide_key(self):
        before = get_settings()
        self.http.side_effect = requests.Timeout('https://example/?key=test-secret')
        with self.assertRaisesRegex(RuntimeError, '已保留原汇率') as caught:
            sync.sync_exchange_rate()
        self.assertNotIn('test-secret', str(caught.exception))
        self.assertEqual(3, self.http.call_count)
        self.assertEqual(before, get_settings())

    def test_retry_after_takes_precedence_over_backoff(self):
        self.http.side_effect = [response(status=429, headers={'Retry-After': '180'}), response(quote())]
        sync.sync_exchange_rate()
        self.wait.assert_called_once_with(180)

    def test_long_retry_after_defers_until_next_run(self):
        before = get_settings()
        self.http.return_value = response(status=429, headers={'Retry-After': '3600'})
        with self.assertRaisesRegex(RuntimeError, '下次执行'):
            sync.sync_exchange_rate()
        self.wait.assert_not_called()
        self.http.assert_called_once()
        self.assertEqual(before, get_settings())

    def test_retry_after_http_date_and_invalid_header(self):
        later = datetime.now(timezone.utc) + timedelta(seconds=180)
        seconds = sync._retry_after(response(headers={'Retry-After': format_datetime(later)}))
        self.assertTrue(178 < seconds <= 180)
        for value in ('invalid', '-1', 'NaN', 'Infinity', ''):
            self.assertEqual(0, sync._retry_after(response(headers={'Retry-After': value})))

    def test_temporary_server_and_json_errors_retry(self):
        invalid = response()
        invalid.json.side_effect = ValueError('not JSON')
        self.http.side_effect = [response(status=503), invalid, response(quote())]
        sync.sync_exchange_rate()
        self.assertEqual(3, self.http.call_count)
        self.assertEqual(2, self.wait.call_count)

    def test_invalid_quotes_and_credentials_do_not_write_or_retry(self):
        before = get_settings()
        payloads = [None, [], {'code': 400, 'msg': '通讯秘钥错误。'},
                    {**quote(), 'from': 'RUB', 'to': 'CNY'},
                    {**quote(), 'rate': None}]
        payloads.extend(quote(rate) for rate in (True, 0, -1, 'nan', 'inf', '1000001', '0.00000001'))
        for payload in payloads:
            with self.subTest(payload=payload):
                self.http.reset_mock()
                self.http.return_value = response(payload)
                with self.assertRaises(RuntimeError):
                    sync.sync_exchange_rate()
                self.http.assert_called_once()
                self.assertEqual(before, get_settings())
        self.wait.assert_not_called()

    def test_missing_credentials_prevent_network_request(self):
        with patch.object(Config, 'EXCHANGE_RATE_API_KEY', ''):
            with self.assertRaisesRegex(ValueError, 'EXCHANGE_RATE_API_KEY'):
                sync.sync_exchange_rate()
        self.http.assert_not_called()

    def test_manual_edit_during_query_is_not_overwritten(self):
        def concurrent_edit(*args, **kwargs):
            update_rate(14)
            return response(quote('13'))
        self.http.side_effect = concurrent_edit
        with self.assertRaisesRegex(ValueError, '汇率已被更新'):
            sync.sync_exchange_rate()
        self.assertEqual(14, get_settings()['rate'])
        self.wait.assert_not_called()

    def test_unchanged_quote_does_not_invalidate_calculations(self):
        before = get_settings()
        self.http.return_value = response(quote(str(before['rate'])))
        sync.sync_exchange_rate()
        self.assertEqual(before, get_settings())

    def test_stop_after_http_response_prevents_write(self):
        before = get_settings()
        event = threading.Event()
        def stop(*args, **kwargs):
            event.set()
            return response(quote())
        self.http.side_effect = stop
        with cancellation_scope(event), self.assertRaises(TaskCancelled):
            sync.sync_exchange_rate()
        self.http.assert_called_once()
        self.assertEqual(before, get_settings())

    def test_retry_wait_can_be_stopped_without_another_request(self):
        before = get_settings()
        self.http.return_value = response(status=429)
        event = threading.Event()
        # Event.wait triggers a simulated user stop during the real backoff code.
        self.wait.side_effect = self.real_wait
        with patch.object(event, 'wait', side_effect=lambda seconds: event.set()), cancellation_scope(event):
            with self.assertRaises(TaskCancelled):
                sync.sync_exchange_rate()
        self.http.assert_called_once()
        self.assertEqual(before, get_settings())

    def test_default_disabled_and_user_schedule_survive_bootstrap(self):
        spec = scheduler.JOB_REGISTRY['exchange_rate_sync']
        self.assertFalse(spec['default_enabled'])
        self.assertFalse(scheduler._get_config('exchange_rate_sync')['enabled'])
        scheduler._ensure_config_rows()
        job = next(job for job in scheduler.get_jobs() if job['job_id'] == 'exchange_rate_sync')
        self.assertFalse(job['enabled'])
        self.assertEqual('0 9 * * *', job['cron'])
        scheduler.resume_job('exchange_rate_sync')
        scheduler.update_schedule('exchange_rate_sync', '0 10 * * *')
        scheduler._ensure_config_rows()
        self.assertTrue(scheduler._get_config('exchange_rate_sync')['enabled'])
        self.assertEqual('0 10 * * *', scheduler._get_config('exchange_rate_sync')['cron'])
        self.http.assert_not_called()

    def test_scheduler_does_not_register_disabled_quote_job(self):
        with patch.object(scheduler, 'BackgroundScheduler') as factory:
            scheduler.init_scheduler()
        ids = [call.kwargs['id'] for call in factory.return_value.add_job.call_args_list]
        self.assertNotIn('exchange_rate_sync', ids)
        self.http.assert_not_called()

    def test_scheduler_records_success_and_exhausted_failure(self):
        scheduler._ensure_config_rows()
        func = scheduler.JOB_REGISTRY['exchange_rate_sync']['func']
        self.http.return_value = response(quote())
        scheduler._wrapped('exchange_rate_sync', func, 'manual')()
        success_log = scheduler.get_logs('exchange_rate_sync')[0][0]
        self.assertEqual('success', success_log['status'])
        self.assertIn('13.123457', success_log['error'])
        before = get_settings()
        self.http.side_effect = requests.Timeout()
        scheduler._wrapped('exchange_rate_sync', func, 'cron')()
        latest = scheduler.get_logs('exchange_rate_sync')[0][0]
        self.assertEqual('error', latest['status'])
        self.assertIn('已保留原汇率', latest['error'])
        self.assertEqual(before, get_settings())
        self.assertFalse(scheduler._get_config('exchange_rate_sync')['enabled'])


if __name__ == '__main__':
    unittest.main()
