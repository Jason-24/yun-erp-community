# -*- coding: utf-8 -*-
"""发布警告回归测试：Rich-контент 版本、重量/尺寸密度、划线价"""
import json
import os
import sys
import unittest
from unittest.mock import patch


BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from services.publish_service import (  # noqa: E402
    _resolve_item_weight,
    normalize_rich_content_attribute_values,
    normalize_rich_content_json,
    validate_ozon_product_items,
)


RICH_TEXT_BLOCK = {
    'widgetName': 'raTextBlock',
    'title': {'items': [{'type': 'text', 'content': '标题'}], 'size': 'size5', 'color': 'color1'},
    'theme': 'primary',
    'padding': 'type2',
    'gapSize': 'm',
}


class NormalizeRichContentTests(unittest.TestCase):
    def test_string_version_is_coerced_to_number(self):
        raw = json.dumps({'content': [RICH_TEXT_BLOCK], 'version': '1'}, ensure_ascii=False)
        normalized, warnings = normalize_rich_content_json(raw)
        payload = json.loads(normalized)
        self.assertEqual(0.3, payload['version'])
        self.assertIsInstance(payload['version'], float)
        self.assertEqual(1, len(payload['content']))
        self.assertTrue(any('version' in warning for warning in warnings))

    def test_number_version_is_kept_without_warning(self):
        raw = json.dumps({'content': [RICH_TEXT_BLOCK], 'version': 0.3}, ensure_ascii=False)
        normalized, warnings = normalize_rich_content_json(raw)
        self.assertEqual(0.3, json.loads(normalized)['version'])
        self.assertEqual([], warnings)

    def test_multiline_text_and_explicit_paragraph_breaks_survive_publish_normalization(self):
        widget = dict(RICH_TEXT_BLOCK, text={'items': [
            {'type': 'text', 'content': 'Первый абзац.'}, {'type': 'br'},
            {'type': 'text', 'content': ''}, {'type': 'br'},
            {'type': 'text', 'content': 'Второй абзац.\nТретья строка.'},
        ], 'size': 'size2', 'align': 'center', 'color': 'color1'})
        normalized, warnings = normalize_rich_content_json({'version': 0.3, 'content': [widget]})
        self.assertEqual(widget['text'], json.loads(normalized)['content'][0]['text'])
        self.assertEqual([], warnings)

    def test_unsupported_widget_is_dropped(self):
        raw = json.dumps({
            'content': [RICH_TEXT_BLOCK, {'widgetName': 'raUnknown'}],
            'version': 0.3,
        }, ensure_ascii=False)
        normalized, warnings = normalize_rich_content_json(raw)
        payload = json.loads(normalized)
        self.assertEqual(['raTextBlock'], [widget['widgetName'] for widget in payload['content']])
        self.assertTrue(any('raUnknown' in warning for warning in warnings))

    def test_invalid_json_returns_warning_and_empty_payload(self):
        normalized, warnings = normalize_rich_content_json('{not json')
        self.assertEqual('', normalized)
        self.assertTrue(warnings)

    def test_empty_text_block_is_dropped(self):
        normalized, warnings = normalize_rich_content_json(
            json.dumps({'content': [{'widgetName': 'raTextBlock'}], 'version': 0.3})
        )
        self.assertEqual('', normalized)
        self.assertTrue(any('文字模块' in warning for warning in warnings))


class NormalizeRichContentAttributeTests(unittest.TestCase):
    def test_attribute_11254_version_is_fixed_in_payload(self):
        item = {
            'attributes': [{
                'id': 11254,
                'values': [{'value': json.dumps(
                    {'content': [RICH_TEXT_BLOCK], 'version': '1'}, ensure_ascii=False
                )}],
            }],
        }
        warnings = normalize_rich_content_attribute_values([item])

        rebuilt = json.loads(item['attributes'][0]['values'][0]['value'])
        self.assertEqual(0.3, rebuilt['version'])
        self.assertTrue(warnings)
        self.assertEqual(len(warnings), len(item['_payload_warnings']))

    def test_unusable_rich_content_attribute_is_not_sent(self):
        item = {'attributes': [{'id': 11254, 'values': [{'value': 'не json'}]}]}
        normalize_rich_content_attribute_values([item])
        self.assertEqual([], item['attributes'])
        self.assertTrue(item['_payload_warnings'])


class ProductRouteRichContentTests(unittest.TestCase):
    def test_saved_rich_content_uses_numeric_version(self):
        from routes.product_routes import _rich_content_to_json

        serialized = _rich_content_to_json({'content': [RICH_TEXT_BLOCK], 'version': '1'})
        self.assertEqual(0.3, json.loads(serialized)['version'])

        serialized = _rich_content_to_json({'content': [RICH_TEXT_BLOCK], 'version': '0.2'})
        self.assertEqual(0.2, json.loads(serialized)['version'])

    def test_empty_rich_content_stays_empty(self):
        from routes.product_routes import _rich_content_to_json

        self.assertEqual('', _rich_content_to_json('{"content":[],"version":1}'))


class ItemWeightTests(unittest.TestCase):
    def test_item_weight_uses_largest_of_product_and_skus(self):
        product = {
            'weight': 1,
            'skus': [{'weight': 500}, {'weight': 650}],
        }
        self.assertEqual(650, _resolve_item_weight(product))

    def test_item_weight_falls_back_to_product_weight(self):
        self.assertEqual(120, _resolve_item_weight({'weight': 120, 'skus': []}))


class PublishWarningTests(unittest.TestCase):
    @patch('services.ozon_api.validate_category_pair', return_value={'valid': True})
    @patch('services.ozon_api.get_category_attributes', return_value={'result': []})
    def test_implausible_density_is_reported(self, _attrs, _pair):
        product = {'descriptionCategoryId': 1, 'typeId': 2}
        item = {
            'name': 'Model',
            'offer_id': 'A-1',
            'description_category_id': 1,
            'type_id': 2,
            'price': '200',
            'images': ['https://example.com/a.jpg'],
            'weight': 1,
            'width': 450,
            'height': 150,
            'depth': 450,
            'attributes': [],
        }
        result = validate_ozon_product_items(product, [item])
        self.assertTrue(result['valid'])
        self.assertTrue(any('密度' in warning for warning in result['warnings']), result['warnings'])

    @patch('services.ozon_api.validate_category_pair', return_value={'valid': True})
    @patch('services.ozon_api.get_category_attributes', return_value={'result': []})
    def test_old_price_above_price_has_no_fixed_twenty_percent_warning(self, _attrs, _pair):
        product = {'descriptionCategoryId': 1, 'typeId': 2}
        item = {
            'name': 'Model',
            'offer_id': 'A-1',
            'description_category_id': 1,
            'type_id': 2,
            'price': '200',
            'old_price': '230',
            'images': ['https://example.com/a.jpg'],
            'weight': 500,
            'width': 250,
            'height': 150,
            'depth': 100,
            'attributes': [],
        }
        result = validate_ozon_product_items(product, [item])
        # 1.2 is the configured automatic price ratio, not a validation minimum.
        # A positive old price above sale price must not get the obsolete warning.
        self.assertFalse(any('划线价' in warning for warning in result['warnings']), result['warnings'])

        item['old_price'] = '260'
        result = validate_ozon_product_items(product, [item])
        self.assertFalse(any('划线价' in warning for warning in result['warnings']), result['warnings'])

    @patch('services.ozon_api.validate_category_pair', return_value={'valid': True})
    @patch('services.ozon_api.get_category_attributes', return_value={'result': []})
    def test_old_price_below_price_is_reported(self, _attrs, _pair):
        product = {'descriptionCategoryId': 1, 'typeId': 2}
        item = {
            'name': 'Model',
            'offer_id': 'A-1',
            'description_category_id': 1,
            'type_id': 2,
            'price': '200',
            'old_price': '179',
            'images': ['https://example.com/a.jpg'],
            'weight': 500,
            'width': 250,
            'height': 150,
            'depth': 100,
            'attributes': [],
        }
        result = validate_ozon_product_items(product, [item])
        self.assertTrue(any('不高于售价' in warning for warning in result['warnings']), result['warnings'])


if __name__ == '__main__':
    unittest.main()
