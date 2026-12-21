"""Tencent deletion uses isolated receipts, content verification and mocked HTTP."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from models.product import Product, PublishRecord, PublishTask
from routes.gallery_routes import gallery_bp
from services import cloud_image_service as cloud
from services import storage_service as storage

PNG = b'\x89PNG\r\n\x1a\ncloud-delete-test'


class CloudImageDeleteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.cfg = {key: '' for key in storage._TEXT_FIELDS}
        self.cfg.update(storage_type='tencent', auto_compress=False, tencent_secret_id='fake-id',
                        tencent_secret_key='fake-key', tencent_bucket='images-1250000000',
                        tencent_region='ap-guangzhou', tencent_domain='https://img.example.com')
        for target, kwargs in [
            ('db.DB_PATH', {'new': str(Path(temporary.name) / 'test.db')}),
            ('services.storage_service._get_storage_config', {'return_value': self.cfg}),
            ('services.storage_service._upload_to_tencent', {'side_effect': lambda _, key, cfg: cfg['tencent_domain'] + '/' + key}),
            ('services.cloud_image_service._request', {}),
        ]:
            mocker = patch(target, **kwargs)
            mocked = mocker.start()
            self.addCleanup(mocker.stop)
            if target.endswith('_request'):
                self.http = mocked
            elif target.endswith('_upload_to_tencent'):
                self.upload = mocked
        db.init_db()
        self.url = storage.save_image(PNG, 'png')
        self.object_id = 'cloud-' + hashlib.sha256(self.url.encode()).hexdigest()
        response = MagicMock()
        response.status, response.headers = 204, {}
        response.read.return_value = PNG
        self.http.return_value.__enter__.return_value = response
        self.response = response
        app = Flask(__name__)
        app.register_blueprint(gallery_bp, url_prefix='/api')
        self.client = app.test_client()

    def delete(self, **changes):
        return self.client.post('/api/gallery/library/tencent/delete', json={
            'objectId': self.object_id, 'confirmed': True, **changes})

    def count(self):
        return db.query('SELECT COUNT(*) AS n FROM image_storage_objects', one=True)['n']

    def test_library_exposes_owned_object_without_cloud_requests(self):
        asset = self.client.get('/api/gallery/library').get_json()['data']['list'][0]
        self.assertEqual(self.object_id, asset['cloudObjectId'])
        self.assertNotIn('fake-key', json.dumps(asset))
        self.http.assert_not_called()

    def test_confirmed_delete_verifies_bytes_then_invalidates_cache_for_reupload(self):
        response = self.delete()
        self.assertEqual(200, response.status_code, response.get_json())
        self.assertEqual(['GET', 'DELETE'], [call.args[3] for call in self.http.call_args_list])
        self.assertEqual(0, self.count())
        self.assertEqual(0, self.client.get('/api/gallery/library').get_json()['data']['total'])
        self.assertEqual(self.url, storage.save_image(PNG, 'png'))
        self.assertEqual(2, self.upload.call_count)

    def test_requires_confirmation_and_never_accepts_a_url_or_key(self):
        for changes in ({'confirmed': False}, {'confirmed': 'true'}, {'objectId': self.url},
                        {'objectId': '../../other.png'}, {'objectId': None}):
            self.assertEqual(400, self.delete(**changes).status_code)
        self.http.assert_not_called()
        self.assertEqual(1, self.count())

    def test_changed_bucket_or_unmanaged_external_url_cannot_be_deleted(self):
        self.cfg['tencent_bucket'] = 'different-bucket'
        self.assertEqual(400, self.delete().status_code)
        self.http.assert_not_called()
        self.assertEqual(1, self.count())

    def test_product_sku_serialized_rich_content_and_proxy_references_block_deletion(self):
        for product in ({'images': [self.url]}, {'skus': [{'images': [self.url]}]},
                        {'richContent': json.dumps({'image': self.url}).replace('/', '\\/')},
                        {'description': '/api/image_proxy?url=' + urllib.parse.quote(self.url, safe='')}):
            with self.subTest(product=product):
                saved = Product.create(product)
                self.assertEqual(400, self.delete().status_code)
                Product.delete(saved['id'])
        self.http.assert_not_called()

    def test_online_editor_and_publish_record_references_block_deletion(self):
        online_id = db.execute('INSERT INTO online_products (title,image) VALUES (?,?)', ('Example', ''))
        db.execute('INSERT INTO online_product_editor (product_id,snapshot_json,draft_json) VALUES (?,?,?)',
                   (online_id, '{}', json.dumps({'richContent': {'url': self.url}})))
        self.assertEqual(400, self.delete().status_code)
        db.execute('DELETE FROM online_product_editor')
        PublishRecord.create({'images': [self.url]})
        self.assertEqual(400, self.delete().status_code)
        self.http.assert_not_called()

    def test_in_flight_publish_blocks_deletion_before_images_are_persisted(self):
        product = Product.create({'title': 'Preparing images'})
        PublishTask.create({'productId': product['id'], 'status': 'pending'})
        self.assertEqual(400, self.delete().status_code)
        self.http.assert_not_called()

    def test_403_does_not_remove_receipt(self):
        def request(*args):
            if args[3] == 'DELETE':
                raise urllib.error.HTTPError(args[0], 403, 'Forbidden', {}, io.BytesIO())
            return MagicMock(__enter__=lambda _: self.response, __exit__=lambda *_: None)
        self.http.side_effect = request
        response = self.delete()
        self.assertEqual(400, response.status_code)
        self.assertIn('cos:DeleteObject', response.get_json()['msg'])
        self.assertEqual(1, self.count())

    def test_content_mismatch_never_sends_delete(self):
        self.response.read.return_value = b'unrelated object'
        self.assertEqual(400, self.delete().status_code)
        self.assertEqual(['GET'], [call.args[3] for call in self.http.call_args_list])
        self.assertEqual(1, self.count())

    def test_old_domain_reference_to_the_same_object_key_also_blocks_deletion(self):
        Product.create({'images': [self.url.replace('img.example.com', 'old-domain.example.com')]})
        self.assertEqual(400, self.delete().status_code)
        self.http.assert_not_called()

    def test_missing_first_endpoint_probes_the_fallback_and_clears_shared_url_receipts(self):
        self.cfg['tencent_endpoint'] = 'https://s3.example.com'
        storage.save_image(PNG, 'png')
        self.assertEqual(2, self.count())
        def request(*args):
            if args[1] == 's3.example.com':
                raise urllib.error.HTTPError(args[0], 404, 'Not found', {}, io.BytesIO())
            return MagicMock(__enter__=lambda _: self.response, __exit__=lambda *_: None)
        self.http.side_effect = request
        self.assertEqual(200, self.delete().status_code)
        self.assertEqual(['GET', 'GET', 'DELETE'], [call.args[3] for call in self.http.call_args_list])
        self.assertEqual(0, self.count())

    def test_missing_object_clears_stale_receipt_without_a_delete_request(self):
        self.http.side_effect = urllib.error.HTTPError(self.url, 404, 'Not found', {}, io.BytesIO())
        response = self.delete()
        self.assertEqual(200, response.status_code)
        self.assertEqual('missing', response.get_json()['data']['status'])
        self.assertEqual(['GET'], [call.args[3] for call in self.http.call_args_list])
        self.assertEqual(0, self.count())

    def test_connection_failure_keeps_receipt_and_does_not_send_delete(self):
        self.http.side_effect = urllib.error.URLError('test network failure')
        self.assertEqual(400, self.delete().status_code)
        self.assertEqual(1, self.count())
        self.assertEqual(['GET'], [call.args[3] for call in self.http.call_args_list])

    def test_versioned_bucket_reports_delete_marker(self):
        self.response.headers = {'x-cos-delete-marker': 'true'}
        response = self.delete()
        self.assertTrue(response.get_json()['data']['deleteMarker'])
        self.assertIn('历史版本仍保留', response.get_json()['msg'])

    def test_s3_fallback_verifies_and_deletes_using_the_same_signature_mode(self):
        def request(*args):
            if args[4] == 'cos':
                raise urllib.error.HTTPError(args[0], 403, 'Signature mismatch', {}, io.BytesIO())
            return MagicMock(__enter__=lambda _: self.response, __exit__=lambda *_: None)
        self.http.side_effect = request
        self.assertEqual(200, self.delete().status_code)
        self.assertEqual([('GET', 'cos'), ('GET', 's3'), ('DELETE', 's3')],
                         [(call.args[3], call.args[4]) for call in self.http.call_args_list])


if __name__ == '__main__':
    unittest.main()
