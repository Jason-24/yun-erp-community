"""A skipped import is reconciled with actual shop products, not assumed to fail."""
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
from services.ozon_api import OzonAPIError


class SkippedImportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        for target, kwargs in [
            ('db.DB_PATH', {'new': str(Path(temporary.name) / 'test.db')}),
            ('services.publish_service._get_store_currency', {'return_value': 'CNY'}),
            ('services.ozon_api._get_store_credentials', {'return_value': ('shop-client', 'fake-key')}),
            ('services.publish_service.push_stock_for_published_product', {}),
        ]:
            mocker = patch(target, **kwargs)
            mocked = mocker.start()
            self.addCleanup(mocker.stop)
            if target.endswith('push_stock_for_published_product'):
                self.stock = mocked
        db.init_db()
        self.product = Product.create({'title': 'Organizer', 'skus': [
            {'skuCode': f'offer-{index}', 'stock': 10} for index in range(3)]})
        self.task = PublishTask.create({'productId': self.product['id'], 'storeId': 'shop',
                                       'status': 'skipped', 'ozonTaskId': 'remote-task'})
        self.record = service._sync_publish_record(self.product, self.task)
        app = Flask(__name__)
        app.register_blueprint(publish_record_bp, url_prefix='/api')
        self.client = app.test_client()
        self.items = [{'offer_id': f'offer-{index}', 'product_id': 100 + index,
                       'status': 'skipped', 'errors': []} for index in range(3)]
        self.products = [{'id': 100 + index, 'offer_id': f'offer-{index}', 'sku': 200 + index,
                          'statuses': {'status': 'price_sent', 'is_created': True,
                                       'moderate_status': 'approved', 'validation_status': 'success',
                                       'status_name': 'Готов к продаже', 'status_description': 'Нет на складе'},
                          'visibility_details': {'has_stock': False}, 'errors': []}
                         for index in range(3)]

    def refresh(self, products=None, error=None):
        with patch.object(service, 'get_import_info', return_value={'result': {'items': self.items}}), \
                patch('services.ozon_api.get_product_info_list',
                      return_value=self.products if products is None else products,
                      side_effect=error) as lookup:
            response = self.client.post(f"/api/publish-records/{self.record['id']}/refresh")
        return response, lookup

    def test_skipped_created_card_with_unsent_positive_stock_requires_attention(self):
        response, lookup = self.refresh()
        result = response.get_json()
        self.assertEqual(200, response.status_code, result)
        self.assertEqual('published_with_errors', result['data']['status'])
        self.assertEqual('published_with_errors', Product.find_by_id(self.product['id'])['publishStatus'])
        self.assertEqual(['skipped'] * 3, result['data']['platformStatuses'])
        self.assertEqual(3, len(result['data']['platformProducts']))
        self.assertIn('审核通过', result['data']['checkMessage'])
        self.assertIn('库存', result['msg'])
        lookup.assert_called_once_with(['100', '101', '102'], client_id='shop-client', api_key='fake-key')
        self.stock.assert_not_called()
        self.assertFalse(PublishTask.find_by_id(self.task['id']).get('stockPushed'))

    def test_missing_products_are_not_marked_successful(self):
        response, _ = self.refresh(products=self.products[:1])
        self.assertEqual('skipped', response.get_json()['data']['status'])
        self.assertIn('无法确认', response.get_json()['msg'])
        self.stock.assert_not_called()

    def test_mismatched_offer_id_is_not_evidence_of_success(self):
        self.products[0]['offer_id'] = 'unrelated-offer'
        response, _ = self.refresh()
        self.assertEqual('skipped', response.get_json()['data']['status'])

    def test_missing_platform_product_ids_cannot_be_verified(self):
        for item in self.items:
            item['product_id'] = 0
        response, lookup = self.refresh()
        self.assertEqual('skipped', response.get_json()['data']['status'])
        self.assertIn('商品 ID', response.get_json()['msg'])
        lookup.assert_not_called()

    def test_product_lookup_failure_keeps_previous_state_and_reports_query_failure(self):
        response, _ = self.refresh(error=OzonAPIError('Product lookup timed out', 504))
        self.assertEqual(502, response.status_code)
        self.assertEqual('skipped', response.get_json()['data']['status'])
        self.assertFalse(response.get_json()['data']['lastCheckSucceeded'])
        self.stock.assert_not_called()

    def test_moderation_errors_are_exposed_instead_of_a_clean_success(self):
        self.products[0]['statuses'].update(moderate_status='declined', status_name='Отклонен')
        self.products[0]['errors'] = [{'code': 'DESCRIPTION_DECLINE', 'message': 'Fix the description'}]
        response, _ = self.refresh()
        result = response.get_json()
        self.assertEqual('published_with_errors', result['data']['status'])
        self.assertIn('Fix the description', result['data']['error'])
        self.stock.assert_not_called()

    def test_reviewing_product_is_not_marked_complete(self):
        self.products[0]['statuses'].update(moderate_status='pending', status_name='На модерации')
        response, _ = self.refresh()
        self.assertEqual('processing', response.get_json()['data']['status'])
        self.stock.assert_not_called()

    def test_normal_imports_do_not_require_an_extra_product_lookup(self):
        for item in self.items:
            item['status'] = 'imported'
        self.stock.return_value = {'pushed': 3, 'errors': []}
        response, lookup = self.refresh()
        self.assertEqual('published', response.get_json()['data']['status'])
        lookup.assert_not_called()
        self.stock.assert_called_once()

    def test_external_picture_repairs_replace_historical_import_errors(self):
        for item in self.items:
            item.update(status='imported', errors=[{'code': 'pictures', 'message': 'Old picture failure'}])
        for product in self.products:
            product['visibility_details']['has_stock'] = True
        PublishTask.update(self.task['id'], {'stockPushed': True})
        response, lookup = self.refresh()
        result = response.get_json()['data']
        self.assertEqual('published', result['status'])
        self.assertEqual([], result['errors'])
        self.assertTrue(all(not row['errors'] for row in result['skuProgress']))
        self.assertIn('当前商品', result['checkMessage'])
        lookup.assert_called_once()
        self.stock.assert_not_called()

    def test_partial_current_lookup_does_not_clear_historical_errors(self):
        for item in self.items:
            item.update(status='imported', errors=[{'code': 'pictures', 'message': 'Old picture failure'}])
        PublishTask.update(self.task['id'], {'stockPushed': True})
        response, _ = self.refresh(products=self.products[:1])
        self.assertEqual('published_with_errors', response.get_json()['data']['status'])
        self.assertIn('Old picture failure', response.get_json()['data']['error'])


if __name__ == '__main__':
    unittest.main()
