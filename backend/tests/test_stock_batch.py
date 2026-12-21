"""Multi-SKU submissions must not repeat network reads for every SKU."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services import online_stock_service as stock
from services.ozon_api import OzonAPIError


class StockBatchTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{'offerId': f'offer-{i}', 'productId': str(100 + i),
                      'warehouseId': '202', 'name': '陆运', 'requested': 10} for i in range(4)]
        self.write = self.mock('services.ozon_api._call_ozon_api', return_value={'result': [
            {'offer_id': row['offerId'], 'warehouse_id': 202, 'updated': True} for row in self.rows]})
        self.read = self.mock('services.online_stock_service.get_product_stocks', return_value={
            row['offerId']: {'present': 10, 'warehouses': [{'warehouse_id': 202, 'present': 10}]}
            for row in self.rows})
        self.info = self.mock('services.online_stock_service.get_product_info_list', return_value=[
            {'id': row['productId'], 'offer_id': row['offerId'], 'sku': 9000 + i} for i, row in enumerate(self.rows)])
        self.warehouse = self.mock('services.online_stock_service._call_ozon_api', return_value={
            'products': [{'sku': 9000 + i, 'warehouse_id': 202, 'free_stock': 10} for i in range(4)]})

    def mock(self, target, **kwargs):
        mocker = patch(target, **kwargs)
        value = mocker.start()
        self.addCleanup(mocker.stop)
        return value

    def submit(self):
        return stock.submit_stock_batch(self.rows, 'client', 'key')

    def test_four_skus_use_one_write_and_one_read(self):
        results = self.submit()
        self.assertEqual(['verified'] * 4, [row['status'] for row in results])
        self.write.assert_called_once()
        endpoint, body, client, key = self.write.call_args.args
        self.assertEqual('/v2/products/stocks', endpoint)
        self.assertEqual(('client', 'key'), (client, key))
        self.assertEqual(4, len(body['stocks']))
        self.assertTrue(all(row['warehouse_id'] == 202 and row['stock'] == 10 for row in body['stocks']))
        self.read.assert_called_once()
        self.info.assert_not_called()
        self.warehouse.assert_not_called()

    def test_missing_warehouse_ids_use_one_batched_detail_and_warehouse_read(self):
        self.read.return_value = {row['offerId']: {'present': 10, 'warehouses': []} for row in self.rows}
        self.assertTrue(all(row['status'] == 'verified' for row in self.submit()))
        self.write.assert_called_once()
        self.read.assert_called_once()
        self.info.assert_called_once()
        self.warehouse.assert_called_once()
        self.assertEqual([9000, 9001, 9002, 9003], self.warehouse.call_args.args[1]['sku'])

    def test_partial_rejection_keeps_other_skus_and_does_not_verify_rejected_row(self):
        self.write.return_value['result'][1].update(updated=False, errors=['blocked'])
        results = {row['offerId']: row for row in self.submit()}
        self.assertEqual('failed', results['offer-1']['status'])
        self.assertIn('blocked', results['offer-1']['message'])
        self.assertTrue(all(results[f'offer-{i}']['status'] == 'verified' for i in (0, 2, 3)))
        self.assertNotIn('offer-1', self.read.call_args.kwargs['offer_ids'])

    def test_another_warehouse_and_missing_acknowledgements_never_imply_success(self):
        self.write.return_value = {'result': []}
        self.read.return_value = {row['offerId']: {'present': 10, 'warehouses': [{'warehouse_id': 101, 'present': 10}]}
                                  for row in self.rows}
        self.warehouse.return_value = {'products': []}
        results = self.submit()
        self.assertTrue(all(row['status'] == 'submitted' and row['actual'] is None for row in results))
        self.assertTrue(all(not row['acknowledged'] for row in results))

    def test_readback_timeout_preserves_accepted_requests_for_later_confirmation(self):
        self.read.side_effect = OzonAPIError('Ozon API 请求超时')
        results = self.submit()
        self.assertTrue(all(row['status'] == 'submitted' and row['acknowledged'] for row in results))
        self.assertTrue(all('回读未完成' in row['message'] for row in results))
        self.read.side_effect = None
        verified = stock.verify_stock_batch(results, 'client', 'key')
        self.assertTrue(all(row['status'] == 'verified' for row in verified))
        self.write.assert_called_once()

    def test_write_timeout_is_uncertain_and_readback_can_confirm_without_rewrite(self):
        self.write.side_effect = OzonAPIError('Ozon API 请求超时')
        results = self.submit()
        self.assertTrue(all(row['status'] == 'submitted' and row['requestUncertain'] for row in results))
        self.assertTrue(all(not row['retryable'] for row in results))
        verified = stock.verify_stock_batch(results, 'client', 'key')
        self.assertTrue(all(row['status'] == 'verified' for row in verified))
        self.write.assert_called_once()

    def test_creation_rejection_is_retained_per_sku_for_deferred_recovery(self):
        self.write.return_value = {'result': [{'offer_id': row['offerId'], 'warehouse_id': 202,
            'updated': False, 'errors': [{'code': 'PRODUCT_IS_NOT_CREATED', 'message': 'Product is not created'}]}
            for row in self.rows]}
        results = self.submit()
        self.assertEqual(4, len(results))
        self.assertTrue(all(row['status'] == 'failed' and row['retryable'] for row in results))
        self.read.assert_not_called()

    def test_fallback_failure_does_not_discard_confirmed_rows_from_same_batch(self):
        self.read.return_value = {row['offerId']: {'present': 10, 'warehouses': []} for row in self.rows}
        self.read.return_value['offer-0']['warehouses'] = [{'warehouse_id': 202, 'present': 10}]
        self.info.side_effect = OzonAPIError('商品信息查询超时')
        results = {row['offerId']: row for row in self.submit()}
        self.assertEqual(('verified', 10), (results['offer-0']['status'], results['offer-0']['actual']))
        self.assertTrue(all(results[f'offer-{i}']['status'] == 'submitted' for i in (1, 2, 3)))
        self.write.assert_called_once()

    def test_201_skus_keep_chunk_boundaries_and_each_sku_result(self):
        self.rows = [{'offerId': f'offer-{i}', 'productId': str(100 + i),
                      'warehouseId': '202', 'name': '陆运', 'requested': i} for i in range(201)]
        self.write.side_effect = lambda endpoint, body, *args: {'result': [
            {'offer_id': row['offer_id'], 'warehouse_id': 202, 'updated': True} for row in body['stocks']]}
        self.read.return_value = {row['offerId']: {'present': row['requested'],
            'warehouses': [{'warehouse_id': 202, 'present': row['requested']}]} for row in self.rows}
        results = self.submit()
        self.assertEqual([100, 100, 1], [len(call.args[1]['stocks']) for call in self.write.call_args_list])
        self.assertEqual(201, len(results))
        self.assertEqual(201, len({row['offerId'] for row in results}))
        self.assertTrue(all(row['status'] == 'verified' and row['actual'] == row['requested'] for row in results))


if __name__ == '__main__':
    unittest.main()
