"""Workspace regression. All stores, uploads and platform responses are temporary fixtures."""
import json
from pathlib import Path
import secrets
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import test_release_access as access
import db
from config import Config
from models.account import Store
from models.online_product import OnlineProduct
from models.product import Product, PublishTask
from services.backups import directory
from services.ozon_api import OzonAPIError


class WorkspaceTests(unittest.TestCase):
    login = access.AccessPolicyTests.login

    def setUp(self):
        access.AccessPolicyTests.setUp(self)
        self.login()
        self.shop = Store.create('east', '东店', client_id='east', api_key=secrets.token_urlsafe())
        self.other = Store.create('west', '西店')
        self.params = dict(storeId=self.shop['id'], dateFrom='2026-12-01', dateTo='2026-12-02')
        self.posting = dict(posting_number='P1', order_number='A1', status='delivered',
                            created_at='2026-12-01T01:00:00Z', products=[{'sku': 42, 'quantity': 2}],
                            customer={'name': 'private fixture'})

    def synchronize(self, response, **extra):
        path = '/api/finance/sync' if 'currency' in extra else '/api/orders/sync'
        with patch('services.orders._call_ozon_api', return_value={'result': response}) as send:
            result = self.client.post(path, json={**self.params, **extra})
            self.assertEqual(result.status_code, 200, result.json)
            send.assert_called_once()
        return result.json['data']

    def test_permissions_and_task_visibility(self):
        for shop in (self.shop, self.other):
            product = Product.create(dict(title=shop['alias'], storeId=shop['store_id']))
            PublishTask.create(dict(productId=product['id'], storeId=shop['store_id'], status='failed'))
            payload = dict(id=shop['store_id'], status='success', storeId=shop['id'],
                           storeName=shop['alias'], startedAt='2026-12-01T00:00:00Z')
            db.execute('INSERT INTO online_product_sync_runs VALUES (?, ?, ?)',
                       (payload['id'], payload['status'], json.dumps(payload)))
        creds = dict(username='ops', password=secrets.token_urlsafe(18))
        self.client.post('/api/accounts', json=dict(creds, role='operator', storeIds=[self.shop['id']]))
        client = self.client.application.test_client()
        self.assertEqual(200, client.post('/api/auth/login', json=creds).status_code)
        tasks = client.get('/api/tasks').json['data']
        self.assertEqual(2, len(tasks))
        self.assertEqual({'东店'}, {t['shop'] for t in tasks})
        self.assertEqual(403, client.get('/api/finance').status_code)
        self.assertEqual(403, client.get('/api/backups').status_code)
        self.assertEqual(403, client.post('/api/backups').status_code)
        self.assertEqual(403, client.get('/api/orders?storeId=' + str(self.other['id'])).status_code)
        self.assertEqual(403, client.post('/api/orders/sync', json={'storeId': self.other['id']}).status_code)
        self.assertEqual(403, client.post('/api/publish/preflight',
                                         json={'storeId': 'east', 'productIds': [product['id']]}).status_code)
        self.assertEqual(200, self.client.get('/api/tasks').status_code)

    def test_idempotent_orders_and_reconciliation_invalidate_on_refund(self):
        fbs = dict(postings=[self.posting], has_next=False)
        self.synchronize(fbs, scheme='FBS')
        row = self.client.get('/api/orders').json['data']['list'][0]
        self.assertNotIn('private fixture', str(row))
        url = '/api/orders/' + str(row['id'])
        self.assertEqual(200, self.client.put(url + '/note', json={'note': '保留备注'}).status_code)
        self.synchronize(fbs, scheme='FBS')
        orders = self.client.get('/api/orders').json['data']
        self.assertEqual(1, orders['total'])
        self.assertEqual('保留备注', orders['list'][0]['note'])
        def facts():
            return self.client.get('/api/finance').json['data']
        self.assertIsNone(facts()['profit'])
        tx = dict(posting={'posting_number': 'P1'}, operation_id=1, amount='105.50', operation_date='2026-12-02')
        transactions = dict(operations=[tx, dict(tx, operation_id=2, amount='-5.50'),
                                        dict(tx, operation_id=4, posting={})], page_count=1)
        for _ in range(2):
            self.synchronize(transactions, currency='RUB')
        self.assertEqual('100.00', facts()['list'][0]['net'])
        self.assertEqual(1, facts()['unmatched'])
        self.assertEqual('4', facts()['exceptions'][0]['operation'])
        cost = dict(purchase=5, freight=1, ads=0, other='0.02', rate=0.1, orderStatus='delivered',
                    ledger=[['1', 'RUB', '105.50'], ['2', 'RUB', '-5.50']])
        self.assertEqual(400, self.client.put(url + '/cost', json=dict(cost, purchase=-1)).status_code)
        self.assertEqual(200, self.client.put(url + '/cost', json=cost).status_code)
        self.assertEqual('3.98', facts()['profit'])
        self.assertEqual('3.98', facts()['shops'][0]['profit'])
        self.synchronize(dict(operations=[dict(tx, operation_id=3, amount=-10)], page_count=1), currency='RUB')
        self.assertIsNone(facts()['profit'])
        self.assertEqual(409, self.client.put(url + '/cost', json=cost).status_code)

    def test_partial_order_page_does_not_commit(self):
        with patch('services.orders._call_ozon_api', side_effect=[
                {'result': {'postings': [self.posting], 'has_next': True}}, OzonAPIError('限流', 429)]):
            result = self.client.post('/api/orders/sync', json=dict(self.params, scheme='FBS'))
            self.assertEqual(429, result.status_code)
        self.assertEqual(0, self.client.get('/api/orders').json['data']['total'])
        self.synchronize([self.posting], scheme='FBO')
        self.assertEqual('FBO', self.client.get('/api/orders').json['data']['list'][0]['scheme'])

    def test_preflight_duplicate_and_changed_draft(self):
        sku = dict(price=12, skuCode='sku-a', weight=20, length=30, width=40, height=50, images=['test'])
        row = Product.create(dict(storeId='east', title='测试', typeId=2, descriptionCategoryId=3, skus=[sku, sku]))
        payload = {'storeId': 'east', 'productIds': [row['id']]}
        data = self.client.post('/api/publish/preflight', json=payload).json['data']
        self.assertIn('货号重复', str(data['rows'][0]['errors']))
        with patch('routes.publish_routes.PublishService.create_task') as send:
            res = self.client.post('/api/publish', json=dict(payload, reviewed={row['id']: 'old'}))
            self.assertEqual(400, res.status_code)
            send.assert_not_called()

    def test_preflight_uses_local_inventory_and_explicit_estimate(self):
        sku = dict(price=12, oldPrice=10, sourcePrice=12, skuCode='cup-a', weight=20,
                   length=30, width=40, height=50, stock=0, images=['/uploads/missing-cup.jpg'])
        row = Product.create(dict(storeId='east', title='杯', currencyCode='CNY', typeId=2,
                                  descriptionCategoryId=3, skus=[sku]))
        OnlineProduct.upsert(dict(store_id=self.shop['id'], ozon_product_id='44', ozon_offer_id='cup-a'))
        payload = {'storeId': 'east', 'productIds': [row['id']]}
        with patch('services.ozon_api.requests.post') as send, \
                patch('routes.operations.get_settings', return_value={'rate': 12.5}):
            res = self.client.post('/api/publish/preflight', json=payload)
            self.assertIsNone(res.json['data']['rows'][0]['margin'])
            result = self.client.post('/api/publish/preflight', json=dict(payload, estimate=True))
            self.assertEqual(200, result.status_code, result.json)
            checked = result.json['data']['rows'][0]
            self.assertIn('图片不存在', str(checked['errors']))
            for term in ('利润率', '划线价', '在线商品', '库存为零', '草稿币种'):
                self.assertIn(term, str(checked['warnings']))
            send.assert_not_called()

    def test_changed_warehouse_snapshot_prevents_batch_overwrite(self):
        item = OnlineProduct.upsert(dict(store_id=self.shop['id'], ozon_product_id='88', ozon_offer_id='cup-b'))
        warehouse = dict(warehouseId='W1', disabled=False, present=3)
        with patch('routes.online_product_routes.inventory_snapshot', return_value={'warehouses': [warehouse]}), \
                patch('routes.online_product_routes.submit_stock_requests') as write:
            result = self.client.put('/api/online-products/' + item['id'] + '/stock',
                                     json=dict(warehouseId='W1', expectedStock=4, stock=0))
            self.assertEqual(409, result.status_code)
            write.assert_not_called()

    def test_financial_access_is_explicit_and_filtered_by_shop(self):
        self.synchronize([self.posting], scheme='FBO')
        self.params['storeId'] = self.other['id']
        with patch('routes.orders.decrypt_secret', return_value='fixture'):
            self.synchronize([self.posting], scheme='FBO')
        role = self.client.post('/api/roles', json={'name': '对账员', 'permissions': ['finance.write']}).json['data']
        creds = dict(username='auditor', password=secrets.token_urlsafe())
        self.client.post('/api/accounts', json=dict(creds, role=role['key'], storeIds=[self.shop['id']]))
        client = self.client.application.test_client()
        client.post('/api/auth/login', json=creds)
        self.assertEqual(2, self.client.get('/api/finance').json['data']['total'])
        report = client.get('/api/finance').json['data']
        self.assertEqual(1, report['total'])
        self.assertEqual('东店', report['list'][0]['alias'])
        west_id = db.query('SELECT id FROM seller_postings WHERE store_id=?', (self.other['id'],), one=True)['id']
        self.assertEqual(404, client.put(f'/api/orders/{west_id}/cost', json={}).status_code)
        self.assertEqual(403, client.post('/api/orders/sync', json=self.params).status_code)
        self.assertEqual(403, client.post('/api/finance/sync', json=self.params).status_code)

    def test_mixed_publish_and_partial_price_receipts(self):
        ids = [Product.create(dict(storeId='east', title=str(i)))['id'] for i in range(2)]
        with patch('routes.publish_routes.PublishService.create_task',
                   side_effect=[{'id': 'one', 'productId': ids[0]}, ValueError('忙')]):
            data = self.client.post('/api/publish', json={'storeId': 'east', 'productIds': ids+['missing']}).json['data']
            self.assertEqual((['one'], 1, 1), (data['taskIds'], data['failedCount'], data['skippedCount']))
        item = OnlineProduct.upsert(dict(store_id=self.shop['id'], ozon_product_id='1', ozon_offer_id='A', price=20))
        url = '/api/online-products/' + item['id'] + '/price'
        for price in (0, -1, 'NaN', 1.234):
            self.assertEqual(400, self.client.put(url, json={'price': price}).status_code)
        for row, status in [({}, 409), (dict(offer_id='A', updated=False), 422),
                            (dict(offer_id='A', updated=True), 409)]:
            with patch('services.ozon_api._call_ozon_api', side_effect=[
                    {'result': [row]}, {'items': [{'offer_id': 'A', 'price': {'price': '21'}}]}]) as send:
                result = self.client.put(url, json={'price': 22})
                self.assertEqual(status, result.status_code)
                self.assertEqual('/v1/product/import/prices', send.call_args_list[0].args[0])
                self.assertEqual('RUB', send.call_args_list[0].args[1]['prices'][0]['currency_code'])
                self.assertEqual(20, OnlineProduct.find_by_id(item['id'])['price'])

    def test_backup_restore_keeps_live_db_and_files_untouched(self):
        root = Path(db.DB_PATH).parent
        (root / '.secret_key').write_text(Config.SECRET_KEY)
        (root / 'uploads').mkdir(exist_ok=True)
        pic = root / 'uploads' / 'demo.jpg'
        pic.write_bytes(b'test-image')
        password = secrets.token_urlsafe()
        result = self.client.post('/api/backups', json={'password': password})
        self.assertEqual(200, result.status_code, result.json)
        name = result.json['data']['name']
        self.assertNotIn(b'test-image', (directory()/name).read_bytes())
        pic.write_bytes(b'new-image')
        verify = '/api/backups/verify'
        self.assertEqual(400, self.client.post(verify, json=dict(name=name, password='incorrect-password')).status_code)
        body = dict(name=name, password=password)
        self.assertEqual(2, self.client.post(verify, json=body).json['data']['counts']['stores'])
        self.assertFalse(list(directory().glob('restored-*')))
        restore = self.client.post('/api/backups/restore', json=body).json['data']
        self.assertEqual(b'test-image', (Path(restore['path'])/'uploads'/'demo.jpg').read_bytes())
        self.assertEqual(b'new-image', pic.read_bytes())
        self.assertNotIn(password, str(self.client.get('/api/operation-logs').json))
        plain = self.client.post('/api/backups', json={}).json['data']['name']
        self.assertEqual(200, self.client.post(verify, json={'name': plain}).status_code)
        with ZipFile(directory()/plain, 'a') as z:
            z.writestr('../escape', 'forbidden')
        self.assertEqual(400, self.client.post(verify, json={'name': plain}).status_code)
        self.assertFalse((root/'escape').exists())
