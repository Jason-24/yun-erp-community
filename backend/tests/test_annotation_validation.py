"""简介（Аннотация / 4191）审核前体检回归测试

背景：Ozon 把商品退回，错误为
    DESCRIPTION_DECLINE  field=description  attribute_id=4191
    «Описание товара полностью на латинице. Исправьте текст, чтобы он
     соответствовал правилам.»
因为富文本里只有占位文字 "test"（全拉丁字母）。这里保证：
1. 富文本 JSON 能正确剥出"买家看到的文字"；
2. 全拉丁字母 / 纯中文 / HTML / 外链 / 超长 会在发布前给出警告；
3. 4191 只保留普通文字，11254 的 version 归一化成数字 0.3。
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from services.publish_service import (
    normalize_rich_content_attribute_values,
    validate_ozon_product_items,
    _rich_content_visible_text,
    describe_annotation_problems,
)


RU_ANNOTATION = (
    'Металлическая модель истребителя Су-57 в масштабе 1:72 — коллекционный сувенир '
    'для любителей авиации.'
)


def _rich(title, paragraphs, version=0.3):
    return {
        'content': [{
            'widgetName': 'raTextBlock',
            'title': {'content': [title], 'theme': 'title'},
            'text': {'content': paragraphs, 'theme': 'default'},
            'gapSize': 'm',
        }],
        'version': version,
    }


class RichContentVisibleTextTests(unittest.TestCase):
    def test_extracts_text_from_rich_json_ignoring_styles_and_widget_names(self):
        raw = json.dumps(_rich('Заголовок', ['Первый абзац', 'Второй абзац']), ensure_ascii=False)

        visible = _rich_content_visible_text(raw)

        self.assertIn('Заголовок', visible)
        self.assertIn('Первый абзац', visible)
        self.assertIn('Второй абзац', visible)
        self.assertNotIn('raTextBlock', visible)
        self.assertNotIn('widgetName', visible)
        self.assertNotIn('gapSize', visible)
        self.assertNotIn('title', visible)

    def test_legacy_editor_shape_with_items_is_extracted(self):
        raw = {
            'content': [{
                'widgetName': 'raTextBlock',
                'title': {'items': [{'type': 'text', 'content': 'test'}], 'size': 'size5', 'color': 'color1'},
                'theme': 'primary',
                'padding': 'type2',
                'gapSize': 'm',
            }],
            'version': 0.3,
        }

        self.assertEqual('test', _rich_content_visible_text(raw))

    def test_plain_text_and_empty_values(self):
        self.assertEqual('Просто текст', _rich_content_visible_text('  Просто текст  '))
        self.assertEqual('', _rich_content_visible_text(''))
        self.assertEqual('', _rich_content_visible_text(None))
        # 坏 JSON 按纯文本处理，交给后面的规则去判断
        self.assertEqual('{broken', _rich_content_visible_text('{broken'))


class AnnotationProblemsTests(unittest.TestCase):
    def test_latin_only_annotation_is_flagged(self):
        problems = describe_annotation_problems('test')

        self.assertTrue(problems)
        self.assertTrue(any('DESCRIPTION_DECLINE' in p for p in problems), problems)
        self.assertTrue(any('test' in p for p in problems), problems)

    def test_chinese_annotation_is_flagged(self):
        problems = describe_annotation_problems('金属苏57战斗机模型 1:72')

        self.assertTrue(any('中文' in p for p in problems), problems)

    def test_russian_annotation_passes(self):
        self.assertEqual([], describe_annotation_problems(RU_ANNOTATION))

    def test_html_links_and_length_are_flagged(self):
        html = describe_annotation_problems('<p>Модель самолёта</p>')
        self.assertTrue(any('HTML' in p for p in html), html)

        url = describe_annotation_problems(RU_ANNOTATION + ' https://example.com/model')
        self.assertTrue(any('链接' in p for p in url), url)

        too_long = describe_annotation_problems('модель ' * 1000)
        self.assertTrue(any('6000' in p for p in too_long), too_long)

    def test_empty_annotation_is_flagged(self):
        self.assertTrue(describe_annotation_problems(''))
        self.assertTrue(describe_annotation_problems('   '))


class RichContentAttributeNormalizationTests(unittest.TestCase):
    def test_annotation_is_plain_text_and_rich_content_version_is_normalized(self):
        item = {
            'attributes': [
                {'id': 4191, 'values': [{'value': json.dumps(_rich('Заголовок', [RU_ANNOTATION], version='1'), ensure_ascii=False)}]},
                {'id': 11254, 'values': [{'value': json.dumps(_rich('Заголовок', [RU_ANNOTATION], version='1'), ensure_ascii=False)}]},
            ]
        }

        normalize_rich_content_attribute_values([item])

        attrs = {attr['id']: attr['values'][0]['value'] for attr in item['attributes']}
        self.assertEqual('Заголовок\n' + RU_ANNOTATION, attrs[4191])
        payload = json.loads(attrs[11254])
        self.assertEqual(0.3, payload['version'])
        self.assertIsInstance(payload['version'], float)


class AnnotationPublishWarningTests(unittest.TestCase):
    def _item(self, description=None, attributes=None):
        item = {
            'name': 'Модель Су-57',
            'offer_id': 'A-1',
            'description_category_id': 1,
            'type_id': 2,
            'price': '200',
            'images': ['https://example.com/a.jpg'],
            'weight': 500,
            'width': 250,
            'height': 150,
            'depth': 100,
            'attributes': attributes or [],
        }
        if description is not None:
            item['description'] = description
        return item

    @patch('services.ozon_api.validate_category_pair', return_value={'valid': True})
    @patch('services.ozon_api.get_category_attributes', return_value={'result': []})
    def test_latin_only_description_warns_before_sending(self, _attrs, _pair):
        result = validate_ozon_product_items(
            {'descriptionCategoryId': 1, 'typeId': 2},
            [self._item(json.dumps(_rich('test', ['test']), ensure_ascii=False))],
        )

        self.assertTrue(result['valid'], result['errors'])
        self.assertTrue(
            any('DESCRIPTION_DECLINE' in w for w in result['warnings']),
            result['warnings'],
        )

    @patch('services.ozon_api.validate_category_pair', return_value={'valid': True})
    @patch('services.ozon_api.get_category_attributes', return_value={'result': []})
    def test_russian_description_does_not_warn(self, _attrs, _pair):
        result = validate_ozon_product_items(
            {'descriptionCategoryId': 1, 'typeId': 2},
            [self._item(json.dumps(_rich('Модель Су-57', [RU_ANNOTATION]), ensure_ascii=False))],
        )

        self.assertFalse(
            any('DESCRIPTION_DECLINE' in w for w in result['warnings']),
            result['warnings'],
        )

    @patch('services.ozon_api.validate_category_pair', return_value={'valid': True})
    @patch('services.ozon_api.get_category_attributes', return_value={'result': []})
    def test_annotation_attribute_is_checked_too(self, _attrs, _pair):
        item = self._item(
            attributes=[{
                'id': 4191,
                'values': [{'value': json.dumps(_rich('test', ['test']), ensure_ascii=False)}],
            }]
        )

        result = validate_ozon_product_items({'descriptionCategoryId': 1, 'typeId': 2}, [item])

        self.assertTrue(any('DESCRIPTION_DECLINE' in w for w in result['warnings']), result['warnings'])

    @patch('services.ozon_api.validate_category_pair', return_value={'valid': True})
    @patch('services.ozon_api.get_category_attributes', return_value={'result': []})
    def test_duplicate_warnings_are_collapsed(self, _attrs, _pair):
        payload = json.dumps(_rich('test', ['test']), ensure_ascii=False)
        item = self._item(
            description=payload,
            attributes=[{'id': 4191, 'values': [{'value': payload}]}, {'id': 11254, 'values': [{'value': payload}]}],
        )

        result = validate_ozon_product_items({'descriptionCategoryId': 1, 'typeId': 2}, [item])

        latin_warnings = [w for w in result['warnings'] if 'DESCRIPTION_DECLINE' in w]
        self.assertEqual(1, len(latin_warnings), result['warnings'])


class RecentPublishedVerifyTests(unittest.TestCase):
    """发布成功后仍要复核：Ozon 审核错误比 imported 晚出

    真实案例：商品已“发布成功”，几小时后 Ozon 报
    DESCRIPTION_DECLINE（简介全拉丁字母），但 ERP 因只轮询 processing 一直不知道。
    """

    def setUp(self):
        import services.publish_service as publish_service
        self.module = publish_service
        publish_service._recent_verify_at.clear()

    def _iso(self, hours_ago):
        from datetime import datetime, timedelta, timezone
        return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()

    def test_only_recent_published_tasks_are_rechecked(self):
        tasks = [
            {'id': 'recent', 'status': 'published', 'ozonTaskId': '111', 'createdAt': self._iso(1)},
            {'id': 'old', 'status': 'published', 'ozonTaskId': '222', 'createdAt': self._iso(72)},
            {'id': 'processing', 'status': 'processing', 'ozonTaskId': '333', 'createdAt': self._iso(1)},
            {'id': 'no-task-id', 'status': 'published', 'createdAt': self._iso(1)},
        ]
        with patch.object(self.module.PublishTask, 'find_recent_published', return_value=tasks), \
                patch.object(self.module.PublishService, 'check_status', return_value={'status': 'published', 'querySuccess': True}) as fake:
            result = self.module.PublishService.refresh_recent_published()

        self.assertEqual(1, result['checked'])
        self.assertEqual(1, result['succeeded'])
        self.assertEqual(0, result['failed'])
        self.assertEqual(1, fake.call_count)
        self.assertEqual('recent', fake.call_args[0][0]['id'])

    def test_repeated_polls_are_throttled(self):
        tasks = [{'id': 'recent', 'status': 'published', 'ozonTaskId': '111', 'createdAt': self._iso(1)}]
        with patch.object(self.module.PublishTask, 'find_recent_published', return_value=tasks), \
                patch.object(self.module.PublishService, 'check_status', return_value={'status': 'published', 'querySuccess': True}) as fake:
            first = self.module.PublishService.refresh_recent_published()
            second = self.module.PublishService.refresh_recent_published()

        self.assertEqual(1, first['checked'])
        self.assertEqual(0, second['checked'])
        self.assertEqual(1, fake.call_count)

    def test_timestamp_parser_handles_z_suffix_and_garbage(self):
        self.assertIsNotNone(self.module._parse_iso_timestamp('2026-10-20T18:44:49Z'))
        self.assertIsNotNone(self.module._parse_iso_timestamp('2026-10-20T18:44:49+03:00'))
        self.assertIsNone(self.module._parse_iso_timestamp('not-a-date'))
        self.assertIsNone(self.module._parse_iso_timestamp(None))


if __name__ == '__main__':
    unittest.main()
