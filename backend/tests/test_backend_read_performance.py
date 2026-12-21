"""Guard read complexity and compatibility without timing-dependent assertions."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask
import db
from models.business_store import write_record
from models.product import Product
from routes import dashboard_routes as dashboard
from routes import publish_record_routes as records


class ReadSnapshotTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(dashboard.dashboard_bp, url_prefix='/api')
        app.register_blueprint(records.publish_record_bp, url_prefix='/api')
        self.client = app.test_client()

    def test_dashboard_reads_each_collection_once_and_refreshes_next_request(self):
        with patch.object(dashboard.Product, 'find_all', side_effect=[[], [
                {'id': 'new', 'status': 'unpublished'}]]) as products, \
                patch.object(dashboard.PublishRecord, 'find_all', return_value=[]) as published, \
                patch.object(dashboard.OnlineProduct, 'get_stats', return_value={'total': 0}), \
                patch.object(dashboard.Store, 'find_all', return_value=[]), \
                patch.object(dashboard, 'get_ai_config', return_value={}):
            first = self.client.get('/api/dashboard/stats').get_json()['data']
            products.assert_called_once_with()
            published.assert_called_once_with()
            second = self.client.get('/api/dashboard/stats').get_json()['data']
            self.assertEqual(2, products.call_count)
            self.assertEqual(2, published.call_count)
        self.assertEqual(0, first['todoTotal'])
        self.assertEqual(1, second['todoTotal'])

    def test_index_keeps_legacy_matching_and_retry_order(self):
        tasks = [
            {'id': 'old', 'productId': 'p', 'storeId': 7, 'createdAt': '3',
             'attemptStartedAt': '1', 'ozonTaskId': 10},
            {'id': 'new', 'productId': 'p', 'storeId': '7', 'createdAt': '2',
             'attemptStartedAt': '4', 'ozonTaskId': 20},
            {'id': 'no-store', 'productId': 'q', 'createdAt': '1'},
            {'id': 'null-store', 'productId': 'r', 'storeId': None},
            {'id': 'no-product', 'storeId': 'other', 'ozonTaskId': 90},
        ]
        cases = [
            {'productId': 'p', 'storeId': 7, 'localTaskId': 'old', 'ozonTaskId': 10},
            {'productId': 'p'},
            {'productId': 'p', 'storeId': 'absent'},
            {'productId': 'q'},
            {'storeId': '7', 'localTaskId': 'old'},
            {'ozonTaskId': 90},
            {'productId': 'r', 'storeId': 'None'},
            {'productId': 'absent', 'ozonTaskId': 123},
            {},
        ]
        lookup = records._PublishTaskLookup(tasks)
        for record in cases:
            with self.subTest(record=record):
                record = {'id': 'record', **record}
                self.assertEqual(records._find_task_for_record(record, tasks),
                                 records._find_task_for_record(record, lookup))
        self.assertEqual('new', records._find_task_for_record(cases[0], lookup)['id'])

    def test_latest_task_selection_runs_once_per_product_store_group(self):
        tasks = [{'id': str(i), 'productId': 'p', 'storeId': 's',
                  'createdAt': str(i).zfill(4)} for i in range(100)]
        with patch.object(records, 'latest_publish_task', wraps=records.latest_publish_task) as latest:
            lookup = records._PublishTaskLookup(tasks)
            for _ in range(100):
                found = records._find_task_for_record({'productId': 'p', 'storeId': 's'}, lookup)
                self.assertEqual('99', found['id'])
            latest.assert_called_once()

    def test_product_filter_precedes_decoration_but_status_uses_latest_task(self):
        raw = [{'id': 'r1', 'productId': 'p', 'storeId': 's', 'status': 'published'},
               {'id': 'r2', 'productId': 'other', 'status': 'failed'}]
        tasks = [{'id': 'task', 'productId': 'p', 'storeId': 's', 'status': 'failed'}]
        with patch.object(records.PublishRecord, 'find_all', return_value=raw), \
                patch.object(records.PublishTask, 'find_all', return_value=tasks), \
                patch.object(records, '_with_currency', side_effect=lambda item: item), \
                patch.object(records, '_with_task_state', wraps=records._with_task_state) as decorate:
            response = self.client.get('/api/publish-records?productIds=p&status=failed')
            self.assertEqual(200, response.status_code)
            data = response.get_json()['data']
            self.assertEqual(['r1'], [item['id'] for item in data['list']])
            self.assertEqual('failed', data['list'][0]['status'])
            decorate.assert_called_once()


class ProductStatusAggregationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db_path = patch.object(db, 'DB_PATH', os.path.join(directory.name, 'test.db'))
        db_path.start()
        self.addCleanup(db_path.stop)
        db.init_db()
        self.conn = db.get_connection()
        self.addCleanup(self.conn.close)
        for item in [
            {'id': 'draft', 'status': 'unpublished'}, {'id': 'missing'},
            {'id': 'null', 'status': None}, {'id': 'unknown', 'status': 'other'},
            {'id': 'scheduled', 'status': 'scheduled'}, {'id': 'live', 'status': 'published'},
        ]:
            write_record(self.conn, 'products', item, insert=True)
        self.conn.commit()

    def test_missing_null_and_unknown_status_match_original_statistics(self):
        with patch.object(Product, 'find_all', side_effect=AssertionError('Full scan in Python')):
            self.assertEqual({'unpublished': 2, 'scheduled': 1, 'published': 1},
                             Product.get_status_stats())
        Product.update('draft', {'status': 'published'})
        Product.delete('scheduled')
        self.assertEqual({'unpublished': 1, 'scheduled': 0, 'published': 2},
                         Product.get_status_stats())

    def test_existing_database_gets_index_and_aggregation_uses_it(self):
        self.conn.execute('DROP INDEX idx_products_status_stats')
        self.conn.commit()
        db.init_db()
        db.init_db()
        with patch('models.product.query', wraps=db.query) as query:
            Product.get_status_stats()
        statement = query.call_args.args[0]
        plan = db.query('EXPLAIN QUERY PLAN ' + statement)
        self.assertIn('idx_products_status_stats', ' '.join(row['detail'] for row in plan))

    def test_damaged_legacy_json_does_not_block_index_or_valid_statistics(self):
        self.conn.execute("INSERT INTO products (id, data) VALUES (?, ?)", ('damaged', '{broken'))
        self.conn.execute("INSERT INTO products (id, data) VALUES (?, ?)", ('array', '[]'))
        self.conn.commit()
        self.conn.execute('DROP INDEX idx_products_status_stats')
        self.conn.commit()
        db.init_db()
        self.assertEqual({'unpublished': 2, 'scheduled': 1, 'published': 1},
                         Product.get_status_stats())


if __name__ == '__main__':
    unittest.main()
