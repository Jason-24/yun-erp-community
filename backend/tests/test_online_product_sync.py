"""Durable background sync and throttle diagnostics; upstream calls are mocked."""
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask
import db
from routes.online_product_routes import online_product_bp
from services import online_product_sync_service as sync
from services import ozon_api
from models.online_product import OnlineProduct


class InventorySyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(__file__)))
        self.addCleanup(temp.cleanup)
        database_patch = patch('db.DB_PATH', os.path.join(temp.name, 'test.db'))
        database_patch.start()
        self.addCleanup(database_patch.stop)
        db.init_db()
        with closing(db.get_connection()) as conn:
            conn.execute("INSERT INTO stores (id,store_id,alias,auth_status) VALUES (1,'seller','测试店铺','active')")
            conn.commit()
        self.app = Flask(__name__)
        self.app.register_blueprint(online_product_bp, url_prefix='/api')
        self.client = self.app.test_client()
        self.patch('routes.online_product_routes._get_store_info', ('cid', 'fake-key', '测试店铺', 1))
        self.submit = self.patch('services.online_product_sync_service._executor.submit')
        self.post = self.patch('services.ozon_api.requests.post')
        self.patch('services.ozon_api._get_rate_limiter', Mock(acquire=Mock()))
        self.calls = []

        def upstream(url, **kwargs):
            endpoint = url.removeprefix(ozon_api.OZON_API_BASE)
            self.calls.append(endpoint)
            if endpoint == '/v3/product/list':
                body = {'result': {'items': [{'product_id': i} for i in range(1, 102)], 'total': 101, 'last_id': ''}}
                if kwargs['json']['filter'].get('visibility') == 'ARCHIVED':
                    body = {'result': {'items': [], 'total': 0, 'last_id': ''}}
            elif endpoint == '/v3/product/info/list':
                body = {'items': [{'id': i, 'offer_id': f'SKU-{i}', 'name': f'商品{i}', 'sku': i + 1000} for i in kwargs['json']['product_id']]}
            else:
                body = {'products': []}
            return Mock(status_code=200, headers={}, json=Mock(return_value=body))
        self.post.side_effect = upstream

    def patch(self, target, value=None):
        p = patch(target, return_value=value) if value is not None else patch(target)
        result = p.start()
        self.addCleanup(p.stop)
        return result

    def start(self, **kwargs):
        response = self.client.post('/api/online-products/sync', json=kwargs)
        self.assertEqual(200, response.status_code)
        return response.get_json()['data']['run']

    def work(self):
        args = self.submit.call_args.args
        args[0](*args[1:])
        return sync.read_runs()['runs'][0]

    def dated_upstream(self, dates):
        original = self.post.side_effect
        def upstream(url, **kwargs):
            response = original(url, **kwargs)
            if url.endswith('/v3/product/info/list'):
                body = response.json()
                for info in body['items']:
                    info['created_at'] = dates.get(str(info['id']), '2026-09-01T00:00:00Z')
                response.json.return_value = body
            return response
        self.post.side_effect = upstream

    def test_date_scope_learns_dates_once_then_skips_unrelated_detail_requests(self):
        self.dated_upstream({'1': '2026-10-20T16:00:00Z', '2': '2026-10-22T15:59:59Z'})
        OnlineProduct.upsert({'ozon_product_id': '999', 'store_id': 1, 'title': '范围外本地记录'})
        run = self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-22')
        self.assertEqual('Asia/Shanghai', run['dateTimezone'])
        with patch.object(OnlineProduct, 'cleanup_orphans') as cleanup:
            first = self.work()
        cleanup.assert_not_called()
        self.assertEqual('success', first['status'])
        self.assertEqual((2, 99, 101), (first['synced'], first['skipped'], first['dateIndexPending']))
        self.assertEqual(3, OnlineProduct.find_all(page_size=1000)[1])
        with closing(db.get_connection()) as conn:
            self.assertEqual(101, conn.execute('SELECT COUNT(*) FROM online_product_date_index').fetchone()[0])
        db.init_db()  # Date metadata survives a new initialization/restart.
        self.post.reset_mock()
        self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-22')
        second = self.work()
        batches = [call.kwargs['json']['product_id'] for call in self.post.call_args_list
                   if call.args[0].endswith('/v3/product/info/list')]
        self.assertEqual([[1, 2]], batches)
        self.assertEqual((2, 99, 0), (second['synced'], second['skipped'], second['dateIndexPending']))
        self.assertEqual(0, second['orphanDeleted'])
        self.assertIsNotNone(OnlineProduct.find_by_ozon_product_id('999'))

    def test_full_sync_also_populates_date_index(self):
        self.dated_upstream({'1': '2026-10-20T16:00:00Z'})
        self.start()
        self.work()
        self.post.reset_mock()
        self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-21')
        run = self.work()
        self.assertEqual((1, 100, 0), (run['synced'], run['skipped'], run['dateIndexPending']))
        batches = [call.kwargs['json']['product_id'] for call in self.post.call_args_list
                   if call.args[0].endswith('/v3/product/info/list')]
        self.assertEqual([[1]], batches)

    def test_new_ids_are_discovered_even_after_dates_are_indexed(self):
        self.dated_upstream({'1': '2026-10-21T00:00:00Z', '102': '2026-10-21T12:00:00Z'})
        self.start()
        self.work()
        original = self.post.side_effect
        def upstream(url, **kwargs):
            response = original(url, **kwargs)
            if url.endswith('/v3/product/list') and kwargs['json']['filter']['visibility'] != 'ARCHIVED':
                body = response.json()
                body['result']['items'].append({'product_id': 102})
                body['result']['total'] = 102
                response.json.return_value = body
            return response
        self.post.side_effect = upstream
        self.post.reset_mock()
        self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-21')
        run = self.work()
        self.assertEqual((1, 2), (run['inserted'], run['synced']))
        batches = [call.kwargs['json']['product_id'] for call in self.post.call_args_list
                   if call.args[0].endswith('/v3/product/info/list')]
        self.assertEqual([[1, 102]], batches)

    def test_verified_cached_creation_date_can_be_used_when_later_response_omits_it(self):
        self.dated_upstream({'1': '2026-10-21T00:00:00Z'})
        self.start()
        self.work()
        original = self.post.side_effect
        def upstream(url, **kwargs):
            response = original(url, **kwargs)
            if url.endswith('/v3/product/info/list'):
                body = response.json()
                for info in body['items']:
                    info.pop('created_at', None)
                response.json.return_value = body
            return response
        self.post.side_effect = upstream
        self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-21')
        run = self.work()
        self.assertEqual((1, 0), (run['synced'], run['dateUnknown']))

    def test_range_with_no_matches_only_lists_ids_and_preserves_inventory(self):
        self.dated_upstream({})
        self.start()
        self.work()
        self.post.reset_mock()
        self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-22')
        run = self.work()
        self.assertEqual((0, 0, 101, 0), (run['total'], run['synced'], run['skipped'], run['orphanDeleted']))
        self.assertTrue(all(call.args[0].endswith('/v3/product/list') for call in self.post.call_args_list))
        self.assertEqual(101, OnlineProduct.find_all(page_size=1000)[1])

    def test_missing_platform_date_is_not_replaced_by_local_import_time(self):
        self.dated_upstream({'1': None})
        OnlineProduct.upsert({'ozon_product_id': '1', 'store_id': 1, 'price': 123})
        self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-22')
        run = self.work()
        self.assertEqual('partial', run['status'])
        self.assertEqual((0, 1, 1), (run['synced'], run['dateUnknown'], run['warnings']))
        self.assertEqual(123, OnlineProduct.find_by_ozon_product_id('1')['price'])

    def test_date_index_does_not_leak_between_shops(self):
        with closing(db.get_connection()) as conn:
            conn.execute("INSERT INTO stores (id,store_id,auth_status) VALUES (2,'another-shop','active')")
            conn.executemany('INSERT INTO online_product_date_index VALUES (?,?,?)',
                             [(2, str(pid), '2026-09-01T00:00:00+00:00') for pid in range(1, 102)])
            conn.commit()
        self.dated_upstream({'1': '2026-10-21T00:00:00Z'})
        self.start(mode='created_range', dateFrom='2026-10-21', dateTo='2026-10-21')
        run = self.work()
        self.assertEqual(101, run['dateIndexPending'])
        self.assertEqual(1, run['synced'])

    def test_invalid_scope_is_rejected_before_reserving_or_requesting(self):
        for body in ({'mode': 'updated_range'}, {'mode': 'created_range'},
                     {'mode': 'created_range', 'dateFrom': 'bad', 'dateTo': '2026-10-21'},
                     {'mode': 'created_range', 'dateFrom': '2026-10-22', 'dateTo': '2026-10-21'},
                     {'mode': 'created_range', 'dateFrom': '2999-01-01', 'dateTo': '2999-01-02'},
                     {'mode': 'full', 'dateFrom': '2026-10-21'}):
            self.assertEqual(400, self.client.post('/api/online-products/sync', json=body).status_code)
        self.submit.assert_not_called()
        self.post.assert_not_called()
        self.assertEqual([], sync.read_runs()['runs'])

    def test_creation_range_boundaries_use_beijing_dates_and_require_timezone(self):
        from services.online_product_dates import in_scope
        run = {'dateFrom': '2026-10-21', 'dateTo': '2026-10-22'}
        self.assertFalse(in_scope('2026-10-20T15:59:59.999999Z', run))
        self.assertTrue(in_scope('2026-10-20T16:00:00Z', run))
        self.assertTrue(in_scope('2026-10-22T23:59:59+08:00', run))
        self.assertFalse(in_scope('2026-10-22T16:00:00Z', run))
        self.assertIsNone(in_scope('2026-10-21T12:00:00', run))

    def test_date_only_backfill_preserves_every_existing_product_field(self):
        from services.online_product_dates import save_dates
        for pid in range(1, 4):
            OnlineProduct.upsert({'ozon_product_id': str(pid), 'store_id': 1, 'title': f'Local {pid}',
                                  'price': 900 + pid, 'stock': 20 + pid, 'note': 'Keep this note'})
        save_dates(1, [{'id': 1, 'created_at': '2026-01-01T00:00:00Z'}])
        before = OnlineProduct.find_all(page_size=100)[0]
        self.dated_upstream({'2': '2026-02-01T00:00:00Z', '3': None})
        self.assertTrue(sync.read_runs()['dateBackfillSupported'])
        self.start(mode='dates_only')
        with patch.object(OnlineProduct, 'upsert') as upsert, patch.object(OnlineProduct, 'cleanup_orphans') as cleanup:
            run = self.work()
        upsert.assert_not_called(); cleanup.assert_not_called()
        self.assertEqual('partial', run['status'])
        self.assertEqual((2, 1, 1, 1), (run['total'], run['synced'], run['dateUnknown'], run['skipped']))
        self.assertEqual(['/v3/product/info/list'], self.calls)
        self.assertEqual([2, 3], self.post.call_args.kwargs['json']['product_id'])
        self.assertEqual(before, OnlineProduct.find_all(page_size=100)[0])

    def test_date_only_backfill_does_not_request_already_known_dates(self):
        from services.online_product_dates import save_dates
        OnlineProduct.upsert({'ozon_product_id': '1', 'store_id': 1})
        save_dates(1, [{'id': 1, 'created_at': '2026-01-01T00:00:00Z'}])
        self.start(mode='dates_only')
        run = self.work()
        self.assertEqual(('success', 0, 0), (run['status'], run['total'], run['requests']))
        self.post.assert_not_called()

    def test_date_only_backfill_stops_on_429_and_retains_product_values(self):
        product = OnlineProduct.upsert({'ozon_product_id': '1', 'store_id': 1, 'price': 123})
        self.start(mode='dates_only')
        self.post.return_value = Mock(status_code=429, headers={}, json=Mock(return_value={'message': 'limited'}))
        self.post.side_effect = None
        run = self.work()
        self.assertEqual('rate_limited', run['status'])
        self.assertEqual(1, self.post.call_count)
        self.assertEqual(product, OnlineProduct.find_by_id(product['id']))

    def test_progress_persists_and_get_only_reads_database(self):
        run = self.start()
        self.assertEqual('queued', run['status'])
        for _ in range(2):
            self.assertEqual(run['id'], self.client.get('/api/online-products/sync-runs').get_json()['data']['active']['id'])
        self.post.assert_not_called()
        finished = self.work()
        self.assertEqual('success', finished['status'])
        self.assertEqual((101, 101, 101, 2, 6), tuple(finished[k] for k in ('total', 'processed', 'synced', 'batches', 'requests')))
        self.assertEqual(101, OnlineProduct.find_all(page_size=1000)[1])
        # A fresh HTTP client reads the same completed durable history.
        fresh = self.app.test_client().get('/api/online-products/sync-runs').get_json()['data']
        self.assertEqual(finished, fresh['runs'][0])
        self.assertIsNone(fresh['active'])
        self.assertNotIn('fake-key', str(fresh))

    def test_concurrent_clicks_allow_only_one_task(self):
        def start(_):
            with self.app.test_client() as client:
                return client.post('/api/online-products/sync', json={}).status_code
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual([200, 409, 409, 409], sorted(pool.map(start, range(4))))
        self.submit.assert_called_once()
        self.post.assert_not_called()

    def test_429_stops_next_batch_preserves_saved_details_and_cooldown(self):
        original = self.post.side_effect
        def upstream(url, **kwargs):
            if url.endswith('/v1/product/rating-by-sku'):
                return Mock(status_code=429, headers={'Retry-After': '1800'}, json=Mock(side_effect=ValueError('not JSON')))
            return original(url, **kwargs)
        self.post.side_effect = upstream
        self.start()
        run = self.work()
        self.assertEqual('rate_limited', run['status'])
        self.assertEqual('ozon', run['limitSource'])
        self.assertEqual((100, 100, 1, 4), tuple(run[k] for k in ('synced', 'processed', 'rateLimitCount', 'requests')))
        self.assertGreater(run['retryAt'] - datetime.now(timezone.utc).timestamp(), 1700)
        self.assertEqual(4, self.post.call_count)
        response = self.client.post('/api/online-products/sync', json={})
        self.assertEqual(429, response.status_code)
        self.assertEqual(run['id'], response.get_json()['data']['run']['id'])
        self.assertEqual(100, OnlineProduct.find_all(page_size=1000)[1])

    def test_local_queue_timeout_is_not_reported_as_upstream_429(self):
        limiter = Mock()
        limiter.acquire.side_effect = ozon_api.OzonAPIError('本地队列等待超时', 429)
        with patch('services.ozon_api._get_rate_limiter', return_value=limiter):
            self.start()
            run = self.work()
        self.assertEqual('rate_limited', run['status'])
        self.assertEqual('local', run['limitSource'])
        self.assertEqual(0, run['rateLimitCount'])
        self.assertEqual(0, run['requests'])
        self.post.assert_not_called()

    def test_truncated_or_filtered_sync_cannot_delete_other_local_products(self):
        OnlineProduct.upsert({'ozon_product_id': '999', 'store_id': 1, 'title': '保留的商品'})
        self.start(limit=1)
        run = self.work()
        self.assertEqual('success', run['status'])
        self.assertEqual(0, run['orphanDeleted'])
        self.assertIsNotNone(OnlineProduct.find_by_ozon_product_id('999'))

    def test_missing_details_count_as_failure_and_disable_cleanup(self):
        self.start()
        with patch.object(sync, 'get_product_info_list', return_value=[]), patch.object(OnlineProduct, 'cleanup_orphans') as cleanup:
            run = self.work()
        self.assertEqual('partial', run['status'])
        self.assertEqual((101, 101, 0), (run['processed'], run['failed'], run['synced']))
        cleanup.assert_not_called()

    def test_malformed_list_does_not_clear_inventory(self):
        self.start()
        self.post.side_effect = None
        self.post.return_value = Mock(status_code=200, headers={}, json=Mock(return_value={}))
        with patch.object(OnlineProduct, 'cleanup_orphans') as cleanup:
            run = self.work()
        self.assertEqual('failed', run['status'])
        cleanup.assert_not_called()

    def test_restart_marks_task_interrupted_without_upstream_requests(self):
        self.start()
        sync.recover_interrupted_runs()
        result = sync.read_runs()
        self.assertIsNone(result['active'])
        self.assertEqual('interrupted', result['runs'][0]['status'])
        self.assertIsNotNone(result['runs'][0]['finishedAt'])
        self.post.assert_not_called()

    def test_optional_rating_failure_preserves_existing_score_and_reports_warning(self):
        OnlineProduct.upsert({'ozon_product_id': '1', 'store_id': 1, 'content_score': 83})
        self.start(limit=1)
        with patch.object(sync, 'get_product_content_ratings', side_effect=ozon_api.OzonAPIError('评分权限不足', 403)):
            run = self.work()
        self.assertEqual('failed', run['status'])
        self.assertEqual(1, run['synced'])
        self.assertEqual(1, run['warnings'])
        self.assertEqual(83, OnlineProduct.find_by_ozon_product_id('1')['contentScore'])

    def test_normal_sync_saves_rating_by_sku_response_for_a_new_product(self):
        upstream = self.post.side_effect
        def with_rating(url, **kwargs):
            if url.endswith('/v1/product/rating-by-sku'):
                return Mock(status_code=200, headers={}, json=Mock(return_value={
                    'products': [{'sku': 1001, 'rating': 62.5}]}))
            return upstream(url, **kwargs)
        self.post.side_effect = with_rating
        self.start(limit=1)
        run = self.work()
        self.assertEqual('success', run['status'])
        self.assertEqual(62.5, OnlineProduct.find_by_ozon_product_id('1')['contentScore'])

    def test_retry_after_accepts_http_dates_and_rejects_nonfinite_seconds(self):
        self.assertEqual(900, sync._retry_delay('NaN'))
        self.assertEqual(900, sync._retry_delay('1'))
        with patch.object(sync.time, 'time', return_value=0):
            self.assertEqual(3600, sync._retry_delay('Thu, 01 Jan 1970 01:00:00 GMT'))

    def test_numeric_store_id_and_invalid_body(self):
        self.start(storeId=1)
        from routes import online_product_routes
        online_product_routes._get_store_info.assert_called_with('1')
        self.assertEqual(400, self.client.post('/api/online-products/sync', json=[]).status_code)
        self.assertEqual(400, self.client.post('/api/online-products/sync', json={'limit': True}).status_code)

    def test_archived_partition_is_paginated_deduplicated_and_saved(self):
        original = self.post.side_effect
        archive_cursors = []
        def upstream(url, **kwargs):
            body = kwargs['json']
            if url.endswith('/v3/product/list') and body['filter'].get('visibility') == 'ARCHIVED':
                archive_cursors.append(body['last_id'])
                items = [{'product_id': 101}, {'product_id': 1001}] if not body['last_id'] else [{'product_id': 1002}]
                return Mock(status_code=200, headers={}, json=Mock(return_value={'result': {
                    'items': items, 'total': 3, 'last_id': 'archive-page-2' if not body['last_id'] else ''}}))
            return original(url, **kwargs)
        self.post.side_effect = upstream
        self.start()
        result = self.work()
        self.assertEqual('success', result['status'])
        self.assertEqual(103, result['synced'])
        self.assertEqual(['', 'archive-page-2'], archive_cursors)
        self.assertEqual(3, OnlineProduct.get_stats()['stats']['archived'])

    def test_archive_partition_failure_never_deletes_existing_local_products(self):
        OnlineProduct.upsert({'ozon_product_id': '999', 'store_id': 1, 'title': '保留的商品'})
        original = self.post.side_effect
        def upstream(url, **kwargs):
            if url.endswith('/v3/product/list') and kwargs['json']['filter'].get('visibility') == 'ARCHIVED':
                return Mock(status_code=500, headers={}, json=Mock(return_value={'message': '归档读取失败'}))
            return original(url, **kwargs)
        self.post.side_effect = upstream
        self.start()
        with patch.object(OnlineProduct, 'cleanup_orphans') as cleanup:
            result = self.work()
        self.assertEqual('failed', result['status'])
        cleanup.assert_not_called()
        self.assertIsNotNone(OnlineProduct.find_by_ozon_product_id('999'))


if __name__ == '__main__':
    unittest.main()
