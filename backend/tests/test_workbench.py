import os
import sys
import unittest
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask
import db
from models.business_store import write_record
from routes.dashboard_routes import dashboard_bp, _build_workbench_todos
from routes.product_routes import product_bp
from routes.publish_record_routes import publish_record_bp
from utils.workbench_filters import filter_workbench_products, workbench_date


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(dashboard_bp, url_prefix='/api')
        app.register_blueprint(product_bp, url_prefix='/api')
        app.register_blueprint(publish_record_bp, url_prefix='/api')
        self.client = app.test_client()
        self.products = [
            {'id': 'draft', 'status': 'unpublished', 'createdAt': '2026-10-20T16:01:00+00:00'},
            {'id': 'processing', 'status': 'unpublished', 'publishStatus': 'processing', 'createdAt': '2026-10-20T15:59:00Z'},
            {'id': 'failed', 'status': 'unpublished', 'publishStatus': 'failed'},
            {'id': 'warning', 'status': 'published', 'publishStatus': 'published_with_errors'},
            {'id': 'scheduled', 'status': 'scheduled'},
        ]
        self.records = [
            {'id': 'r1', 'productId': 'failed', 'status': 'failed', 'createdAt': '2026-10-19T00:00:00Z'},
            {'id': 'r2', 'productId': 'warning', 'status': 'published_with_errors'},
            {'id': 'r3', 'productId': 'processing', 'status': 'processing'},
        ]
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        database = patch('db.DB_PATH', os.path.join(temporary.name, 'test.db'))
        database.start()
        self.addCleanup(database.stop)
        db.init_db()
        conn = db.get_connection()
        self.addCleanup(conn.close)
        with conn:
            for product in self.products:
                write_record(conn, 'products', product, insert=True)
        for target, value in [
            ('models.product.PublishRecord.find_all', self.records),
            ('models.product.PublishTask.find_all', []),
            ('routes.dashboard_routes.Store.find_all', [{'auth_status': 'pending', 'api_key': 'private-key'}]),
            ('routes.dashboard_routes.OnlineProduct.get_stats', {'total': 3}),
            ('routes.dashboard_routes.get_ai_config', {'api_key': ''}),
        ]:
            mocked = patch(target, return_value=value)
            mocked.start()
            self.addCleanup(mocked.stop)

    def test_beijing_date_handles_utc_boundary_and_invalid_timestamps(self):
        self.assertEqual('2026-10-21', workbench_date('2026-10-20T16:01:00Z'))
        self.assertEqual('2026-10-20', workbench_date('2026-10-20T15:59:00+00:00'))
        self.assertEqual('2026-10-21', workbench_date('2026-10-20T16:01:00'))
        self.assertEqual('', workbench_date('invalid'))
        items = filter_workbench_products(self.products, created_date='2026-10-21')
        self.assertEqual(['draft'], [item['id'] for item in items])

    def test_counters_and_destination_lists_use_identical_filters(self):
        with patch('utils.workbench_filters.workbench_date', wraps=workbench_date) as date:
            date.side_effect = lambda value=None: '2026-10-21' if value is None else workbench_date(value)
            dashboard = self.client.get('/api/dashboard/stats').get_json()['data']
            today = self.client.get('/api/products?createdDate=today').get_json()['data']
        pending = self.client.get('/api/products?view=pending').get_json()['data']
        attention = self.client.get('/api/publish-records?status=attention').get_json()['data']
        metrics = {item['key']: item['value'] for item in dashboard['metrics']}
        self.assertEqual(1, metrics['pendingPublish'])
        self.assertEqual(metrics['pendingPublish'], pending['total'])
        self.assertEqual(metrics['todayCollected'], today['total'])
        self.assertEqual(2, metrics['failedPublish'])
        self.assertEqual(metrics['failedPublish'], attention['total'])
        self.assertEqual({'r1', 'r2'}, {item['id'] for item in attention['list']})
        self.assertNotIn('private-key', str(dashboard))

    def test_todos_prioritize_exceptions_and_do_not_repeat_linked_products(self):
        todos = _build_workbench_todos()
        self.assertEqual(['r1', 'r2', 'draft'], [item['id'] for item in todos])
        self.assertEqual(['attention', 'attention', 'pending'], [item['status'] for item in todos])

    def test_list_pages_keep_legacy_order_and_skip_full_collection_read(self):
        with patch('models.product.Product.find_all', side_effect=AssertionError('full read')):
            for page, expected in [(1, ['draft', 'processing']), (2, ['failed', 'warning']),
                                   (3, ['scheduled']), (4, [])]:
                result = self.client.get(f'/api/products?pageSize=2&page={page}').get_json()['data']
                self.assertEqual(5, result['total'])
                self.assertEqual(expected, [item['id'] for item in result['list']])

    def test_filtered_summary_preserves_unicode_literal_search_and_full_detail(self):
        record = dict(id='abc', title='ЧАШКА 10%_1', note='备注', group='G', status='published',
                      images=['first', 'second'], skus=[{'price': 1}, {'price': 2}], description='long')
        with db.get_connection() as conn:
            write_record(conn, 'products', record, insert=True)
        conn.close()
        for text in ('чашка', '%_', '备注'):
            args = dict(status='published', group='G', keyword=text, summary=1)
            page = self.client.get('/api/products', query_string=args).get_json()['data']
            self.assertEqual(1, page['total'])
            self.assertEqual(['first'], page['list'][0]['images'])
            self.assertEqual(2, page['list'][0]['skuCount'])
            self.assertNotIn('skus', page['list'][0])
        full = self.client.get('/api/products?group=G').get_json()['data']
        self.assertEqual([record], full['list'])

    def test_reject_mismatched_editor_id_before_write(self):
        with patch('models.product.Product.update') as update:
            response = self.client.put('/api/products/draft', json={'id': 'other', 'title': 'wrong'})
            self.assertEqual(409, response.status_code)
            update.assert_not_called()

    def test_publish_counts_use_current_store_and_all_statuses(self):
        self.records[0]['storeId'] = 42
        self.records[1]['storeId'] = '42'
        result = self.client.get('/api/publish-records?storeId=42&includeStats=1&status=failed').get_json()['data']
        self.assertEqual(1, result['total'])
        self.assertEqual(2, result['stats']['total'])
        self.assertEqual(1, result['stats']['published_with_errors'])

    def test_publish_search_accepts_dashboard_record_id_and_error(self):
        self.records[0]['error'] = '缺少重量'
        for keyword in ('r1', '重量'):
            data = self.client.get('/api/publish-records', query_string={'keyword': keyword}).get_json()['data']
            self.assertEqual(['r1'], [row['id'] for row in data['list']])

    def test_empty_store_and_unconfigured_ai_remain_actionable(self):
        with patch('routes.dashboard_routes.Store.find_all', return_value=[]):
            data = self.client.get('/api/dashboard/stats').get_json()['data']
        statuses = {item['key']: item for item in data['systemStatus']}
        self.assertEqual('warn', statuses['stores']['status'])
        self.assertEqual('未绑定店铺', statuses['stores']['text'])
        self.assertEqual('未配置', statuses['ai']['text'])
        self.assertEqual(len(data['todos']), data['todoTotal'])


if __name__ == '__main__':
    unittest.main()
