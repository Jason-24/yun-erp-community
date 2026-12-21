"""Sales safety contract. All upstream traffic is mocked; never use a real seller key."""
import os
import json
import sqlite3
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from unittest.mock import patch, Mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask
import db
from routes.sales_routes import sales_bp
from services import sales_service as sales
from services import ozon_api
from services.sales_storage import migrate_sales_snapshots, save_daily


class SalesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(__file__)))
        self.addCleanup(temp.cleanup)
        db_patch = patch('db.DB_PATH', os.path.join(temp.name, 'test.db'))
        db_patch.start()
        self.addCleanup(db_patch.stop)
        db.init_db()
        conn = db.get_connection()
        conn.executemany(
            "INSERT INTO stores (id,store_id,alias,client_id,api_key,auth_status) VALUES (?,?,?,?,?,?)",
            [(1, 'seller-1', '测试店铺', 'client-1', 'fake-key', 'active'),
             (2, 'seller-2', '另一家店铺', 'client-2', 'fake-key', 'active')])
        conn.commit()
        conn.close()
        for target, value in [('services.sales_service.report_today', date(2026, 10, 22)),
                              ('routes.sales_routes.report_today', date(2026, 10, 22)),
                              ('services.sales_service.time.time', 10000),
                              ('services.sales_service.decrypt_secret', 'fake-key')]:
            p = patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        app = Flask(__name__)
        app.register_blueprint(sales_bp, url_prefix='/api')
        self.app, self.client = app, app.test_client()
        self.selection = {'storeId': 1, 'dateFrom': '2026-10-20', 'dateTo': '2026-10-22'}
        self.result = {'result': {'data': [
            {'dimensions': [{'id': '2026-10-20'}], 'metrics': [12.1, 2]},
            {'dimensions': [{'id': '2026-10-22'}], 'metrics': [0.2, 1]},
        ]}}
        upstream_patch = patch('services.sales_service._call_ozon_api', return_value=self.result)
        self.upstream = upstream_patch.start()
        self.addCleanup(upstream_patch.stop)

    def sync(self, **changes):
        return self.client.post('/api/sales/sync', json={**self.selection, **changes})

    def cached(self, **changes):
        return self.client.get('/api/sales/stats', query_string={**self.selection, **changes}).get_json()['data']

    def expire(self):
        conn = db.get_connection()
        conn.execute('UPDATE sales_sync_control SET next_allowed_at=0')
        conn.commit()
        conn.close()

    def test_initialization_and_filter_reads_never_call_ozon(self):
        for params in ({}, {'storeId': 2}, self.selection):
            response = self.client.get('/api/sales/stats', query_string=params)
            self.assertEqual(200, response.status_code)
            self.assertIsNone(response.get_json()['data']['snapshot'])
            self.assertNotIn('fake-key', response.get_data(as_text=True))
            self.assertNotIn('api_key', response.get_data(as_text=True))
        self.upstream.assert_not_called()

    def test_manual_sync_makes_one_request_and_saves_daily_snapshot(self):
        response = self.sync()
        self.assertEqual(200, response.status_code)
        snapshot = response.get_json()['data']['snapshot']
        self.assertEqual(12.3, snapshot['revenue'])
        self.assertEqual(3, snapshot['orderedUnits'])
        self.assertEqual(4.1, snapshot['averageUnitPrice'])
        self.assertEqual(0, snapshot['daily'][1]['orderedUnits'])
        self.upstream.assert_called_once()
        endpoint, body = self.upstream.call_args.args
        self.assertEqual('/v1/analytics/data', endpoint)
        self.assertEqual(['day'], body['dimension'])
        self.assertEqual(['revenue', 'ordered_units'], body['metrics'])
        self.assertEqual(snapshot, self.cached()['snapshot'])
        self.assertIsNone(self.cached(storeId=2)['snapshot'])
        subset = self.cached(dateFrom='2026-10-21')['snapshot']
        self.assertEqual(0.2, subset['revenue'])
        self.assertEqual(2, subset['coverage']['savedDays'])
        self.upstream.assert_called_once()

    def test_repeat_click_other_store_and_other_range_share_persisted_cooldown(self):
        self.assertEqual(200, self.sync().status_code)
        # A new client represents another tab/process reading the same DB guard.
        self.client = self.app.test_client()
        for changes in ({}, {'storeId': 2}, {'dateFrom': '2026-10-21'}):
            response = self.sync(**changes)
            self.assertEqual(429, response.status_code)
            self.assertEqual('300', response.headers['Retry-After'])
        self.upstream.assert_called_once()
        self.expire()
        self.assertEqual(200, self.sync().status_code)
        self.assertEqual(2, self.upstream.call_count)

    def test_concurrent_admission_only_allows_one_request(self):
        def send(_):
            with self.app.test_client() as client:
                return client.post('/api/sales/sync', json=self.selection).status_code
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(send, range(4)))
        self.assertEqual([200, 429, 429, 429], sorted(statuses))
        self.upstream.assert_called_once()

    def test_429_preserves_cache_stops_without_retry_and_honors_longer_retry_after(self):
        self.sync()
        old = self.cached()['snapshot']
        self.expire()
        self.upstream.side_effect = ozon_api.OzonAPIError('limited', 429, retry_after='3600')
        response = self.sync()
        self.assertEqual(429, response.status_code)
        self.assertEqual('3600', response.headers['Retry-After'])
        self.assertEqual(old, self.cached()['snapshot'])
        self.assertEqual(2, self.upstream.call_count)
        self.assertEqual(429, self.sync(storeId=2).status_code)
        self.assertEqual(2, self.upstream.call_count)

    def test_local_queue_timeout_is_not_reported_as_ozon_429_or_extended_to_fifteen_minutes(self):
        self.upstream.side_effect = ozon_api.OzonLocalRateLimitError('Local queue timeout')
        response = self.sync()
        self.assertEqual(429, response.status_code)
        self.assertIn('本次请求尚未发送到平台', response.get_json()['msg'])
        self.assertNotIn('Ozon 返回 429', response.get_json()['msg'])
        self.assertEqual('300', response.headers['Retry-After'])
        self.upstream.assert_called_once()

    def test_previous_month_is_one_valid_sync_request_not_a_date_limit(self):
        self.upstream.return_value = {'result': {'data': []}}
        response = self.sync(dateFrom='2026-09-01', dateTo='2026-09-30')
        self.assertEqual(200, response.status_code)
        self.assertEqual(30, response.get_json()['data']['snapshot']['coverage']['savedDays'])
        self.upstream.assert_called_once()
        self.assertEqual('2026-09-01', self.upstream.call_args.args[1]['date_from'])
        self.assertEqual('2026-09-30', self.upstream.call_args.args[1]['date_to'])

    def test_retry_after_http_date_and_minimum_backoff(self):
        for header, expected in [(None, 900), ('invalid', 900), ('NaN', 900),
                                  ('5', 900), ('Thu, 01 Jan 1970 03:53:20 GMT', 4000)]:
            with self.subTest(header=header):
                self.expire()
                self.upstream.side_effect = ozon_api.OzonAPIError('limited', 429, retry_after=header)
                self.assertEqual(expected, self.sync().get_json()['data']['control']['retryAfterSeconds'])

    def test_timeout_and_invalid_data_preserve_last_success_and_consume_cooldown(self):
        self.sync()
        old = self.cached()['snapshot']
        for failure in [ozon_api.OzonAPIError('timeout'), {'result': {}},
                        {'result': {'data': [{'dimensions': [{'id': '2026-10-20'}], 'metrics': ['NaN', 2]}]}}]:
            self.expire()
            if isinstance(failure, Exception):
                self.upstream.side_effect = failure
            else:
                self.upstream.side_effect = None
                self.upstream.return_value = failure
            calls = self.upstream.call_count
            self.assertEqual(502, self.sync().status_code)
            self.assertEqual(calls + 1, self.upstream.call_count)
            self.assertEqual(old, self.cached()['snapshot'])
            self.assertEqual(429, self.sync().status_code)
            self.assertEqual(calls + 1, self.upstream.call_count)

    def test_no_sales_is_real_zero_and_undefined_average(self):
        self.upstream.return_value = {'result': {'data': []}}
        snapshot = self.sync().get_json()['data']['snapshot']
        self.assertEqual(0, snapshot['revenue'])
        self.assertEqual(0, snapshot['orderedUnits'])
        self.assertIsNone(snapshot['averageUnitPrice'])

    def test_invalid_ranges_or_unauthorized_store_do_not_consume_calls(self):
        for changes in [{'dateFrom': 'bad'}, {'dateFrom': '2026-10-23'}, {'dateTo': '2026-10-23'},
                        {'dateFrom': '2026-08-01'}, {'dateFrom': '2026-01-01'}, {'storeId': 999}]:
            self.assertEqual(400, self.sync(**changes).status_code)
        conn = db.get_connection()
        conn.execute("UPDATE stores SET auth_status='pending' WHERE id=1")
        conn.commit()
        conn.close()
        self.assertEqual(400, self.sync().status_code)
        self.upstream.assert_not_called()
        self.assertEqual(0, sales.read_control()['retryAfterSeconds'])

    def test_permission_failure_is_not_retried(self):
        self.upstream.side_effect = ozon_api.OzonAPIError('forbidden', 403)
        self.assertEqual(403, self.sync().status_code)
        self.upstream.assert_called_once()

    def test_partial_history_distinguishes_missing_dates_from_saved_zero(self):
        self.sync()
        data = self.cached(dateFrom='2026-10-18')
        coverage = data['coverage']
        self.assertEqual((3, 5, 2, False),
                         (coverage['savedDays'], coverage['totalDays'], coverage['missingDays'], coverage['complete']))
        self.assertEqual([{'dateFrom': '2026-10-18', 'dateTo': '2026-10-19'}], coverage['missingRanges'])
        daily = data['snapshot']['daily']
        self.assertIsNone(daily[0]['revenue'])
        self.assertIsNone(daily[0]['orderedUnits'])
        self.assertFalse(daily[0]['saved'])
        self.assertEqual(0, daily[3]['revenue'])
        self.assertTrue(daily[3]['saved'])
        self.assertEqual(12.3, data['snapshot']['revenue'])
        self.assertEqual(4.1, data['snapshot']['averageUnitPrice'])
        self.upstream.assert_called_once()

    def test_currency_prefers_configured_cny_estimate_and_never_changes_saved_rub_values(self):
        snapshot = self.sync().get_json()['data']['snapshot']
        self.assertEqual('RUB', snapshot['currency'])
        self.assertEqual('CNY', snapshot['displayCurrency'])
        self.assertEqual(12.5, snapshot['exchangeRateCnyToRub'])
        db.execute("UPDATE stores SET currency='CNY' WHERE id=1")
        db.execute('UPDATE pricing_config SET exchange_rate_cny_to_rub=10 WHERE id=1')
        updated = self.cached()['snapshot']
        self.assertEqual('RUB', updated['currency'], 'store settlement currency must not relabel analytics')
        self.assertEqual(10, updated['exchangeRateCnyToRub'])
        self.assertEqual(snapshot['revenue'], updated['revenue'])
        self.assertEqual(snapshot['daily'], updated['daily'])
        self.upstream.assert_called_once()

    def test_missing_or_invalid_exchange_rate_falls_back_to_rub_without_hiding_sales(self):
        self.sync()
        for rate in (0, -1, 'invalid', 'NaN', 'Infinity', ''):
            with self.subTest(rate=rate):
                db.execute('UPDATE pricing_config SET exchange_rate_cny_to_rub=? WHERE id=1', (rate,))
                snapshot = self.cached()['snapshot']
                self.assertEqual('RUB', snapshot['displayCurrency'])
                self.assertIsNone(snapshot['exchangeRateCnyToRub'])
                self.assertEqual(12.3, snapshot['revenue'])
        db.execute('DELETE FROM pricing_config WHERE id=1')
        self.assertEqual('RUB', self.cached()['snapshot']['displayCurrency'])
        self.upstream.assert_called_once()

    def test_overlapping_sync_updates_days_and_reaggregates_every_range(self):
        self.sync()
        self.expire()
        self.upstream.return_value = {'result': {'data': [
            {'dimensions': [{'id': '2026-10-21'}], 'metrics': [5.5, 2]}]}}
        self.sync(dateFrom='2026-10-21')
        snapshot = self.cached()['snapshot']
        self.assertEqual(17.6, snapshot['revenue'])
        self.assertEqual(4, snapshot['orderedUnits'])
        self.assertEqual(0, snapshot['daily'][-1]['revenue'], 'new confirmed zero replaces an older value')
        conn = db.get_connection()
        self.assertEqual(3, conn.execute('SELECT COUNT(*) FROM sales_daily').fetchone()[0])
        conn.close()
        self.assertEqual(2, self.upstream.call_count)

    def test_old_cross_year_history_is_readable_without_loosening_sync_limits(self):
        conn = db.get_connection()
        save_daily(conn, 1, [{'date': '2024-12-31', 'revenue': 0.1, 'orderedUnits': 1},
                             {'date': '2025-01-01', 'revenue': 0.2, 'orderedUnits': 1}],
                   '2025-01-03T00:00:00Z')
        conn.commit()
        conn.close()
        data = self.cached(dateFrom='2024-12-31', dateTo='2025-01-01')
        self.assertEqual(0.3, data['snapshot']['revenue'])
        self.assertTrue(data['coverage']['complete'])
        self.assertFalse(data['syncAvailability']['allowed'])
        self.assertEqual(400, self.sync(dateFrom='2024-12-31', dateTo='2025-01-01').status_code)
        year = self.cached(dateFrom='2024-01-01', dateTo='2024-12-31')
        self.assertEqual(366, year['coverage']['totalDays'])
        self.assertEqual(1, year['coverage']['savedDays'])
        for start, end in [('2024-01-01', '2025-01-01'), ('2026-10-23', '2026-10-23'), ('bad', '2026-10-22')]:
            self.assertEqual(400, self.client.get('/api/sales/stats', query_string={
                'storeId': 1, 'dateFrom': start, 'dateTo': end}).status_code)
        self.upstream.assert_not_called()
        self.assertEqual(0, sales.read_control()['retryAfterSeconds'])

    def test_long_local_range_is_allowed_but_sync_rejected_before_networking(self):
        data = self.cached(dateFrom='2026-09-01')
        self.assertIsNone(data['snapshot'])
        self.assertEqual(0, data['coverage']['savedDays'])
        self.assertFalse(data['syncAvailability']['allowed'])
        self.assertEqual(400, self.sync(dateFrom='2026-09-01').status_code)
        self.upstream.assert_not_called()

    def test_all_store_overview_uses_daily_coverage_without_duplicate_amounts(self):
        self.sync()
        data = self.cached(storeId='all', dateFrom='2026-10-19')
        first, second = data['snapshots']
        self.assertEqual(12.3, first['snapshot']['revenue'])
        self.assertNotIn('daily', first['snapshot'])
        self.assertEqual(1, first['coverage']['missingDays'])
        self.assertIsNone(second['snapshot'])
        self.assertEqual(4, second['coverage']['missingDays'])
        self.assertNotIn('revenue', data, 'overview must not total money from different stores')
        self.upstream.assert_called_once()

    def test_daily_and_snapshot_write_failures_roll_back_together(self):
        self.sync()
        old = self.cached()['snapshot']
        self.expire()
        conn = db.get_connection()
        conn.execute("CREATE TRIGGER fail_snapshot BEFORE INSERT ON sales_snapshots "
                     "BEGIN SELECT RAISE(ABORT, 'test write failure'); END")
        conn.commit()
        conn.close()
        self.upstream.return_value = {'result': {'data': []}}
        with self.assertRaises(sqlite3.IntegrityError):
            sales.sync_sales(sales.get_store(1), self.selection['dateFrom'], self.selection['dateTo'])
        self.assertEqual(old, self.cached()['snapshot'])

    def _legacy(self, start, end, amount, timestamp):
        day, last, daily = date.fromisoformat(start), date.fromisoformat(end), []
        while day <= last:
            daily.append({'date': day.isoformat(), 'revenue': amount, 'orderedUnits': 1})
            day += timedelta(days=1)
        conn = db.get_connection()
        conn.execute("DELETE FROM schema_migrations WHERE name='sales_daily_v1'")
        conn.execute('INSERT INTO sales_snapshots (store_pk,date_from,date_to,payload) VALUES (1,?,?,?)',
                     (start, end, json.dumps({'daily': daily, 'syncedAt': timestamp})))
        conn.commit()
        conn.close()

    def test_legacy_migration_merges_overlap_by_actual_sync_time_and_is_idempotent(self):
        self._legacy('2026-10-20', '2026-10-22', 1, '2026-10-23T01:00:00+03:00')
        self._legacy('2026-10-21', '2026-10-22', 2, '2026-10-22T23:00:00Z')
        db.init_db()
        snapshot = self.cached()['snapshot']
        self.assertEqual(5, snapshot['revenue'])
        self.assertEqual(3, snapshot['coverage']['savedDays'])
        conn = db.get_connection()
        original = conn.execute('SELECT payload FROM sales_snapshots ORDER BY date_from').fetchall()
        save_daily(conn, 1, [{'date': '2026-10-20', 'revenue': 9, 'orderedUnits': 1}],
                   '2026-10-24T00:00:00Z')
        conn.commit()
        conn.close()
        db.init_db()
        self.assertEqual(13, self.cached()['snapshot']['revenue'])
        conn = db.get_connection()
        self.assertEqual(original, conn.execute('SELECT payload FROM sales_snapshots ORDER BY date_from').fetchall())
        self.assertEqual(1, conn.execute("SELECT COUNT(*) FROM schema_migrations WHERE name='sales_daily_v1'").fetchone()[0])
        conn.close()
        self.upstream.assert_not_called()

    def test_corrupt_legacy_migration_keeps_originals_and_rolls_back_all_daily_writes(self):
        self._legacy('2026-10-20', '2026-10-20', 1, '2026-10-22T00:00:00Z')
        self._legacy('2026-10-21', '2026-10-22', 2, '2026-10-23T00:00:00Z')
        conn = db.get_connection()
        conn.execute("UPDATE sales_snapshots SET payload='{}' WHERE date_from='2026-10-21'")
        conn.commit()
        with self.assertRaisesRegex(ValueError, '原始数据已保留'):
            migrate_sales_snapshots(conn)
        self.assertEqual(0, conn.execute('SELECT COUNT(*) FROM sales_daily').fetchone()[0])
        self.assertEqual(2, conn.execute('SELECT COUNT(*) FROM sales_snapshots').fetchone()[0])
        self.assertEqual(0, conn.execute("SELECT COUNT(*) FROM schema_migrations WHERE name='sales_daily_v1'").fetchone()[0])
        conn.close()
        self.upstream.assert_not_called()


class UpstreamRateLimitTests(unittest.TestCase):
    def test_local_timeout_is_distinguishable_and_never_sends_http(self):
        limiter = ozon_api.RateLimiter()
        limiter.tokens = 0
        with self.assertRaises(ozon_api.OzonLocalRateLimitError) as raised:
            limiter.acquire(timeout=0)
        self.assertEqual(429, raised.exception.status_code)
        with patch.object(ozon_api, '_get_rate_limiter', return_value=limiter), \
                patch.object(limiter, 'acquire', side_effect=raised.exception), \
                patch.object(ozon_api.requests, 'post') as request:
            with self.assertRaises(ozon_api.OzonLocalRateLimitError):
                ozon_api._call_ozon_api('/v1/analytics/data', {}, 'fake-client', 'fake-key')
        request.assert_not_called()

    def test_non_json_429_keeps_status_and_retry_after(self):
        response = Mock(status_code=429, headers={'Retry-After': '1800'})
        response.json.side_effect = ValueError('HTML response')
        with patch('services.ozon_api.requests.post', return_value=response) as post:
            with self.assertRaises(ozon_api.OzonAPIError) as raised:
                ozon_api._call_ozon_api('/v1/analytics/data', {}, 'fake-client', 'fake-key', skip_rate_limit=True)
            self.assertEqual(429, raised.exception.status_code)
            self.assertEqual('1800', raised.exception.retry_after)
            post.assert_called_once()


if __name__ == '__main__':
    unittest.main()
