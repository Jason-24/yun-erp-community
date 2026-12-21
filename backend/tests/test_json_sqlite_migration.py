"""Migration safety, persistence and concurrent business writes (no network)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import db
from models.product import Product, Notice, PublishTask, PublishRecord, User
from services import ai_config_service as ai
from services.ai_prompt_service import get_prompts
from utils.security import decrypt_secret


class JsonSqliteMigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        patcher = patch.object(db, 'DB_PATH', str(self.directory / 'test.db'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def source(self, table, records):
        path = self.directory / (table + '.json')
        path.write_text(json.dumps(records, ensure_ascii=False), encoding='utf-8')
        return path

    def test_imports_all_models_preserving_nested_fields_ids_and_timestamps(self):
        models = (Product, Notice, PublishTask, PublishRecord, User)
        for model in models:
            record = {'id': model.TABLE + '_old', 'username': '旧用户',
                      'createdAt': '2024-01-01T00:00:00Z', 'updatedAt': '2025-01-01T00:00:00Z',
                      'unknown': {'images': ['a.jpg'], 'sku': [None, {'price': 12.34}]},
                      'status': 'published', 'originalUrl': 'https://example.com/item?q=1',
                      'group': '旧分组', 'storeId': 12, 'productId': 'origin'}
            self.source(model.TABLE, [record])
        originals = {path: path.read_bytes() for path in self.directory.glob('*.json')}
        db.init_db()
        for model in models:
            expected = json.loads((self.directory / (model.TABLE + '.json')).read_text(encoding='utf-8'))
            self.assertEqual(expected, model.find_all())
        row = db.query('SELECT * FROM products', one=True)
        self.assertEqual('旧分组', row['grp'])
        self.assertEqual('https://example.com/item', row['original_url_base'])
        self.assertEqual('2024-01-01T00:00:00Z', row['created_at'])
        for path, content in originals.items():
            self.assertEqual(content, path.read_bytes())

    def test_restart_never_overwrites_updated_records_or_resurrects_deleted_ones(self):
        self.source('products', [{'id': 'keep', 'title': 'old'}, {'id': 'delete'}])
        db.init_db()
        Product.update('keep', {'title': 'new'})
        self.assertTrue(Product.delete('delete'))
        db.init_db()
        self.assertEqual('new', Product.find_by_id('keep')['title'])
        self.assertIsNone(Product.find_by_id('delete'))
        Product.delete('keep')
        db.init_db()
        self.assertEqual(0, Product.count())

    def test_invalid_later_file_rolls_back_entire_import_then_can_retry(self):
        self.source('products', [{'id': 'p'}])
        source = self.source('publish_records', [{'title': 'missing id'}])
        with self.assertRaisesRegex(ValueError, 'publish_records.json'):
            db.init_db()
        self.assertEqual([], db.query('SELECT * FROM products'))
        self.assertEqual([], db.query('SELECT * FROM json_data_migrations'))
        source.write_text('[{"id": "r"}]', encoding='utf-8')
        db.init_db()
        self.assertEqual(1, Product.count())
        self.assertEqual(1, PublishRecord.count())

    def test_corrupt_json_and_duplicate_ids_are_rejected_without_completion(self):
        source = self.source('products', [])
        for content in ('{broken', '{}', '[{"id":"p"},{"id":"p"}]'):
            source.write_text(content, encoding='utf-8')
            with self.assertRaises(ValueError):
                db.init_db()
            self.assertEqual([], db.query('SELECT * FROM json_data_migrations'))

    def test_existing_database_conflict_aborts_without_overwriting(self):
        db.init_db()
        product = Product.create({'title': 'sqlite'})
        self.source('products', [{**product, 'title': 'json'}])
        db.execute('DELETE FROM json_data_migrations')
        with self.assertRaisesRegex(ValueError, '冲突'):
            db.init_db()
        self.assertEqual('sqlite', Product.find_by_id(product['id'])['title'])

    def test_crud_filters_and_fresh_reads_for_all_models(self):
        db.init_db()
        for model in (Product, Notice, PublishTask, PublishRecord, User):
            with self.subTest(model=model.TABLE):
                item = model.create({'username': 'new', 'group': 'A', 'custom': {'value': [1]}})
                item['custom']['value'].append(2)
                saved = model.find_by_id(item['id'])
                self.assertEqual([1], saved['custom']['value'])
                self.assertEqual(1, model.count({'group': 'A'}))
                self.assertEqual([], model.find_all({'group': 'B'}))
                updated = model.update(item['id'], {'custom': None, 'id': 'cannot-change-id'})
                self.assertEqual(item['id'], updated['id'])
                self.assertEqual(saved['createdAt'], updated['createdAt'])
                self.assertIsNone(model.find_by_id(item['id'])['custom'])
                self.assertTrue(model.delete(item['id']))
                self.assertFalse(model.delete(item['id']))
                self.assertIsNone(model.update('absent', {'title': 'x'}))
        self.assertEqual([], list(self.directory.glob('*.json')))

    def test_concurrent_updates_preserve_independent_fields_and_indexes(self):
        db.init_db()
        item = Product.create({'title': 'initial'})
        def update(index):
            Product.update(item['id'], {f'field{index}': index})
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(update, range(24)))
        saved = Product.find_by_id(item['id'])
        for index in range(24):
            self.assertEqual(index, saved[f'field{index}'])
        Product.update(item['id'], {'title': 'new', 'status': 'published', 'group': 'B'})
        row = db.query('SELECT title, status, grp FROM products WHERE id = ?', (item['id'],), one=True)
        self.assertEqual({'title': 'new', 'status': 'published', 'grp': 'B'}, row)

    def test_url_and_sku_lookup_remain_compatible(self):
        db.init_db()
        item = Product.create({'url': 'https://example.com/p/?a=1',
                               'skuList': [{'skuId': 'child'}], 'productId': 'parent'})
        self.assertEqual(item, Product.find_by_original_url('https://example.com/p#section'))
        self.assertEqual(item, Product.find_by_sku('child'))
        self.assertEqual(item, Product.find_by_sku('parent'))

    def test_ai_models_prompts_and_encrypted_keys_move_together(self):
        original = {'schema_version': 2, 'active_provider': 'custom',
                    'providers': {'custom': {'api_key': 'test-secret', 'model': 'example'}},
                    'prompts': {'title': {'system': '自定义提示词', 'user': '{text}'}}}
        source = self.source('ai_models', original)
        content = source.read_bytes()
        db.init_db()
        stored = db.query("SELECT data FROM app_settings WHERE key = 'ai_models'", one=True)['data']
        self.assertNotIn('test-secret', stored)
        config = ai._load_config()
        self.assertEqual('test-secret', decrypt_secret(config['providers']['custom']['api_key']))
        self.assertEqual('自定义提示词', get_prompts()['title']['system'])
        ai.update_provider('custom', {'model': 'changed'})
        db.init_db()
        self.assertEqual('changed', ai._load_config()['providers']['custom']['model'])
        self.assertEqual(content, source.read_bytes())

    def test_migrated_product_can_be_read_edited_and_deleted_through_existing_api(self):
        from flask import Flask
        from routes.product_routes import product_bp
        self.source('products', [{'id': 'legacy', 'title': '旧标题', 'status': 'unpublished',
                                  'createdAt': '2024-01-01', 'custom': {'keep': True}}])
        db.init_db()
        app = Flask(__name__)
        app.register_blueprint(product_bp, url_prefix='/api')
        client = app.test_client()
        body = client.get('/api/products').get_json()
        self.assertEqual(1, body['data']['total'])
        result = client.put('/api/products/legacy', json={'title': '新标题', 'note': '持久化'}).get_json()
        self.assertEqual(200, result['code'], result)
        db.init_db()
        saved = Product.find_by_id('legacy')
        self.assertEqual('新标题', saved['title'])
        self.assertEqual('持久化', saved['note'])
        self.assertEqual({'keep': True}, saved['custom'])
        self.assertEqual(200, client.delete('/api/products/legacy').status_code)
        db.init_db()
        self.assertEqual(0, client.get('/api/products').get_json()['data']['total'])


if __name__ == '__main__':
    unittest.main()
