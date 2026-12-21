# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""上架记录价格币种的回归测试

背景：上架记录的价格金额是店铺合同币种，但页面把符号写死成 ₽，
人民币店铺（跨境店 CNY）就会把 ¥200 显示成 ₽200，看起来"和实际设置的不一样"。
"""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch


BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from models.product import Product, PublishRecord  # noqa: E402
from routes.publish_record_routes import _with_currency  # noqa: E402
from services.publish_service import _sync_publish_record  # noqa: E402
import db


class PublishRecordCurrencyTests(unittest.TestCase):
    def test_existing_currency_is_not_overwritten(self):
        record = {'id': 'r1', 'price': 200, 'currency': 'RUB'}
        self.assertEqual(_with_currency(record)['currency'], 'RUB')

    def test_missing_currency_uses_store_contract_currency(self):
        record = {'id': 'r1', 'price': 200, 'storeId': '9000001'}
        with patch('models.account.Store.find_by_store_id', return_value={'alias': 'Test store'}), \
                patch('services.publish_service._get_store_currency', return_value='CNY'):
            self.assertEqual(_with_currency(record)['currency'], 'CNY')

    def test_missing_currency_falls_back_to_product_currency(self):
        record = {'id': 'r1', 'price': 200, 'storeId': None, 'productId': 'id_1'}
        with patch('services.publish_service._get_store_currency', return_value=None), \
                patch.object(Product, 'find_by_id', return_value={'currencyCode': 'RUB'}):
            self.assertEqual(_with_currency(record)['currency'], 'RUB')

    def test_unknown_currency_stays_empty_instead_of_guessing(self):
        record = {'id': 'r1', 'price': 200, 'storeId': None, 'productId': None}
        self.assertEqual(_with_currency(record)['currency'], '')


class SyncPublishRecordTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        self.addCleanup(temporary.cleanup)
        mocker = patch.object(db, 'DB_PATH', os.path.join(temporary.name, 'test.db'))
        mocker.start(); self.addCleanup(mocker.stop)
        db.init_db()

    def test_new_record_stores_currency_and_keeps_store_name(self):
        product = {'id': 'id_1', 'title': '测试商品', 'price': 200}
        task = {'status': 'failed', 'storeId': '9000001', 'error': '组装失败'}
        with patch('services.publish_service._get_store_currency', return_value='CNY'):
            created = _sync_publish_record(product, task, store_name='示例店铺 Пример')

        self.assertEqual(created['currency'], 'CNY')
        self.assertEqual(created['storeName'], '示例店铺 Пример')
        self.assertEqual(created['error'], '组装失败')

    def test_failed_sync_without_store_name_does_not_wipe_existing_one(self):
        product = {'id': 'id_1', 'title': '测试商品', 'price': 200}
        task = {'status': 'failed', 'storeId': '9000001', 'error': '最终失败'}
        existing = PublishRecord.create({'productId': 'id_1', 'storeName': '示例店铺 Пример', 'currency': 'CNY'})
        with patch('services.publish_service._get_store_currency', return_value='CNY'):
            updated = _sync_publish_record(product, task, store_name='')

        self.assertEqual(updated['storeName'], '示例店铺 Пример')
        self.assertEqual(updated['currency'], 'CNY')


if __name__ == '__main__':
    unittest.main()
