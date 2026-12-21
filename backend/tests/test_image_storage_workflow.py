# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Drafts and content-addressed uploads. No real OSS or Ozon requests are made."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

BACKEND = str(Path(__file__).resolve().parents[1])
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

import db
from config import Config
from services import storage_service as storage
from services.image_transfer_service import prepare_image_url, is_ozon_image_url
from utils import net_guard
from services.publish_service import preprocess_images_for_publish

PNG = b'\x89PNG\r\n\x1a\nexample-image-content'


class _ImageWorkflowBase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.db_path = str(self.directory / 'test.db')
        self.cfg = {key: '' for key in storage._TEXT_FIELDS}
        self.cfg.update(storage_type='qiniu', auto_compress=False, compress_max_edge=1600,
                        compress_quality=85, qiniu_access_key='fake-ak', qiniu_secret_key='fake-sk',
                        qiniu_bucket='test-images', qiniu_domain='https://cdn.example.com')
        self._patch('db.DB_PATH', self.db_path)
        self._patch('config.Config.UPLOAD_DIR', str(self.directory / 'uploads'))
        self._patch('config.Config.IMAGE_BASE_URL', '')
        self._patch('services.storage_service._get_storage_config', return_value=self.cfg)
        self.qiniu = self._patch('services.storage_service._upload_to_qiniu', side_effect=self._uploaded)
        self.tencent = self._patch('services.storage_service._upload_to_tencent', side_effect=self._uploaded)
        self.download = self._patch('utils.net_guard.open_url', side_effect=AssertionError('unexpected download'))
        db.init_db()

    def _patch(self, *args, **kwargs):
        mocker = patch(*args, **kwargs)
        result = mocker.start()
        self.addCleanup(mocker.stop)
        return result

    @staticmethod
    def _uploaded(data, key, cfg):
        return (cfg.get('qiniu_domain') if cfg['storage_type'] == 'qiniu' else cfg.get('tencent_domain')) + '/' + key


class ImageWorkflowTests(_ImageWorkflowBase):
    def test_draft_ignores_cloud_settings_and_deduplicates_original_bytes(self):
        first = storage.save_draft_image(PNG, 'png')
        second = storage.save_draft_image(PNG, 'jpg')
        self.assertEqual(first, second)
        self.assertTrue(first.startswith('/uploads/draft-'))
        self.assertEqual(PNG, (Path(Config.UPLOAD_DIR) / first.rsplit('/', 1)[-1]).read_bytes())
        self.assertEqual(1, len(list(Path(Config.UPLOAD_DIR).iterdir())))
        self.qiniu.assert_not_called()
        self.tencent.assert_not_called()

    def test_publish_promotes_local_bytes_and_persists_reuse(self):
        draft = storage.save_draft_image(PNG)
        first = prepare_image_url(draft, publish=True)
        self.assertTrue(first.startswith('https://cdn.example.com/image-'))
        self.assertEqual(first, prepare_image_url(draft, publish=True))
        self.qiniu.assert_called_once()
        self.download.assert_not_called()
        self.assertTrue((Path(Config.UPLOAD_DIR) / draft.rsplit('/', 1)[-1]).exists())
        row = db.query('SELECT * FROM image_storage_objects', one=True)
        self.assertEqual(len(PNG), row['size_bytes'])
        self.assertNotIn('fake-ak', json.dumps(row))
        self.assertNotIn('fake-sk', json.dumps(row))
        # A new Python process has no in-memory cache and must still skip the upload.
        program = (
            "import db; from services import storage_service as s; from unittest.mock import patch; "
            f"db.DB_PATH={self.db_path!r}; "
            f"cfg={self.cfg!r}; "
            "p=patch.object(s,'_upload_to_qiniu',side_effect=AssertionError('must reuse')); p.start(); "
            f"print(s.save_image({PNG!r}, 'png', cfg=cfg))"
        )
        result = subprocess.run([sys.executable, '-c', program], cwd=BACKEND, capture_output=True, text=True, check=True)
        self.assertEqual(first, result.stdout.strip().splitlines()[-1])

    def test_parallel_publish_workers_only_upload_once(self):
        def slow_upload(*args):
            time.sleep(.02)
            return self._uploaded(*args)
        self.qiniu.side_effect = slow_upload
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda _: storage.save_image(PNG), range(16)))
        self.assertEqual(1, len(set(results)))
        self.qiniu.assert_called_once()

    def test_content_deduplication_uses_final_compressed_bytes(self):
        self.cfg['auto_compress'] = True
        with patch.object(storage, '_compress_image', return_value=(PNG, 'png')):
            self.assertEqual(storage.save_image(b'original-one'), storage.save_image(b'original-two'))
        self.qiniu.assert_called_once()

    def test_different_buckets_and_providers_have_separate_entries(self):
        first = storage.save_image(PNG)
        self.cfg.update(qiniu_bucket='second-bucket', qiniu_domain='https://second.example.com')
        self.assertNotEqual(first, storage.save_image(PNG))
        self.assertEqual(2, self.qiniu.call_count)
        self.cfg.update(storage_type='tencent', tencent_secret_id='fake-id', tencent_secret_key='fake-key',
                        tencent_bucket='cos-images', tencent_region='ap-guangzhou', tencent_domain='https://cos.example.com')
        third = storage.save_image(PNG)
        self.assertEqual(third, storage.save_image(PNG))
        self.tencent.assert_called_once()
        self.assertEqual(3, len(db.query('SELECT * FROM image_storage_objects')))

    def test_failed_upload_is_not_cached_and_keeps_local_draft(self):
        draft = storage.save_draft_image(PNG)
        self.qiniu.side_effect = None
        self.qiniu.return_value = None
        with self.assertRaises(RuntimeError):
            prepare_image_url(draft, publish=True)
        self.assertEqual([], db.query('SELECT * FROM image_storage_objects'))
        self.assertTrue((Path(Config.UPLOAD_DIR) / draft.rsplit('/', 1)[-1]).exists())
        self.qiniu.side_effect = self._uploaded
        self.assertTrue(prepare_image_url(draft, publish=True).startswith('https://cdn.example.com/'))
        self.assertEqual(2, self.qiniu.call_count)

    def test_existing_cloud_images_and_proxy_wrappers_are_reused(self):
        for url in ('https://cdn.example.com/old-random-name.jpg', 'https://cdn.example.com/uploads/legacy.jpg'):
            self.assertEqual(url, prepare_image_url(url, publish=True))
            wrapped = '/api/image_proxy?url=' + quote(url, safe='')
            self.assertEqual(url, prepare_image_url(wrapped, publish=True))
        self.qiniu.assert_not_called()
        self.download.assert_not_called()
        with self.assertRaises(AssertionError):
            prepare_image_url('https://cdn.example.com.evil.test/image.jpg', publish=True)

    def test_different_source_urls_with_the_same_bytes_share_one_cloud_object(self):
        self.download.side_effect = None
        self.download.return_value = (PNG, 'image/png')
        first = prepare_image_url('https://source.example.com/one.png', publish=True)
        second = prepare_image_url('https://other.example.com/two.png', publish=True)
        self.assertEqual(first, second)
        self.qiniu.assert_called_once()

    def test_existing_ozon_images_are_reused_without_downloading_or_rehosting(self):
        urls = ['https://ir-20.ozonstatic.cn/s3/multimedia-1-a/bag.jpg',
                'https://ir.ozone.ru/s3/multimedia-a/bag.jpg',
                'https://ir-3.ozonstatic.ru/s3/multimedia/bag.jpg']
        for url in urls:
            self.assertTrue(is_ozon_image_url(url))
            self.assertEqual(url, prepare_image_url(url, publish=True))
            self.assertEqual(url, prepare_image_url('/api/image_proxy?url=' + quote(url, safe=''), publish=True))
        # Direct server fetches are still denied when DNS resolves to a reserved IP.
        with patch('utils.net_guard.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('198.18.0.2', 443))]):
            with self.assertRaises(net_guard.BlockedURLError):
                net_guard.validate_url(urls[0])
        self.download.assert_not_called()
        self.qiniu.assert_not_called()
        self.tencent.assert_not_called()

    def test_ozon_lookalikes_credentials_and_other_urls_do_not_get_reuse_exemption(self):
        for url in ['https://ir-20.ozonstatic.cn.evil.test/s3/image.jpg',
                    'https://evil-ir-20.ozonstatic.cn/s3/image.jpg',
                    'https://user:secret@ir-20.ozonstatic.cn/s3/image.jpg',
                    'https://ir-20.ozonstatic.cn:8443/s3/image.jpg',
                    'http://ir-20.ozonstatic.cn/s3/image.jpg',
                    'https://ir-20.ozonstatic.cn/redirect?url=http://127.0.0.1/',
                    'https://127.0.0.1/s3/image.jpg']:
            with self.subTest(url=url):
                self.assertFalse(is_ozon_image_url(url))
                with self.assertRaises(AssertionError):
                    prepare_image_url(url, publish=True)
        self.qiniu.assert_not_called()

    def test_blocked_image_error_is_actionable_and_not_repeated_per_image(self):
        self.download.side_effect = net_guard.BlockedURLError('禁止访问内网或保留地址: source.example.com')
        ok, errors = preprocess_images_for_publish({'images': [
            'https://source.example.com/one.jpg', 'https://source.example.com/two.jpg']})
        self.assertFalse(ok)
        self.assertEqual(1, len(errors))
        self.assertIn('代理/DNS', errors[0])
        self.assertIn('source.example.com', errors[0])

    def test_local_images_publish_with_public_local_storage_and_without_cloud_uploads(self):
        self.cfg.update(storage_type='local', image_base_url='https://erp.example.com')
        draft = storage.save_draft_image(PNG)
        url = prepare_image_url(draft, publish=True)
        self.assertTrue(url.startswith('https://erp.example.com/uploads/image-'))
        self.assertEqual(url, prepare_image_url(draft, publish=True))
        self.qiniu.assert_not_called()
        self.tencent.assert_not_called()

    def test_missing_local_images_and_traversal_never_attempt_upload(self):
        for url in ('/uploads/../config.py', '/uploads/%2e%2e%5cconfig.py', '/uploads/missing.png'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                prepare_image_url(url, publish=True)
        self.qiniu.assert_not_called()
        self.download.assert_not_called()

    def test_preprocessing_promotes_sku_and_all_json_mirrors_including_mobile_images(self):
        draft = storage.save_draft_image(PNG)
        mobile = storage.save_draft_image(PNG + b'-mobile')
        document = {'version': .3, 'content': [
            {'widgetName': 'raShowcase', 'type': 'roll', 'blocks': [{'img': {'src': draft, 'srcMobile': mobile}}]},
            {'widgetName': 'raVideo', 'sources': [{'src': 'https://video.example.com/video.mp4'}]},
            {'widgetName': 'raTextBlock', 'text': {'items': [{'type': 'text', 'content': draft}]}},
        ]}
        raw = json.dumps(document)
        product = {'images': [draft], 'skus': [{'images': [draft]}], 'detailImages': [draft],
                   'richContent': raw, 'description': raw,
                   'attributes': [{'id': 11254, 'value': raw}, {'id': 4191, 'values': [{'value': raw}]}]}
        ok, errors = preprocess_images_for_publish(product)
        self.assertTrue(ok, errors)
        self.assertEqual(2, self.qiniu.call_count)
        main = product['images'][0]
        self.assertEqual([main], product['skus'][0]['images'])
        self.assertEqual([main], product['detailImages'])
        rich = json.loads(product['richContent'])
        self.assertEqual(main, rich['content'][0]['blocks'][0]['img']['src'])
        self.assertTrue(rich['content'][0]['blocks'][0]['img']['srcMobile'].startswith('https://cdn.example.com/'))
        self.assertEqual(draft, rich['content'][2]['text']['items'][0]['content'])
        self.assertEqual('https://video.example.com/video.mp4', rich['content'][1]['sources'][0]['src'])
        self.assertEqual(product['richContent'], product['description'])
        self.assertEqual(product['richContent'], product['attributes'][0]['value'])
        self.assertEqual(product['richContent'], product['attributes'][1]['values'][0]['value'])
        ok, errors = preprocess_images_for_publish(product)
        self.assertTrue(ok, errors)
        self.assertEqual(2, self.qiniu.call_count, 'publishing again must reuse existing cloud objects')

    def test_preprocessing_refuses_unhosted_drafts_and_upload_failures(self):
        draft = storage.save_draft_image(PNG)
        self.cfg.update(storage_type='local', image_base_url='')
        ok, errors = preprocess_images_for_publish({'images': [draft]})
        self.assertFalse(ok)
        self.assertTrue(any('Ozon' in message for message in errors))
        self.cfg['storage_type'] = 'qiniu'
        self.qiniu.side_effect = None
        self.qiniu.return_value = None
        product = {'images': [draft]}
        ok, errors = preprocess_images_for_publish(product)
        self.assertFalse(ok)
        self.assertEqual([draft], product['images'])


class ImagePublishProgressTests(_ImageWorkflowBase):
    def test_selected_sku_gallery_does_not_upload_unused_collected_detail_images(self):
        selected = [storage.save_draft_image(PNG + str(i).encode()) for i in range(6)]
        unused = [f'https://source.example.com/detail-{i}.jpg' for i in range(24)]
        product = {'images': selected + ['https://source.example.com/removed.jpg'],
                   'skus': [{'images': selected[:], 'imagesAuthoritative': True,
                             'image': 'https://source.example.com/removed.jpg'}],
                   'detailImages': unused, 'richContent': {'version': .3, 'content': []}}
        snapshots = []
        ok, errors = preprocess_images_for_publish(product, progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        self.assertEqual((6, 6), (snapshots[-1]['total'], snapshots[-1]['uploaded']))
        self.assertEqual(6, self.qiniu.call_count)
        self.assertEqual(product['images'], product['skus'][0]['images'])
        self.assertEqual(unused, product['detailImages'])
        self.download.assert_not_called()

    def test_only_detail_images_referenced_by_rich_content_are_promoted(self):
        main = storage.save_draft_image(PNG)
        detail = storage.save_draft_image(PNG + b'-detail')
        product = {'images': [main], 'detailImages': [detail, 'https://source.example.com/unused.jpg'],
                   'richContent': {'version': .3, 'content': [
                       {'widgetName': 'raShowcase', 'blocks': [{'img': {'src': detail}}]}]}}
        snapshots = []
        ok, errors = preprocess_images_for_publish(product, progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        self.assertEqual(2, snapshots[-1]['total'])
        self.assertEqual(product['detailImages'][0], product['richContent']['content'][0]['blocks'][0]['img']['src'])
        self.download.assert_not_called()

    def test_split_saved_sku_galleries_do_not_upload_old_shared_gallery(self):
        product = {'images': ['https://source.example.com/old.jpg'], 'skus': [
            {'skuCode': 'A', 'images': [storage.save_draft_image(PNG)], 'imagesAuthoritative': True},
            {'skuCode': 'B', 'images': [storage.save_draft_image(PNG + b'2')], 'imagesAuthoritative': True}]}
        snapshots = []
        ok, errors = preprocess_images_for_publish(product, progress_callback=snapshots.append, publish_mode='split')
        self.assertTrue(ok, errors)
        self.assertEqual(2, snapshots[-1]['total'])
        self.download.assert_not_called()

    def test_cleared_sku_images_do_not_restore_or_upload_stale_images(self):
        product = {'images': ['https://source.example.com/old.jpg'], 'skus': [
            {'imagesCleared': True, 'images': [storage.save_draft_image(PNG)]}]}
        ok, errors = preprocess_images_for_publish(product)
        self.assertFalse(ok)
        self.assertEqual([], product['images'])
        self.qiniu.assert_not_called()
        self.download.assert_not_called()

    def test_uploading_snapshot_is_persisted_before_the_cloud_upload_returns(self):
        from models.product import Product, PublishTask, PublishRecord
        from services.publish_service import _sync_publish_record
        product = Product.create({'images': [storage.save_draft_image(PNG)]})
        task = PublishTask.create({'productId': product['id'], 'status': 'processing'})
        _sync_publish_record(product, task)
        started, release = threading.Event(), threading.Event()

        def upload(*args):
            started.set()
            if not release.wait(5):
                raise RuntimeError('Test upload was not released')
            return self._uploaded(*args)

        self.qiniu.side_effect = upload
        def persist(snapshot):
            PublishTask.update(task['id'], {'imageProgress': snapshot})
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(preprocess_images_for_publish, product, progress_callback=persist)
            try:
                self.assertTrue(started.wait(5))
                current = PublishTask.find_by_id(task['id'])['imageProgress']
                self.assertEqual('processing', current['status'])
                self.assertEqual('uploading', current['items'][0]['status'])
                self.assertEqual(0, current['completed'])
                self.assertIsNone(current['finishedAt'])
            finally:
                release.set()
            self.assertTrue(result.result(timeout=5)[0])
        self.assertEqual(1, PublishTask.find_by_id(task['id'])['imageProgress']['uploaded'])

    def test_counts_real_uploads_reuse_and_duplicate_image_references(self):
        draft = storage.save_draft_image(PNG)
        self.download.side_effect = None
        self.download.return_value = (PNG, 'image/png')
        product = {'images': [draft, 'https://source.example.com/image.png',
                              'https://cdn.example.com/already.jpg',
                              'https://ir.ozone.ru/s3/existing.jpg'],
                   'skus': [{'images': [draft, 'https://source.example.com/image.png',
                                        'https://cdn.example.com/already.jpg',
                                        'https://ir.ozone.ru/s3/existing.jpg', draft]}]}
        snapshots = []
        ok, errors = preprocess_images_for_publish(product, progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        last = snapshots[-1]
        self.assertEqual((4, 4, 1, 3, 0),
                         tuple(last[key] for key in ('total', 'completed', 'uploaded', 'reused', 'failed')))
        self.assertEqual('completed', last['status'])
        self.assertTrue(last['startedAt'])
        self.assertTrue(last['finishedAt'])
        self.assertTrue(all(item['finishedAt'] and item['resultUrl'] for item in last['items']))
        self.assertTrue(any(item['status'] == 'uploading' for snapshot in snapshots for item in snapshot['items']))
        self.assertEqual(sorted(snapshot['completed'] for snapshot in snapshots),
                         [snapshot['completed'] for snapshot in snapshots])
        self.qiniu.assert_called_once()

    def test_failed_upload_is_visible_and_does_not_remove_the_draft(self):
        draft = storage.save_draft_image(PNG)
        self.qiniu.side_effect = None
        self.qiniu.return_value = None
        snapshots = []
        ok, errors = preprocess_images_for_publish({'images': [draft]}, progress_callback=snapshots.append)
        self.assertFalse(ok)
        last = snapshots[-1]
        self.assertEqual('failed', last['status'])
        self.assertEqual((1, 1, 0), tuple(last[key] for key in ('completed', 'failed', 'uploaded')))
        self.assertEqual(errors, last['errors'])
        self.assertTrue((Path(Config.UPLOAD_DIR) / draft.rsplit('/', 1)[-1]).exists())

    def test_source_references_and_local_hosting_are_never_labeled_cloud_uploads(self):
        self.cfg.update(storage_type='local', image_base_url='')
        snapshots = []
        ok, errors = preprocess_images_for_publish({'images': ['https://source.example.com/image.png']},
                                                   progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        self.assertEqual(1, snapshots[-1]['referenced'])
        self.assertEqual(0, snapshots[-1]['uploaded'])
        self.download.assert_not_called()
        self.cfg['image_base_url'] = 'https://erp.example.com'
        snapshots.clear()
        draft = storage.save_draft_image(PNG)
        ok, errors = preprocess_images_for_publish({'images': [draft]}, progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        self.assertEqual(1, snapshots[-1]['hosted'])
        self.assertEqual(0, snapshots[-1]['uploaded'])

    def test_snapshots_do_not_duplicate_base64_payloads_or_include_storage_credentials(self):
        data_uri = 'data:image/png;base64,' + base64.b64encode(PNG).decode()
        snapshots = []
        ok, errors = preprocess_images_for_publish({'images': [data_uri]}, progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        serialized = json.dumps(snapshots)
        for secret in (data_uri, 'fake-ak', 'fake-sk'):
            self.assertNotIn(secret, serialized)

    def test_reused_image_keeps_the_original_successful_cloud_upload_time(self):
        cloud = storage.save_image(PNG)
        db.execute("UPDATE image_storage_objects SET created_at='2026-10-24 08:30:00'")
        snapshots = []
        ok, errors = preprocess_images_for_publish({'images': [cloud]}, progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        item = snapshots[-1]['items'][0]
        self.assertEqual('reused', item['status'])
        self.assertEqual('2026-10-24T08:30:00+00:00', item['uploadedAt'])
        self.assertNotEqual(item['uploadedAt'], item['finishedAt'])

    def test_progress_is_readable_from_records_while_the_task_is_still_running(self):
        from flask import Flask
        from models.product import Product, PublishTask
        from routes.publish_record_routes import publish_record_bp
        from routes.publish_routes import publish_bp
        from services.publish_service import _sync_publish_record
        product = Product.create({'title': 'Progress draft', 'images': [storage.save_draft_image(PNG)]})
        task = PublishTask.create({'productId': product['id'], 'status': 'processing', 'stage': 'images'})
        record = _sync_publish_record(product, task)
        snapshots = []

        def persist(snapshot):
            snapshots.append(snapshot)
            PublishTask.update(task['id'], {'imageProgress': snapshot})

        ok, errors = preprocess_images_for_publish(product, progress_callback=persist)
        self.assertTrue(ok, errors)
        app = Flask(__name__)
        app.register_blueprint(publish_record_bp, url_prefix='/api')
        app.register_blueprint(publish_bp, url_prefix='/api')
        client = app.test_client()
        with patch('services.publish_service.get_import_info') as ozon:
            detail = client.get('/api/publish-records/' + record['id']).get_json()['data']
            status = client.get('/api/publish/' + task['id'] + '/status').get_json()['data']
        self.assertEqual(snapshots[-1], detail['imageProgress'])
        self.assertEqual(snapshots[-1], status['imageProgress'])
        self.assertEqual('processing', detail['status'])
        ozon.assert_not_called()

    def test_retry_reuses_successful_cloud_objects_and_only_uploads_missing_images(self):
        drafts = [storage.save_draft_image(data) for data in (PNG, PNG + b'2')]
        self.qiniu.side_effect = lambda data, key, cfg: None if data == PNG + b'2' else self._uploaded(data, key, cfg)
        ok, _ = preprocess_images_for_publish({'images': drafts})
        self.assertFalse(ok)
        self.qiniu.side_effect = self._uploaded
        self.qiniu.reset_mock()
        snapshots = []
        ok, errors = preprocess_images_for_publish({'images': drafts}, progress_callback=snapshots.append)
        self.assertTrue(ok, errors)
        self.assertEqual((1, 1), (snapshots[-1]['uploaded'], snapshots[-1]['reused']))
        self.qiniu.assert_called_once()


class ImageDraftApiTests(_ImageWorkflowBase):
    def setUp(self):
        super().setUp()
        from app import create_app
        # Disable startup jobs and recovery; tests use an isolated database only.
        with patch.dict(os.environ, {'FLASK_DEBUG': '1', 'WERKZEUG_RUN_MAIN': ''}), \
                patch('app.register_blueprints'), patch('app._start_publish_status_poller'), \
                patch('services.category_sync_service.init_sync_on_startup'), \
                patch('services.publish_service.PublishService.recover_stuck_tasks'):
            self.client = create_app().test_client()
        session = patch('routes.auth_routes._session', return_value=({'id': 1, 'username': 'tester', 'role': 'admin'}, 'web'))
        session.start()
        self.addCleanup(session.stop)

    def test_file_and_base64_uploads_stay_local_even_with_cloud_enabled(self):
        first = self.client.post('/api/images/upload', data={'file': (io.BytesIO(PNG), 'one.png')}).get_json()
        second = self.client.post('/api/images/upload', json={'image': 'data:image/png;base64,' + base64.b64encode(PNG).decode()}).get_json()
        self.assertEqual(200, first['code'])
        self.assertTrue(first['data']['draft'])
        self.assertEqual('local', first['data']['storage'])
        self.assertEqual(first['data']['url'], second['data']['url'])
        preview = self.client.get(first['data']['url'])
        self.assertEqual(PNG, preview.data)
        preview.close()
        self.qiniu.assert_not_called()

    def test_transfer_endpoint_stages_locally_without_an_oss_put(self):
        self.download.side_effect = None
        self.download.return_value = (PNG, 'image/png')
        result = self.client.post('/api/images/transfer', json={'images': ['https://source.example.com/image.png']}).get_json()
        image = result['data']['results'][0]
        self.assertTrue(image['success'])
        self.assertTrue(image['url'].startswith('/uploads/draft-'))
        self.qiniu.assert_not_called()
        self.tencent.assert_not_called()

    def test_online_product_submission_also_promotes_drafts(self):
        from flask import Flask
        from routes.online_product_routes import online_product_bp
        app = Flask(__name__)
        app.register_blueprint(online_product_bp, url_prefix='/api')
        draft = storage.save_draft_image(PNG)
        product = {'images': [draft], 'skus': [{'skuCode': 'existing-offer', 'images': [draft]}]}
        with patch('routes.online_product_routes.OnlineProduct.find_by_id', return_value={'sku': 'existing-offer', 'storeId': 1}), \
                patch('routes.online_product_routes._get_store_info', return_value=('client', 'key', '', '')), \
                patch('routes.online_product_routes.build_ozon_product_items', side_effect=lambda p, **_: [{'images': p['images']}]), \
                patch('routes.online_product_routes.editor_cache.save_draft'), \
                patch('routes.online_product_routes.import_products', return_value={'result': {'task_id': 1}}) as submit:
            response = app.test_client().put('/api/online-products/1/edit-data', json=product).get_json()
        self.assertEqual(200, response['code'], response)
        self.assertTrue(submit.call_args.args[0][0]['images'][0].startswith('https://cdn.example.com/'))
        self.qiniu.assert_called_once()

    def test_saving_and_reopening_a_product_preserves_local_draft_images(self):
        from flask import Flask
        from routes.product_routes import product_bp
        app = Flask(__name__)
        app.register_blueprint(product_bp, url_prefix='/api')
        client = app.test_client()
        draft = storage.save_draft_image(PNG)
        state = {'id': 'draft-product', 'platform': 'manual', 'images': [], 'attributes': [], 'skus': []}
        rich = json.dumps({'version': .3, 'content': [{'widgetName': 'raShowcase', 'type': 'roll',
                                                     'blocks': [{'img': {'src': draft, 'srcMobile': draft}}]}]})

        def update(_id, fields):
            state.update(fields)
            return state

        with patch('routes.product_routes.Product.find_by_id', side_effect=lambda _: state), \
                patch('routes.product_routes.Product.update', side_effect=update):
            saved = client.put('/api/products/draft-product', json={
                'images': [draft], 'richContent': rich,
                'collectedImages': [draft, 'https://source.example.com/library-only.png'],
                'skus': [{'skuCode': 'draft-offer', 'imagesAuthoritative': True, 'images': [draft]}],
            }).get_json()
            self.assertEqual(200, saved['code'], saved)
            reopened = client.get('/api/products/draft-product').get_json()['data']
        self.assertEqual([draft], reopened['images'])
        self.assertEqual([draft], reopened['skus'][0]['images'])
        self.assertEqual([draft, 'https://source.example.com/library-only.png'], reopened['collectedImages'])
        self.assertEqual(draft, json.loads(reopened['richContent'])['content'][0]['blocks'][0]['img']['src'])
        self.qiniu.assert_not_called()


if __name__ == '__main__':
    unittest.main()
