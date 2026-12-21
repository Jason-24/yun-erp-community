"""Bound publishing preparation and resolve brands without crawling every page."""
import copy
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from models.category import AttributeDictionaryValue as Dictionary
from services import ozon_api as api
from services import publish_service as service


class BrandPreparationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        patcher = patch.object(db, 'DB_PATH', os.path.join(temporary.name, 'test.db'))
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()

    def test_brand_uses_complete_dictionary_for_the_same_category_without_network(self):
        Dictionary.replace_for_dictionary(9, 85, [{'value_id': 123, 'value': 'Нет бренда'}], 2, 1)
        with patch.object(api, 'search_attribute_values') as search, \
                patch.object(api, 'get_attribute_values') as pages:
            matches = service._match_large_dictionary_values(1, 2, 85, ['Нет бренда'], dictionary_id=9)
        self.assertEqual([123], [row['value_id'] for row in matches])
        search.assert_not_called()
        pages.assert_not_called()

    def test_other_category_brand_cache_is_not_reused_and_search_is_exact(self):
        Dictionary.replace_for_dictionary(9, 85, [{'value_id': 123, 'value': 'Нет бренда'}], 99, 99)
        with patch.object(api, 'search_attribute_values', return_value={'result': [
                {'id': 999, 'value': 'Нет бренда Plus'}, {'id': 456, 'value': 'Нет бренда'}]}) as search, \
                patch.object(api, 'get_attribute_values') as pages:
            matches = service._match_large_dictionary_values(1, 2, 85, ['Нет бренда'], dictionary_id=9)
        self.assertEqual([456], [row['value_id'] for row in matches])
        search.assert_called_once_with(1, 2, 85, 'Нет бренда', language='RU', limit=100)
        pages.assert_not_called()

    def test_unknown_brand_is_not_replaced_with_a_similar_brand(self):
        with patch.object(api, 'search_attribute_values', return_value={'result': [
                {'id': 999, 'value': 'Brand Plus'}]}):
            self.assertEqual([], service._match_large_dictionary_values(1, 2, 85, ['Brand']))

    def test_dictionary_repair_does_not_fully_download_brand_dictionary(self):
        Dictionary.replace_for_dictionary(9, 85, [{'value_id': 123, 'value': 'Нет бренда'}], 2, 1)
        items = [{'attributes': [{'id': 85, 'values': [{'value': 'Нет бренда'}]}]}]
        with patch.object(service, '_dictionary_attribute_schema', return_value={85: {'dictionary_id': 9}}), \
                patch.object(service, 'get_attribute_values_full') as full:
            service.repair_dictionary_attribute_values(items, {'descriptionCategoryId': 1, 'typeId': 2})
        self.assertEqual('123', items[0]['attributes'][0]['values'][0]['dictionary_value_id'])
        full.assert_not_called()


class RequestBudgetTests(unittest.TestCase):
    def test_search_uses_dedicated_endpoint_and_value_parameter(self):
        with patch.object(api, '_cache_get_with_language_alias', return_value=None), \
                patch.object(api, '_cache_set'), \
                patch.object(api, '_call_ozon_api', return_value={'result': []}) as call:
            api.search_attribute_values(1, 2, 85, 'Нет бренда')
        self.assertEqual('/v1/description-category/attribute/values/search', call.call_args.args[0])
        self.assertEqual({'description_category_id': 1, 'type_id': 2, 'attribute_id': 85,
                          'value': 'Нет бренда', 'limit': 50}, call.call_args.args[1])

    def test_expired_budget_stops_further_requests_and_is_removed_after_exit(self):
        clock = [0]
        response = Mock(status_code=200)
        response.json.return_value = {'result': []}
        def wait(**kwargs):
            clock[0] += 2
        def request(*args, **kwargs):
            self.assertEqual(3, kwargs['timeout'])
            clock[0] += 4
            return response
        with patch.object(api.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(api, '_get_rate_limiter', return_value=Mock(acquire=wait)), \
                patch.object(api.requests, 'post', side_effect=request) as post:
            with self.assertRaisesRegex(api.OzonAPIError, '超过时间限制'):
                with api.api_request_budget(5):
                    api._call_ozon_api('/test', {}, 'client', 'key')
            self.assertEqual(1, post.call_count)
            self.assertEqual(30, api._request_budget_remaining())

    def test_nested_budget_keeps_the_shorter_deadline(self):
        clock = [0]
        with patch.object(api.time, 'monotonic', side_effect=lambda: clock[0]):
            with api.api_request_budget(5):
                with api.api_request_budget(100):
                    self.assertEqual(5, api._request_budget_remaining())
                self.assertEqual(5, api._request_budget_remaining())


class AuthoritativeSkuGalleryTests(unittest.TestCase):
    def test_split_skus_with_own_images_can_publish_without_shared_gallery(self):
        product = {'title': 'Title', 'price': 100, 'images': [], 'skus': [
            {'skuCode': code, 'images': [f'https://cdn.test/{code}.jpg']} for code in ('A', 'B')]}
        with patch('services.storage_service._get_storage_config', return_value={}), \
                patch('services.image_transfer_service.prepare_image_url', side_effect=lambda url, **kw: url), \
                patch('services.image_transfer_service.is_public_image_url', return_value=True), \
                patch.object(service, '_get_store_currency', return_value='CNY'):
            self.assertEqual((True, []), service.preprocess_images_for_publish(product, publish_mode='split'))
            self.assertEqual(2, len(service.build_ozon_product_items(product, publish_mode='split')))

    def test_empty_authoritative_sku_is_rejected_instead_of_using_shared_images(self):
        product = {'title': 'Title', 'images': ['https://cdn.test/supplier.jpg'], 'skus': [
            {'skuCode': 'A', 'images': ['https://cdn.test/a.jpg']},
            {'skuCode': 'B', 'images': [], 'imagesAuthoritative': True}]}
        with patch('services.storage_service._get_storage_config', return_value={}), \
                patch('services.image_transfer_service.prepare_image_url', side_effect=lambda url, **kw: url) as promote, \
                patch('services.image_transfer_service.is_public_image_url', return_value=True):
            ok, errors = service.preprocess_images_for_publish(product, publish_mode='split')
        self.assertFalse(ok)
        self.assertTrue(any('B' in error and '主图' in error for error in errors))
        self.assertNotIn('https://cdn.test/supplier.jpg', [call.args[0] for call in promote.call_args_list])

    def test_legacy_saved_sku_galleries_do_not_append_shared_supplier_images(self):
        product = {'id': 'p', 'title': 'Title', 'price': 100,
                   'images': ['https://cdn.test/supplier.jpg'], 'skus': [
                       {'skuCode': code, 'images': [f'https://cdn.test/{code}-{i}.jpg' for i in range(5)]}
                       for code in ('A', 'B', 'C', 'D')]}
        original = copy.deepcopy(product)
        promoted = []
        def transfer(url, **kwargs):
            promoted.append(url)
            return url
        with patch('services.storage_service._get_storage_config', return_value={}), \
                patch('services.image_transfer_service.prepare_image_url', side_effect=transfer), \
                patch('services.image_transfer_service.is_public_image_url', return_value=True), \
                patch.object(service, '_get_store_currency', return_value='CNY'):
            self.assertEqual((True, []), service.preprocess_images_for_publish(product, publish_mode='split'))
            items = service.build_ozon_product_items(product, publish_mode='split')
        self.assertEqual(20, len(promoted))
        self.assertNotIn(original['images'][0], promoted)
        self.assertEqual([sku['images'] for sku in original['skus']], [item['images'] for item in items])

    def test_single_legacy_sku_gallery_also_excludes_shared_images(self):
        product = {'title': 'Title', 'price': 100, 'images': ['https://cdn.test/supplier.jpg'],
                   'skus': [{'skuCode': 'A', 'images': ['https://cdn.test/a.jpg']}]}
        with patch.object(service, '_get_store_currency', return_value='CNY'):
            items = service.build_ozon_product_items(product)
        self.assertEqual(['https://cdn.test/a.jpg'], items[0]['images'])

    def test_split_items_use_each_skus_saved_gallery(self):
        product = {'id': 'p', 'title': 'Title', 'images': ['https://cdn.test/old.jpg'],
                   'price': 100, 'skus': [
                       {'skuCode': 'A', 'images': ['https://cdn.test/a.jpg'], 'imagesAuthoritative': True},
                       {'skuCode': 'B', 'images': ['https://cdn.test/b.jpg'], 'imagesAuthoritative': True}]}
        with patch.object(service, '_get_store_currency', return_value='CNY'):
            items = service.build_ozon_product_items(copy.deepcopy(product), publish_mode='split')
        self.assertEqual([['https://cdn.test/a.jpg'], ['https://cdn.test/b.jpg']],
                         [item['images'] for item in items])


if __name__ == '__main__':
    unittest.main()
