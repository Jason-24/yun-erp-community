"""Paged image library reads saved URLs without downloading or changing products."""
import os
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from flask import Flask

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

import db
from models.product import Product
from routes.gallery_routes import gallery_bp


class ImageLibraryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.gallery = self.directory / 'gallery'
        self.gallery.mkdir()
        files = patch('routes.gallery_routes.GALLERY_DIR', str(self.gallery))
        files.start()
        self.addCleanup(files.stop)
        filename = os.path.join(temporary.name, 'library.db')
        with sqlite3.connect(filename) as connection:
            with open(os.path.join(BACKEND, 'schema.sql'), encoding='utf-8') as schema:
                connection.executescript(schema.read())
        connection.close()
        mocker = patch.object(db, 'DB_PATH', filename)
        mocker.start()
        self.addCleanup(mocker.stop)
        app = Flask(__name__)
        app.register_blueprint(gallery_bp, url_prefix='/api')
        self.client = app.test_client()
        self.urls = [f'https://cdn.example.com/product/{index:02}.jpg' for index in range(27)]
        self.product = Product.create({
            'title': '旅行包', 'collectedImages': self.urls[:15], 'images': self.urls[10:20],
            'detailImages': self.urls[20:25], 'sourceImages': ['javascript:alert(1)', '', None],
            'skus': [{'images': self.urls[25:] + self.urls[:1], 'image': 'data:image/png;base64,xxx'}],
        })
        self.asset_id = db.execute(
            "INSERT INTO gallery_assets (filename, title, source, favorite) VALUES (?, ?, ?, ?)",
            ('upload.png', '手动上传图', 'upload', 1))
        db.execute("INSERT INTO gallery_assets (filename, title, source, prompt) VALUES (?, ?, ?, ?)",
                   ('ai.png', 'AI 收纳包', 'ai', '棚拍旅行包'))

    def get(self, query=''):
        response = self.client.get('/api/gallery/library' + query)
        self.assertEqual(response.status_code, 200)
        return response.get_json()['data']

    def test_pagination_has_stable_nonoverlapping_urls_and_preserves_products(self):
        before = Product.find_by_id(self.product['id'])
        pages = [self.get(f'?page={page}&pageSize=12') for page in (1, 2, 3)]
        self.assertEqual([12, 12, 5], [len(page['list']) for page in pages])
        self.assertEqual([29, 29, 29], [page['total'] for page in pages])
        assets = [asset for page in pages for asset in page['list']]
        self.assertEqual(29, len({asset['url'] for asset in assets}))
        self.assertTrue(set(self.urls).issubset({asset['url'] for asset in assets}))
        collected = [asset for asset in assets if asset['source'] == 'product']
        self.assertEqual(27, len(collected))
        self.assertTrue(all(asset['readonly'] and asset['product_id'] == self.product['id'] for asset in collected))
        self.assertEqual(pages[0], self.get('?page=1&pageSize=12'))
        self.assertEqual(before, Product.find_by_id(self.product['id']))

    def test_source_url_keyword_and_favorite_filters_apply_before_paging(self):
        self.assertEqual(27, self.get('?source=product')['total'])
        self.assertEqual(1, self.get('?source=ai&keyword=棚拍')['total'])
        self.assertEqual(1, self.get('?keyword=product/26.jpg')['total'])
        favorites = self.get('?favorite=1')
        self.assertEqual(1, favorites['total'])
        self.assertEqual(str(self.asset_id), favorites['list'][0]['id'])
        self.assertEqual(0, self.get('?source=product&favorite=1')['total'])
        self.assertEqual(0, self.get('?keyword=不存在')['total'])

    def test_page_clamps_after_deletion_and_handles_invalid_parameters(self):
        last = self.get('?page=999&pageSize=7')
        self.assertEqual((5, 5, 1), (last['page'], last['pages'], len(last['list'])))
        bounded = self.get('?page=-9&pageSize=9999')
        self.assertEqual((1, 60), (bounded['page'], bounded['pageSize']))
        self.assertEqual(12, self.get('?page=oops&pageSize=oops')['pageSize'])
        db.execute('DELETE FROM gallery_assets')
        db.execute('DELETE FROM products')
        self.assertEqual({'list': [], 'total': 0, 'page': 1, 'pageSize': 12, 'pages': 1}, self.get('?page=5'))

    def test_duplicate_product_urls_do_not_create_assets_and_legacy_ai_list_is_unchanged(self):
        Product.create({'title': '另一个商品', 'images': self.urls + ['/api/gallery/files/upload.png']})
        data = self.get('?pageSize=60')
        self.assertEqual(29, data['total'])
        shared = next(asset for asset in data['list'] if asset['url'] == '/api/gallery/files/upload.png')
        self.assertEqual('upload', shared['source'])
        self.assertFalse(shared.get('readonly'))
        self.assertEqual(2, db.query('SELECT COUNT(*) AS n FROM gallery_assets', one=True)['n'])
        legacy = self.client.get('/api/gallery?source=ai').get_json()['data']
        self.assertEqual(1, legacy['total'])
        self.assertEqual('ai', legacy['list'][0]['source'])

    def test_malformed_product_and_unsupported_image_values_are_skipped(self):
        db.execute("INSERT INTO products (id, data) VALUES (?, ?)", ('invalid', 'not json'))
        db.execute("INSERT INTO products (id, data) VALUES (?, ?)", ('array', '[]'))
        Product.create({'title': '兼容旧数据', 'skus': 42, 'images': [
            'https://[invalid', 'file:///tmp/image.png', {'url': 'https://example.com/a.jpg'},
            '/uploads/draft-test.png', '//cdn.example.com/protocol-relative.png',
        ]})
        self.assertEqual(31, self.get('?pageSize=60')['total'])

    def test_location_filters_are_independent_of_source_and_apply_before_paging(self):
        self.assertEqual(27, self.get('?location=remote')['total'])
        local = self.get('?location=local')
        self.assertEqual(2, local['total'])
        self.assertTrue(all(asset['location'] == 'local' for asset in local['list']))
        remote = self.get('?source=product&location=remote&pageSize=2&page=2')
        self.assertEqual((27, 2, 2), (remote['total'], remote['page'], len(remote['list'])))
        self.assertEqual(1, self.get('?favorite=1&location=local')['total'])
        self.assertEqual(0, self.get('?source=ai&location=remote')['total'])
        self.assertEqual(400, self.client.get('/api/gallery/library?location=invalid').status_code)

    def test_location_uses_the_original_image_not_the_preview_proxy(self):
        urls = {
            '/uploads/local.png': 'local',
            'http://localhost:5000/uploads/old.png': 'local',
            'https://erp.example.com/uploads/public-local.png': 'local',
            '/api/image_proxy?url=https%3A%2F%2Fcloud.example.com%2Fimage.jpg': 'remote',
            '/api/image_proxy?url=http%3A%2F%2Flocalhost%3A5000%2Fuploads%2Fproxy-local.png': 'local',
            'https://cloud.example.com/uploads/remote.png': 'remote',
            '//cdn.example.com/image.png': 'remote',
            '/api/image_proxy?url=https%3A%2F%2F%5Binvalid': 'remote',
        }
        Product.create({'images': list(urls)})
        with patch('services.storage_service._get_storage_config', return_value={'image_base_url': 'https://erp.example.com'}):
            assets = self.get('?pageSize=60')['list']
        locations = {asset['url']: asset['location'] for asset in assets}
        self.assertEqual(urls, {url: locations[url] for url in urls})

    def test_mixed_batch_deletes_unused_local_files_and_removes_remote_references_only(self):
        before = Product.find_by_id(self.product['id'])
        local_file = self.gallery / 'upload.png'
        local_file.write_bytes(b'local-upload')
        remote = self.get('?source=product&pageSize=1')['list'][0]
        with patch('routes.gallery_routes.net_guard.open_url') as download:
            response = self.client.post('/api/gallery/library/batch/delete',
                                        json={'ids': [self.asset_id, remote['id'], self.asset_id, 'missing-id']})
        result = response.get_json()['data']
        self.assertEqual((2, 0, 1), (result['deleted'], result['failed'], result['missing']))
        self.assertFalse(local_file.exists())
        self.assertEqual(27, self.get()['total'])
        self.assertNotIn(remote['url'], [asset['url'] for asset in self.get('?pageSize=60')['list']])
        self.assertEqual(before, Product.find_by_id(self.product['id']))
        download.assert_not_called()

    def test_deleting_a_used_local_asset_preserves_product_and_rich_content_images(self):
        path = '/api/gallery/files/upload.png'
        local_file = self.gallery / 'upload.png'
        local_file.write_bytes(b'still-needed')
        product = Product.create({'images': [path], 'skus': [{'images': [path]}],
                                  'richContent': '{"image":"\\/api\\/gallery\\/files\\/upload.png"}'})
        response = self.client.post('/api/gallery/library/batch/delete', json={'ids': [self.asset_id]})
        self.assertEqual(1, response.get_json()['data']['deleted'])
        self.assertTrue(response.get_json()['data']['results'][0]['fileRetained'])
        self.assertTrue(local_file.exists())
        self.assertEqual(product, Product.find_by_id(product['id']))
        self.assertNotIn(path, [asset['url'] for asset in self.get('?pageSize=60')['list']])
        preview = self.client.get(path)
        self.assertEqual(b'still-needed', preview.data)
        preview.close()

    def test_local_files_used_only_by_online_editor_drafts_are_retained(self):
        local_file = self.gallery / 'upload.png'
        local_file.write_bytes(b'editor-draft')
        product_id = db.execute('INSERT INTO online_products (title) VALUES (?)', ('Online draft',))
        db.execute('INSERT INTO online_product_editor (product_id,draft_json) VALUES (?,?)',
                   (product_id, '{"images":["/api/gallery/files/upload.png"]}'))
        response = self.client.delete('/api/gallery/' + str(self.asset_id))
        self.assertEqual(200, response.status_code)
        self.assertTrue(local_file.exists())
        self.assertTrue(response.get_json()['data']['fileRetained'])

    def test_batch_reports_partial_failure_and_never_deletes_outside_gallery(self):
        outside = self.directory / 'outside.png'
        outside.write_bytes(b'keep')
        bad_id = db.execute("INSERT INTO gallery_assets (filename,title) VALUES (?,?)", ('../outside.png', 'Invalid path'))
        response = self.client.post('/api/gallery/library/batch/delete', json={'ids': [self.asset_id, bad_id]})
        data = response.get_json()['data']
        self.assertEqual((1, 1), (data['deleted'], data['failed']))
        self.assertEqual(b'keep', outside.read_bytes())
        self.assertIsNotNone(db.query('SELECT id FROM gallery_assets WHERE id=?', (bad_id,), one=True))

    def test_invalid_batches_do_not_mutate_library(self):
        for body in ({}, {'ids': []}, {'ids': 'all'}, {'ids': [True]}, {'ids': [{}]}, {'ids': ['']}, {'ids': ['1'] * 501}):
            with self.subTest(body=str(body)[:60]):
                response = self.client.post('/api/gallery/library/batch/delete', json=body)
                self.assertEqual(400, response.status_code)
        self.assertEqual(29, self.get()['total'])

    def test_removing_local_product_reference_does_not_remove_draft_file(self):
        draft = self.directory / 'draft.png'
        draft.write_bytes(b'local-draft')
        product = Product.create({'images': ['/uploads/draft.png']})
        asset = next(asset for asset in self.get('?source=product&pageSize=60')['list'] if asset['url'] == '/uploads/draft.png')
        response = self.client.post('/api/gallery/library/batch/delete', json={'ids': [asset['id']]})
        self.assertEqual(1, response.get_json()['data']['deleted'])
        self.assertEqual(b'local-draft', draft.read_bytes())
        self.assertEqual(product, Product.find_by_id(product['id']))

    def test_remote_types_use_exact_domains_custom_storage_and_unwrapped_urls(self):
        expected = {
            'https://ir-20.ozonstatic.cn/s3/a.jpg': 'ozon',
            'https://cdn1.ozone.ru/multimedia/a.jpg': 'ozon',
            'https://cbu01.alicdn.com/img/a.jpg': 'supplier',
            '/api/image_proxy?url=https%3A%2F%2Fcbu01.alicdn.com%2Fimg%2Fb.jpg': 'supplier',
            'https://qiniu.shop.test/assets/image.jpg': 'qiniu',
            'https://cos.shop.test/pictures/image.jpg': 'tencent',
            'https://bucket.cos.ap-guangzhou.myqcloud.com/image.jpg': 'tencent',
            'https://test.clouddn.com/image.jpg': 'qiniu',
            'https://cbu01.alicdn.com.evil.test/image.jpg': 'other',
            'https://ir-20.ozonstatic.cn.evil.test/image.jpg': 'other',
            'https://qiniu.shop.test/assets-lookalike/image.jpg': 'other',
            'https://unknown.example.com/image.jpg': 'other',
        }
        Product.create({'images': list(expected) + ['/uploads/local.png']})
        cfg = {'image_base_url': '', 'qiniu_domain': 'https://qiniu.shop.test/assets',
               'tencent_domain': 'https://cos.shop.test/pictures'}
        with patch('services.storage_service._get_storage_config', return_value=cfg):
            assets = self.get('?pageSize=60')['list']
            actual = {asset['url']: asset['remote_type'] for asset in assets}
            self.assertEqual(expected, {url: actual[url] for url in expected})
            self.assertEqual('', actual['/uploads/local.png'])
            remote_total = self.get('?location=remote')['total']
            self.assertEqual(remote_total, sum(self.get('?remoteType=' + kind)['total']
                                              for kind in ('ozon', 'supplier', 'qiniu', 'tencent', 'cloud', 'other')))
            self.assertEqual(2, self.get('?source=product&location=remote&remoteType=supplier&pageSize=1&page=2')['total'])
            self.assertEqual(0, self.get('?location=local&remoteType=ozon')['total'])
        self.assertEqual(400, self.client.get('/api/gallery/library?remoteType=invalid').status_code)

    def test_ozon_synced_main_and_cached_detail_images_are_visible_without_network(self):
        main = 'https://ir-20.ozonstatic.cn/s3/main.jpg'
        detail = 'https://ir-20.ozonstatic.cn/s3/detail.jpg'
        sku = 'https://ir-20.ozonstatic.cn/s3/sku.jpg'
        item_id = db.execute('INSERT INTO online_products (title,image,store) VALUES (?,?,?)', ('Ozon organizer', main, 'Shop A'))
        snapshot = json.dumps({'images': [main], 'detailImages': [detail], 'skus': [{'images': [sku]}]})
        db.execute('INSERT INTO online_product_editor (product_id,snapshot_json) VALUES (?,?)', (item_id, snapshot))
        with patch('routes.gallery_routes.net_guard.open_url') as download:
            result = self.get('?source=ozon&remoteType=ozon&pageSize=60')
        self.assertEqual({main, detail, sku}, {asset['url'] for asset in result['list']})
        self.assertTrue(all(asset['readonly'] and asset['source'] == 'ozon' and asset['store_name'] == 'Shop A'
                            for asset in result['list']))
        self.assertEqual(snapshot, db.query('SELECT snapshot_json FROM online_product_editor WHERE product_id=?', (item_id,), one=True)['snapshot_json'])
        download.assert_not_called()

    def test_ozon_source_does_not_force_non_ozon_hosts_into_the_ozon_type(self):
        db.execute('INSERT INTO online_products (title,image) VALUES (?,?)', ('External material', 'https://other.example.com/product.jpg'))
        asset = self.get('?source=ozon')['list'][0]
        self.assertEqual(('remote', 'other'), (asset['location'], asset['remote_type']))
        self.assertEqual(0, self.get('?source=ozon&remoteType=ozon')['total'])

    def test_cloud_upload_receipts_are_visible_and_deduplicated_with_product_images(self):
        url = 'https://custom-old-cloud.example.com/image.jpg'
        db.execute('INSERT INTO image_storage_objects (storage_target,content_hash,object_key,url,size_bytes) VALUES (?,?,?,?,?)',
                   ('target', 'hash', 'image.jpg', url, 123))
        Product.create({'images': [url]})
        cloud = self.get('?source=cloud')['list'][0]
        self.assertEqual(('cloud', 'remote', 'cloud'), (cloud['source'], cloud['location'], cloud['remote_type']))
        self.assertEqual(123, cloud['file_size'])
        self.assertEqual(1, sum(asset['url'] == url for asset in self.get('?pageSize=60')['list']))
        self.assertEqual(1, self.get('?remoteType=cloud')['total'])
        self.assertEqual('cloud', self.get('?source=product&keyword=custom-old-cloud')['list'][0]['remote_type'])

    def test_tencent_object_key_survives_product_and_proxy_deduplication(self):
        from urllib.parse import quote
        key = '商品图/收纳包 +主图%20.jpg'
        url = 'https://images.cos.ap-guangzhou.myqcloud.com/' + quote(key)
        proxy = '/api/image_proxy?url=' + quote(url, safe='')
        db.execute('INSERT INTO image_storage_objects (storage_target,content_hash,object_key,url,size_bytes,created_at) '
                   'VALUES (?,?,?,?,?,?)', ('old-target', 'hash', key, url, 123, '2000-01-01 00:00:00'))
        Product.create({'title': '商品标题与对象名不同', 'images': [proxy]})
        db.execute('INSERT INTO online_products (title,image) VALUES (?,?)', ('在线商品标题', url))
        with patch('routes.gallery_routes.net_guard.open_url') as download:
            for source in ('', 'product', 'ozon', 'cloud'):
                with self.subTest(source=source):
                    result = self.get('?remoteType=tencent&source=' + source)
                    self.assertEqual(1, result['total'])
                    asset = result['list'][0]
                    self.assertEqual(key, asset['cloudObjectKey'])
                    self.assertEqual('tencent', asset['remote_type'])
                    if source == 'product':
                        self.assertEqual('商品标题与对象名不同', asset['title'])
                    self.assertEqual(1, self.get('?remoteType=tencent&source=' + source + '&keyword=' + quote(key))['total'])
            download.assert_not_called()

    def test_removing_online_and_cloud_entries_preserves_source_records_and_uploaded_objects(self):
        ozon_url = 'https://ir.ozone.ru/s3/synced.jpg'
        cloud_url = 'https://cloud.example.com/image.jpg'
        online_id = db.execute('INSERT INTO online_products (title,image) VALUES (?,?)', ('Ozon product', ozon_url))
        db.execute('INSERT INTO image_storage_objects (storage_target,content_hash,object_key,url,size_bytes) VALUES (?,?,?,?,?)',
                   ('target', 'hash', 'image.jpg', cloud_url, 123))
        selected = self.get('?source=ozon')['list'] + self.get('?source=cloud')['list']
        result = self.client.post('/api/gallery/library/batch/delete', json={'ids': [asset['id'] for asset in selected]}).get_json()
        self.assertEqual(2, result['data']['deleted'])
        self.assertEqual(0, self.get('?source=ozon')['total'])
        self.assertEqual(0, self.get('?source=cloud')['total'])
        self.assertEqual(ozon_url, db.query('SELECT image FROM online_products WHERE id=?', (online_id,), one=True)['image'])
        self.assertEqual(1, db.query('SELECT COUNT(*) AS n FROM image_storage_objects', one=True)['n'])

    def test_malformed_online_snapshot_keeps_the_main_image_visible(self):
        url = 'https://ir.ozone.ru/s3/main.jpg'
        item_id = db.execute('INSERT INTO online_products (title,image) VALUES (?,?)', ('Main image', url))
        db.execute('INSERT INTO online_product_editor (product_id,snapshot_json) VALUES (?,?)', (item_id, 'not json'))
        self.assertEqual([url], [asset['url'] for asset in self.get('?source=ozon')['list']])

    def test_proxy_and_direct_ozon_links_deduplicate_and_remain_removed_across_sources(self):
        url = 'https://ir.ozone.ru/s3/shared.jpg'
        proxy = '/api/image_proxy?url=https%3A%2F%2Fir.ozone.ru%2Fs3%2Fshared.jpg'
        Product.create({'images': [proxy]})
        db.execute('INSERT INTO online_products (title,image) VALUES (?,?)', ('Shared Ozon image', url))
        assets = self.get('?remoteType=ozon')['list']
        self.assertEqual(1, len(assets))
        self.client.post('/api/gallery/library/batch/delete', json={'ids': [assets[0]['id']]})
        self.assertEqual(0, self.get('?remoteType=ozon')['total'])
        self.assertEqual(0, self.get('?source=ozon')['total'])


if __name__ == '__main__':
    unittest.main()
