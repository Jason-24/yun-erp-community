"""Database setup contracts: encrypted secrets, read-only tests and no switching."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from routes.database_config_routes import database_config_bp
from services import database_config_service as service
from utils.security import decrypt_secret


class DatabaseSettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        patcher = patch.object(db, 'DB_PATH', str(Path(temporary.name) / 'test.db'))
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()
        app = Flask(__name__)
        app.register_blueprint(database_config_bp, url_prefix='/api')
        self.client = app.test_client()
        self.config = {'targetType': 'mysql', 'host': 'db.example.com', 'port': 3306,
                       'database': 'erp', 'username': 'operator', 'password': ' secret with spaces '}

    def test_save_restart_and_read_never_expose_password_or_switch_database(self):
        response = self.client.put('/api/config/database', json=self.config)
        self.assertEqual(200, response.status_code)
        self.assertTrue(response.get_json()['data']['hasPassword'])
        self.assertNotIn('password', response.get_json()['data'])
        raw = db.query("SELECT data FROM app_settings WHERE key='database_connection'", one=True)['data']
        self.assertNotIn(self.config['password'], raw)
        self.assertEqual(self.config['password'], decrypt_secret(json.loads(raw)['password']))
        db.init_db()
        public = self.client.get('/api/config/database').get_json()['data']
        self.assertEqual('mysql', public['targetType'])
        self.assertEqual('sqlite', public['activeType'])
        self.assertFalse(public['canSwitch'])
        self.assertNotIn('password', public)

    def test_blank_password_preserves_secret_and_clear_is_explicit(self):
        service.save_config(self.config)
        service.save_config({'password': '', 'port': 3307})
        self.assertEqual(self.config['password'], decrypt_secret(service.load_config()['password']))
        service.save_config({'clearPassword': True})
        self.assertFalse(service.public_config()['hasPassword'])

    def test_invalid_input_is_rejected_without_changing_saved_config(self):
        service.save_config(self.config)
        previous = service.load_config()
        for data in ([], None, {'port': True}, {'port': 3306.5}, {'port': 0}, {'port': 65536},
                     {'host': 'http://localhost'}, {'targetType': 'postgres'}, {'tls': 'false'},
                     {'password': 123}, {'database': ''}, {'host': 7}):
            response = self.client.put('/api/config/database', json=data)
            self.assertEqual(400, response.status_code, data)
            self.assertEqual(previous, service.load_config())

    def test_mysql_test_uses_unsaved_fields_saved_password_and_only_selects(self):
        service.save_config(self.config)
        previous = service.load_config()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (1,)
        driver = SimpleNamespace(connect=MagicMock(return_value=connection))
        with patch.dict(sys.modules, {'pymysql': driver}):
            response = self.client.post('/api/config/database/test', json={
                'host': 'new.example.com', 'port': 3307, 'password': '', 'tls': True})
        self.assertTrue(response.get_json()['data']['ok'])
        args = driver.connect.call_args.kwargs
        self.assertEqual('new.example.com', args['host'])
        self.assertEqual(3307, args['port'])
        self.assertEqual(self.config['password'], args['password'])
        self.assertEqual(5, args['connect_timeout'])
        self.assertIsNotNone(args['ssl'])
        cursor.execute.assert_called_once_with('SELECT 1')
        connection.close.assert_called_once()
        self.assertEqual(previous, service.load_config())

    def test_mysql_errors_are_actionable_and_never_echo_credentials(self):
        service.save_config(self.config)
        for code, hint in ((1045, '账号'), (1049, '不存在'), (2003, '无法连接'), (2026, 'TLS'), (9999, '验证失败')):
            driver = SimpleNamespace(connect=MagicMock(side_effect=Exception(code, self.config['password'])))
            with patch.dict(sys.modules, {'pymysql': driver}):
                result = self.client.post('/api/config/database/test', json={}).get_json()['data']
            self.assertFalse(result['ok'])
            self.assertIn(hint, result['message'])
            self.assertNotIn(self.config['password'], result['message'])

    def test_failed_query_still_closes_connection(self):
        service.save_config(self.config)
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value.execute.side_effect = Exception('secret')
        with patch.dict(sys.modules, {'pymysql': SimpleNamespace(connect=MagicMock(return_value=connection))}):
            self.assertFalse(service.test_connection({})['ok'])
        connection.close.assert_called_once()

    def test_missing_driver_is_reported_without_persisting_test_form(self):
        with patch.dict(sys.modules, {'pymysql': None}):
            response = self.client.post('/api/config/database/test', json=self.config)
        self.assertFalse(response.get_json()['data']['ok'])
        self.assertEqual('sqlite', service.load_config()['targetType'])

    def test_sqlite_status_and_test_do_not_expose_paths_or_secrets(self):
        self.assertTrue(self.client.post('/api/config/database/test', json={}).get_json()['data']['ok'])
        status = self.client.get('/api/config/database/status').get_json()['data']
        self.assertEqual('sqlite', status['activeType'])
        self.assertEqual('test.db', status['fileName'])
        self.assertEqual(0, status['counts']['products'])
        self.assertEqual(6, len(status['migrations']))
        self.assertNotIn(str(Path(db.DB_PATH).parent), json.dumps(status))


if __name__ == '__main__':
    unittest.main()
