# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Published titles resolve Ozon SKU links without confusing seller product IDs."""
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
from services.ozon_api import OzonAPIError


class ProductMarketplaceLinkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        patcher = patch.object(db, 'DB_PATH', str(Path(temporary.name) / 'test.db'))
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()
        db.execute("INSERT INTO stores (id,store_id,client_id,api_key,auth_status) VALUES (1,'seller','client','fake-key','active')")
        self.product = Product.create({'title': 'Published title', 'publishStatus': 'published',
                                       'ozonProductId': '123', 'storeId': 1})
        app = Flask(__name__)
        app.register_blueprint(product_bp, url_prefix='/api')
        self.client = app.test_client()
        self.path = f'/api/products/{self.product["id"]}/marketplace'
        mocker = patch('services.product_link_service.get_product_info_list', return_value=[{'id': 123, 'sku': 987}])
        self.upstream = mocker.start()
        self.addCleanup(mocker.stop)

    def test_redirects_using_ozon_sku_and_reuses_cache(self):
        for _ in range(2):
            response = self.client.get(self.path)
            self.assertEqual(302, response.status_code)
            self.assertEqual('https://www.ozon.ru/product/987/', response.location)
            self.assertEqual('no-store', response.headers['Cache-Control'])
        self.upstream.assert_called_once_with(['123'], client_id='client', api_key='fake-key')
        self.assertEqual('987', Product.find_by_id(self.product['id'])['ozonMarketplaceSku'])

    def test_legacy_success_and_sources_sku_are_supported(self):
        Product.update(self.product['id'], {'publishStatus': None, 'status': 'published'})
        self.upstream.return_value = [{'id': 123, 'sources': [{'sku': 456, 'source': 'fbs'}]}]
        self.assertEqual('https://www.ozon.ru/product/456/', self.client.get(self.path).location)

    def test_processing_failed_partial_and_draft_never_query_ozon(self):
        for state in ('processing', 'failed', 'published_with_errors', 'pending', 'unpublished'):
            Product.update(self.product['id'], {'status': 'published', 'publishStatus': state})
            response = self.client.get(self.path)
            self.assertEqual(409, response.status_code, state)
            self.assertIn('text/html', response.content_type)
            self.assertNotIn('fake-key', response.get_data(as_text=True))
        self.upstream.assert_not_called()

    def test_product_id_is_never_used_as_public_sku_fallback(self):
        self.upstream.return_value = [{'id': 123, 'offer_id': '987', 'sku': 0, 'sources': []}]
        response = self.client.get(self.path)
        self.assertEqual(409, response.status_code)
        self.assertIsNone(response.location)
        self.assertNotIn('https://www.ozon.ru/product/123', response.get_data(as_text=True))

    def test_wrong_product_or_invalid_sku_never_redirects(self):
        for data in ([{'id': 999, 'sku': 987}], [{'id': 123, 'sku': 'https://evil.example'}]):
            self.upstream.return_value = data
            self.assertEqual(409, self.client.get(self.path).status_code)

    def test_store_and_task_context_are_required_and_scoped(self):
        Product.update(self.product['id'], {'storeId': None})
        self.assertEqual(409, self.client.get(self.path).status_code)
        self.upstream.assert_not_called()
        task = PublishTask.create({'productId': self.product['id'], 'storeId': 1})
        Product.update(self.product['id'], {'publishTaskId': task['id']})
        self.assertEqual(302, self.client.get(self.path).status_code)

    def test_changing_publish_identity_invalidates_cached_sku(self):
        self.client.get(self.path)
        Product.update(self.product['id'], {'ozonProductId': '321'})
        self.upstream.return_value = [{'id': 321, 'sku': 654}]
        self.assertEqual('https://www.ozon.ru/product/654/', self.client.get(self.path).location)
        self.assertEqual(2, self.upstream.call_count)

    def test_publish_task_seller_id_resolves_to_local_shop_and_caches_the_link(self):
        # Actual publishing stores an external seller ID in the task, not stores.id.
        db.execute("UPDATE stores SET store_id='9000001' WHERE id=1")
        task = PublishTask.create({'productId': self.product['id'], 'storeId': '9000001'})
        Product.update(self.product['id'], {'storeId': None, 'publishTaskId': task['id']})
        for _ in range(2):
            response = self.client.get(self.path)
            self.assertEqual(302, response.status_code)
            self.assertEqual('https://www.ozon.ru/product/987/', response.location)
        self.upstream.assert_called_once_with(['123'], client_id='client', api_key='fake-key')
        self.assertEqual(1, Product.find_by_id(self.product['id'])['ozonMarketplaceStoreId'])

    def test_direct_legacy_seller_id_is_also_supported(self):
        db.execute("UPDATE stores SET store_id='9000001' WHERE id=1")
        Product.update(self.product['id'], {'storeId': '9000001'})
        self.assertEqual(302, self.client.get(self.path).status_code)
        self.upstream.assert_called_once_with(['123'], client_id='client', api_key='fake-key')

    def test_task_seller_id_takes_priority_over_another_shops_colliding_local_id(self):
        db.execute("UPDATE stores SET store_id='2' WHERE id=1")
        db.execute("INSERT INTO stores (id,store_id,client_id,api_key,auth_status) "
                   "VALUES (2,'other-seller','wrong-client','wrong-key','active')")
        task = PublishTask.create({'productId': self.product['id'], 'storeId': '2'})
        Product.update(self.product['id'], {'storeId': None, 'publishTaskId': task['id']})
        self.assertEqual(302, self.client.get(self.path).status_code)
        self.upstream.assert_called_once_with(['123'], client_id='client', api_key='fake-key')
        # A product's explicit local shop ID retains its original meaning.
        Product.update(self.product['id'], {'storeId': 2})
        self.assertEqual(302, self.client.get(self.path).status_code)
        self.assertEqual('wrong-client', self.upstream.call_args.kwargs['client_id'])

    def test_task_shop_change_during_lookup_does_not_cache_or_redirect_stale_link(self):
        task = PublishTask.create({'productId': self.product['id'], 'storeId': 'seller'})
        Product.update(self.product['id'], {'storeId': None, 'publishTaskId': task['id']})
        def change_shop(*args, **kwargs):
            PublishTask.update(task['id'], {'storeId': 'another-seller'})
            return [{'id': 123, 'sku': 987}]
        self.upstream.side_effect = change_shop
        response = self.client.get(self.path)
        self.assertEqual(409, response.status_code)
        self.assertIsNone(response.location)
        self.assertNotIn('ozonMarketplaceSku', Product.find_by_id(self.product['id']))

    def test_missing_foreign_or_unauthorized_task_shop_never_uses_another_store(self):
        for owner, reference in [('unrelated-product', 'seller'), (self.product['id'], 'missing-seller')]:
            task = PublishTask.create({'productId': owner, 'storeId': reference})
            Product.update(self.product['id'], {'storeId': None, 'publishTaskId': task['id']})
            self.assertEqual(409, self.client.get(self.path).status_code)
        task = PublishTask.create({'productId': self.product['id'], 'storeId': 'seller'})
        Product.update(self.product['id'], {'publishTaskId': task['id']})
        db.execute("UPDATE stores SET auth_status='pending' WHERE id=1")
        self.assertEqual(409, self.client.get(self.path).status_code)
        self.upstream.assert_not_called()

    def test_upstream_failure_is_friendly_and_does_not_leak_error_details(self):
        self.upstream.side_effect = OzonAPIError('fake-key error detail', 429)
        response = self.client.get(self.path)
        self.assertEqual(429, response.status_code)
        self.assertIn('稍后', response.get_data(as_text=True))
        self.assertNotIn('fake-key', response.get_data(as_text=True))
        self.assertNotIn('ozonMarketplaceSku', Product.find_by_id(self.product['id']))

    def test_republish_during_lookup_does_not_redirect_to_previous_product(self):
        def republish(*args, **kwargs):
            Product.update(self.product['id'], {'ozonProductId': '999', 'publishStatus': 'processing'})
            return [{'id': 123, 'sku': 987}]
        self.upstream.side_effect = republish
        response = self.client.get(self.path)
        self.assertEqual(409, response.status_code)
        self.assertIsNone(response.location)
        self.assertNotIn('ozonMarketplaceSku', Product.find_by_id(self.product['id']))


if __name__ == '__main__':
    unittest.main()
