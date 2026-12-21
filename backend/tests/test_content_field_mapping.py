"""Regression for Rich Content JSON appearing literally in Ozon's annotation."""
import copy
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from services.content_fields import annotation_text, repair_editor_content
from services.publish_service import build_ozon_product_items, normalize_rich_content_attribute_values


def rich(text='Первый абзац.\n\nВторой абзац.'):
    return {'version': 0.3, 'content': [{'widgetName': 'raTextBlock', 'theme': 'primary', 'padding': 'type2',
            'gapSize': 'm', 'text': {'items': [{'type': 'text', 'content': text}], 'size': 'size2', 'align': 'left', 'color': 'color1'}},
            {'widgetName': 'raShowcase', 'type': 'roll', 'blocks': [{'img': {'src': 'https://cdn.example.com/bag.jpg'}}]}]}


class ContentFieldMappingTests(unittest.TestCase):
    def test_visible_text_keeps_paragraphs_and_inline_runs(self):
        document = rich()
        document['content'][0]['text']['items'] = [{'type': 'text', 'content': 'Одна '},
            {'type': 'text', 'content': 'строка.'}, {'type': 'br'}, {'type': 'br'}, {'type': 'text', 'content': 'Следующий абзац.'}]
        self.assertEqual('Одна строка.\n\nСледующий абзац.', annotation_text(document))
        self.assertNotIn('primary', annotation_text(document))
        self.assertNotIn('https://', annotation_text(document))

    def test_double_encoded_legacy_content_is_recovered(self):
        self.assertEqual('Первый абзац.\n\nВторой абзац.', annotation_text(json.dumps(json.dumps(rich()))))
        self.assertEqual('', annotation_text('{"content":[{"widgetName":"raTextBlock"'))
        self.assertEqual('Строка 1\nСтрока 2', annotation_text('<p>Строка 1</p><p>Строка 2</p>'))

    def test_paragraph_array_preserves_blank_paragraphs(self):
        document = rich()
        document['content'][0]['text'] = {'content': ['Первый абзац.', '', 'Второй абзац.']}
        self.assertEqual('Первый абзац.\n\nВторой абзац.', annotation_text(document))

    def test_boundary_migrates_old_annotation_json_to_rich_attribute(self):
        document = rich()
        item = {'description': json.dumps(document), 'attributes': [{'id': 4191, 'values': [{'value': json.dumps(document)}]}]}
        normalize_rich_content_attribute_values([item])
        attrs = {str(row['id']): row['values'][0]['value'] for row in item['attributes']}
        self.assertEqual('Первый абзац.\n\nВторой абзац.', item['description'])
        self.assertEqual(item['description'], attrs['4191'])
        self.assertEqual(document, json.loads(attrs['11254']))
        before = copy.deepcopy(item)
        normalize_rich_content_attribute_values([item])
        self.assertEqual(before, item, 'normalization must be idempotent')

    def test_explicit_rich_document_and_plain_copy_are_preserved(self):
        document = rich('Актуальный текст.')
        item = {'description': 'Отдельная краткая аннотация.', 'attributes': [
            {'id': 4191, 'values': [{'value': json.dumps(rich('Старый текст.'))}]},
            {'id': 11254, 'values': [{'value': json.dumps(document)}]}]}
        normalize_rich_content_attribute_values([item])
        attrs = {row['id']: row['values'][0]['value'] for row in item['attributes']}
        self.assertEqual(document, json.loads(attrs[11254]))
        self.assertEqual('Отдельная краткая аннотация.', attrs[4191])

    def test_plain_annotation_is_never_dropped_as_invalid_json(self):
        item = {'attributes': [{'id': 4191, 'values': [{'value': 'Обычное описание.\n\nНовый абзац.'}]}]}
        self.assertEqual([], normalize_rich_content_attribute_values([item]))
        self.assertEqual('Обычное описание.\n\nНовый абзац.', item['attributes'][0]['values'][0]['value'])

    def test_image_only_rich_content_has_no_json_annotation(self):
        document = rich(); document['content'].pop(0)
        item = {'description': json.dumps(document), 'attributes': []}
        normalize_rich_content_attribute_values([item])
        self.assertNotIn('description', item)
        self.assertEqual([11254], [row['id'] for row in item['attributes']])

    def test_editor_repairs_legacy_copy_without_mutating_saved_attributes(self):
        raw = json.dumps(rich())
        saved = {'description': raw, 'attributes': [{'id': 4191, 'value': raw}]}
        loaded = dict(saved)
        repair_editor_content(loaded)
        self.assertEqual(raw, saved['attributes'][0]['value'])
        self.assertEqual('Первый абзац.\n\nВторой абзац.', loaded['plainDescription'])
        self.assertEqual(rich(), json.loads(loaded['richContent']))

    @patch('services.publish_service._get_store_currency', return_value='CNY')
    @patch('services.publish_service._normalize_product_category_ids')
    @patch('services.publish_service.repair_dictionary_attribute_values')
    def test_merge_and_split_import_payloads_never_send_json_as_description(self, *_):
        document = rich()
        product = {'id': 'test', 'title': 'Сумка', 'descriptionCategoryId': 1, 'typeId': 2, 'price': 170,
                   'weight': 100, 'length': 100, 'width': 100, 'height': 100,
                   'richContent': json.dumps(document), 'description': json.dumps(document),
                   'plainDescription': 'Краткое описание.\n\nУход за товаром.',
                   'skus': [{'skuCode': 'A', 'price': 170}, {'skuCode': 'B', 'price': 180}], 'attributes': []}
        for mode in ('merge', 'split'):
            items = build_ozon_product_items(copy.deepcopy(product), publish_mode=mode)
            self.assertEqual(1 if mode == 'merge' else 2, len(items))
            for item in items:
                attrs = {row['id']: row['values'][0]['value'] for row in item['attributes']}
                self.assertEqual(product['plainDescription'], attrs[4191])
                self.assertEqual(product['plainDescription'], item['description'])
                self.assertEqual(document, json.loads(attrs[11254]))


if __name__ == '__main__':
    unittest.main()
