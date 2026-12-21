"""Listing dates must come from verified Ozon dates, never local sync timestamps."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from models.online_product import OnlineProduct
from routes.online_product_routes import online_product_bp
from services.online_product_dates import save_dates, with_platform_dates


class OnlineListingDateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        patcher = patch.object(db, 'DB_PATH', str(Path(temp.name) / 'test.db'))
        patcher.start(); self.addCleanup(patcher.stop)
        db.init_db()
        db.execute("INSERT INTO stores(id,store_id,alias,currency) VALUES (1,'shop-a','Shop A','CNY')")
        db.execute("INSERT INTO stores(id,store_id,alias,currency) VALUES (2,'shop-b','Shop B','RUB')")
        self.item = OnlineProduct.upsert({'ozon_product_id': '123', 'store_id': 1, 'title': 'Old platform product'})
        self.app = Flask(__name__)
        self.app.register_blueprint(online_product_bp, url_prefix='/api')
        self.client = self.app.test_client()

    def test_list_exposes_persisted_date_without_platform_requests(self):
        save_dates(1, [{'id': 123, 'created_at': '2024-06-01T12:00:00+08:00'}])
        with patch('routes.online_product_routes.get_product_info') as upstream:
            rows = self.client.get('/api/online-products?storeId=1').get_json()['data']['list']
        self.assertEqual('2024-06-01T04:00:00+00:00', rows[0]['ozonCreatedAt'])
        self.assertEqual('CNY', rows[0]['currency'])
        self.assertNotEqual(rows[0]['createdAt'], rows[0]['ozonCreatedAt'])
        upstream.assert_not_called()

    def test_missing_platform_date_stays_unknown_despite_local_sync_time(self):
        OnlineProduct.update(self.item['id'], {'note': 'Updated locally'})
        row = self.client.get('/api/online-products').get_json()['data']['list'][0]
        self.assertIsNone(row['ozonCreatedAt'])
        self.assertTrue(row['createdAt'])
        self.assertTrue(row['updatedAt'])

    def test_metadata_is_keyed_by_shop_and_does_not_mutate_items(self):
        save_dates(1, [{'id': 123, 'created_at': '2024-01-01T00:00:00Z'}])
        save_dates(2, [{'id': 123, 'created_at': '2025-01-01T00:00:00Z'}])
        items = [{'storeId': 1, 'productId': '123'}, {'storeId': '2', 'ozonProductId': '123'},
                 {'storeId': 1, 'productId': 'missing'}, {'productId': '123'}]
        results = with_platform_dates(items)
        self.assertEqual(['2024-01-01T00:00:00+00:00', '2025-01-01T00:00:00+00:00', None, None],
                         [row['ozonCreatedAt'] for row in results])
        self.assertTrue(all('ozonCreatedAt' not in item for item in items))

    def test_single_sync_fills_listing_date_for_returned_row_and_future_lists(self):
        info = {'id': 123, 'offer_id': 'ABC', 'name': 'Updated', 'created_at': '2025-06-02T12:30:00Z'}
        with patch('routes.online_product_routes._get_store_info', return_value=('cid', 'fake-key', 'Shop A', 1)), \
                patch('routes.online_product_routes.get_product_info', return_value=info), \
                patch('routes.online_product_routes.get_product_content_ratings', return_value=[]):
            response = self.client.post(f"/api/online-products/{self.item['id']}/sync")
        self.assertEqual(200, response.status_code, response.get_json())
        self.assertEqual('2025-06-02T12:30:00+00:00', response.get_json()['data']['ozonCreatedAt'])
        row = self.client.get('/api/online-products').get_json()['data']['list'][0]
        self.assertEqual(response.get_json()['data']['ozonCreatedAt'], row['ozonCreatedAt'])


if __name__ == '__main__':
    unittest.main()
