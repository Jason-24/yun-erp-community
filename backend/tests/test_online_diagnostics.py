# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Read/sync regression coverage for moderation, update errors and store currency."""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask
import db
from models.online_product import OnlineProduct, from_ozon_info
from models import online_product_editor as cache
from routes.online_product_routes import online_product_bp
from services.ozon_api import OzonAPIError
from services.publish_service import _get_store_currency, build_ozon_product_items


class OnlineDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        self.addCleanup(temporary.cleanup)
        database = patch.object(db, 'DB_PATH', os.path.join(temporary.name, 'test.db'))
        database.start(); self.addCleanup(database.stop)
        db.init_db()
        db.execute("INSERT INTO stores (id,store_id,alias,currency) VALUES (4,'9000001','CNY 店铺','CNY')")
        self.info = {'id': 123, 'offer_id': 'BAG-1', 'name': '商品', 'price': '170',
                     'statuses': {'status': 'new', 'status_failed': 'imported', 'moderate_status': 'approved',
                                  'validation_status': 'success', 'status_name': 'Не продается',
                                  'status_description': 'Не обновлен', 'is_created': True,
                                  'status_tooltip': 'Проверьте историю обновлений'}, 'errors': []}
        self.item = OnlineProduct.upsert(from_ozon_info(self.info, store_id=4))
        cache.save_snapshot(self.item['id'], {'title': '商品', 'images': []})
        cache.save_draft(self.item['id'], {'title': '修改后的商品'}, task_id=456)
        app = Flask(__name__)
        app.register_blueprint(online_product_bp, url_prefix='/api')
        self.client = app.test_client()
        self.mock('routes.online_product_routes._get_store_info', ('cid', 'key', 'CNY 店铺', 4))
        self.upstream = self.mock('routes.online_product_routes.get_product_info', self.info)
        self.mock('routes.online_product_routes.get_product_content_ratings', [])
        self.task = self.mock('services.online_product_diagnostics.get_import_info', {'result': {'items': [
            {'offer_id': 'BAG-1', 'product_id': 123, 'status': 'imported', 'errors': [
                {'code': 'currency_differs_from_contract', 'field': 'currency', 'level': 'error',
                 'message': 'Неверно указана валюта.'}]}]}})

    def mock(self, target, value):
        mocked = patch(target, return_value=value)
        result = mocked.start(); self.addCleanup(mocked.stop)
        return result

    def sync(self):
        response = self.client.post(f"/api/online-products/{self.item['id']}/sync")
        self.assertEqual(200, response.status_code, response.get_json())
        return response.get_json()['data']

    def test_update_failure_keeps_approved_moderation_and_persists_exact_task_reason(self):
        item = self.sync()
        self.assertEqual('CNY', item['currency'])
        self.assertEqual('update_failed', item['status'])
        diagnostics = item['ozonDiagnostics']
        self.assertEqual('approved', diagnostics['moderateStatus'])
        self.assertEqual('Не обновлен', diagnostics['statusDescription'])
        self.assertEqual('currency_differs_from_contract', diagnostics['updateErrors'][0]['code'])
        self.assertEqual('currency', diagnostics['updateErrors'][0]['field'])
        self.assertEqual('456', diagnostics['updateTaskId'])
        db.init_db()
        listed = self.client.get('/api/online-products?status=update_failed').get_json()['data']['list']
        self.assertEqual('CNY', listed[0]['currency'])
        self.assertEqual(diagnostics, listed[0]['ozonDiagnostics'])
        self.assertEqual(1, OnlineProduct.get_stats()['stats']['update_failed'])

    def test_positive_sync_clears_previous_failure_details_without_requerying_old_task(self):
        self.sync()
        self.task.reset_mock()
        self.upstream.return_value = {**self.info, 'statuses': {
            'status': 'price_sent', 'status_name': 'Продается', 'moderate_status': 'approved', 'validation_status': 'success'}}
        item = self.sync()
        self.assertEqual('onsale', item['status'])
        self.assertFalse(item['ozonDiagnostics'].get('updateErrors'))
        self.assertFalse(item['ozonDiagnostics']['failedStage'])
        self.task.assert_not_called()

    def test_reason_query_failure_does_not_erase_platform_state_or_saved_draft(self):
        self.task.side_effect = OzonAPIError('平台限流', 429)
        item = self.sync()
        self.assertEqual('update_failed', item['status'])
        self.assertEqual('平台限流', item['ozonDiagnostics']['updateQueryError'])
        self.assertEqual('修改后的商品', cache.read(self.item['id'])['draft']['title'])

    def test_moderation_errors_and_attributes_are_retained_separately(self):
        self.upstream.return_value = {**self.info, 'statuses': {'moderate_status': 'declined'},
                                    'errors': [{'code': 'ATTRIBUTE_ERROR', 'attribute_id': 10097,
                                                'attribute_name': 'Название цвета', 'message': 'Укажите цвет'}]}
        item = self.sync()
        self.assertEqual('rejected', item['status'])
        error = item['ozonDiagnostics']['errors'][0]
        self.assertEqual('10097', error['attribute_id'])
        self.assertEqual('Название цвета', error['attribute_name'])

    def test_old_database_gets_the_diagnostics_column_on_restart(self):
        db.execute('ALTER TABLE online_products DROP COLUMN ozon_diagnostics')
        db.init_db()
        self.assertEqual({}, OnlineProduct.find_by_id(self.item['id'])['ozonDiagnostics'])

    def test_contract_currency_resolves_the_online_store_primary_key(self):
        self.assertEqual('CNY', _get_store_currency(4))
        self.assertEqual('CNY', _get_store_currency('9000001'))
        product = {'id': 'bag', 'title': '商品', 'price': 171, 'attributes': [], 'images': [],
                   'skus': [{'skuCode': 'BAG-1', 'price': 171}]}
        with patch.dict(os.environ, {'OZON_CURRENCY_CODE': 'RUB'}):
            item = build_ozon_product_items(product, store_id=4)[0]
        self.assertEqual('CNY', item['currency_code'])


if __name__ == '__main__':
    unittest.main()
