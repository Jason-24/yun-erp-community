"""Editor cache/drafts use a disposable database and mocked upstream only."""
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask
import db
from models.online_product import OnlineProduct
from models import online_product_editor as cache
from routes.online_product_routes import online_product_bp
from services.ozon_api import OzonAPIError


class OnlineEditorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(__file__)))
        self.addCleanup(temp.cleanup)
        database = patch('db.DB_PATH', os.path.join(temp.name, 'test.db'))
        database.start()
        self.addCleanup(database.stop)
        db.init_db()
        self.item = OnlineProduct.upsert({'ozon_product_id': '123', 'ozon_offer_id': 'offer-1',
                                         'sku': 'offer-1', 'title': '列表标题', 'price': 100, 'stock': 2})
        self.id = self.item['id']
        self.url = f'/api/online-products/{self.id}/edit-data'
        self.draft_url = f'/api/online-products/{self.id}/draft'
        self.app = Flask(__name__)
        self.app.register_blueprint(online_product_bp, url_prefix='/api')
        self.client = self.app.test_client()
        self.credentials = self.mock('routes.online_product_routes._get_store_info', ('cid', 'key', '', None))
        self.info = self.mock('routes.online_product_routes.get_product_info', {
            'id': 123, 'offer_id': 'offer-1', 'name': '平台标题', 'price': '200', 'old_price': '250',
            'stocks': {'stocks': [{'present': 8}]}, 'images': ['https://example.com/p.png'],
        })
        self.attrs = self.mock('routes.online_product_routes.get_product_attributes', [{'attributes': []}])
        self.description = self.mock('routes.online_product_routes.get_product_description', {'description': '完整描述'})
        self.mock('routes.online_product_routes._get_bilingual_category_attributes', [])
        self.mock('routes.online_product_routes.get_category_tree_bilingual', [])

    def mock(self, target, value):
        mocked = patch(target, return_value=value)
        result = mocked.start()
        self.addCleanup(mocked.stop)
        return result

    def open(self, refresh=False):
        response = self.client.get(self.url + ('?refresh=1' if refresh else ''))
        self.assertEqual(200, response.status_code, response.get_json())
        return response.get_json()['data']

    def test_complete_snapshot_survives_reinitialization_without_credentials(self):
        first = self.open()
        self.assertEqual('ozon', first['_editorCache']['source'])
        self.assertEqual(200, first['price'])
        self.assertEqual('完整描述', first['description'])
        db.init_db()
        self.credentials.return_value = (None, None, '', None)
        second = self.app.test_client().get(self.url).get_json()['data']
        self.assertEqual('local', second['_editorCache']['source'])
        self.assertEqual(first['images'], second['images'])
        self.assertEqual(200, second['price'])
        self.info.assert_called_once()
        self.attrs.assert_called_once()
        self.description.assert_called_once()
        self.credentials.assert_called_once()

    def test_concurrent_first_opens_fetch_upstream_once(self):
        def read(_):
            with self.app.test_client() as client:
                return client.get(self.url).status_code
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual([200] * 4, list(pool.map(read, range(4))))
        self.info.assert_called_once()

    def test_refresh_failure_keeps_complete_snapshot(self):
        self.open()
        self.description.side_effect = OzonAPIError('限流', status_code=429)
        self.assertEqual(429, self.client.get(self.url + '?refresh=1').status_code)
        self.assertEqual('完整描述', self.open()['description'])
        self.assertEqual(2, self.info.call_count)

    def test_partial_response_is_never_saved_as_complete(self):
        self.attrs.return_value = []
        self.assertEqual(502, self.client.get(self.url).status_code)
        self.assertIsNone(cache.read(self.id))
        self.attrs.return_value = [{'attributes': []}]
        self.description.side_effect = OzonAPIError('描述失败', status_code=502)
        self.assertEqual(502, self.client.get(self.url).status_code)
        self.assertIsNone(cache.read(self.id))

    def test_draft_is_durable_and_cannot_be_overwritten_by_refresh(self):
        product = self.open()
        product['title'] = '未发布草稿'
        self.assertEqual(200, self.client.put(self.draft_url, json=product).status_code)
        db.init_db()
        restored = self.open()
        self.assertEqual('未发布草稿', restored['title'])
        self.assertEqual('draft', restored['_editorCache']['source'])
        self.assertEqual('列表标题', OnlineProduct.find_by_id(self.id)['title'])
        self.assertEqual(409, self.client.get(self.url + '?refresh=1').status_code)
        self.info.assert_called_once()
        self.assertEqual(200, self.client.delete(self.draft_url).status_code)
        self.assertEqual('平台标题', self.open()['title'])

    def test_newer_list_sync_updates_price_without_destroying_draft(self):
        product = self.open()
        OnlineProduct.upsert({'ozon_product_id': '123', 'price': 300, 'stock': 0,
                              'last_synced_at': '2099-01-01 00:00:00'})
        fresh = self.open()
        self.assertEqual((300, 0), (fresh['price'], fresh['skus'][0]['stock']))
        self.client.put(self.draft_url, json=product)
        self.assertEqual(200, self.open()['price'])

    def test_submission_keeps_recoverable_draft_and_pending_task(self):
        product = self.open()
        product['title'] = '提交的新标题'
        self.mock('routes.online_product_routes.preprocess_images_for_publish', (True, []))
        self.mock('routes.online_product_routes.build_ozon_product_items', [{'offer_id': 'offer-1'}])
        self.mock('routes.online_product_routes.import_products', {'result': {'task_id': 456}})
        response = self.client.put(self.url, json=product)
        self.assertEqual(200, response.status_code, response.get_json())
        pending = self.open()
        self.assertEqual('456', pending['_editorCache']['taskId'])
        self.assertTrue(pending['_editorCache']['submittedAt'])
        self.assertEqual('列表标题', OnlineProduct.find_by_id(self.id)['title'])

    def test_deleted_product_removes_editor_data_and_invalid_drafts_are_rejected(self):
        self.open()
        self.assertEqual(400, self.client.put(self.draft_url, json=[]).status_code)
        OnlineProduct.delete(self.id)
        self.assertIsNone(cache.read(self.id))
        self.assertEqual(404, self.client.get(self.url).status_code)

    def test_failed_submission_preserves_draft_without_marking_platform_success(self):
        product = self.open()
        product['title'] = '提交失败后可恢复'
        self.mock('routes.online_product_routes.preprocess_images_for_publish', (True, []))
        self.mock('routes.online_product_routes.build_ozon_product_items', [{'offer_id': 'offer-1'}])
        submit = self.mock('routes.online_product_routes.import_products', None)
        submit.side_effect = OzonAPIError('平台拒绝', status_code=400)
        self.assertEqual(400, self.client.put(self.url, json=product).status_code)
        restored = self.open()
        self.assertEqual('提交失败后可恢复', restored['title'])
        self.assertIsNone(restored['_editorCache']['submittedAt'])

    def test_existing_ozon_images_do_not_block_price_edits_when_downloads_are_unavailable(self):
        product = self.open()
        url = 'https://ir-20.ozonstatic.cn/s3/multimedia-1-a/bag.jpg'
        product.update(images=[url], price=171, title='修改了售价的在线商品')
        product['skus'][0].update(images=[url], image=url, price=171)
        cfg = {'storage_type': 'qiniu', 'qiniu_domain': 'https://cdn.example.com'}
        self.mock('services.storage_service._get_storage_config', cfg)
        submitted = self.mock('routes.online_product_routes.import_products', {'result': {'task_id': 789}})
        with patch('services.image_transfer_service.net_guard.open_url', side_effect=AssertionError('must not download')) as download, \
                patch('services.image_transfer_service.storage.save_image', side_effect=AssertionError('must not rehost')) as upload:
            response = self.client.put(self.url, json=product)
        self.assertEqual(200, response.status_code, response.get_json())
        items = submitted.call_args.args[0]
        self.assertEqual([url], items[0]['images'])
        self.assertEqual('171', items[0]['price'])
        self.assertEqual(205.2, float(items[0]['old_price']))
        download.assert_not_called()
        upload.assert_not_called()

    def test_image_failure_retains_recoverable_edits_and_does_not_submit(self):
        product = self.open()
        product['title'] = '图片失败时保留的修改'
        self.mock('routes.online_product_routes.preprocess_images_for_publish', (False, ['无法读取图片：请检查代理/DNS']))
        submit = self.mock('routes.online_product_routes.import_products', None)
        response = self.client.put(self.url, json=product)
        self.assertEqual(400, response.status_code)
        self.assertEqual(product['title'], self.open()['title'])
        self.assertIsNone(self.open()['_editorCache']['submittedAt'])
        submit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
