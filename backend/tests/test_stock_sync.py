# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""库存同步（仓库数量）回归测试

用户反馈：「填了仓库数量但没同步到 Ozon」。
根因有两处，这里都锁住：
1. ERP 调的是 `/v3/products/update-stocks`，Ozon 上这个地址是 **404**，
   正确接口是 `/v2/products/stocks`，而且必须带 `warehouse_id`。
2. `/v3/product/import` 建品接口根本不接受库存字段，建品后库存恒为 0，
   必须建品成功后再单独推一次库存。
"""
import os
import sys
import unittest
from unittest.mock import patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import services.ozon_api as ozon_api
import services.publish_service as publish_service
from services.ozon_api import (
    OzonAPIError, get_product_stocks, resolve_warehouse_id, update_stocks,
)
from services.publish_service import (
    PublishService, _local_sku_stock_items, push_stock_for_published_product,
)
from models.product import Product, PublishRecord, PublishTask


class UpdateStocksEndpointTests(unittest.TestCase):
    def setUp(self):
        ozon_api._WAREHOUSE_CACHE.clear()

    def _calls(self, stocks_items, warehouse_id=555, readback=None, api_errors=None):
        calls = []

        def fake_call(endpoint, body, client_id=None, api_key=None, skip_rate_limit=False):
            calls.append((endpoint, body))
            if api_errors and endpoint == '/v2/products/stocks':
                return api_errors
            if endpoint == '/v4/product/info/stocks':
                return readback or {'items': []}
            return {'stocks': []}

        with patch.object(ozon_api, '_call_ozon_api', side_effect=fake_call), \
                patch.object(ozon_api, '_get_store_credentials', return_value=('cid', 'key')), \
                patch.object(ozon_api, 'get_warehouses', return_value=[{'warehouse_id': warehouse_id, 'name': 'cel'}]):
            result = update_stocks(stocks_items)
        return calls, result

    def test_uses_v2_products_stocks_with_warehouse_id(self):
        calls, _ = self._calls([{'offer_id': 'A-1', 'stock': 7}],
                               readback={'items': [{'offer_id': 'A-1', 'stocks': [{'warehouse_id': 555, 'present': 7}]}]})

        endpoint, body = calls[0]
        self.assertEqual('/v2/products/stocks', endpoint)
        self.assertEqual([{'offer_id': 'A-1', 'stock': 7, 'warehouse_id': 555}], body['stocks'])

    def test_never_calls_the_dead_v3_endpoint(self):
        calls, _ = self._calls([{'offer_id': 'A-1', 'stock': 1}])
        self.assertNotIn('/v3/products/update-stocks', [c[0] for c in calls])

    def test_present_dict_form_is_accepted(self):
        calls, _ = self._calls([{'offer_id': 'A-1', 'stock': {'present': 12, 'reserved': 3}}],
                               readback={'items': [{'offer_id': 'A-1', 'stocks': [{'present': 12}]}]})
        self.assertEqual(12, calls[0][1]['stocks'][0]['stock'])

    def test_chunks_more_than_hundred_items(self):
        items = [{'offer_id': f'SKU-{i}', 'stock': 1} for i in range(150)]
        readback = {'items': [{'offer_id': f'SKU-{i}', 'stocks': [{'present': 1}]} for i in range(150)]}
        calls = []
        pushes = []

        def fake_call(endpoint, body, client_id=None, api_key=None, skip_rate_limit=False):
            calls.append((endpoint, body))
            if endpoint == '/v2/products/stocks':
                pushes.append(body)
                return {'stocks': []}
            return readback

        with patch.object(ozon_api, '_call_ozon_api', side_effect=fake_call), \
                patch.object(ozon_api, 'get_warehouses', return_value=[{'warehouse_id': 555}]), \
                patch.object(ozon_api, '_get_store_credentials', return_value=('cid', 'key')):
            update_stocks(items, client_id='cid', api_key='key')

        self.assertEqual([100, 50], [len(p['stocks']) for p in pushes])

    def test_no_warehouse_is_a_clear_error(self):
        with patch.object(ozon_api, '_call_ozon_api', return_value={'stocks': []}), \
                patch.object(ozon_api, '_get_store_credentials', return_value=('cid', 'key')), \
                patch.object(ozon_api, 'get_warehouses', return_value=[]):
            with self.assertRaises(OzonAPIError) as ctx:
                update_stocks([{'offer_id': 'A-1', 'stock': 1}])
        self.assertIn('仓库', str(ctx.exception.message))

    def test_env_warehouse_override(self):
        with patch.dict(os.environ, {'OZON_WAREHOUSE_ID': '999'}), \
                patch.object(ozon_api, 'get_warehouses') as fake_list:
            self.assertEqual(999, resolve_warehouse_id(client_id='cid', api_key='key'))
        fake_list.assert_not_called()

    def test_invalid_items_are_rejected(self):
        for bad in ({'stock': 1}, {'offer_id': 'A', 'stock': 'abc'}, {'offer_id': 'A', 'stock': -3}):
            with self.assertRaises(OzonAPIError):
                update_stocks([bad], client_id='cid', api_key='key')

    def test_readback_flags_unknown_offer_id(self):
        # Ozon 对不存在的 offer_id 返回 200 但什么都不改，必须回读才能发现
        _, result = self._calls([{'offer_id': 'GHOST', 'stock': 1}], readback={'items': []})
        self.assertTrue(any('查不到该货号' in e for e in result['errors']), result)

    def test_readback_flags_stock_not_applied(self):
        _, result = self._calls(
            [{'offer_id': 'A-1', 'stock': 5}],
            readback={'items': [{'offer_id': 'A-1', 'stocks': [{'present': 0}]}]},
        )
        self.assertTrue(any('回读仍为 0' in e for e in result['errors']), result)

    def test_readback_parses_offers(self):
        with patch.object(ozon_api, '_call_ozon_api', return_value={'items': [
            {'offer_id': 'A-1', 'stocks': [{'warehouse_id': 1, 'present': 3}, {'warehouse_id': 2, 'present': 4}]},
        ]}):
            summary = get_product_stocks(offer_ids=['A-1'], client_id='cid', api_key='key')
        self.assertEqual(7, summary['A-1']['present'])
        self.assertEqual(2, len(summary['A-1']['warehouses']))

    def test_result_array_acknowledgements_are_preserved(self):
        row = {'offer_id': 'A-1', 'warehouse_id': 555, 'updated': True, 'errors': []}
        _, result = self._calls([{'offer_id': 'A-1', 'stock': 10}],
            api_errors={'result': [row]},
            readback={'items': [{'offer_id': 'A-1', 'stocks': [{'warehouse_id': 555, 'present': 10}]}]})
        self.assertEqual([row], result['stocks'])

    def test_result_array_rejection_is_not_lost(self):
        with self.assertRaisesRegex(OzonAPIError, '库存推送失败'):
            self._calls([{'offer_id': 'A-1', 'stock': 10}], api_errors={'result': [
                {'offer_id': 'A-1', 'updated': False, 'errors': [{'code': 'SKU_NOT_FOUND'}]}]})


class StockItemBuildingTests(unittest.TestCase):
    def test_local_skus_map_to_offer_ids(self):
        product = {'skus': [
            {'offerId': 'A-1', 'stock': 3},
            {'skuCode': 'A-2', 'stock': 0},
            {'offerId': 'A-3', 'stock': '5'},
        ]}
        items = _local_sku_stock_items(product, [{'offer_id': 'A-1', 'product_id': 111}])
        self.assertEqual([{'offer_id': 'A-1', 'stock': 3, 'product_id': 111},
                          {'offer_id': 'A-2', 'stock': 0},
                          {'offer_id': 'A-3', 'stock': 5}], items)

    def test_explicit_zero_stock_is_a_real_update(self):
        self.assertEqual([{'offer_id': 'A-1', 'stock': 0}],
                         _local_sku_stock_items({'skus': [{'offerId': 'A-1', 'stock': 0}]}, []))

    def test_single_offer_falls_back_to_product_stock(self):
        product = {'stock': 4, 'skus': [{'offerId': 'A-1'}]}
        items = _local_sku_stock_items(product, [{'offer_id': 'A-1', 'product_id': 222}])
        self.assertEqual([{'offer_id': 'A-1', 'stock': 4, 'product_id': 222}], items)

    def test_push_never_raises(self):
        with patch('services.publish_inventory_service._get_store_credentials', side_effect=OzonAPIError('boom', 500)):
            result = push_stock_for_published_product({'skus': [{'offerId': 'A-1', 'stock': 2}]},
                                                      [{'offer_id': 'A-1', 'product_id': 1}], 'shop')
        self.assertEqual(0, result['pushed'])
        self.assertEqual(['boom'], result['errors'])


class PublishPushesStockTests(unittest.TestCase):
    def _run_check_status(self, task):
        import_info = {'result': {'items': [
            {'offer_id': 'A-1', 'product_id': 6696973174, 'status': 'imported', 'errors': []},
        ]}}
        updates = []
        with patch.object(publish_service, 'get_import_info', return_value=import_info), \
                patch.object(ozon_api, '_get_store_credentials', return_value=('cid', 'key')), \
                patch.object(Product, 'find_by_id', return_value={'id': 'p1', 'skus': [{'offerId': 'A-1', 'stock': 1}]}), \
                patch.object(Product, 'update'), \
                patch.object(publish_service, '_update_product_for_publish_task'), \
                patch.object(PublishTask, 'find_all', return_value=[]), \
                patch.object(PublishTask, 'find_by_id', return_value=None), \
                patch.object(PublishTask, 'update', side_effect=lambda tid, data: updates.append(data)), \
                patch.object(PublishRecord, 'find_all', return_value=[]), \
                patch.object(PublishRecord, 'create'), \
                patch.object(publish_service, 'push_stock_for_published_product',
                             return_value={'status': 'verified', 'pushed': 1, 'errors': []}) as fake_push:
            result = PublishService.check_status(task)
        return result, updates, fake_push

    def test_stock_pushed_once_after_publish(self):
        result, updates, fake_push = self._run_check_status(
            {'id': 't1', 'productId': 'p1', 'storeId': '9000001', 'ozonTaskId': '777', 'status': 'processing'})
        self.assertEqual('published', result['status'])
        self.assertTrue(fake_push.called)
        self.assertTrue(any(u.get('stockPushed') for u in updates), updates)

    def test_already_pushed_is_not_repeated(self):
        _, updates, fake_push = self._run_check_status(
            {'id': 't1', 'productId': 'p1', 'storeId': '9000001', 'ozonTaskId': '777',
             'status': 'processing', 'stockPushed': True})
        self.assertFalse(fake_push.called)
        self.assertFalse(any(u.get('stockPushed') for u in updates), updates)


if __name__ == '__main__':
    unittest.main()
