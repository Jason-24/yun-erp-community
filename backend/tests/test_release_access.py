"""Local role, demo and pairing permissions, using only a temporary database."""
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app
from config import Config
import db
from models.account import Account, Store
from models import store_warehouse
from models.online_product import OnlineProduct
from models.product import Product, PublishRecord, PublishTask
from routes import auth_routes
from services.ozon_api import OzonAPIError
from routes.access_policy import _EXTENSION, RULES


class AccessPolicyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for name, value in (
            ('db.DB_PATH', os.path.join(directory.name, 'db.sqlite')),
            ('routes.auth_routes._token_store', {}),
            ('services.scheduler_service.init_scheduler', lambda: None),
            ('services.category_sync_service.init_sync_on_startup', lambda: None),
            ('app._start_publish_status_poller', lambda: None),
            ('services.publish_service.PublishService.recover_stuck_tasks', lambda: None),
        ):
            stub = patch(name, value)
            stub.start()
            self.addCleanup(stub.stop)
        self.client = create_app().test_client()
        self.credentials = {'username': 'admin', 'password': secrets.token_urlsafe(18)}

    def login(self):
        reply = self.client.post('/api/auth/login', json=self.credentials)
        self.assertEqual(reply.status_code, 200)
        self.assertIn('HttpOnly', reply.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict', reply.headers['Set-Cookie'])
        return reply.get_json()['data']['token']

    def add_user(self, role):
        credentials = {'username': 'test_' + role, 'password': secrets.token_urlsafe(18)}
        response = self.client.post('/api/accounts', json={**credentials, 'role': role, 'storeIds': None})
        self.assertEqual(200, response.status_code)
        self.assertNotIn('password_hash', response.json['data'])
        other = self.client.application.test_client()
        login = other.post('/api/auth/login', json=credentials)
        self.assertEqual(200, login.status_code)
        info = other.get('/api/user/info').json['data']
        self.assertEqual(role, info['user']['role'])
        self.assertEqual(login.json['data']['permissions'], info['permissions'])
        return other, '/api/accounts/' + str(info['user']['id']), credentials

    def test_policy_rules_match_registered_routes(self):
        registered = {(method, rule.rule) for rule in self.client.application.url_map.iter_rules()
                      for method in rule.methods}
        for rules in RULES.values():
            for pair in rules:
                self.assertIn(tuple(pair.split()), registered)
        for method, rules in _EXTENSION.items():
            for rule in rules:
                self.assertIn((method, rule), registered)

    def test_ozon_authorization_failures_do_not_expire_local_session(self):
        self.login()
        store = Store.create('east', '东店')
        item = OnlineProduct.upsert({'store_id': store['id'], 'ozon_product_id': '123', 'ozon_offer_id': 'book'})
        path = f"/api/online-products/{item['id']}"
        with patch('services.category_sync_service.sync_category_tree', return_value={'success': False}), \
                patch('services.ozon_api.get_category_tree_bilingual',
                      side_effect=OzonAPIError('未配置 Ozon API 凭证', 401)):
            categories = self.client.get('/api/categories?refresh=1')
        self.assertIn('未配置 Ozon API 凭证', categories.json['msg'])
        responses = [
            categories,
            self.client.post('/api/online-products/sync', json={'storeId': store['id']}),
            self.client.get(path + '/warehouse-stocks'),
            self.client.put(path + '/stock', json={'stock': 1}),
            self.client.put(path + '/price', json={'price': 12}),
        ]
        with patch('routes.online_product_routes._get_store_info', return_value=('east', 'test', '东店', store['id'])), \
                patch('routes.online_product_routes.update_prices', side_effect=OzonAPIError('凭证无效', 401)):
            responses.append(self.client.put(path + '/price', json={'price': 12}))
        for response in responses:
            self.assertEqual(409, response.status_code, response.json)
            self.assertEqual(409, response.json['code'])
        self.assertTrue(self.client.get('/api/user/info').json['data']['isLoggedIn'])
        self.assertEqual(200, self.client.get('/api/accounts').status_code)
        self.client.post('/api/auth/logout')
        self.assertEqual(401, self.client.get('/api/categories').status_code)

    def test_role_boundaries(self):
        self.login()
        with self.client.get('/api/rich_content/editor') as editor:
            self.assertEqual(200, editor.status_code)
            self.assertIn(b'EDITOR_READY', editor.data)
        viewer, _, _ = self.add_user('viewer')
        operator, _, _ = self.add_user('operator')
        Store.create('demo', '演示店', client_id='client-hidden', api_key=secrets.token_urlsafe(16))
        for client in (viewer, operator):
            for path in ('/api/products', '/api/dashboard/stats', '/api/stores', '/api/sales/stats',
                         '/api/warehouses', '/api/online-products', '/api/publish-records'):
                self.assertEqual(200, client.get(path).status_code, path)
            shop = client.get('/api/stores').json['data']['list'][0]
            self.assertEqual({'id', 'store_id', 'alias', 'currency', 'storeGroup', 'authStatus'}, set(shop))
            for path in ('/api/accounts', '/api/config/database', '/api/config/storage', '/api/config/pricing', '/api/ai/models',
                         '/api/jobs', '/api/selection/rules'):
                self.assertEqual(403, client.get(path).status_code, path)
            for path in ('/api/accounts', '/api/auth/extension', '/api/stores', '/api/exchange_rate'):
                self.assertEqual(403, client.post(path, json={}).status_code, path)
            self.assertEqual(403, client.put('/api/accounts/1', json={'role': 'admin'}).status_code)
        for path in ('/api/publish', '/api/products/collect', '/api/sales/sync', '/api/warehouses/sync',
                     '/api/online-products/sync', '/api/publish-records/batch/delete'):
            self.assertEqual(403, viewer.post(path, json={}).status_code, path)
        self.assertEqual(403, viewer.get('/api/categories?refresh=1').status_code)
        self.assertEqual(403, viewer.get('/api/online-products/1/warehouse-stocks').status_code)
        product = operator.post('/api/products/collect', json={
            'platform': 'manual', 'title': '测试商品', 'note': '首次暂存',
            'skus': [{'skuCode': 'manual-1', 'price': 123, 'stock': 0, 'manual': True}],
        })
        self.assertEqual(200, product.status_code)
        path = '/api/products/' + str(product.json['data']['id'])
        with patch('routes.product_routes.Product.update') as update:
            saved = viewer.get(path)
            self.assertEqual(200, saved.status_code)
            self.assertEqual('首次暂存', saved.json['data']['note'])
            self.assertEqual(0, saved.json['data']['skus'][0]['stock'])
            self.assertEqual(123, saved.json['data']['skus'][0]['price'])
            update.assert_not_called()
        self.assertEqual(403, viewer.put(path, json={'note': 'x'}).status_code)
        self.assertEqual(403, viewer.delete(path).status_code)
        self.assertEqual(200, operator.put(path, json={'note': 'ok'}).status_code)
        self.assertEqual(200, operator.delete(path).status_code)
        self.assertEqual(200, viewer.post('/api/auth/logout').status_code)

    def test_account_validation_and_session_revocation(self):
        self.login()
        other, path, credentials = self.add_user('admin')
        paired = other.post('/api/auth/extension').json['data']['token']
        ext = self.client.application.test_client()
        self.assertNotIn('password_hash', self.client.get('/api/accounts').text)
        self.assertEqual(409, self.client.post('/api/accounts', json={**credentials, 'role': 'admin'}).status_code)
        for fields in ({'role': 'unknown'}, {'password': 'short'}, {'status': 'active'}, {'username': ' '}):
            self.assertEqual(400, self.client.post('/api/accounts',
                             json={**credentials, 'role': 'viewer', **fields}).status_code)
        for fields in ({'status': 'disabled'}, {'role': 'operator'}):
            self.assertEqual(403, self.client.put('/api/accounts/1', json=fields).status_code)
        self.assertEqual(403, self.client.put('/api/accounts/1/password', json={}).status_code)
        self.assertEqual(400, self.client.put(path, json={'role': 'unknown'}).status_code)
        self.assertEqual(400, self.client.put(path, json={'password_hash': 'x'}).status_code)
        self.assertEqual(200, self.client.put(path, json={'role': 'viewer'}).status_code)
        self.assertEqual(401, other.get('/api/products').status_code)
        self.assertEqual(401, ext.get('/api/config/pricing', headers={'X-API-Token': paired}).status_code)
        self.assertEqual(200, other.post('/api/auth/login', json=credentials).status_code)
        self.assertEqual(403, other.get('/api/accounts').status_code)
        self.assertEqual(200, self.client.put(path, json={'status': 'disabled'}).status_code)
        self.assertEqual(401, other.post('/api/auth/login', json=credentials).status_code)
        self.assertEqual(200, self.client.put(path, json={'status': 'active'}).status_code)
        self.assertEqual(401, other.get('/api/products').status_code)
        self.assertEqual(200, other.post('/api/auth/login', json=credentials).status_code)
        new_password = secrets.token_urlsafe(18)
        self.assertEqual(200, self.client.put(path + '/password', json={'newPassword': new_password}).status_code)
        self.assertEqual(401, other.get('/api/products').status_code)
        self.assertEqual(401, other.post('/api/auth/login', json=credentials).status_code)
        credentials['password'] = new_password
        self.assertEqual(200, other.post('/api/auth/login', json=credentials).status_code)
        change = {'currentPassword': 'wrong', 'newPassword': secrets.token_urlsafe(18)}
        self.assertEqual(400, other.put('/api/auth/password', json=change).status_code)
        change['currentPassword'] = new_password
        self.assertEqual(200, other.put('/api/auth/password', json=change).status_code)
        self.assertEqual(401, other.get('/api/products').status_code)
        self.assertEqual(200, other.post('/api/auth/login', json={
            **credentials, 'password': change['newPassword']}).status_code)

    def test_demo_admin_is_read_only(self):
        with patch.object(Config, 'DEMO_MODE', True), patch('demo.seed_demo'):
            self.client = create_app().test_client()
            self.login()
            permissions = self.client.get('/api/user/info').json['data']['permissions']
            self.assertIn('workspace.read', permissions)
            self.assertNotIn('admin.manage', permissions)
            self.assertNotIn('products.write', permissions)
            self.assertEqual(200, self.client.get('/api/products').status_code)
            for path in ('/api/accounts', '/api/categories?refresh=1', '/api/products/favorites', '/api/sales/stats',
                         '/api/rich_content/editor'):
                self.assertEqual(403, self.client.get(path).status_code, path)
            self.assertEqual(403, self.client.put('/api/auth/password', json={}).status_code)
            self.assertEqual(403, self.client.post('/api/auth/extension').status_code)
            self.assertEqual(200, self.client.post('/api/auth/logout').status_code)

    def test_switching_account_in_same_browser_replaces_original_credentials(self):
        web = self.login()
        _, _, viewer = self.add_user('viewer')
        paired = self.client.post('/api/auth/extension').json['data']['token']
        other = self.client.application.test_client()
        bearer = {'Authorization': 'Bearer ' + web}
        self.assertEqual(200, other.get('/api/accounts', headers=bearer).status_code)
        self.assertEqual(403, other.get('/api/accounts', headers={'X-API-Token': web}).status_code)
        self.assertEqual(403, other.get('/api/user/info', headers={'X-API-Token': paired}).status_code)
        self.assertEqual(200, self.client.post('/api/auth/login', json=viewer).status_code)
        self.assertEqual(403, self.client.get('/api/accounts').status_code)
        self.assertEqual(401, other.get('/api/accounts', headers=bearer).status_code)
        self.assertEqual(401, other.get('/api/config/pricing', headers={'X-API-Token': paired}).status_code)

    def test_upgrade_keeps_store_and_requires_enabling_legacy_operator(self):
        old_db = os.path.join(os.path.dirname(db.DB_PATH), 'old.db')
        with patch.object(db, 'DB_PATH', old_db):
            conn = db.get_connection()
            try:
                schema = Path(db.SCHEMA_PATH).read_text(encoding='utf-8')
                conn.executescript(schema.replace("'admin', 'operator', 'viewer'", "'admin', 'operator'"))
            finally:
                conn.close()
            admin = Account.create(**self.credentials, role='admin')
            old = Account.create('legacy', secrets.token_urlsafe(18))
            store = Store.create('test', 'Test', account_id=old['id'])
            db.init_db()
            self.assertEqual(admin, Account.find_by_id(admin['id']))
            self.assertEqual(old['id'], Store.find_by_id(store['id'])['account_id'])
            self.assertEqual('disabled', Account.find_by_id(old['id'])['status'])
            Account.update(old['id'], status='active', role='viewer')
            db.init_db()
            self.assertEqual('viewer', Account.find_by_id(old['id'])['role'])
            self.assertEqual('active', Account.find_by_id(old['id'])['status'])

    def test_private_by_default(self):
        self.assertEqual(200, self.client.get('/api/health').status_code)
        for path in ['/api/products', '/api/stores', '/api/rich_content/editor', '/uploads/test.png']:
            self.assertEqual(401, self.client.get(path).status_code)
        self.assertEqual(401, self.client.post('/api/publish').status_code)
        self.assertEqual(403, self.client.get('/api/health', base_url='http://example.com').status_code)
        self.assertEqual(403, self.client.get('/api/products',
                         environ_overrides={'REMOTE_ADDR': '192.0.2.1'}).status_code)
        external = {'Origin': 'https://www.ozon.ru'}
        self.assertEqual(403, self.client.post('/api/auth/login', headers=external,
                         json=self.credentials).status_code)
        self.assertTrue(self.client.get('/api/user/info').json['data']['needsSetup'])
        token = self.login()
        self.assertEqual(200, self.client.get('/api/products').status_code)
        self.assertEqual(403, self.client.get('/api/products', headers=external).status_code)
        self.assertEqual(403, self.client.get('/api/products', headers={'Origin': 'null'}).status_code)
        self.assertEqual(403, self.client.get('/api/products',
                         headers={'Origin': 'http://127.0.0.1:8088'}).status_code)
        auth_routes._token_store[token]['expiresAt'] = 0
        self.assertEqual(401, self.client.get('/api/products').status_code)

    def test_scoped_pairing_rotation_and_logout(self):
        self.login()
        ext = self.client.application.test_client()
        origin = 'chrome-extension://' + 'a'*32
        def issue():
            pair = self.client.post('/api/auth/extension').json['data']['token']
            return {'Origin': origin, 'X-API-Token': pair}
        old = issue()
        self.assertEqual(200, ext.get('/api/config/pricing', headers=old).status_code)
        for path in ['/api/stores', '/api/auth/extension', '/api/auth/login', '/api/products']:
            self.assertEqual(403, ext.get(path, headers=old).status_code)
        self.assertEqual(403, ext.put('/api/exchange_rate', json={}, headers=old).status_code)
        self.assertEqual(403, ext.post('/api/exchange_rate', json={}, headers=old).status_code)
        self.assertEqual(403, ext.post('/api/watermark/templates', json={}, headers=old).status_code)
        self.assertEqual(403, ext.get('/api/ozon/sku_data', headers=old).status_code)
        self.assertEqual(403, ext.put('/api/config/pricing', headers=old,
                         json={'exchangeRateCnyToRub': 15, 'vatRate': 0.1}).status_code)
        self.assertEqual(200, ext.put('/api/config/pricing', headers=old, json={'vatRate': 0.1}).status_code)
        self.assertEqual(403, ext.delete('/api/auth/extension', headers=old).status_code)
        preflight = ext.options('/api/products/collect', headers={
            'Origin': origin, 'Access-Control-Request-Method': 'POST',
            'Access-Control-Request-Headers': 'Content-Type, X-API-Token',
        })
        self.assertEqual(origin, preflight.headers.get('Access-Control-Allow-Origin'))
        self.assertIn('X-API-Token', preflight.headers.get('Access-Control-Allow-Headers', ''))
        denied = ext.get('/api/config/pricing', headers={**old, 'Origin': 'https://detail.1688.com'})
        self.assertEqual(403, denied.status_code)
        new = issue()
        self.assertEqual(401, ext.get('/api/config/pricing', headers=old).status_code)
        self.assertEqual(200, self.client.delete('/api/auth/extension').status_code)
        self.assertEqual(401, ext.get('/api/config/pricing', headers=new).status_code)
        new = issue()
        self.assertEqual(200, self.client.post('/api/auth/logout').status_code)
        self.assertEqual(401, ext.get('/api/config/pricing', headers=new).status_code)
        self.assertEqual(401, self.client.get('/api/stores').status_code)

    def test_scoped_lists_stats_and_batch_actions(self):
        self.login()
        # Local IDs and remote IDs deliberately collide in opposite directions.
        a, b = Store.create('2', '东店'), Store.create('1', '西店')
        self.assertEqual((1, 2), (a['id'], b['id']))
        items = []
        for shop in (a, b):
            items.append(OnlineProduct.upsert({'store_id': shop['id'], 'ozon_product_id': '77', 'title': shop['alias']}))
            store_warehouse.save(shop['id'], [{'warehouseId': shop['alias']}])
        self.assertNotEqual(items[0]['id'], items[1]['id'])
        allowed = Product.create({'title': '东店新品', 'storeId': '2'})['id']
        hidden = Product.create({'title': '西店新品', 'storeId': '1'})['id']
        unassigned = Product.create({})['id']
        legacy = Product.create({})['id']
        mixed = Product.create({'storeId': '2'})['id']
        visible = PublishRecord.create({'productId': legacy, 'storeId': '2'})['id']
        blocked = PublishRecord.create({'productId': hidden, 'storeId': '1'})['id']
        PublishTask.create({'productId': mixed, 'storeId': '1'})
        task = PublishTask.create({'productId': mixed, 'storeId': '2'})['id']

        for url in ('products', 'products/stats', 'publish-records', 'publish-records/stats'):
            self.assertEqual(1, self.client.get('/api/' + url + '?storeId=1').json['data']['total'], url)
        other, path, credentials = self.add_user('operator')
        for invalid in ([True], [0], [999], 'all'):
            self.assertEqual(400, self.client.put(path, json={'storeIds': invalid}).status_code)
        changed = self.client.put(path, json={'storeIds': [1, 1]})
        self.assertEqual([1], changed.json['data']['storeIds'])
        self.assertEqual(401, other.get('/api/stores').status_code)
        self.assertEqual(200, other.post('/api/auth/login', json=credentials).status_code)
        for url in ('stores', 'warehouses', 'online-products', 'publish-records', 'sales/stats?storeId=all',
                    'dashboard/stats', 'products?summary=1'):
            res = other.get('/api/' + url)
            self.assertEqual(200, res.status_code, url)
            self.assertNotIn('西店', str(res.json), url)
        self.assertEqual([1], [s['id'] for s in other.get('/api/stores').json['data']['list']])
        for url, n in (('products', 2), ('online-products', 1), ('publish-records', 1)):
            self.assertEqual(n, other.get('/api/' + url + '?pageSize=1').json['data']['total'], url)
            self.assertEqual(n, other.get('/api/' + url + '/stats').json['data']['total'], url)
        self.assertEqual({legacy, allowed}, {p['id'] for p in other.get('/api/products').json['data']['list']})
        self.assertEqual(2, other.get('/api/products/stats?storeId=2').json['data']['total'])
        self.assertEqual(403, other.get('/api/products?storeId=1').status_code)
        for url in ('products/' + hidden, 'products/' + mixed, 'products/' + unassigned,
                    'publish-records?storeId=1', 'online-products?storeId=2', 'warehouses?storeId=2',
                    'sales/stats?storeId=2', f'publish/{task}/status'):
            self.assertEqual(403, other.get('/api/' + url).status_code, url)
        for action in ('price', 'stock'):
            self.assertEqual(403, other.put(f"/api/online-products/{items[1]['id']}/{action}", json={}).status_code)
        for url in ('online-products/sync', 'warehouses/sync', 'sales/sync'):
            self.assertEqual(403, other.post('/api/' + url, json={'storeId': 2}).status_code)
        for url, ids in (('products/batch/delete', [allowed, hidden]), ('publish-records/batch/delete', [visible, blocked]),
                         ('publish-records/batch/submit', [visible, blocked])):
            self.assertEqual(403, other.post('/api/' + url, json={'ids': ids}).status_code)
        self.assertIsNotNone(PublishRecord.find_by_id(visible))
        self.assertEqual(403, other.put('/api/products/' + allowed, json={'storeId': '1'}).status_code)
        self.assertEqual(200, other.put('/api/products/' + allowed, json={'note': 'ok'}).status_code)
        with patch('routes.publish_routes.PublishService.create_task', return_value={'id': 'test'}) as create:
            for shop, ids in (('1', [allowed]), ('2', [allowed, hidden])):
                self.assertEqual(403, other.post('/api/publish', json={'storeId': shop, 'productIds': ids}).status_code)
            create.assert_not_called()
            self.assertEqual(200, other.post('/api/publish', json={'storeId': '2', 'productIds': [allowed]}).status_code)
            create.assert_called_once()
        draft = {'platform': 'manual', 'title': '新建'}
        self.assertEqual(403, other.post('/api/products/collect', json={**draft, 'storeId': '1'}).status_code)
        self.assertEqual('2', other.post('/api/products/collect', json=draft).json['data']['storeId'])
        self.assertEqual(200, self.client.post('/api/products/batch/update',
                         json={'ids': [unassigned], 'updates': {'storeId': '2'}}).status_code)
        self.assertEqual(200, other.get('/api/products/' + unassigned).status_code)
        self.client.put(path, json={'storeIds': []})
        other.post('/api/auth/login', json=credentials)
        for url in ('products', 'publish-records', 'online-products', 'stores', 'warehouses'):
            self.assertEqual([], other.get('/api/' + url).json['data']['list'], url)
        self.assertEqual(403, other.post('/api/products/collect', json=draft).status_code)

    def test_custom_role_dependencies_revocation_and_audit(self):
        token = self.login()
        for name, keys in [('管理员', ['online.price']), ('', ['sales.read']), ('无权限', []),
                           ('管理', ['admin.manage']), ('未知', ['sales.create'])]:
            self.assertEqual(400, self.client.post('/api/roles', json={'name': name, 'permissions': keys}).status_code)
        role = {'name': '调价专员', 'permissions': ['online.price']}
        saved = self.client.post('/api/roles', json=role).json['data']
        url = '/api/roles/' + str(saved['id'])
        self.assertEqual({'online.read', 'online.price'}, set(saved['permissions']))
        self.assertEqual(409, self.client.post('/api/roles', json=role).status_code)
        credentials = {'username': 'limited', 'password': secrets.token_urlsafe(18)}
        result = self.client.post('/api/accounts', json={**credentials, 'role': saved['key']}).json['data']
        self.assertEqual([], result['storeIds'])
        self.assertEqual('调价专员', result['roleName'])
        other = self.client.application.test_client()
        other.post('/api/auth/login', json=credentials)
        self.assertEqual(200, other.get('/api/online-products').status_code)
        for resource in ('products', 'publish-records', 'roles', 'accounts', 'operation-logs', 'sales/stats'):
            self.assertEqual(403, other.get('/api/' + resource).status_code)
        self.assertEqual(['published'], [m['key'] for m in other.get('/api/dashboard/stats').json['data']['metrics']])
        self.assertEqual(403, other.post('/api/auth/extension').status_code)
        self.assertEqual(409, self.client.delete(url).status_code)
        updated = self.client.put(url, json={'name': '上架专员', 'permissions': ['publish.submit']}).json['data']
        self.assertEqual({'products.read', 'publish.submit', 'publish.read'}, set(updated['permissions']))
        self.assertEqual(401, other.get('/api/online-products').status_code)
        self.assertEqual(401, other.post('/api/auth/login', json={**credentials, 'password': 'wrong-test-pwd'}).status_code)
        other.post('/api/auth/login', json=credentials)
        self.assertEqual(200, other.get('/api/products').status_code)
        self.assertEqual(403, other.get('/api/online-products').status_code)
        self.assertEqual(403, other.post('/api/products/collect', json={}).status_code)
        self.client.put('/api/accounts/' + str(result['id']), json={'role': 'viewer'})
        self.assertEqual(200, self.client.delete(url).status_code)
        log_url = '/api/operation-logs'
        logs = self.client.get(log_url + '?days=1&pageSize=100').json['data']['list']
        for sensitive in (credentials['password'], self.credentials['password'], 'wrong-test-pwd', token):
            self.assertNotIn(sensitive, str(logs))
        self.assertTrue(any('移除修改售价' in row['detail'] and '上架专员' in row['target'] for row in logs))
        denied = self.client.get(log_url + '?result=denied&keyword=limited&pageSize=1').json['data']
        self.assertGreater(denied['total'], 1)
        self.assertEqual(1, len(denied['list']))
        self.assertEqual(403, denied['list'][0]['status'])
        self.assertEqual(400, self.client.get(log_url + '?result=unknown').status_code)

    def test_price_grant_is_limited_to_selected_store_and_audited(self):
        self.login()
        secret = secrets.token_urlsafe(24)
        a = Store.create('east', '东店', client_id='east', api_key=secret)
        b = Store.create('west', '西店', client_id='west', api_key=secrets.token_urlsafe(24))
        rows = [OnlineProduct.upsert({'store_id': shop['id'], 'ozon_product_id': '99',
                                      'ozon_offer_id': 'book', 'price': 100}) for shop in (a, b)]
        urls = [f"/api/online-products/{item['id']}" for item in rows]
        role = self.client.post('/api/roles', json={'name': '仅调价', 'permissions': ['online.price']}).json['data']
        credentials = {'username': 'pricer', 'password': secrets.token_urlsafe(18)}
        self.client.post('/api/accounts', json={**credentials, 'role': role['key'], 'storeIds': [a['id']]})
        client = self.client.application.test_client()
        client.post('/api/auth/login', json=credentials)
        with patch('routes.online_product_routes.update_prices', return_value={
                'result': [{'offer_id': 'book', 'updated': True}]}) as push, \
                patch('services.ozon_api.read_offer_price', return_value={'price': '120.00'}):
            self.assertEqual(403, client.put(urls[1] + '/price', json={'price': 150}).status_code)
            self.assertEqual(403, client.put(urls[0] + '/stock', json={'stock': 1}).status_code)
            self.assertEqual(403, client.delete(urls[0]).status_code)
            self.assertEqual(200, client.put(urls[0] + '/price', json={'price': 120}).status_code)
            push.assert_called_once()
            self.assertEqual('east', push.call_args.kwargs['client_id'])
        self.assertEqual([120, 100], [OnlineProduct.find_by_id(item['id'])['price'] for item in rows])
        logs = self.client.get('/api/operation-logs?keyword=pricer&result=success').json['data']['list']
        self.assertEqual('调整售价', logs[0]['action'])
        self.assertIn('店铺 #1', logs[0]['detail'])
        self.assertIn('120', logs[0]['detail'])
        self.assertNotIn(secret, str(logs))
        self.assertNotIn(credentials['password'], str(logs))

    def test_bad_configuration(self):
        with patch.object(Config, 'HOST', '0.0.0.0'), self.assertRaises(ValueError):
            create_app()
        with patch.object(Config, 'CORS_ALLOWED_ORIGINS', ['*']), self.assertRaises(ValueError):
            create_app()


if __name__ == '__main__':
    unittest.main()
