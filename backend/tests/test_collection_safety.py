"""Collection save and publish safety, using a temporary DB and no upstream calls."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from models.product import Product, PublishTask
from routes.product_routes import product_bp
from routes.publish_routes import publish_bp
from services.publish_service import PublishService


class CollectionSafetyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        db_patch = patch.object(db, 'DB_PATH', str(Path(temporary.name) / 'test.db'))
        db_patch.start()
        self.addCleanup(db_patch.stop)
        db.init_db()
        self.product = Product.create({'title': 'Original', 'platform': 'manual'})
        app = Flask(__name__)
        app.register_blueprint(product_bp, url_prefix='/api')
        app.register_blueprint(publish_bp, url_prefix='/api')
        self.client = app.test_client()
        queue = patch('services.publish_service._executor.submit')
        self.queue = queue.start()
        self.addCleanup(queue.stop)

    def create_task(self, **kwargs):
        return PublishService.create_task(self.product['id'], store_id='seller', **kwargs)

    def test_stale_editor_cannot_erase_published_identity_or_state(self):
        stale = dict(self.product)
        Product.update(self.product['id'], {'status': 'published', 'publishStatus': 'published',
                                           'publishTaskId': 'current-task', 'ozonProductId': '12345'})
        stale['title'] = 'User edit'
        result = self.client.put(f'/api/products/{self.product["id"]}', json=stale)
        self.assertEqual(200, result.status_code)
        saved = Product.find_by_id(self.product['id'])
        self.assertEqual('User edit', saved['title'])
        self.assertEqual('published', saved['status'])
        self.assertEqual('published', saved['publishStatus'])
        self.assertEqual('current-task', saved['publishTaskId'])
        self.assertEqual('12345', saved['ozonProductId'])

    def test_state_only_edit_is_rejected(self):
        result = self.client.put(f'/api/products/{self.product["id"]}',
                                 json={'publishStatus': 'published', 'ozonProductId': 'fake'})
        self.assertEqual(400, result.status_code)
        self.assertIsNone(Product.find_by_id(self.product['id'])['ozonProductId'])

    def test_concurrent_publication_reserves_and_enqueues_one_task(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            tasks = list(workers.map(lambda _: self.create_task(), range(8)))
        self.assertEqual(1, len({task['id'] for task in tasks}))
        self.assertEqual(1, PublishTask.count())
        self.assertEqual(7, sum(task.get('reused', False) for task in tasks))
        self.queue.assert_called_once()
        self.assertEqual(tasks[0]['id'], Product.find_by_id(self.product['id'])['publishTaskId'])

    def test_processing_task_is_reused_but_terminal_task_allows_new_publication(self):
        first = self.create_task()
        PublishTask.update(first['id'], {'status': 'processing', 'ozonTaskId': 'upstream'})
        self.assertEqual(first['id'], self.create_task()['id'])
        PublishTask.update(first['id'], {'status': 'published'})
        second = self.create_task()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(2, self.queue.call_count)

    def test_other_store_cannot_overwrite_an_active_product_task(self):
        first = self.create_task()
        with self.assertRaisesRegex(ValueError, '其他店铺'):
            PublishService.create_task(self.product['id'], store_id='other')
        self.assertEqual(first['id'], Product.find_by_id(self.product['id'])['publishTaskId'])
        self.queue.assert_called_once()

    def test_enqueue_failure_releases_reservation(self):
        self.queue.side_effect = RuntimeError('queue stopped')
        first = self.create_task()
        self.assertEqual('failed', first['status'])
        self.queue.side_effect = None
        second = self.create_task()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual('pending', second['status'])

    def test_route_deduplicates_ids_and_reuses_task_across_requests(self):
        body = {'productIds': [self.product['id'], self.product['id']], 'storeId': 'seller'}
        one = self.client.post('/api/publish', json=body).get_json()
        two = self.client.post('/api/publish', json=body).get_json()
        self.assertEqual(1, one['data']['count'])
        self.assertEqual(one['data']['taskIds'], two['data']['taskIds'])
        self.assertTrue(two['data']['tasks'][0]['reused'])
        self.queue.assert_called_once()

    def test_publish_validates_selection_before_creating_tasks(self):
        for body in ({'productIds': 'bad', 'storeId': 'seller'},
                     {'productIds': [self.product['id']]},
                     {'productIds': [None], 'storeId': 'seller'}):
            self.assertEqual(400, self.client.post('/api/publish', json=body).status_code)
        self.queue.assert_not_called()

    def test_concurrent_retries_enqueue_only_once(self):
        failed = self.create_task()
        PublishTask.update(failed['id'], {'status': 'failed'})
        self.queue.reset_mock()
        def retry(_):
            try:
                return PublishService.retry_task(failed['id'])
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(retry, range(8)))
        self.assertEqual(1, sum(result is not None for result in results))
        self.queue.assert_called_once()
        self.assertEqual(1, PublishTask.count())

    def test_retry_of_old_failure_cannot_override_new_active_publication(self):
        old = self.create_task()
        PublishTask.update(old['id'], {'status': 'failed'})
        active = self.create_task()
        with self.assertRaisesRegex(ValueError, '正在执行'):
            PublishService.retry_task(old['id'])
        self.assertEqual(active['id'], Product.find_by_id(self.product['id'])['publishTaskId'])
        self.assertEqual('failed', PublishTask.find_by_id(old['id'])['status'])

    def test_retry_enqueue_failure_can_be_manually_retried(self):
        task = self.create_task()
        PublishTask.update(task['id'], {'status': 'failed'})
        self.queue.side_effect = RuntimeError('stopped')
        result = PublishService.retry_task(task['id'])
        self.assertEqual('failed', result['status'])
        self.queue.side_effect = None
        result = PublishService.retry_task(task['id'])
        self.assertEqual('pending', result['status'])


if __name__ == '__main__':
    unittest.main()
