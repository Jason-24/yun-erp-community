"""Warehouse selection, independent stock writes and honest readback; no live DB/API."""
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from flask import Flask
import db
from models.online_product import OnlineProduct
from models import online_product_editor as cache
from routes.online_product_routes import online_product_bp
from services.ozon_api import OzonAPIError
from models import store_warehouse


class WarehouseStockTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.path.dirname(__file__))
        self.addCleanup(temporary.cleanup)
        database = patch.object(db, 'DB_PATH', os.path.join(temporary.name, 'test.db'))
        database.start(); self.addCleanup(database.stop)
        db.init_db()
        db.execute("INSERT INTO stores (id,store_id,alias,auth_status) VALUES (4,'shop-4','店铺四','active')")
        self.item = OnlineProduct.upsert({'ozon_product_id': '123', 'ozon_offer_id': 'offer-1',
                                         'sku': 'offer-1', 'title': '商品', 'stock': 0, 'store_id': 4})
        self.id = self.item['id']
        self.url = f'/api/online-products/{self.id}'
        self.product = {'title': '未保存修改', 'stockUpdateRequested': True, 'stockWarehouseId': '202',
                        'skus': [{'skuCode': 'offer-1', 'stock': 10}]}
        cache.save_snapshot(self.id, {'title': '原版本'})
        cache.save_draft(self.id, self.product, task_id=456)
        app = Flask(__name__); app.register_blueprint(online_product_bp, url_prefix='/api')
        self.client = app.test_client()
        self.mock('routes.online_product_routes._get_store_info', ('cid', 'key', '店铺', 4))
        self.warehouses = self.mock('services.online_stock_service.get_warehouses', [
            {'warehouse_id': 101, 'name': '陆运（25-30天）', 'status': 'created'},
            {'warehouse_id': 202, 'name': '标准（15-20天）', 'status': 'created'}])
        self.write = self.mock('services.online_stock_service.update_stocks', {'stocks': [{'offer_id': 'offer-1', 'updated': True}]})
        self.readback = self.mock('services.online_stock_service.get_product_stocks', {'offer-1': {'present': 10,
                                                 'warehouses': [{'warehouse_id': 202, 'present': 10}]}})
        self.info = self.mock('services.online_stock_service.get_product_info', {'sku': 9001})
        self.warehouse_read = self.mock('services.online_stock_service._call_ozon_api', {'products': [], 'has_next': False})
        self.mock('routes.online_product_routes.preprocess_images_for_publish', (True, []))
        self.mock('routes.online_product_routes.build_ozon_product_items', [{'offer_id': 'offer-1'}])
        self.content = self.mock('routes.online_product_routes.import_products', {'result': {'task_id': 789}})

    def mock(self, target, value):
        mocker = patch(target, return_value=value)
        result = mocker.start(); self.addCleanup(mocker.stop); return result

    def put_stock(self, **overrides):
        return self.client.put(self.url + '/stock', json={'stock': 10, 'warehouseId': '202', **overrides})

    def test_warehouse_options_are_store_scoped_read_only_and_refreshable(self):
        response = self.client.get(self.url + '/warehouses?refresh=1')
        self.assertEqual(200, response.status_code)
        self.assertEqual(['101', '202'], [row['warehouseId'] for row in response.json['data']['warehouses']])
        self.warehouses.assert_called_once_with(client_id='cid', api_key='key', force=True)
        self.write.assert_not_called(); self.content.assert_not_called()

    def test_missing_foreign_disabled_warehouse_and_invalid_numbers_never_write(self):
        for warehouse in ('', '999'):
            self.assertEqual(400, self.put_stock(warehouseId=warehouse).status_code)
        for value in ('', None, True, -1, '1.5', 'NaN', 'Infinity'):
            self.assertEqual(400, self.put_stock(stock=value).status_code, value)
        self.warehouses.return_value[1]['is_active'] = False
        self.assertEqual(400, self.put_stock().status_code)
        self.write.assert_not_called()

    def test_explicit_warehouse_writes_once_and_keeps_content_task_and_other_edits(self):
        response = self.put_stock(editorDraft={**self.product, 'title': '当前编辑标题'})
        self.assertEqual(200, response.status_code, response.json)
        self.write.assert_called_once_with([{'offer_id': 'offer-1', 'product_id': '123', 'warehouse_id': 202, 'stock': 10}], client_id='cid', api_key='key', verify_readback=False)
        self.assertEqual('verified', response.json['data']['stockUpdate']['status'])
        self.assertEqual(10, OnlineProduct.find_by_id(self.id)['stock'])
        stored = cache.read(self.id)
        self.assertEqual('456', stored['task_id'])
        self.assertEqual('当前编辑标题', stored['draft']['title'])
        self.assertEqual('202', stored['draft']['stockWarehouseId'])
        self.content.assert_not_called()

    def test_accepted_but_still_zero_is_pending_and_never_fakes_stock_ten(self):
        self.readback.return_value = {'offer-1': {'present': 0, 'warehouses': []}}
        response = self.put_stock()
        self.assertEqual('submitted', response.json['data']['stockUpdate']['status'])
        self.assertEqual(0, OnlineProduct.find_by_id(self.id)['stock'])
        self.assertIn('尚未确认生效', response.json['msg'])

    def test_other_warehouse_stock_cannot_confirm_this_warehouse(self):
        self.readback.return_value = {'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 101, 'present': 10}]}}
        response = self.put_stock()
        self.assertEqual('submitted', response.json['data']['stockUpdate']['status'])
        self.assertIsNone(response.json['data']['stockUpdate']['actual'])

    def test_per_warehouse_endpoint_can_confirm_quantity(self):
        self.readback.return_value = {'offer-1': {'present': 15, 'warehouses': []}}
        self.warehouse_read.return_value = {'products': [{'sku': 9001, 'warehouse_id': 202, 'free_stock': 10}], 'has_next': False}
        result = self.put_stock().json['data']['stockUpdate']
        self.assertEqual(('verified', 10, 15), (result['status'], result['actual'], result['totalPresent']))
        self.warehouse_read.assert_called_once_with('/v2/product/info/stocks-by-warehouse/fbs', {'sku': [9001], 'limit': 1000}, 'cid', 'key')

    def test_zero_stock_is_valid(self):
        self.readback.return_value = {'offer-1': {'present': 0, 'warehouses': []}}
        self.assertEqual('verified', self.put_stock(stock=0).json['data']['stockUpdate']['status'])

    def test_content_import_and_inventory_are_independent_even_when_content_is_unchanged(self):
        response = self.client.put(self.url + '/edit-data', json=self.product)
        self.assertEqual(200, response.status_code, response.json)
        self.assertEqual(789, response.json['data']['taskId'])
        self.assertEqual('verified', response.json['data']['stockUpdate']['status'])
        self.content.assert_called_once(); self.write.assert_called_once()

    def test_partial_inventory_failure_retains_content_task_and_draft(self):
        self.write.side_effect = OzonAPIError('仓库暂时禁止更新', 400)
        response = self.client.put(self.url + '/edit-data', json=self.product)
        self.assertEqual(200, response.status_code)
        self.assertEqual('failed', response.json['data']['stockUpdate']['status'])
        self.assertEqual('789', cache.read(self.id)['task_id'])
        self.assertEqual('未保存修改', cache.read(self.id)['draft']['title'])
        self.assertEqual(0, OnlineProduct.find_by_id(self.id)['stock'])

    def test_rejected_acknowledgement_cannot_claim_success(self):
        self.write.return_value = {'stocks': [{'offer_id': 'offer-1', 'updated': False, 'errors': []}]}
        self.assertEqual('failed', self.put_stock().json['data']['stockUpdate']['status'])
        self.readback.assert_not_called()

    def test_failed_readback_never_reuses_a_previous_confirmation(self):
        self.put_stock()
        self.readback.side_effect = OzonAPIError('库存查询限流', 429)
        response = self.put_stock()
        result = response.json['data']['stockUpdate']
        self.assertEqual('submitted', result['status'])
        self.assertIsNone(result['actual'])
        self.assertIsNone(result['totalPresent'])
        self.assertIn('库存查询限流', result['message'])

    def test_warehouse_validation_precedes_any_content_submission(self):
        response = self.client.put(self.url + '/edit-data', json={**self.product, 'stockWarehouseId': ''})
        self.assertEqual(400, response.status_code)
        self.content.assert_not_called(); self.write.assert_not_called()

    def test_legacy_content_only_request_never_updates_inventory(self):
        self.product.pop('stockUpdateRequested')
        self.assertEqual(200, self.client.put(self.url + '/edit-data', json=self.product).status_code)
        self.write.assert_not_called()

    def test_explicit_single_sync_rechecks_stock_without_resubmission(self):
        self.readback.return_value = {'offer-1': {'present': 0, 'warehouses': []}}
        self.put_stock()
        self.readback.return_value = {'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 202, 'present': 10}]}}
        self.mock('routes.online_product_routes.get_product_info', {'id': 123, 'offer_id': 'offer-1', 'sku': 9001,
                  'stocks': {'stocks': [{'present': 0}]}, 'statuses': {'status': 'price_sent'}})
        self.mock('routes.online_product_routes.get_product_content_ratings', [])
        response = self.client.post(self.url + '/sync')
        self.assertEqual(200, response.status_code, response.json)
        self.assertEqual(10, response.json['data']['stock'])
        self.assertEqual('verified', response.json['data']['ozonDiagnostics']['stockUpdate']['status'])
        self.write.assert_called_once()
        self.assertEqual('456', cache.read(self.id)['task_id'])

    def test_explicit_sync_recovers_failed_request_after_ozon_manual_repair_without_writing(self):
        self.write.side_effect = OzonAPIError('商品尚未创建', 400)
        self.assertEqual('failed', self.put_stock().json['data']['stockUpdate']['status'])
        self.mock('routes.online_product_routes.get_product_info', {'id': 123, 'offer_id': 'offer-1', 'sku': 9001,
                  'stocks': {'stocks': [{'present': 10}]}, 'statuses': {'status': 'price_sent'}})
        self.mock('routes.online_product_routes.get_product_content_ratings', [])
        result = self.client.post(self.url + '/sync').json['data']
        self.assertEqual(10, result['stock'])
        self.assertEqual('verified', result['ozonDiagnostics']['stockUpdate']['status'])
        self.assertEqual('verified', cache.read(self.id)['draft']['stockUpdateResult']['status'])
        self.assertEqual('456', cache.read(self.id)['task_id'])
        self.write.assert_called_once()
        self.content.assert_not_called()

    def test_failed_online_request_stays_failed_when_actual_quantity_still_differs(self):
        self.write.side_effect = OzonAPIError('仓库拒绝', 400)
        self.put_stock()
        self.readback.return_value = {'offer-1': {'present': 7, 'warehouses': [{'warehouse_id': 202, 'present': 7}]}}
        self.mock('routes.online_product_routes.get_product_info', {'id': 123, 'offer_id': 'offer-1', 'sku': 9001,
                  'stocks': {'stocks': [{'present': 7}]}, 'statuses': {'status': 'price_sent'}})
        self.mock('routes.online_product_routes.get_product_content_ratings', [])
        result = self.client.post(self.url + '/sync').json['data']
        self.assertEqual(7, result['stock'])
        self.assertEqual('failed', result['ozonDiagnostics']['stockUpdate']['status'])
        self.assertIn('仓库拒绝', result['ozonDiagnostics']['stockUpdate']['message'])
        self.write.assert_called_once()

    def test_partial_online_failure_can_recover_each_warehouse_by_reading_only(self):
        self.write.side_effect = [OzonAPIError('仓库暂时禁止更新', 400), {'stocks': [
            {'offer_id': 'offer-1', 'warehouse_id': 202, 'updated': True}]}]
        self.readback.return_value = {'offer-1': {'present': 20, 'warehouses': [{'warehouse_id': 202, 'present': 20}]}}
        result = self.client.put(self.url + '/stock', json={'warehouses': [
            {'warehouseId': '101', 'stock': 10}, {'warehouseId': '202', 'stock': 20}]}).json['data']['stockUpdate']
        self.assertEqual('partial', result['status'])
        self.readback.return_value = {'offer-1': {'present': 30, 'warehouses': [
            {'warehouse_id': 101, 'present': 10}, {'warehouse_id': 202, 'present': 20}]}}
        self.mock('routes.online_product_routes.get_product_info', {'id': 123, 'offer_id': 'offer-1', 'sku': 9001,
                  'stocks': {'stocks': [{'present': 30}]}, 'statuses': {'status': 'price_sent'}})
        self.mock('routes.online_product_routes.get_product_content_ratings', [])
        synced = self.client.post(self.url + '/sync').json['data']
        self.assertEqual(30, synced['stock'])
        self.assertEqual('verified', synced['ozonDiagnostics']['stockUpdate']['status'])
        self.assertEqual(['verified', 'verified'], [row['status'] for row in synced['ozonDiagnostics']['stockUpdate']['rows']])
        self.assertEqual(2, self.write.call_count)

    def test_verified_receipt_does_not_overwrite_new_stock_after_sales(self):
        self.put_stock()
        self.readback.reset_mock()
        self.mock('routes.online_product_routes.get_product_info', {'id': 123, 'offer_id': 'offer-1', 'sku': 9001,
                  'stocks': {'stocks': [{'present': 8}]}, 'statuses': {'status': 'price_sent'}})
        self.mock('routes.online_product_routes.get_product_content_ratings', [])
        synced = self.client.post(self.url + '/sync').json['data']
        self.assertEqual(8, synced['stock'], 'sales must not be undone by an old 10-unit receipt')
        self.assertEqual('verified', synced['ozonDiagnostics']['stockUpdate']['status'])
        self.readback.assert_not_called()
        self.write.assert_called_once()

    def test_mixed_warehouses_use_fresh_total_instead_of_old_verified_receipt_total(self):
        from services.online_stock_service import verify_stock_result
        base = {'offerId': 'offer-1', 'productId': '123', 'name': '仓库', 'requested': 10,
                'checkedAt': '2000-01-01T00:00:00+00:00', 'message': 'old receipt'}
        previous = {'status': 'partial', 'rows': [
            {**base, 'warehouseId': '101', 'status': 'failed', 'errors': ['rejected']},
            {**base, 'warehouseId': '202', 'status': 'verified', 'actual': 10, 'totalPresent': 10}]}
        self.readback.return_value = {'offer-1': {'present': 17, 'warehouses': [
            {'warehouse_id': 101, 'present': 7}, {'warehouse_id': 202, 'present': 10}]}}
        result = verify_stock_result(previous, 'cid', 'key')
        self.assertEqual(17, result['totalPresent'])
        self.assertEqual('failed', result['rows'][0]['status'])
        self.assertEqual('verified', result['rows'][1]['status'])
        self.readback.assert_called_once()
        self.write.assert_not_called()


    def test_multiple_warehouses_validate_before_any_write_and_blank_is_unchanged(self):
        response = self.client.put(self.url + '/stock', json={'warehouses': [
            {'warehouseId': '101', 'stock': 10}, {'warehouseId': '999', 'stock': 20}]})
        self.assertEqual(400, response.status_code)
        self.write.assert_not_called()
        response = self.client.put(self.url + '/stock', json={'warehouses': [
            {'warehouseId': '101', 'stock': ''}, {'warehouseId': '202', 'stock': 10}]})
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, self.write.call_count)
        self.assertEqual(202, self.write.call_args.args[0][0]['warehouse_id'])
        self.write.reset_mock()
        self.assertEqual(400, self.client.put(self.url + '/stock', json={'warehouses': [
            {'warehouseId': '101', 'stock': 0}, {'warehouseId': '101', 'stock': 1}]}).status_code)
        self.write.assert_not_called()

    def test_multiple_warehouse_partial_failure_keeps_each_result_and_content_task(self):
        self.write.side_effect = [{'stocks': [{'offer_id': 'offer-1', 'updated': True}]}, OzonAPIError('标准仓库暂时停用', 400)]
        self.readback.return_value = {'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 101, 'present': 10}]}}
        response = self.client.put(self.url + '/stock', json={'warehouses': [
            {'warehouseId': '101', 'stock': 10}, {'warehouseId': '202', 'stock': 20}]})
        result = response.json['data']['stockUpdate']
        self.assertEqual('partial', result['status'])
        self.assertEqual(['verified', 'failed'], [row['status'] for row in result['rows']])
        self.assertEqual(10, OnlineProduct.find_by_id(self.id)['stock'])
        self.assertEqual('456', cache.read(self.id)['task_id'])
        self.assertEqual(2, len(cache.read(self.id)['draft']['warehouseStocks']))

    def test_popup_snapshot_keeps_unknown_separate_from_zero_and_never_writes(self):
        self.readback.return_value = {'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 101, 'present': 10}]}}
        response = self.client.get(self.url + '/warehouse-stocks')
        self.assertEqual(200, response.status_code, response.json)
        result = response.json['data']
        self.assertEqual([10, None], [row['present'] for row in result['warehouses']])
        self.readback.return_value = {'offer-1': {'present': 0, 'warehouses': []}}
        result = self.client.get(self.url + '/warehouse-stocks?refresh=1').json['data']
        self.assertEqual([0, 0], [row['present'] for row in result['warehouses']])
        self.write.assert_not_called(); self.content.assert_not_called()

    def test_warehouse_module_reads_local_data_and_sync_keeps_last_success_on_failure(self):
        db.execute("INSERT INTO stores (id,store_id,alias,auth_status) VALUES (5,'shop-5','店铺五','active')")
        store_warehouse.save(5, [{'warehouseId': '505', 'name': '另一店铺仓库'}])
        self.assertEqual([], self.client.get('/api/warehouses?storeId=4').json['data']['list'])
        self.warehouses.assert_not_called()
        response = self.client.post('/api/warehouses/sync', json={'storeId': '4'})
        self.assertEqual(200, response.status_code, response.json)
        self.assertEqual(['101', '202'], [row['warehouseId'] for row in response.json['data']['list']])
        self.assertEqual('店铺四', response.json['data']['list'][0]['storeName'])
        self.warehouses.side_effect = OzonAPIError('仓库接口限流', 429)
        response = self.client.post('/api/warehouses/sync', json={'storeId': '4'})
        self.assertEqual('failed', response.json['data']['results'][0]['status'])
        self.assertEqual(2, len(response.json['data']['list']))
        self.assertEqual(1, len(self.client.get('/api/warehouses?storeId=5').json['data']['list']))
        self.assertEqual(3, len(self.client.get('/api/warehouses').json['data']['list']))
        self.write.assert_not_called()


if __name__ == '__main__':
    unittest.main()
