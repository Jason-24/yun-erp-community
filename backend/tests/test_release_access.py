"""Public release access boundary, using only a temporary local database."""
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
from routes import auth_routes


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
        self.assertEqual(200, self.client.post('/api/auth/logout').status_code)
        self.assertEqual(401, ext.get('/api/config/pricing', headers=new).status_code)
        self.assertEqual(401, self.client.get('/api/stores').status_code)

    def test_bad_configuration(self):
        with patch.object(Config, 'HOST', '0.0.0.0'), self.assertRaises(ValueError):
            create_app()
        with patch.object(Config, 'CORS_ALLOWED_ORIGINS', ['*']), self.assertRaises(ValueError):
            create_app()


if __name__ == '__main__':
    unittest.main()
