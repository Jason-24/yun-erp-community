# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Record resubmission keeps its target shop; no image or Ozon requests are sent."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import Flask
import db
from models.account import Store
from models.product import Product, PublishRecord, PublishTask
from routes.publish_record_routes import publish_record_bp
from services import publish_service as service


class PublishRecordSubmitTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        for target, kwargs in [
            ('db.DB_PATH', {'new': str(Path(temporary.name) / 'test.db')}),
            ('services.publish_service._executor.submit', {}),
            ('services.publish_service._get_store_currency', {'return_value': 'CNY'}),
        ]:
            mocker = patch(target, **kwargs)
            mocked = mocker.start()
            self.addCleanup(mocker.stop)
            if target.endswith('_executor.submit'):
                self.queue = mocked
        db.init_db()
        Store.create('shop-a', '示例店铺 Пример', currency='CNY')
        Store.create('shop-b', 'Second shop', currency='CNY')
        app = Flask(__name__)
        app.register_blueprint(publish_record_bp, url_prefix='/api')
        self.client = app.test_client()

    def failed_record(self, store_id):
        product = Product.create({'title': 'Image retry product', 'platform': '1688'})
        task = PublishTask.create({'productId': product['id'], 'storeId': store_id,
                                   'status': 'failed', 'error': 'Image download failed'})
        return service._sync_publish_record(product, task)

    def test_single_retry_uses_the_existing_records_shop(self):
        record = self.failed_record('shop-b')
        response = self.client.post(f"/api/publish-records/{record['id']}/submit")
        result = response.get_json()
        self.assertEqual(200, response.status_code, result)
        self.assertEqual('shop-b', result['data']['storeId'])
        self.assertEqual('shop-b', self.queue.call_args.args[4])
        saved = PublishRecord.find_by_id(record['id'])
        self.assertEqual('shop-b', saved['storeId'])
        self.assertEqual('Second shop', saved['storeName'])
        self.assertEqual(result['data']['id'], saved['localTaskId'])
        self.assertIsNone(saved['error'])

    def test_batch_retry_keeps_each_records_own_shop(self):
        records = [self.failed_record(shop) for shop in ('shop-a', 'shop-b')]
        response = self.client.post('/api/publish-records/batch/submit',
                                    json={'ids': [record['id'] for record in records]})
        result = response.get_json()
        self.assertEqual(200, response.status_code, result)
        self.assertEqual(['submitted', 'submitted'],
                         [item['status'] for item in result['data']['results']])
        self.assertEqual(['shop-a', 'shop-b'],
                         [call.args[4] for call in self.queue.call_args_list])
        for record in records:
            saved = PublishRecord.find_by_id(record['id'])
            task = PublishTask.find_by_id(saved['localTaskId'])
            self.assertEqual(record['storeId'], task['storeId'])

    def test_repeat_submission_reuses_the_active_task_for_the_same_shop(self):
        record = self.failed_record('shop-a')
        first = self.client.post(f"/api/publish-records/{record['id']}/submit").get_json()
        second = self.client.post(f"/api/publish-records/{record['id']}/submit").get_json()
        self.assertEqual(200, first['code'], first)
        self.assertEqual(first['data']['id'], second['data']['id'])
        self.queue.assert_called_once()

    def test_missing_target_does_not_choose_an_arbitrary_existing_shop(self):
        record = self.failed_record(None)
        response = self.client.post(f"/api/publish-records/{record['id']}/submit")
        self.assertEqual(400, response.status_code)
        self.assertIn('请选择要发布到的 Ozon 店铺', response.get_json()['msg'])
        self.queue.assert_not_called()


if __name__ == '__main__':
    unittest.main()
