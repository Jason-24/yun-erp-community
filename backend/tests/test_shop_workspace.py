# Modified by Yun-ERP maintainers to verify each store independently of row order.
"""Shop workspace scope: local inventory, per-store counts and saved sales."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from routes.online_product_routes import online_product_bp
from routes.sales_routes import sales_bp
from services.sales_storage import save_daily


class ShopWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        patcher = patch.object(db, 'DB_PATH', str(Path(temporary.name) / 'test.db'))
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()
        for store_id, currency in ((1, 'RUB'), (2, 'CNY'), (3, 'RUB')):
            db.execute("INSERT INTO stores (id,store_id,alias,currency,auth_status) VALUES (?,?,?,?, 'active')",
                       (store_id, f'seller-{store_id}', f'Shop {store_id}', currency))
        for store_id, status in ((1, 'onsale'), (1, 'offline'), (2, 'onsale')):
            db.execute('INSERT INTO online_products (store_id,title,status) VALUES (?,?,?)',
                       (store_id, f'Shop {store_id} product', status))
        app = Flask(__name__)
        app.register_blueprint(online_product_bp, url_prefix='/api')
        app.register_blueprint(sales_bp, url_prefix='/api')
        self.client = app.test_client()

    def test_inventory_list_and_status_counts_use_same_shop(self):
        for shop, count in (('1', 2), ('2', 1), ('3', 0), ('', 3)):
            products = self.client.get('/api/online-products', query_string={'storeId': shop}).get_json()['data']
            stats = self.client.get('/api/online-products/stats', query_string={'storeId': shop}).get_json()['data']
            self.assertEqual(count, products['total'])
            self.assertEqual(count, stats['total'])
            if shop:
                self.assertTrue(all(str(item['storeId']) == shop for item in products['list']))
        self.assertEqual(400, self.client.get('/api/online-products/stats?storeId=invalid').status_code)

    def test_all_shop_sales_reads_saved_snapshots_without_summing_money_or_calling_upstream(self):
        for store_id, revenue, units in ((1, 1200, 4), (2, 80, 2)):
            conn = db.get_connection()
            save_daily(conn, store_id, [{'date': '2026-10-20', 'revenue': revenue, 'orderedUnits': units}],
                       '2026-10-22T00:00:00Z')
            conn.commit()
            conn.close()
        with patch('routes.sales_routes.report_today') as today, patch('services.sales_service._call_ozon_api') as upstream:
            from datetime import date
            today.return_value = date(2026, 10, 22)
            response = self.client.get('/api/sales/stats', query_string={
                'storeId': 'all', 'dateFrom': '2026-10-20', 'dateTo': '2026-10-22'})
            self.assertEqual(200, response.status_code, response.get_json())
            data = response.get_json()['data']
            self.assertEqual('all', data['scope'])
            self.assertIsNone(data['snapshot'])
            # Store.find_all sorts by creation time, which can span several seconds.
            self.assertEqual(3, len(data['snapshots']))
            revenues = {row['store']['id']: row['snapshot']['revenue'] if row['snapshot'] else None
                        for row in data['snapshots']}
            self.assertEqual({1: 1200, 2: 80, 3: None}, revenues)
            self.assertNotIn('revenue', data)
            self.assertNotIn('api_key', response.get_data(as_text=True))
            upstream.assert_not_called()

    def test_content_score_sync_only_uses_selected_store(self):
        with patch('routes.online_product_routes._get_store_info', return_value=(None, None, '', None)) as credentials:
            response = self.client.post('/api/online-products/sync-content-scores', json={'storeId': 2})
            self.assertEqual(200, response.status_code)
            credentials.assert_called_once_with(2)
            self.assertEqual(1, response.get_json()['data']['failed'])


if __name__ == '__main__':
    unittest.main()
