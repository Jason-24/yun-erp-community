"""字典缓存只能在完整同步后命中，失败和中断不能破坏上次快照。"""
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import db
from flask import Flask
from models.category import AttributeDictionaryValue as Dictionary
from routes.category_routes import category_bp
from services.category_sync_service import sync_single_attribute_values
from services.ozon_api import OzonAPIError, get_attribute_values_full


def full(values):
    return {'result': values, 'has_next': False, 'total': len(values), 'complete': True}


class DictionaryDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path_patch = patch.object(db, 'DB_PATH', os.path.join(self.directory.name, 'test.db'))
        self.path_patch.start()
        connection = db.get_connection()
        with open(db.SCHEMA_PATH, encoding='utf-8') as source:
            connection.executescript(source.read())
        connection.close()
        app = Flask(__name__)
        app.register_blueprint(category_bp, url_prefix='/api')
        self.client = app.test_client()
        self.attr_patch = patch('models.category.CategoryAttribute.find_by_category_and_attr_id',
                                return_value={'dictionary_id': 9})
        self.attr_patch.start()

    def tearDown(self):
        self.attr_patch.stop()
        self.path_patch.stop()
        self.directory.cleanup()

    def seed_legacy(self):
        db.execute('''INSERT INTO ozon_attribute_dictionary_values
            (dictionary_id, attribute_id, description_category_id, type_id, value_id, value)
            VALUES (9, 3, 101, 202, 1, '旧值')''')

    def snapshot(self, values=None):
        Dictionary.replace_for_dictionary(9, 3, values if values is not None else [
            {'value_id': 1, 'value': '完整值'}], 202, 101)

    def single(self, suffix=''):
        return self.client.get('/api/categories/attribute-values?description_category_id=101'
                               '&type_id=202&attribute_id=3' + suffix)

    def options(self, **params):
        return self.client.get('/api/categories/attribute-values/options', query_string={
            'description_category_id': 101, 'type_id': 202, 'attribute_id': 3, **params})

    @patch('routes.category_routes.start_attr_values_sync')
    def test_options_page_and_selected_values_are_independent(self, start):
        self.snapshot([{'value_id': i, 'value': f'选项 {i:03}'} for i in range(1, 86)])
        Dictionary.replace_for_dictionary(9, 3, [{'value_id': 999, 'value': '其他类目'}], 202, 999)
        data = self.options(page=2, selected_ids='1,85').get_json()['data']
        self.assertEqual(85, data['total'])
        self.assertEqual(list(range(41, 81)), [row['value_id'] for row in data['items']])
        self.assertEqual({1, 85}, {row['value_id'] for row in data['selected']})
        self.assertTrue(data['ready'])
        start.assert_not_called()

    @patch('routes.category_routes.start_attr_values_sync')
    def test_options_search_handles_cyrillic_and_literal_wildcards(self, start):
        self.snapshot([
            {'value_id': 1, 'value': '金属（Металл）', 'value_zh': '金属', 'value_ru': 'Металл'},
            {'value_id': 2, 'value': '100%_棉'}, {'value_id': 3, 'value': '纯棉'}])
        data = self.options(query='МЕТАЛЛ', selected_ids='3').get_json()['data']
        self.assertEqual([1], [row['value_id'] for row in data['items']])
        self.assertEqual([3], [row['value_id'] for row in data['selected']])
        self.assertEqual(1, self.options(query='%_').get_json()['data']['total'])

    @patch('routes.category_routes.start_attr_values_sync')
    def test_options_return_pending_and_retryable_states_without_waiting(self, start):
        self.seed_legacy()
        data = self.options().get_json()['data']
        self.assertTrue(data['syncing'])
        self.assertFalse(data['ready'])
        self.assertEqual([], data['items'])
        Dictionary.record_sync_failure(9, 202, 101, '连接中断')
        start.reset_mock()
        data = self.options().get_json()['data']
        self.assertFalse(data['syncing'])
        self.assertEqual('连接中断', data['error'])
        start.assert_not_called()
        self.assertTrue(self.options(refresh=1).get_json()['data']['syncing'])

    @patch('routes.category_routes.start_attr_values_sync')
    def test_options_refresh_keeps_existing_snapshot_visible(self, start):
        self.snapshot()
        db.execute("UPDATE ozon_dictionary_sync_state SET completed_at=datetime('now','-2 days')")
        data = self.options(refresh=1).get_json()['data']
        self.assertTrue(data['ready'])
        self.assertTrue(data['refreshing'])
        self.assertFalse(data['syncing'])
        self.assertEqual([1], [row['value_id'] for row in data['items']])
        start.assert_called_once_with('101_202_3', 101, 202, 3, 9, True)

    @patch('services.attribute_dictionary_service.start_sync')
    def test_preparation_prioritizes_required_and_skips_fresh_and_duplicate_dictionaries(self, start):
        from services.attribute_dictionary_service import prepare_category
        self.snapshot()
        result = prepare_category(101, 202, [
            {'id': 4, 'dictionary_id': 10, 'required': False},
            {'id': 5, 'dictionary_id': 11, 'required': True},
            {'id': 6, 'dictionary_id': 11, 'required': False},
            {'id': 3, 'dictionary_id': 9, 'required': True}])
        self.assertEqual([5, 4], [call.args[3] for call in start.call_args_list])
        self.assertEqual({'total': 3, 'ready': 1, 'queued': 2}, result)

    def test_legacy_nonempty_dictionary_is_not_complete(self):
        self.seed_legacy()
        self.assertFalse(Dictionary.has_values(9, 202, 101))
        with patch('routes.category_routes.start_attr_values_sync') as start:
            response = self.single().get_json()
        self.assertTrue(response['syncing'])
        self.assertEqual([], response['data'])
        start.assert_called_once_with('101_202_3', 101, 202, 3, 9, False)

    def test_empty_completed_dictionary_is_cached(self):
        self.snapshot([])
        self.assertTrue(Dictionary.has_values(9, 202, 101))
        self.assertFalse(Dictionary.has_values(9, 202, 999))
        with patch('routes.category_routes.start_attr_values_sync') as start:
            response = self.single().get_json()
        self.assertTrue(response['complete'])
        self.assertEqual([], response['data'])
        start.assert_not_called()

    @patch('services.ozon_api.get_attribute_values_full', return_value=full([{'id': 7, 'value': '选项'}]))
    def test_missing_metadata_fallback_uses_full_pagination_and_normalizes_ids(self, get_full):
        with patch('models.category.CategoryAttribute.find_by_category_and_attr_id', return_value=None):
            result = self.single('&refresh=1').get_json()
        self.assertTrue(result['complete'])
        self.assertEqual(7, result['data'][0]['value_id'])
        self.assertTrue(get_full.call_args.kwargs['refresh'])

    def test_expiry_and_count_mismatch_trigger_resync(self):
        self.snapshot()
        self.assertTrue(Dictionary.has_values(9, 202, 101))
        db.execute("UPDATE ozon_dictionary_sync_state SET completed_at = datetime('now', '-2 days')")
        self.assertFalse(Dictionary.has_values(9, 202, 101))
        self.snapshot()
        db.execute('DELETE FROM ozon_attribute_dictionary_values')
        self.assertFalse(Dictionary.has_values(9, 202, 101))

    def test_snapshot_and_completion_marker_roll_back_together(self):
        self.snapshot()
        # 模拟在替换值之后、提交完成标记时写入失败。
        db.execute('''CREATE TRIGGER fail_sync_marker BEFORE UPDATE ON ozon_dictionary_sync_state
                      BEGIN SELECT RAISE(ABORT, 'simulated interruption'); END''')
        with self.assertRaises(sqlite3.IntegrityError):
            Dictionary.replace_for_dictionary(9, 3, [{'value_id': 2, 'value': '新值'}], 202, 101)
        self.assertEqual([1], [row['value_id'] for row in Dictionary.find_by_dictionary_id(9, 202, 101)])
        self.assertTrue(Dictionary.has_values(9, 202, 101))

    @patch('services.ozon_api.get_attribute_values_full')
    def test_legacy_dictionary_refetches_and_merges_both_languages(self, get_full):
        self.seed_legacy()
        get_full.side_effect = [full([{'id': 1, 'value': '红色'}]), full([
            {'id': 1, 'value': 'Красный'}, {'id': 2, 'value': 'Синий'}])]
        result = sync_single_attribute_values(101, 202, 3, 9)
        self.assertTrue(result['success'])
        self.assertFalse(result['from_cache'])
        self.assertEqual(2, result['value_count'])
        self.assertTrue(Dictionary.has_values(9, 202, 101))
        rows = Dictionary.find_by_dictionary_id(9, 202, 101)
        self.assertEqual({1, 2}, {row['value_id'] for row in rows})
        self.assertIn('红色（Красный）', [row['value'] for row in rows])

    @patch('services.ozon_api.get_attribute_values_full')
    def test_language_failure_keeps_old_snapshot_and_reports_retryable_error(self, get_full):
        self.snapshot()
        get_full.side_effect = [full([{'id': 2, 'value': '新值'}]), OzonAPIError('连接中断')]
        result = sync_single_attribute_values(101, 202, 3, 9, force=True)
        self.assertFalse(result['success'])
        self.assertTrue(all(call.kwargs['refresh'] for call in get_full.call_args_list))
        self.assertEqual([1], [row['value_id'] for row in Dictionary.find_by_dictionary_id(9, 202, 101)])
        with patch('routes.category_routes.start_attr_values_sync') as start:
            response = self.single()
        self.assertEqual(200, response.status_code)
        self.assertEqual([1], [v['value_id'] for v in response.get_json()['data']])
        self.assertIn('连接中断', response.get_json()['refresh_error'])
        start.assert_not_called()
        with patch('routes.category_routes.start_attr_values_sync') as start:
            self.assertTrue(self.single('&refresh=1').get_json()['syncing'])
        self.assertTrue(start.call_args.args[-1])

    @patch('services.ozon_api.get_attribute_values_full')
    def test_completed_dictionary_skips_api_including_valid_empty(self, get_full):
        self.snapshot([])
        result = sync_single_attribute_values(101, 202, 3, 9)
        self.assertTrue(result['from_cache'])
        get_full.assert_not_called()

    @patch('routes.category_routes.start_attr_values_sync')
    def test_expired_complete_snapshot_is_served_while_refreshing(self, start):
        self.snapshot()
        db.execute("UPDATE ozon_dictionary_sync_state SET completed_at = datetime('now', '-2 days')")
        response = self.single().get_json()
        self.assertEqual([1], [v['value_id'] for v in response['data']])
        self.assertTrue(response['complete'])
        self.assertTrue(response['refreshing'])
        self.assertFalse(response.get('syncing', False))
        start.assert_called_once()
        start.reset_mock()
        with patch('routes.category_routes.is_attr_values_syncing', return_value=True):
            self.assertEqual([1], [v['value_id'] for v in self.single().get_json()['data']])
        start.assert_not_called()

    @patch('routes.category_routes.start_attr_values_sync')
    @patch('models.category.CategoryAttribute.find_by_category_and_attr_ids')
    def test_batch_serves_expired_snapshot_and_empty_snapshot_without_waiting(self, get_attrs, start):
        self.snapshot()
        Dictionary.replace_for_dictionary(10, 4, [], 202, 101)
        db.execute("UPDATE ozon_dictionary_sync_state SET completed_at = datetime('now', '-2 days')")
        get_attrs.return_value = [
            {'attribute_id': 3, 'dictionary_id': 9},
            {'attribute_id': 4, 'dictionary_id': 10}]
        response = self.client.post('/api/categories/attribute-values/batch', json={
            'description_category_id': 101, 'type_id': 202, 'attribute_ids': [3, 4]}).get_json()
        self.assertEqual([1], [v['value_id'] for v in response['data']['3']])
        self.assertEqual([], response['data']['4'])
        self.assertEqual([], response['pending_attribute_ids'])
        self.assertFalse(response['syncing'])
        self.assertEqual(['3', '4'], response['refreshing_attribute_ids'])
        self.assertEqual(2, start.call_count)

    @patch('routes.category_routes.start_attr_values_sync')
    def test_missing_snapshot_failure_remains_retryable(self, start):
        Dictionary.record_sync_failure(9, 202, 101, '网络错误')
        self.assertEqual(503, self.single().status_code)
        start.assert_not_called()

    @patch('routes.category_routes.start_attr_values_sync')
    @patch('models.category.CategoryAttribute.find_by_category_and_attr_ids')
    def test_batch_distinguishes_partial_complete_empty_and_failed(self, get_attrs, start):
        self.seed_legacy()
        Dictionary.replace_for_dictionary(10, 4, [], 202, 101)
        Dictionary.record_sync_failure(11, 202, 101, '网络错误')
        get_attrs.return_value = [
            {'attribute_id': 3, 'dictionary_id': 9},
            {'attribute_id': 4, 'dictionary_id': 10},
            {'attribute_id': 5, 'dictionary_id': 11}]
        response = self.client.post('/api/categories/attribute-values/batch', json={
            'description_category_id': 101, 'type_id': 202, 'attribute_ids': [3, 4, 5]}).get_json()
        self.assertEqual(['3'], response['pending_attribute_ids'])
        self.assertEqual({'5': '网络错误'}, response['errors'])
        self.assertEqual([], response['data']['4'])
        start.assert_called_once_with('101_202_3', 101, 202, 3, 9, False)

    @patch('routes.category_routes.start_attr_values_sync')
    @patch('models.category.CategoryAttribute.find_by_category_and_attr_ids')
    def test_batch_refresh_bypasses_complete_snapshot(self, get_attrs, start):
        self.snapshot()
        get_attrs.return_value = [{'attribute_id': 3, 'dictionary_id': 9}]
        response = self.client.post('/api/categories/attribute-values/batch', json={
            'description_category_id': 101, 'type_id': 202, 'attribute_ids': [3], 'refresh': True}).get_json()
        self.assertEqual(['3'], response['pending_attribute_ids'])
        start.assert_called_once_with('101_202_3', 101, 202, 3, 9, True)


class DictionaryPaginationTests(unittest.TestCase):
    def setUp(self):
        self.cache_get = patch('services.ozon_api._cache_get_with_language_alias', return_value=None).start()
        self.cache_set = patch('services.ozon_api._cache_set').start()
        self.api = patch('services.ozon_api._call_ozon_api').start()

    def tearDown(self):
        patch.stopall()

    def test_legacy_cache_is_repaired_after_all_pages_succeed(self):
        self.cache_get.return_value = {'result': [{'id': 99}], 'has_next': False, 'total': 1}
        self.api.side_effect = [
            {'result': [{'id': 1}], 'has_next': True},
            {'result': [{'id': 2}], 'has_next': False}]
        result = get_attribute_values_full(101, 202, 3)
        self.assertTrue(result['complete'])
        self.assertEqual([1, 2], [row['id'] for row in result['result']])
        self.assertEqual(1, self.api.call_args_list[1].args[1]['last_value_id'])
        self.cache_set.assert_called_once()

    def test_interrupted_second_page_is_not_cached(self):
        self.api.side_effect = [
            {'result': [{'id': 1}], 'has_next': True}, OzonAPIError('连接中断')]
        with self.assertRaises(OzonAPIError):
            get_attribute_values_full(101, 202, 3)
        self.cache_set.assert_not_called()

    def test_invalid_or_stalled_page_cannot_be_marked_complete(self):
        for pages in ([{}], [{'result': [], 'has_next': True}], [
                {'result': [{'id': 1}], 'has_next': True},
                {'result': [{'id': 1}], 'has_next': True}]):
            with self.subTest(pages=pages):
                self.api.side_effect = pages
                with self.assertRaises(OzonAPIError):
                    get_attribute_values_full(101, 202, 3)
                self.cache_set.assert_not_called()

    def test_force_refresh_skips_even_complete_disk_cache(self):
        self.cache_get.return_value = full([{'id': 1}])
        self.api.return_value = {'result': [{'id': 2}], 'has_next': False}
        result = get_attribute_values_full(101, 202, 3, refresh=True)
        self.cache_get.assert_not_called()
        self.assertEqual(2, result['result'][0]['id'])

    def test_complete_cache_is_reused(self):
        self.cache_get.return_value = full([])
        self.assertEqual(full([]), get_attribute_values_full(101, 202, 3))
        self.api.assert_not_called()


class DictionaryConcurrencyTests(unittest.TestCase):
    def test_batch_sync_limits_active_jobs_and_deduplicates_queued_keys(self):
        from routes import category_routes as routes
        from services import attribute_dictionary_service as coordinator
        release = threading.Event()
        full = threading.Event()
        guard = threading.Lock()
        threads = []
        active = 0
        maximum = 0
        started = 0
        thread_class = threading.Thread

        def sync(*args, **kwargs):
            nonlocal active, maximum, started
            with guard:
                started += 1
                active += 1
                maximum = max(maximum, active)
                if active == 4:
                    full.set()
            try:
                if not release.wait(5):
                    raise AssertionError('test worker release timed out')
            finally:
                with guard:
                    active -= 1

        def create_thread(*args, **kwargs):
            thread = thread_class(*args, **kwargs)
            threads.append(thread)
            return thread

        with patch('services.category_sync_service.sync_single_attribute_values', side_effect=sync), \
             patch.object(coordinator.threading, 'Thread', side_effect=create_thread):
            try:
                for attr_id in range(8):
                    key = f'concurrency_test_{attr_id}'
                    routes.start_attr_values_sync(key, 101, 202, attr_id, 9, False)
                    routes.start_attr_values_sync(key, 101, 202, attr_id, 9, False)
                self.assertTrue(full.wait(5), 'four workers should overlap their network waits')
                self.assertEqual(8, len(threads), 'queued keys must not start duplicate jobs')
                self.assertEqual(4, maximum)
            finally:
                release.set()
                for thread in threads:
                    thread.join(5)
        self.assertEqual(8, started)
        self.assertEqual(4, maximum)
        self.assertFalse(any(routes.is_attr_values_syncing(f'concurrency_test_{i}') for i in range(8)))


if __name__ == '__main__':
    unittest.main()
