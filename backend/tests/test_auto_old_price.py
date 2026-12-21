import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.price_policy import automatic_old_price
from services.publish_service import build_ozon_product_items, _apply_price_offset, validate_ozon_product_items


class AutoOldPriceTests(unittest.TestCase):
    def setUp(self):
        config = patch('services.price_policy._get_pricing_config', return_value={'old_price_ratio': 1.2})
        config.start(); self.addCleanup(config.stop)
        currency = patch('services.publish_service._get_store_currency', return_value='CNY')
        currency.start(); self.addCleanup(currency.stop)

    def product(self):
        return {'id': 'bag', 'title': 'Bag', 'price': 170, 'oldPrice': 79,
                'weight': 1100, 'length': 440, 'width': 290, 'height': 50,
                'attributes': [], 'images': ['https://example.com/bag.jpg'],
                'skus': [{'skuCode': 'BAG-1', 'price': 170, 'oldPrice': 79},
                         {'skuCode': 'BAG-2', 'price': 200, 'oldPrice': 200}]}

    def test_currency_decimal_rounding_and_invalid_values(self):
        for price, expected in [(170, 204), (188, 225.6), ('190.99', 229.19), ('0.01', 0.02),
                                (0, 0), (-1, 0), ('invalid', 0), ('NaN', 0), ('Infinity', 0)]:
            self.assertEqual(expected, automatic_old_price(price), str(price))
        self.assertEqual(255, automatic_old_price(170, 1.5))
        for ratio in [1, -1, 'invalid', float('inf')]:
            self.assertEqual(204, automatic_old_price(170, ratio))

    def test_split_and_merged_payloads_follow_final_sale_prices(self):
        for mode in ('split', 'merge'):
            product = self.product()
            items = build_ozon_product_items(product, publish_mode=mode)
            self.assertEqual('204.0', items[0]['old_price'])
            sources = [source for item in items for source in item['sources']]
            self.assertEqual([204, 240], [float(source['old_price']) for source in sources])
            self.assertFalse(any('划线价' in warning for warning in validate_ozon_product_items(product, items)['warnings']))

    def test_manual_mode_preserves_entered_values_and_auto_recalculates_after_offsets(self):
        product = self.product(); product.update(oldPriceMode='manual', oldPrice=200)
        product['skus'][0]['oldPrice'] = 200
        items = build_ozon_product_items(product, publish_mode='split')
        self.assertEqual(200, float(items[0]['old_price']))
        self.assertFalse(any('划线价' in warning for warning in validate_ozon_product_items(product, items)['warnings']))
        product = _apply_price_offset(self.product(), 50)
        items = build_ozon_product_items(product, publish_mode='split')
        self.assertEqual([264, 300], [float(item['old_price']) for item in items])


if __name__ == '__main__':
    unittest.main()
