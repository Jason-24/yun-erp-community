"""A missing alias must not hide the rating actually returned by Ozon."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from flask import Flask
from models.online_product import OnlineProduct, from_ozon_info, _extract_content_score
from routes.online_product_routes import online_product_bp
from services.ozon_api import OzonAPIError


class ContentScoreExtractionTests(unittest.TestCase):
    def test_absent_or_empty_first_alias_does_not_hide_real_content_rating(self):
        for data in ({'content_rating': 62.5}, {'content_rating_score': 82},
                     {'content_score': None, 'content_rating': 62.5},
                     {'content_score': '', 'content_rating': 62.5},
                     {'content_score': 'invalid', 'content_rating': 62.5}):
            with self.subTest(data=data):
                self.assertIn(_extract_content_score(data), (62.5, 82))
        self.assertEqual(62.5, from_ozon_info({'id': 1, 'content_rating': 62.5})['content_score'])

    def test_zero_is_a_valid_score_including_nested_responses(self):
        for data in ({'content_score': 0}, {'content_rating': 0},
                     {'content_rating': {'value': 0, 'rating': 82}},
                     {'content_rating': {'value': None, 'score': 0}}):
            with self.subTest(data=data):
                self.assertEqual(0, _extract_content_score(data))

    def test_invalid_scores_are_unknown_and_buyer_rating_is_not_used(self):
        for raw in (True, False, 'NaN', 'Infinity', -1, 101, {}, [], 'missing'):
            with self.subTest(raw=raw):
                self.assertIsNone(_extract_content_score({'content_rating': raw}))
        self.assertIsNone(_extract_content_score({'rating': 4.8, 'reviews_count': 100}))
        self.assertIsNone(_extract_content_score({}))


class SingleProductContentScoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        patcher = patch.object(db, 'DB_PATH', str(Path(temp.name) / 'test.db'))
        patcher.start(); self.addCleanup(patcher.stop)
        db.init_db()
        self.item = OnlineProduct.upsert({'ozon_product_id': '123', 'store_id': 1,
                                          'content_score': 83, 'note': 'Keep note'})
        app = Flask(__name__)
        app.register_blueprint(online_product_bp, url_prefix='/api')
        self.client = app.test_client()

    def sync(self, ratings=None, error=None):
        with patch('routes.online_product_routes._get_store_info', return_value=('cid', 'key', 'Shop', 1)), \
                patch('routes.online_product_routes.get_product_info', return_value={
                    'id': 123, 'sku': 9001, 'offer_id': 'A', 'name': 'Product'}), \
                patch('routes.online_product_routes.get_product_content_ratings',
                      return_value=ratings or [], side_effect=error), \
                patch('routes.online_product_routes.enrich_update_diagnostics'):
            return self.client.post(f"/api/online-products/{self.item['id']}/sync")

    def test_single_sync_saves_platform_score_instead_of_treating_it_as_unrated(self):
        response = self.sync([{'sku': 9001, 'rating': 62.5}])
        self.assertEqual(200, response.status_code, response.get_json())
        self.assertEqual(62.5, response.get_json()['data']['contentScore'])
        self.assertEqual('Keep note', response.get_json()['data']['note'])

    def test_missing_or_unavailable_score_does_not_erase_previous_value(self):
        for error in (None, OzonAPIError('评分接口暂时不可用', 503)):
            with self.subTest(error=error):
                response = self.sync(error=error)
                self.assertEqual(200, response.status_code)
                self.assertEqual(83, response.get_json()['data']['contentScore'])


if __name__ == '__main__':
    unittest.main()
