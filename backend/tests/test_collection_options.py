"""Collection-time notes and manual categories, isolated from upstream services."""
from pathlib import Path
from contextlib import closing
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from models.category import OzonCategory
from models.product import Product
from routes.category_routes import category_bp
from routes.product_routes import product_bp


class CollectionOptionsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        database = patch.object(db, 'DB_PATH', str(Path(temporary.name) / 'test.db'))
        database.start()
        self.addCleanup(database.stop)
        db.init_db()
        with closing(db.get_connection()) as conn, conn:
            conn.executemany(
                'INSERT INTO ozon_categories '
                '(id, description_category_id, type_id, parent_id, level, category_name, disabled) '
                'VALUES (?, ?, ?, ?, ?, ?, ?)',
                [(1, 100, None, None, 1, '家居', 0),
                 (2, 200, None, 1, 2, '收纳用品', 0),
                 (3, None, 300, 2, 3, '收纳盒', 0),
                 (4, None, 301, 2, 3, '收纳袋', 0),
                 (5, None, 302, 2, 3, '禁用收纳类目', 1)])
        app = Flask(__name__)
        app.register_blueprint(product_bp, url_prefix='/api')
        app.register_blueprint(category_bp, url_prefix='/api')
        self.client = app.test_client()
        for target in ('routes.product_routes._match_category_with_product_signals',
                       'services.publish_service.match_attributes_by_name'):
            mock = patch(target)
            started = mock.start()
            self.addCleanup(mock.stop)
            if target.endswith('_match_category_with_product_signals'):
                self.matcher = started
        quiet = patch('builtins.print')
        quiet.start()
        self.addCleanup(quiet.stop)

    def collect(self, **updates):
        return self.client.post('/api/products/collect', json={
            'title': '桌面收纳盒', 'platform': '1688',
            'sourceUrl': 'https://detail.1688.com/offer/12345678.html',
            'category': '家居 / 桌面收纳', **updates,
        })

    def options(self, note='先拿样', type_id=300):
        return {'note': note, 'category': {'descriptionCategoryId': 200, 'typeId': type_id}}

    def test_search_returns_selectable_l3_with_inherited_parent_id(self):
        rows = self.client.get('/api/categories/search?keyword=收纳').get_json()['data']
        self.assertEqual({300, 301}, {row['type_id'] for row in rows})
        self.assertTrue(all(row['description_category_id'] == 200 for row in rows))
        self.assertTrue(all(row['parent_category_name'] == '收纳用品' for row in rows))

    def test_missing_category_waits_for_editor_without_sending_title_to_ai(self):
        response = self.collect(category='')
        self.assertEqual(200, response.status_code)
        match = response.json['data']['categoryMatch']
        self.assertFalse(match['matched'])
        self.assertIn('缺少货源类目', match['reason'])
        self.matcher.assert_not_called()

    def test_note_and_manual_category_persist_without_auto_matching(self):
        response = self.collect(collectionOptions=self.options('  主推粉色\n先拿样  '))
        self.assertEqual(200, response.status_code)
        self.assertIn('已使用所选类目', response.get_json()['msg'])
        saved = Product.find_by_id(response.get_json()['data']['id'])
        self.assertEqual('主推粉色\n先拿样', saved['note'])
        self.assertEqual((200, 300), (saved['descriptionCategoryId'], saved['typeId']))
        self.assertEqual('collection_manual', saved['categoryMatch']['_source'])
        self.assertEqual('家居 / 收纳用品 / 收纳盒', saved['categoryMatch']['label'])
        self.assertNotIn('collectionOptions', saved)
        self.matcher.assert_not_called()

    def test_recollection_honors_explicit_choices_and_protects_publication(self):
        first = self.collect(collectionOptions=self.options()).get_json()['data']
        Product.update(first['id'], {'status': 'published', 'ozonProductId': 'remote-1',
                                     'publishTaskId': 'task-1', 'publishStatus': 'published'})
        response = self.collect(collectionOptions=self.options('换个规格拿样', 301))
        self.assertEqual(200, response.status_code)
        saved = Product.find_by_id(first['id'])
        self.assertEqual(1, Product.count())
        self.assertEqual('换个规格拿样', saved['note'])
        self.assertEqual((200, 301), (saved['descriptionCategoryId'], saved['typeId']))
        self.assertEqual(301, saved['categoryMatch']['type_id'])
        self.assertEqual('collection_manual', saved['categoryMatch']['_source'])
        self.assertEqual(('published', 'remote-1', 'task-1', 'published'),
                         tuple(saved[key] for key in ('status', 'ozonProductId', 'publishTaskId', 'publishStatus')))

        # A subsequent scanner snapshot must not undo the user's manual choice.
        self.collect(descriptionCategoryId=200, typeId=300, collectionOptions={'note': '  '})
        saved = Product.find_by_id(first['id'])
        self.assertEqual('换个规格拿样', saved['note'])
        self.assertEqual(301, saved['typeId'])
        self.assertEqual('collection_manual', saved['categoryMatch']['_source'])

    def test_note_only_and_unfilled_options_keep_automatic_collection_available(self):
        self.matcher.return_value = {'matched': False, 'candidates': []}
        first = self.collect(collectionOptions={'note': '<内部备注>'}).get_json()['data']
        self.assertEqual('<内部备注>', first['note'])
        self.assertTrue(self.matcher.called)
        response = self.collect()
        self.assertEqual(200, response.status_code)
        self.assertEqual('<内部备注>', Product.find_by_id(first['id'])['note'])

    def test_pricing_confirmation_also_saves_explicit_category_and_note_to_existing_draft(self):
        from services.exchange_rate_service import get_settings
        first = self.collect(collectionOptions=self.options()).get_json()['data']
        options = self.options('定价时更换类目', 301)
        options['pricing'] = {
            'sellPriceRub': 1000, 'oldPriceRub': 1200,
            'weightG': 270, 'lengthMm': 250, 'widthMm': 100, 'heightMm': 210,
            'exchangeRateRevision': get_settings()['revision'], 'scope': 'all',
        }
        response = self.collect(collectionOptions=options)
        self.assertEqual(200, response.status_code, response.get_json())
        saved = Product.find_by_id(first['id'])
        self.assertEqual((200, 301), (saved['descriptionCategoryId'], saved['typeId']))
        self.assertEqual(301, saved['categoryMatch']['type_id'])
        self.assertEqual('定价时更换类目', saved['note'])
        self.assertEqual(270, saved['weight'])
        self.assertGreater(saved['price'], 0)

        # Invalid category selection must not partially replace the price/package.
        options['category']['typeId'] = 302
        options['pricing']['weightG'] = 999
        response = self.collect(collectionOptions=options)
        self.assertEqual(400, response.status_code)
        self.assertEqual(270, Product.find_by_id(first['id'])['weight'])

    def test_invalid_options_never_partially_save(self):
        invalid = [[], {'note': 123}, {'note': 'a' * 501}, {'category': None},
                   {'category': {'descriptionCategoryId': 999, 'typeId': 300}},
                   {'category': {'descriptionCategoryId': 200, 'typeId': 302}},
                   {'category': {'descriptionCategoryId': 200, 'typeId': 'bad'}}]
        for options in invalid:
            with self.subTest(options=options):
                response = self.collect(collectionOptions=options)
                self.assertEqual(400, response.status_code)
                self.assertEqual(0, Product.count())


if __name__ == '__main__':
    unittest.main()
