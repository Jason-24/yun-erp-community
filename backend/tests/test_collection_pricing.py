"""Confirmed prices/packages survive collection, editing and publication assembly."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from models.product import Product
from models.account import Store
from routes.product_routes import product_bp
from services.exchange_rate_service import get_settings, update_rate
from services.publish_service import build_ozon_product_item


class CollectionPricingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        database = patch.object(db, 'DB_PATH', str(Path(temporary.name) / 'pricing.db'))
        database.start(); self.addCleanup(database.stop)
        db.init_db()
        app = Flask(__name__)
        app.register_blueprint(product_bp, url_prefix='/api')
        self.client = app.test_client()
        for target in ('routes.product_routes._match_category_with_product_signals',
                       'services.publish_service.match_attributes_by_name'):
            mock = patch(target, return_value={'matched': False, 'candidates': []})
            mock.start(); self.addCleanup(mock.stop)
        quiet = patch('builtins.print'); quiet.start(); self.addCleanup(quiet.stop)
        self.product = {
            'title': '测试收纳盒', 'platform': '1688', 'price': 10, 'sourcePrice': 10,
            'sourceUrl': 'https://detail.1688.com/offer/12345678.html',
            'images': ['https://example.com/main.jpg'],
            'skus': [{'sourceSku': 'red', 'price': 10, 'sourcePrice': 10, 'stock': 7, 'combo': {'颜色': '红色'}},
                     {'sourceSku': 'blue', 'price': 12, 'sourcePrice': 12, 'stock': 9, 'combo': {'颜色': '蓝色'}}],
        }

    def confirmation(self, **updates):
        return {'sellPriceRub': 1000.01, 'oldPriceRub': 1200.02,
                'weightG': 550, 'lengthMm': 220, 'widthMm': 150, 'heightMm': 80,
                'exchangeRateRevision': get_settings()['revision'], 'scope': 'all', **updates}

    def save(self, confirmation=None, **product_updates):
        return self.client.post('/api/products/collect', json={
            **self.product, **product_updates,
            'collectionOptions': {'pricing': confirmation or self.confirmation()},
        })

    def test_new_product_and_all_skus_convert_rub_to_cny_without_changing_procurement(self):
        response = self.save()
        self.assertEqual(200, response.status_code, response.get_json())
        product = Product.find_by_id(response.get_json()['data']['id'])
        self.assertEqual(80.01, product['price']); self.assertEqual(96.01, product['oldPrice'])
        self.assertEqual('CNY', product['currency'])
        self.assertEqual((550, 220, 150, 80), tuple(product[key] for key in ('weight', 'length', 'width', 'height')))
        self.assertEqual([10, 12], [sku['sourcePrice'] for sku in product['skus']])
        self.assertEqual(10, product['sourcePrice'])
        self.assertEqual([7, 9], [sku['stock'] for sku in product['skus']])
        self.assertEqual([80.01, 80.01], [sku['price'] for sku in product['skus']])
        self.assertEqual(product['skus'], product['skuList']); self.assertEqual(product['skus'], product['variants'])
        self.assertNotIn('collectionOptions', product)

    def test_existing_product_only_updates_confirmed_fields_and_preserves_publication(self):
        first = self.save().get_json()['data']
        Product.update(first['id'], {'title': '用户编辑后的标题', 'description': '已有描述',
            'note': '保留备注', 'status': 'published', 'ozonProductId': 'remote-1', 'publishTaskId': 'task-1',
            'publishStatus': 'published'})
        response = self.save(self.confirmation(sellPriceRub=1500, oldPriceRub=1800))
        self.assertEqual(200, response.status_code)
        saved = Product.find_by_id(first['id'])
        self.assertEqual(1, Product.count()); self.assertEqual(120, saved['price'])
        self.assertEqual('用户编辑后的标题', saved['title']); self.assertEqual('已有描述', saved['description'])
        self.assertEqual('保留备注', saved['note']); self.assertEqual('remote-1', saved['ozonProductId'])
        self.assertEqual('published', saved['publishStatus']); self.assertEqual('task-1', saved['publishTaskId'])
        # Ordinary recollection must not turn a confirmed selling price back into a source price.
        self.client.post('/api/products/collect', json=self.product)
        refreshed = Product.find_by_id(first['id'])
        self.assertEqual(120, refreshed['price'])
        self.assertEqual([120, 120], [sku['price'] for sku in refreshed['skus']])

    def test_single_sku_changes_only_that_sku(self):
        first = self.save().get_json()['data']
        response = self.save(self.confirmation(scope='sku', skuKey='blue', sellPriceRub=2000, oldPriceRub=2400, weightG=900))
        self.assertEqual(200, response.status_code, response.get_json())
        saved = Product.find_by_id(first['id'])
        self.assertEqual(80.01, saved['price']); self.assertEqual(550, saved['weight'])
        self.assertEqual(80.01, saved['skus'][0]['price']); self.assertEqual(550, saved['skus'][0]['weight'])
        self.assertEqual(160, saved['skus'][1]['price']); self.assertEqual(900, saved['skus'][1]['weight'])
        self.assertEqual(12, saved['skus'][1]['sourcePrice'])

    def test_bound_rub_store_keeps_rubles_and_publication_uses_saved_values(self):
        store = Store.create('russian', '俄罗斯店', currency='RUB')
        response = self.save(storeId=store['id'], store=store['alias'])
        self.assertEqual(200, response.status_code, response.get_json())
        saved = response.get_json()['data']
        self.assertEqual('RUB', saved['currency']); self.assertEqual(1000.01, saved['price'])
        prepared = {**saved, **saved['skus'][0], 'descriptionCategoryId': 200, 'typeId': 300,
                    'offerId': saved['skus'][0]['offerId']}
        with patch('services.publish_service._normalize_product_category_ids'):
            item = build_ozon_product_item(prepared, store_id='russian')
        self.assertEqual('RUB', item['currency_code']); self.assertEqual('1000.01', item['price'])
        self.assertEqual((550, 220, 150, 80), tuple(item[key] for key in ('weight', 'depth', 'width', 'height')))
        self.client.post('/api/products/collect', json=self.product)
        self.assertEqual('RUB', Product.find_by_id(saved['id'])['currency'])

    def test_invalid_and_stale_confirmations_never_write(self):
        for updates in ({'weightG': 0}, {'lengthMm': 2.5}, {'sellPriceRub': 'NaN'}, {'widthMm': True},
                        {'oldPriceRub': 1}, {'scope': ''}, {'scope': 'sku', 'skuKey': 'missing'},
                        {'exchangeRateRevision': None}):
            with self.subTest(updates=updates):
                response = self.save(self.confirmation(**updates))
                self.assertEqual(400, response.status_code, response.get_json()); self.assertEqual(0, Product.count())
        old = self.confirmation()
        update_rate(13)
        response = self.save(old)
        self.assertEqual(400, response.status_code); self.assertEqual(0, Product.count())
        self.assertIn('汇率已更新', response.get_json()['msg'])

    def test_unsupported_store_currency_does_not_create_a_product(self):
        store = Store.create('usd', '美元店', currency='USD')
        response = self.save(store=store['alias'])
        self.assertEqual(400, response.status_code); self.assertEqual(0, Product.count())

    def test_single_product_without_variants_persists_an_explicit_priced_sku(self):
        response = self.save(skus=[])
        self.assertEqual(200, response.status_code, response.get_json())
        saved = response.get_json()['data']
        self.assertEqual(1, len(saved['skus']))
        self.assertEqual(saved['price'], saved['skus'][0]['price'])
        self.assertEqual(550, saved['skus'][0]['weight'])
        self.assertEqual(10, saved['skus'][0]['sourcePrice'])
        self.assertTrue(saved['skus'][0]['skuCode'])


if __name__ == '__main__':
    unittest.main()
