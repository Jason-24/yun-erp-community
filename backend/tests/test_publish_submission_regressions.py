"""Publication races, partial failures and resumable retries; no upstream requests."""
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from models.product import Product, PublishRecord, PublishTask
from routes.publish_record_routes import publish_record_bp
from services import publish_service as service


class PublishSubmissionRegressions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        for target, kwargs in [
            ('db.DB_PATH', {'new': str(Path(temporary.name) / 'test.db')}),
            ('services.publish_service._get_store_currency', {'return_value': 'CNY'}),
            ('services.ozon_api._get_store_credentials', {'return_value': ('test-client', 'test-key')}),
            ('services.publish_service._executor.submit', {}),
            ('services.publish_service.push_stock_for_published_product', {'return_value': {'pushed': 0}}),
        ]:
            mocker = patch(target, **kwargs)
            mocked = mocker.start()
            self.addCleanup(mocker.stop)
            if target.endswith('_executor.submit'):
                self.queue = mocked
            if target.endswith('push_stock_for_published_product'):
                self.stock = mocked
        db.init_db()
        self.product = Product.create({'title': 'Test product', 'price': 100})
        self.record = PublishRecord.create({'productId': self.product['id'], 'storeId': 'shop', 'status': 'failed'})
        app = Flask(__name__)
        app.register_blueprint(publish_record_bp, url_prefix='/api')
        self.client = app.test_client()

    def submit(self):
        return self.client.post(f"/api/publish-records/{self.record['id']}/submit")

    def batch_submit(self, ids=None):
        return self.client.post('/api/publish-records/batch/submit', json={'ids': ids or [self.record['id']]})

    def test_single_enqueue_failure_is_reported_as_failure(self):
        self.queue.side_effect = RuntimeError('executor stopped')
        response = self.submit()
        self.assertEqual(400, response.status_code)
        self.assertEqual('failed', response.get_json()['data']['status'])
        self.assertEqual('failed', PublishRecord.find_by_id(self.record['id'])['status'])

    def test_batch_enqueue_failure_is_not_counted_as_submitted(self):
        self.queue.side_effect = RuntimeError('executor stopped')
        response = self.batch_submit()
        body = response.get_json()
        self.assertEqual(400, response.status_code)
        self.assertEqual(0, body['data']['count'])
        self.assertEqual(1, body['data']['failedCount'])
        self.assertEqual('failed', body['data']['results'][0]['status'])

    def test_batch_reports_success_failure_and_missing_records_separately(self):
        other = Product.create({'title': 'Second product'})
        failed = PublishRecord.create({'productId': other['id'], 'storeId': 'shop'})
        self.queue.side_effect = [None, RuntimeError('executor stopped')]
        response = self.batch_submit([self.record['id'], failed['id'], 'missing', self.record['id']])
        body = response.get_json()
        self.assertEqual(200, response.status_code)
        self.assertEqual((1, 1, 1), tuple(body['data'][key] for key in ('count', 'failedCount', 'skippedCount')))
        self.assertEqual(2, self.queue.call_count)

    def test_single_and_batch_do_not_replace_a_workers_newer_state(self):
        def finish_before_http_returns(_fn, task_id, *_args):
            task = PublishTask.update(task_id, {'status': 'processing', 'ozonTaskId': 'remote-task'})
            service._sync_publish_record(self.product, task)

        self.queue.side_effect = finish_before_http_returns
        for batch in (False, True):
            with self.subTest(batch=batch):
                for task in PublishTask.find_all():
                    PublishTask.update(task['id'], {'status': 'failed'})
                response = self.batch_submit() if batch else self.submit()
                self.assertEqual(200, response.status_code)
                record = PublishRecord.find_by_id(self.record['id'])
                self.assertEqual('processing', record['status'])
                self.assertEqual('remote-task', record['ozonTaskId'])

    def test_partial_sku_failure_keeps_polling_and_preserves_error_details(self):
        self.submit()
        task = PublishTask.find_all()[0]
        task = PublishTask.update(task['id'], {'status': 'processing', 'ozonTaskId': 'remote-task'})
        failed = {'offer_id': 'A', 'status': 'failed', 'errors': [{'code': 'INVALID', 'message': 'Invalid attribute'}]}
        pending = {'offer_id': 'B', 'status': 'processing', 'errors': []}
        with patch.object(service, 'get_import_info', return_value={'result': {'items': [failed, pending]}}):
            response = self.client.post(f"/api/publish-records/{self.record['id']}/refresh")
        record = response.get_json()['data']
        self.assertEqual('processing', record['status'])
        self.assertIn('Invalid attribute', record['error'])
        self.assertEqual('processing', Product.find_by_id(self.product['id'])['publishStatus'])
        self.assertEqual(1, len(service.PublishService.get_processing_tasks()))
        self.stock.assert_not_called()

        failed_b = {**pending, 'status': 'failed', 'errors': [{'message': 'No image'}]}
        with patch.object(service, 'get_import_info', return_value={'result': {'items': [failed, failed_b]}}):
            response = self.client.post(f"/api/publish-records/{self.record['id']}/refresh")
        self.assertEqual('failed', response.get_json()['data']['status'])
        self.assertIn('No image', response.get_json()['data']['error'])
        self.assertEqual([], service.PublishService.get_processing_tasks())

    def test_retry_reuses_payload_but_rebuilds_after_a_real_product_edit(self):
        task = service.PublishService.create_task(self.product['id'], store_id='shop', price_offset=5)
        with ExitStack() as stack:
            images = stack.enter_context(patch.object(service, 'preprocess_images_for_publish', return_value=(True, [])))
            stack.enter_context(patch.object(service, '_normalize_product_category_ids'))
            stack.enter_context(patch.object(service, 'match_attributes_by_name', return_value={}))
            stack.enter_context(patch.object(service, 'prefill_required_attributes', return_value={}))
            build = stack.enter_context(patch.object(service, 'build_ozon_product_items',
                side_effect=lambda product, **_: [{'offer_id': 'A', 'price': product['price']}]))
            stack.enter_context(patch.object(service, 'validate_ozon_product_items',
                return_value={'valid': True, 'warnings': []}))
            upstream = stack.enter_context(patch.object(service, 'import_products',
                side_effect=service.OzonAPIError('Invalid API request', 400)))
            stack.enter_context(patch.object(service._ozon_rate_limiter, 'acquire'))

            def run():
                service._publish_product_async(task['id'], self.product['id'], 'ozon', 'shop', price_offset=5)

            run()
            self.assertEqual('failed', PublishTask.find_by_id(task['id'])['status'])
            service.PublishService.retry_task(task['id'])
            run()
            self.assertEqual(1, images.call_count)
            self.assertEqual(1, build.call_count)
            self.assertEqual(105, upstream.call_args.args[0][0]['price'])
            self.assertEqual(100, Product.find_by_id(self.product['id'])['price'])

            Product.update(self.product['id'], {'price': 200})
            service.PublishService.retry_task(task['id'])
            run()
            self.assertEqual(2, images.call_count)
            self.assertEqual(2, build.call_count)
            self.assertEqual(205, upstream.call_args.args[0][0]['price'])


if __name__ == '__main__':
    unittest.main()
