# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Regression tests for HTTP gzip compression middleware and SQLite PRAGMA tuning."""
import gzip
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as server
import db


class HttpCompressionAndDbPragmaTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'js').mkdir()
        (self.root / 'assets').mkdir()
        self.big_script = ('const payload = "yun-erp-compression-test";\n' * 80).encode('utf-8')
        (self.root / 'js/app.js').write_bytes(self.big_script)
        (self.root / 'js/tiny.js').write_bytes(b'window.ok = 1;')
        (self.root / 'assets/pixel.png').write_bytes(b'\x89PNG\r\n\x1a\n' + b'\x00' * 1024)
        (self.root / 'index.html').write_text('<!doctype html><title>Test</title>', encoding='utf-8')

        self.db_file = str(self.root / 'perf.db')
        for target, kwargs in [
            ('app.FRONTEND_DIR', {'new': str(self.root)}),
            ('db.DB_PATH', {'new': self.db_file}),
            ('services.online_product_sync_service.recover_interrupted_runs', {}),
            ('services.work_queue.recover', {}),
            ('services.scheduler_service.init_scheduler', {}),
            ('services.category_sync_service.init_sync_on_startup', {}),
            ('app._start_publish_status_poller', {}),
            ('services.publish_service.PublishService.recover_stuck_tasks', {}),
        ]:
            mocker = patch(target, **kwargs)
            mocker.start()
            self.addCleanup(mocker.stop)

        self.flask_app = server.create_app()

        @self.flask_app.route('/api/_test_large_json')
        def _large_json():
            from flask import jsonify
            return jsonify({'items': [{'id': i, 'name': f'Product {i}'} for i in range(60)]})

        self.client = self.flask_app.test_client()
        login = self.client.post('/api/auth/login', json={'username': 'admin', 'password': 'only-for-test'})
        self.assertEqual(login.status_code, 200)

    def get(self, *args, **kwargs):
        response = self.client.get(*args, **kwargs)
        self.addCleanup(response.close)
        return response

    def test_static_js_compresses_with_gzip_and_supports_304_revalidation(self):
        resp = self.get('/js/app.js', headers={'Accept-Encoding': 'gzip, deflate'})
        self.assertEqual(200, resp.status_code)
        self.assertEqual('gzip', resp.headers.get('Content-Encoding'))
        self.assertIn('Accept-Encoding', resp.headers.get('Vary', ''))
        self.assertLess(len(resp.data), len(self.big_script) // 3)
        self.assertEqual(self.big_script, gzip.decompress(resp.data))

        # Revalidation with the returned ETag still returns 304 empty body
        revalidated = self.get(
            '/js/app.js',
            headers={'Accept-Encoding': 'gzip', 'If-None-Match': resp.headers['ETag']},
        )
        self.assertEqual(304, revalidated.status_code)
        self.assertEqual(b'', revalidated.data)
        self.assertIsNone(revalidated.headers.get('Content-Encoding'))

    def test_gzip_cache_invalidates_when_static_file_changes(self):
        first = self.get('/js/app.js', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(self.big_script, gzip.decompress(first.data))
        first.close()

        updated = ('const updatedPayload = "v2-fresh-content";\n' * 80).encode('utf-8')
        js_file = self.root / 'js/app.js'
        js_file.write_bytes(updated)
        mtime = js_file.stat().st_mtime + 2
        os.utime(js_file, (mtime, mtime))

        second = self.get(
            '/js/app.js',
            headers={'Accept-Encoding': 'gzip', 'If-None-Match': first.headers['ETag']},
        )
        self.assertEqual(200, second.status_code)
        self.assertEqual('gzip', second.headers.get('Content-Encoding'))
        self.assertEqual(updated, gzip.decompress(second.data))

    def test_json_api_compresses_when_accepted_and_skips_when_rejected(self):
        compressed = self.get('/api/_test_large_json', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(200, compressed.status_code)
        self.assertEqual('gzip', compressed.headers.get('Content-Encoding'))
        self.assertIn('Accept-Encoding', compressed.headers.get('Vary', ''))

        plain = self.get('/api/_test_large_json')
        self.assertEqual(200, plain.status_code)
        self.assertIsNone(plain.headers.get('Content-Encoding'))
        self.assertEqual(plain.data, gzip.decompress(compressed.data))

        rejected = self.get('/api/_test_large_json', headers={'Accept-Encoding': 'gzip;q=0, identity'})
        self.assertIsNone(rejected.headers.get('Content-Encoding'))

    def test_tiny_and_binary_responses_are_not_compressed(self):
        tiny = self.get('/js/tiny.js', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(200, tiny.status_code)
        self.assertIsNone(tiny.headers.get('Content-Encoding'))
        self.assertEqual(b'window.ok = 1;', tiny.data)

        png = self.get('/assets/pixel.png', headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(200, png.status_code)
        self.assertIsNone(png.headers.get('Content-Encoding'))

    def test_sqlite_connection_applies_performance_and_concurrency_pragmas(self):
        conn = db.get_connection()
        self.addCleanup(conn.close)
        self.assertEqual('wal', conn.execute('PRAGMA journal_mode').fetchone()[0].lower())
        self.assertEqual(1, conn.execute('PRAGMA synchronous').fetchone()[0])  # 1 = NORMAL
        self.assertGreaterEqual(conn.execute('PRAGMA busy_timeout').fetchone()[0], 10000)
        self.assertEqual(db.SQLITE_CACHE_SIZE_KB, conn.execute('PRAGMA cache_size').fetchone()[0])
        self.assertEqual(2, conn.execute('PRAGMA temp_store').fetchone()[0])  # 2 = MEMORY
        self.assertEqual(1, conn.execute('PRAGMA foreign_keys').fetchone()[0])


if __name__ == '__main__':
    unittest.main()
