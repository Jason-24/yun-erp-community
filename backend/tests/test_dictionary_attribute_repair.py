# -*- coding: utf-8 -*-
"""字典属性值修复回归测试

背景：采集来的颜色值是纯文本（如 "1: 100 SU-57数码迷彩"），
Ozon 的颜色属性（Цвет товара / 10096）是字典属性，只接受
dictionary_value_id。旧代码在解析失败时会把文本原样写进 payload，
导致每次上架都报：
    商品数据组装失败: Payload校验失败: item[1] 字典属性 Цвет товара 缺少 dictionary_value_id
"""
import os
import sys
import unittest
from unittest.mock import patch


BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from services.publish_service import (  # noqa: E402
    _color_lookup_candidates,
    _match_color_in_dictionary,
    build_ozon_product_items,
    repair_dictionary_attribute_values,
)


def _product(skus, **overrides):
    product = {
        'id': 'test-product',
        'title': 'Test product',
        'price': 100,
        'weight': 100,
        'length': 450,
        'width': 150,
        'height': 450,
        'images': ['https://example.com/image.jpg'],
        'attributes': [],
        'skuAttrs': [],
        'skus': skus,
    }
    product.update(overrides)
    return product


class ColorCandidateTests(unittest.TestCase):
    def test_scan_index_prefix_is_stripped_and_camo_is_translated(self):
        candidates = _color_lookup_candidates('1: 100 SU-57数码迷彩')
        self.assertIn('数码迷彩', candidates)
        self.assertIn('камуфляж', candidates)

    def test_bracketed_russian_translation_is_used(self):
        candidates = _color_lookup_candidates('哑光黑色（черный матовый）')
        self.assertIn('черный матовый', candidates)
        self.assertIn('черный', candidates)

    def test_dictionary_matching_ignores_case_and_matches_whole_words(self):
        self.assertEqual('111', _match_color_in_dictionary(['камуфляж'], {'Камуфляж': '111'}))
        self.assertEqual('222', _match_color_in_dictionary(['черный матовый'], {'черный': '222'}))
        self.assertIsNone(_match_color_in_dictionary(['неведомый'], {'Камуфляж': '111'}))

    def test_empty_inputs_are_safe(self):
        self.assertEqual([], _color_lookup_candidates(''))
        self.assertIsNone(_match_color_in_dictionary([], {'Камуфляж': '111'}))
        self.assertIsNone(_match_color_in_dictionary(['камуфляж'], {}))


class RepairDictionaryAttributeValuesTests(unittest.TestCase):
    @patch('services.publish_service._dictionary_attribute_schema')
    @patch('services.publish_service._find_color_id')
    def test_text_values_are_replaced_with_dictionary_ids(self, find_color, schema):
        schema.return_value = {
            10096: {'id': 10096, 'name': 'Цвет товара', 'dictionary_id': 1494},
        }
        find_color.return_value = '970671251'
        item = {
            'attributes': [{'id': 10096, 'values': [{'value': '1: 100 SU-57数码迷彩'}]}],
            'sources': [{'attributes': [{'id': 10096, 'values': [{'value': '1: 100 SU-57数码迷彩'}]}]}],
        }

        dropped = repair_dictionary_attribute_values(
            [item], {'descriptionCategoryId': 1, 'typeId': 2}
        )

        self.assertEqual([], dropped)
        self.assertEqual([{'dictionary_value_id': '970671251'}], item['attributes'][0]['values'])
        self.assertEqual(
            [{'dictionary_value_id': '970671251'}],
            item['sources'][0]['attributes'][0]['values'],
        )
        self.assertNotIn('_payload_warnings', item)

    @patch('services.publish_service._dictionary_attribute_schema')
    @patch('services.publish_service._find_color_id', return_value=None)
    def test_unresolvable_values_are_dropped_and_reported(self, _find_color, schema):
        schema.return_value = {
            10096: {'id': 10096, 'name': 'Цвет товара', 'dictionary_id': 1494},
        }
        item = {'attributes': [{'id': 10096, 'values': [{'value': '神秘色'}]}]}

        dropped = repair_dictionary_attribute_values(
            [item], {'descriptionCategoryId': 1, 'typeId': 2}
        )

        self.assertEqual(['Цвет товара="神秘色"'], dropped)
        # 没有合法值的字典属性不能提交（空 values 会被 Ozon 拒绝）
        self.assertEqual([], item['attributes'])
        self.assertEqual(['Цвет товара="神秘色"'], item['_payload_warnings'])

    @patch('services.publish_service._dictionary_attribute_schema')
    def test_text_attributes_keep_their_plain_values(self, schema):
        schema.return_value = {
            10097: {'id': 10097, 'name': 'Название цвета', 'dictionary_id': None},
        }
        item = {'attributes': [{'id': 10097, 'values': [{'value': 'Черный матовый'}]}]}

        dropped = repair_dictionary_attribute_values(
            [item], {'descriptionCategoryId': 1, 'typeId': 2}
        )

        self.assertEqual([], dropped)
        self.assertEqual([{'value': 'Черный матовый'}], item['attributes'][0]['values'])

    @patch('services.publish_service._dictionary_attribute_schema', return_value={})
    def test_missing_category_schema_is_a_noop(self, _schema):
        item = {'attributes': [{'id': 10096, 'values': [{'value': '神秘色'}]}]}
        self.assertEqual([], repair_dictionary_attribute_values([item], {}))
        self.assertEqual([{'value': '神秘色'}], item['attributes'][0]['values'])


class BuildSkuColorTests(unittest.TestCase):
    def _color_product(self):
        return _product(
            [{
                'offerId': 'PLATFORM-SKU-1',
                'skuCode': 'PLATFORM-SKU-1',
                'price': 100,
                'stock': 5,
                'combo': {'商品颜色（Цвет товара）': '1: 100 SU-57数码迷彩'},
            }],
            descriptionCategoryId=17028665,
            typeId=92937,
            skuAttrs=[{
                'name': '商品颜色（Цвет товара）',
                'attrId': 10096,
                'dictionaryId': 1494,
                'skuType': 'color',
            }],
        )

    @patch('services.publish_service._dictionary_attribute_schema', return_value={})
    @patch('services.publish_service._find_color_id', return_value='970671251')
    def test_resolved_color_is_sent_as_dictionary_value(self, _find_color, _schema):
        item = build_ozon_product_items(self._color_product(), publish_mode='split')[0]
        attrs = {attr['id']: attr['values'] for attr in item['sources'][0]['attributes']}
        self.assertEqual([{'dictionary_value_id': '970671251'}], attrs[10096])

    @patch('services.publish_service._dictionary_attribute_schema', return_value={})
    @patch('services.publish_service._find_color_id', return_value=None)
    def test_unresolved_color_is_never_sent_as_plain_text(self, _find_color, _schema):
        item = build_ozon_product_items(self._color_product(), publish_mode='split')[0]
        source_attrs = item['sources'][0].get('attributes') or []
        self.assertFalse(
            any(
                attr.get('id') == 10096 and not all(
                    value.get('dictionary_value_id') for value in attr.get('values') or []
                )
                for attr in source_attrs
            ),
            f'字典属性不能被纯文本提交: {source_attrs}',
        )


if __name__ == '__main__':
    unittest.main()
