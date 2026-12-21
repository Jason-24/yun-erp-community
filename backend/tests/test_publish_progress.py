import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask
import db
from models.product import Product, PublishTask, PublishRecord
from routes.publish_record_routes import publish_record_bp
from services import publish_service as service
from services.ozon_api import OzonAPIError


class PublishProgressTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(__file__)))
        self.addCleanup(temp.cleanup)
        database = patch('db.DB_PATH', os.path.join(temp.name, 'test.db'))
        database.start(); self.addCleanup(database.stop)
        currency = patch.object(service, '_get_store_currency', return_value='CNY')
        currency.start(); self.addCleanup(currency.stop)
        db.init_db()
        self.product = Product.create({'title': '商品'})
        self.task = PublishTask.create({'productId': self.product['id'], 'status': 'processing', 'ozonTaskId': 'remote-1'})
        self.record = service._sync_publish_record(self.product, self.task)
        self.app = Flask(__name__)
        self.app.register_blueprint(publish_record_bp, url_prefix='/api')
        self.client = self.app.test_client()

    def test_reads_reconcile_stale_processing_records_from_local_failure_without_network(self):
        PublishTask.update(self.task['id'], {'status': 'failed', 'ozonTaskId': None, 'error': '图片下载失败'})
        PublishRecord.update(self.record['id'], {'ozonTaskId': None, 'localTaskId': None})
        with patch.object(service, 'get_import_info') as upstream:
            rows = self.client.get('/api/publish-records').get_json()['data']['list']
            self.assertEqual('failed', rows[0]['status'])
            self.assertEqual('图片下载失败', rows[0]['error'])
            self.assertEqual(1, self.client.get('/api/publish-records/stats').get_json()['data']['stats']['failed'])
            data = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()
            self.assertEqual('failed', data['data']['status'])
            self.assertIn('图片下载失败', data['msg'])
            upstream.assert_not_called()

    def test_platform_empty_result_records_real_check_time(self):
        with patch.object(service, 'get_import_info', return_value={'result': {'items': []}}):
            result = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()
        self.assertEqual(200, result['code'])
        self.assertEqual('processing', result['data']['status'])
        self.assertTrue(result['data']['lastCheckedAt'])
        self.assertTrue(result['data']['lastCheckSucceeded'])
        self.assertIn('尚未返回', result['msg'])

    def test_sync_local_failure_explains_that_there_is_no_platform_task(self):
        PublishTask.update(self.task['id'], {'status': 'failed', 'ozonTaskId': None,
                                            'error': '图片下载失败'})
        with patch.object(service, 'get_import_info') as upstream:
            result = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()
        self.assertEqual(200, result['code'])
        self.assertTrue(result['localOnly'])
        self.assertIn('尚未提交到 Ozon', result['msg'])
        self.assertIn('重试', result['msg'])
        self.assertIn('图片下载失败', result['msg'])
        upstream.assert_not_called()

    def test_batch_sync_counts_local_failures_separately_from_platform_queries(self):
        PublishTask.update(self.task['id'], {'status': 'failed', 'ozonTaskId': None,
                                            'error': '图片下载失败'})
        with patch.object(service, 'get_import_info') as upstream:
            result = self.client.post('/api/publish-records/batch/refresh',
                                      json={'ids': [self.record['id']]}).get_json()
        self.assertEqual(0, result['data']['refreshed'])
        self.assertEqual(1, result['data']['localOnly'])
        upstream.assert_not_called()

    def test_sync_uses_the_task_target_shop_credentials(self):
        PublishTask.update(self.task['id'], {'storeId': 'target-shop'})
        PublishRecord.update(self.record['id'], {'storeId': 'target-shop'})
        with patch('services.ozon_api._get_store_credentials', return_value=('target-client', 'fake-key')) as credentials, \
                patch.object(service, 'get_import_info', return_value={'result': {'items': []}}) as upstream:
            result = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()
        self.assertEqual(200, result['code'])
        self.assertFalse(result['localOnly'])
        credentials.assert_called_once_with('target-shop')
        upstream.assert_called_once_with('remote-1', client_id='target-client', api_key='fake-key')

    def test_platform_query_error_is_failure_not_fake_success_or_terminal_task_failure(self):
        with patch.object(service, 'get_import_info', side_effect=OzonAPIError('连接超时', 504)):
            result = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()
        self.assertEqual(502, result['code'])
        self.assertEqual('processing', result['data']['status'])
        self.assertFalse(result['data']['lastCheckSucceeded'])
        self.assertIn('连接超时', result['data']['queryLastError'])
        self.assertEqual('processing', PublishTask.find_by_id(self.task['id'])['status'])

    def test_image_preprocessing_failure_updates_the_record_before_return(self):
        PublishTask.update(self.task['id'], {'status': 'pending', 'ozonTaskId': None})
        with patch.object(service, 'preprocess_images_for_publish', return_value=(False, ['图片地址不可访问'])):
            service._publish_product_async(self.task['id'], self.product['id'], 'ozon')
        updated = PublishRecord.find_by_id(self.record['id'])
        self.assertEqual('failed', updated['status'])
        self.assertIn('图片地址不可访问', updated['error'])
        self.assertEqual('images', updated['stage'])

    def test_product_filter_only_returns_requested_collected_products(self):
        data = self.client.get('/api/publish-records?productIds=another-product').get_json()['data']
        self.assertEqual([], data['list'])

    def test_assembly_timeout_becomes_visible_failure_without_submitting(self):
        clock = [0]
        def slow_match(_product):
            clock[0] = 181
            return {}
        with patch('services.ozon_api.time.monotonic', side_effect=lambda: clock[0]), \
                patch.object(service, 'preprocess_images_for_publish', return_value=(True, [])), \
                patch.object(service, 'match_attributes_by_name', side_effect=slow_match), \
                patch.object(service, 'prefill_required_attributes', return_value={}), \
                patch.object(service, 'build_ozon_product_items', return_value=[{'offer_id': 'A'}]), \
                patch.object(service, 'validate_ozon_product_items', return_value={'valid': True, 'warnings': []}), \
                patch.object(service, 'import_products') as upstream:
            service._publish_product_async(self.task['id'], self.product['id'], 'ozon', 'shop')
        updated = PublishRecord.find_by_id(self.record['id'])
        self.assertEqual('failed', updated['status'])
        self.assertIn('超过时间限制', updated['error'])
        self.assertEqual(updated['error'], Product.find_by_id(self.product['id'])['publishError'])
        upstream.assert_not_called()

    def test_old_preparation_cache_rebuilds_with_current_image_selection(self):
        PublishTask.update(self.task['id'], {'ozonTaskId': None, 'progress': {
            'step': 'assembled', 'pricePolicyVersion': 1,
            'productFingerprint': service._publish_product_fingerprint(self.product),
            'ozonItems': [{'offer_id': 'old-gallery'}]}})
        with patch.object(service, 'preprocess_images_for_publish', return_value=(False, ['Test stop'])) as images, \
                patch.object(service, 'import_products') as upstream:
            service._publish_product_async(self.task['id'], self.product['id'], 'ozon', 'shop')
        images.assert_called_once()
        upstream.assert_not_called()

    def test_flow_preserves_reached_stages_and_exposes_them_through_local_reads(self):
        for stage in ('images', 'assembling', 'submitting', 'platform', 'platform'):
            service._set_publish_stage(self.task['id'], self.product, stage, f'Stage {stage}')
        with patch.object(service, 'get_import_info') as upstream:
            record = self.client.get(f"/api/publish-records/{self.record['id']}").get_json()['data']
        self.assertEqual(['images', 'assembling', 'submitting', 'platform'],
                         [entry['stage'] for entry in record['stageHistory']])
        self.assertTrue(all(entry['startedAt'] for entry in record['stageHistory']))
        self.assertEqual(self.task['createdAt'], record['taskStartedAt'])
        upstream.assert_not_called()

    def test_flow_retains_individual_sku_feedback_and_completion_time(self):
        items = [{'offer_id': 'A', 'status': 'failed', 'errors': [{'message': 'Invalid size'}]},
                 {'offer_id': 'B', 'status': 'processing', 'errors': []}]
        with patch.object(service, 'get_import_info', return_value={'result': {'items': items}}):
            record = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()['data']
        self.assertEqual(['A', 'B'], [row['offerId'] for row in record['skuProgress']])
        self.assertEqual(['Invalid size'], record['skuProgress'][0]['errors'])
        self.assertIsNone(record['completedAt'])
        items[1]['status'] = 'failed'
        with patch.object(service, 'get_import_info', return_value={'result': {'items': items}}):
            record = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()['data']
        self.assertEqual('failed', record['status'])
        self.assertTrue(record['completedAt'])
        self.assertEqual(record['skuProgress'], PublishTask.find_by_id(self.task['id'])['skuProgress'])

    def test_retry_resets_old_progress_but_preserves_payload_cache(self):
        progress = {'step': 'assembled', 'ozonItems': [{'offer_id': 'A'}]}
        PublishTask.update(self.task['id'], {'status': 'failed', 'ozonTaskId': None,
            'stage': 'submitting', 'stageHistory': [{'stage': 'images'}],
            'imageProgress': {'status': 'completed'}, 'skuProgress': [{'offerId': 'old'}],
            'queryLastError': 'Old query error', 'completedAt': 'old', 'progress': progress})
        with patch.object(service._executor, 'submit'):
            task = service.PublishService.retry_task(self.task['id'])
        self.assertEqual('queued', task['stage'])
        self.assertEqual(['queued'], [entry['stage'] for entry in task['stageHistory']])
        self.assertIsNone(task['imageProgress'])
        self.assertIsNone(task['completedAt'])
        self.assertIsNone(task['queryLastError'])
        self.assertEqual([], task['skuProgress'])
        self.assertEqual(progress, task['progress'])

    def newer_task(self, **fields):
        PublishTask.update(self.task['id'], {'createdAt': '2026-01-01T00:00:00+00:00'})
        task = PublishTask.create({'productId': self.product['id'], 'status': 'published',
                                   'ozonTaskId': 'remote-new', 'stockPushed': True, **fields})
        task = PublishTask.update(task['id'], {'createdAt': '2026-02-01T00:00:00+00:00'})
        Product.update(self.product['id'], {'publishTaskId': task['id'], 'publishStatus': task['status']})
        return task

    def test_old_warning_does_not_overwrite_a_new_successful_submission(self):
        newest = self.newer_task()
        record = service._sync_publish_record(self.product, newest)
        old = PublishTask.update(self.task['id'], {'status': 'published_with_errors', 'error': '旧划线价 79'})
        service._sync_publish_record(self.product, old)
        stored = PublishRecord.find_by_id(record['id'])
        self.assertEqual('published', stored['status'])
        self.assertEqual(newest['id'], stored['localTaskId'])
        self.assertIsNone(stored['error'])

    def test_reads_repair_an_old_task_pointer_using_submission_time_not_last_poll_time(self):
        newest = self.newer_task()
        PublishTask.update(self.task['id'], {'status': 'published_with_errors', 'error': '过期警告',
                                             'updatedAt': '2099-01-01T00:00:00+00:00'})
        rows = self.client.get('/api/publish-records').get_json()['data']['list']
        self.assertEqual(newest['id'], rows[0]['localTaskId'])
        self.assertEqual('published', rows[0]['status'])
        self.assertIsNone(rows[0]['error'])
        with patch.object(service, 'get_import_info', return_value={'result': {'items': [
            {'status': 'imported', 'product_id': 901, 'errors': []}]}}) as upstream:
            response = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()
        self.assertEqual('remote-new', upstream.call_args.args[0])
        self.assertEqual('published', response['data']['status'])

    def test_late_old_query_neither_rolls_back_product_state_nor_pushes_old_stock(self):
        newest = self.newer_task()
        service._sync_publish_record(self.product, newest)
        with patch.object(service, 'get_import_info', return_value={'result': {'items': [
            {'status': 'imported', 'product_id': 901, 'errors': [{'code': 'price', 'message': '旧划线价'}]}]}}), \
                patch.object(service, 'push_stock_for_published_product') as stock:
            service.PublishService.check_status(self.task)
        self.assertEqual('published', Product.find_by_id(self.product['id'])['publishStatus'])
        self.assertEqual('published', PublishRecord.find_by_id(self.record['id'])['status'])
        stock.assert_not_called()

    def test_new_local_submission_does_not_inherit_old_ozon_task_id(self):
        newest = self.newer_task(status='pending', ozonTaskId=None)
        rows = self.client.get('/api/publish-records').get_json()['data']['list']
        self.assertEqual(newest['id'], rows[0]['localTaskId'])
        self.assertIsNone(rows[0]['ozonTaskId'])
        self.assertEqual('processing', rows[0]['status'])

    def test_explicit_retry_is_ordered_by_its_new_attempt_time(self):
        newest = self.newer_task()
        retry = {**self.task, 'attemptStartedAt': '2026-03-01T00:00:00+00:00'}
        self.assertEqual(retry['id'], service.latest_publish_task([newest, retry], self.product['id'], None)['id'])

    def test_a_submission_created_during_a_query_supersedes_the_old_response(self):
        def old_response(*args, **kwargs):
            newest = self.newer_task(status='processing')
            service._sync_publish_record(self.product, newest)
            return {'result': {'items': [{'status': 'imported', 'product_id': 901,
                                          'errors': [{'code': 'price', 'message': '过期划线价'}]}]}}
        with patch.object(service, 'get_import_info', side_effect=old_response), \
                patch.object(service, 'push_stock_for_published_product') as stock:
            result = self.client.post(f"/api/publish-records/{self.record['id']}/refresh").get_json()
        self.assertEqual('processing', result['data']['status'])
        self.assertIn('最新任务', result['msg'])
        self.assertNotEqual(self.task['id'], result['data']['localTaskId'])
        self.assertIsNone(result['data']['error'])
        stock.assert_not_called()

    def test_price_mode_survives_the_real_product_save_endpoint(self):
        from routes.product_routes import product_bp
        self.app.register_blueprint(product_bp, url_prefix='/api')
        for mode in ('manual', 'auto'):
            response = self.client.put(f"/api/products/{self.product['id']}",
                                       json={'price': 170, 'oldPrice': 200, 'oldPriceMode': mode})
            self.assertEqual(200, response.status_code)
            self.assertEqual(mode, Product.find_by_id(self.product['id'])['oldPriceMode'])


if __name__ == '__main__':
    unittest.main()
