"""Static asset revalidation never uses a stale script or starts background work."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as server


class StaticAssetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'js').mkdir()
        (self.root / 'js/test.js').write_text('window.version = 1;', encoding='utf-8')
        (self.root / 'index.html').write_text('<!doctype html><title>Test</title>', encoding='utf-8')
        for target, kwargs in [
            ('app.FRONTEND_DIR', {'new': str(self.root)}),
            ('app.init_db', {}),
            ('services.online_product_sync_service.recover_interrupted_runs', {}),
            ('services.work_queue.recover', {}),
            ('services.scheduler_service.init_scheduler', {}),
            ('services.category_sync_service.init_sync_on_startup', {}),
            ('app._start_publish_status_poller', {}),
            ('services.publish_service.PublishService.recover_stuck_tasks', {}),
        ]:
            mocker = patch(target, **kwargs)
            mocker.start(); self.addCleanup(mocker.stop)
        self.client = server.create_app().test_client()

    def get(self, *args, **kwargs):
        response = self.client.get(*args, **kwargs)
        self.addCleanup(response.close)
        return response

    def test_unchanged_script_is_storable_and_revalidates_with_zero_body(self):
        original = self.get('/js/test.js')
        self.assertEqual(200, original.status_code)
        self.assertNotIn('no-store', original.headers['Cache-Control'])
        self.assertIn('must-revalidate', original.headers['Cache-Control'])
        checked = self.get('/js/test.js', headers={'If-None-Match': original.headers['ETag']})
        self.assertEqual(304, checked.status_code)
        self.assertEqual(b'', checked.data)

    def test_deployed_script_is_returned_even_when_the_url_version_is_unchanged(self):
        original = self.get('/js/test.js?v=fixed')
        filename = self.root / 'js/test.js'
        original.close()
        filename.write_text('window.version = 2;', encoding='utf-8')
        timestamp = filename.stat().st_mtime + 2
        os.utime(filename, (timestamp, timestamp))
        current = self.get('/js/test.js?v=fixed', headers={'If-None-Match': original.headers['ETag']})
        self.assertEqual(200, current.status_code)
        self.assertIn(b'version = 2', current.data)
        self.assertNotEqual(original.headers['ETag'], current.headers['ETag'])

    def test_html_retains_no_store_and_paths_cannot_escape_the_static_root(self):
        self.assertIn('no-store', self.get('/frontend/index.html').headers['Cache-Control'])
        self.assertEqual(404, self.get('/js/..%2f..%2fprivate.js').status_code)


if __name__ == '__main__':
    unittest.main()
