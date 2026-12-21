"""SKU 行删除的持久化回归测试

背景：编辑页删除一行规格组合后，只移除 DOM 行的话，下一次重绘或重新打开商品
时会被规格笛卡尔积重新生成。前端把删除过的组合指纹写到 product.deletedSkuCombos，
这里保证后端更新接口不会把这个字段丢掉。
"""
import os
import sys
import unittest


BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from routes.product_routes import ALLOWED_UPDATE_FIELDS


class SkuDeletionPersistenceTests(unittest.TestCase):
    def test_deleted_sku_combos_survive_product_update(self):
        self.assertIn('deletedSkuCombos', ALLOWED_UPDATE_FIELDS)

    def test_sku_row_fields_are_still_updatable(self):
        for field in ('skus', 'skuAttrs', 'skuList'):
            self.assertIn(field, ALLOWED_UPDATE_FIELDS)

    def test_sku_editor_switches_survive_product_update(self):
        for field in ('skuColorSamplesEnabled', 'skuIndividualTitles'):
            self.assertIn(field, ALLOWED_UPDATE_FIELDS)

    def test_plain_description_is_saved_separately_from_rich_content(self):
        self.assertIn('plainDescription', ALLOWED_UPDATE_FIELDS)


if __name__ == '__main__':
    unittest.main()
