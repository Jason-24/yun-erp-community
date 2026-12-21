"""Import skipped + saved stock 10 must still submit and verify warehouse stock."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
import db
from models.product import Product, PublishTask, PublishRecord
from routes.publish_record_routes import publish_record_bp
from services import publish_service as service
from services.publish_inventory_service import stock_snapshot, stock_items


class PublishInventoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.mock('db.DB_PATH', new=os.path.join(temporary.name, 'test.db'))
        db.init_db()
        self.mock('services.publish_service._get_store_currency', return_value='CNY')
        self.mock('services.ozon_api._get_store_credentials', return_value=('shop-client', 'key'))
        self.mock('services.publish_inventory_service._get_store_credentials', return_value=('shop-client', 'key'))
        self.product = Product.create({'title': 'Cart', 'stockWarehouseId': '202',
                                       'skus': [{'skuCode': 'offer-1', 'stock': 10}]})
        self.task = PublishTask.create({'productId': self.product['id'], 'storeId': 'shop',
                                       'status': 'processing', 'ozonTaskId': 'remote',
                                       'stockRequest': stock_snapshot(self.product)})
        self.record = service._sync_publish_record(self.product, self.task)
        self.items = [{'offer_id': 'offer-1', 'product_id': 123, 'status': 'skipped', 'errors': []}]
        self.mock('services.publish_service.get_import_info', return_value={'result': {'items': self.items}})
        self.mock('services.ozon_api.get_product_info_list', return_value=[{
            'id': 123, 'offer_id': 'offer-1', 'sku': 9001, 'errors': [],
            'statuses': {'status': 'price_sent', 'is_created': True,
                         'moderate_status': 'approved', 'validation_status': 'success'},
            'visibility_details': {'has_stock': False}}])
        self.mock('services.online_stock_service.get_warehouses', return_value=[
            {'warehouse_id': 101, 'name': '陆运', 'status': 'created'},
            {'warehouse_id': 202, 'name': '标准', 'status': 'created'}])
        self.write = self.mock('services.online_stock_service.update_stocks', return_value={
            'stocks': [{'offer_id': 'offer-1', 'warehouse_id': 202, 'updated': True}]})
        self.read = self.mock('services.online_stock_service.get_product_stocks', return_value={
            'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 202, 'present': 10}]}})
        self.mock('services.online_stock_service.get_product_info', return_value={'sku': 9001})
        self.mock('services.online_stock_service._call_ozon_api', return_value={
            'products': [{'sku': 9001, 'warehouse_id': 202, 'free_stock': 0}], 'has_next': False})
        self.content = self.mock('services.publish_service.import_products')
        app = Flask(__name__)
        app.register_blueprint(publish_record_bp, url_prefix='/api')
        self.client = app.test_client()
        self.url = f"/api/publish-records/{self.record['id']}"

    def mock(self, target, **kwargs):
        patcher = patch(target, **kwargs)
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def refresh(self):
        return self.client.post(self.url + '/refresh').get_json()

    def test_skipped_content_still_submits_ten_once_and_verifies_selected_warehouse(self):
        result = self.refresh()
        self.assertEqual('published', result['data']['status'], result)
        self.write.assert_called_once_with([{'offer_id': 'offer-1', 'product_id': '123',
                                            'warehouse_id': 202, 'stock': 10}],
                                           client_id='shop-client', api_key='key', verify_readback=False)
        self.assertTrue(PublishTask.find_by_id(self.task['id'])['stockPushed'])
        self.assertEqual('verified', result['data']['stockPush']['status'])
        self.assertIn('10 件', result['msg'])
        self.assertNotIn('当前无库存', result['msg'])
        self.refresh()
        self.write.assert_called_once()
        self.content.assert_not_called()

    def test_pending_readback_is_attention_and_later_refresh_does_not_resubmit(self):
        self.read.return_value = {'offer-1': {'present': 0, 'warehouses': [{'warehouse_id': 202, 'present': 0}]}}
        result = self.refresh()
        self.assertEqual('published_with_errors', result['data']['status'])
        self.assertFalse(PublishTask.find_by_id(self.task['id'])['stockPushed'])
        self.assertEqual('submitted', result['data']['stockPush']['status'])
        self.read.return_value = {'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 202, 'present': 10}]}}
        result = self.refresh()
        self.assertEqual('verified', result['data']['stockPush']['status'])
        self.assertEqual('published', result['data']['status'])
        self.write.assert_called_once()

    def test_legacy_failed_write_recovers_from_manual_ozon_fix_by_reading_only(self):
        self.write.return_value = {'stocks': [{'offer_id': 'offer-1', 'updated': False,
                                               'errors': [{'code': 'PRODUCT_IS_NOT_CREATED'}]}]}
        self.refresh()
        self.assertEqual('failed', PublishTask.find_by_id(self.task['id'])['stockPush']['status'])
        result = self.refresh()
        self.assertEqual('verified', result['data']['stockPush']['status'])
        self.assertEqual('published', result['data']['status'])
        self.assertTrue(PublishTask.find_by_id(self.task['id'])['stockPushed'])
        self.write.assert_called_once()

    def test_creation_rejection_retries_only_when_ready_and_readback_is_zero(self):
        from services.publish_inventory_service import recheck_inventory
        row = {'offerId': 'offer-1', 'productId': '123', 'warehouseId': '202', 'name': '标准',
               'requested': 10, 'status': 'failed', 'retryable': True, 'errors': ['PRODUCT_IS_NOT_CREATED']}
        self.read.return_value = {'offer-1': {'present': 0, 'warehouses': [{'warehouse_id': 202, 'present': 0}]}}
        ready = [{'id': 123, 'offer_id': 'offer-1', 'statuses': {'is_created': True,
            'moderate_status': 'approved', 'validation_status': 'success'},
            'visibility_details': {'has_stock': False}, 'errors': []}]
        with patch('services.publish_inventory_service.get_product_info_list', return_value=ready):
            result = recheck_inventory({'rows': [row]}, 'shop', allow_write=True)
        self.write.assert_called_once()
        self.assertEqual(1, result['rows'][0]['retryCount'])
        self.assertEqual('submitted', result['status'])
        # An accepted write with delayed readback is never resubmitted.
        recheck_inventory(result, 'shop', allow_write=True)
        self.write.assert_called_once()

    def test_readonly_check_or_nonzero_external_stock_never_retries_rejected_write(self):
        from services.publish_inventory_service import recheck_inventory
        row = {'offerId': 'offer-1', 'productId': '123', 'warehouseId': '202', 'name': '标准',
               'requested': 10, 'status': 'failed', 'retryable': True, 'errors': ['PRODUCT_IS_NOT_CREATED']}
        for actual, allow_write in ((0, False), (7, True)):
            self.read.return_value = {'offer-1': {'present': actual, 'warehouses': [{'warehouse_id': 202, 'present': actual}]}}
            result = recheck_inventory({'rows': [row]}, 'shop', allow_write=allow_write)
            self.assertEqual('failed', result['status'])
        self.write.assert_not_called()

    def test_unready_card_and_retry_limit_do_not_write(self):
        from services.publish_inventory_service import recheck_inventory
        row = {'offerId': 'offer-1', 'productId': '123', 'warehouseId': '202', 'name': '标准',
               'requested': 10, 'status': 'failed', 'retryable': True, 'errors': ['PRODUCT_IS_NOT_CREATED']}
        self.read.return_value = {'offer-1': {'present': 0, 'warehouses': [{'warehouse_id': 202, 'present': 0}]}}
        with patch('services.publish_inventory_service.get_product_info_list', return_value=[{
                'id': 123, 'offer_id': 'offer-1', 'statuses': {'is_created': False, 'moderate_status': 'pending'}}]):
            recheck_inventory({'rows': [row]}, 'shop', allow_write=True)
        recheck_inventory({'rows': [{**row, 'retryCount': 3}]}, 'shop', allow_write=True)
        recheck_inventory({'rows': [{**row, 'nextRetryAt': '2999-01-01T00:00:00+00:00'}]}, 'shop', allow_write=True)
        self.write.assert_not_called()

    def test_persistent_creation_rejection_stops_after_three_retries(self):
        from services.publish_inventory_service import recheck_inventory
        row = {'offerId': 'offer-1', 'productId': '123', 'warehouseId': '202', 'name': '标准',
               'requested': 10, 'status': 'failed', 'retryable': True, 'errors': ['PRODUCT_IS_NOT_CREATED']}
        self.read.return_value = {'offer-1': {'present': 0, 'warehouses': [{'warehouse_id': 202, 'present': 0}]}}
        self.write.return_value = {'stocks': [{'offer_id': 'offer-1', 'updated': False,
                                               'errors': [{'code': 'PRODUCT_IS_NOT_CREATED'}]}]}
        ready = [{'id': 123, 'offer_id': 'offer-1', 'statuses': {'is_created': True,
            'moderate_status': 'approved', 'validation_status': 'success'},
            'visibility_details': {'has_stock': False}, 'errors': []}]
        previous = {'rows': [row]}
        with patch('services.publish_inventory_service.get_product_info_list', return_value=ready):
            for count in range(1, 4):
                previous = recheck_inventory(previous, 'shop', allow_write=True)
                self.assertEqual(count, previous['rows'][0]['retryCount'])
                # A restart/manual refresh inside the persisted cooldown cannot write.
                recheck_inventory(previous, 'shop', allow_write=True)
                self.assertEqual(count, self.write.call_count)
                previous['rows'][0]['nextRetryAt'] = '2000-01-01T00:00:00+00:00'
            recheck_inventory(previous, 'shop', allow_write=True)
        self.assertEqual(3, self.write.call_count)
        self.assertFalse(previous['rows'][0]['retryable'])

    def test_rejected_ack_is_not_success_and_not_automatically_rewritten(self):
        for rows in ([{'offer_id': 'offer-1', 'updated': False, 'errors': []}],):
            with self.subTest(rows=rows):
                PublishTask.update(self.task['id'], {'stockPush': None, 'stockPushed': False})
                self.write.return_value = {'stocks': rows}
                result = self.refresh()
                self.assertEqual('failed', result['data']['stockPush']['status'])
                self.assertEqual('published_with_errors', result['data']['status'])
                self.assertFalse(PublishTask.find_by_id(self.task['id'])['stockPushed'])
                count = self.write.call_count
                self.refresh()
                self.assertEqual(count, self.write.call_count)

    def test_missing_ack_is_resolved_by_actual_warehouse_readback_not_assumed_success(self):
        self.write.return_value = {'stocks': []}
        self.read.return_value = {'offer-1': {'present': 0, 'warehouses': [{'warehouse_id': 202, 'present': 0}]}}
        result = self.refresh()
        self.assertEqual('submitted', result['data']['stockPush']['status'])
        self.assertEqual('published_with_errors', result['data']['status'])
        self.read.return_value = {'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 202, 'present': 10}]}}
        result = self.refresh()
        self.assertEqual('verified', result['data']['stockPush']['status'])
        self.assertEqual('published', result['data']['status'])
        self.write.assert_called_once()

    def test_stock_in_another_warehouse_is_not_confirmation(self):
        self.read.return_value = {'offer-1': {'present': 10, 'warehouses': [{'warehouse_id': 101, 'present': 10}]}}
        result = self.refresh()
        self.assertEqual('submitted', result['data']['stockPush']['status'])
        self.assertEqual(0, result['data']['stockPush']['rows'][0]['actual'])

    def test_explicit_zero_is_submitted_and_never_falls_back_to_old_product_stock(self):
        source = {'stock': 50, 'stockWarehouseId': '202', 'skus': [{'skuCode': 'offer-1', 'stock': 0}]}
        PublishTask.update(self.task['id'], {'stockRequest': source})
        self.read.return_value = {'offer-1': {'present': 0, 'warehouses': [{'warehouse_id': 202, 'present': 0}]}}
        result = self.refresh()
        self.assertEqual(0, self.write.call_args.args[0][0]['stock'])
        self.assertEqual('verified', result['data']['stockPush']['status'])

    def test_quantity_is_submission_snapshot_not_a_later_edit(self):
        Product.update(self.product['id'], {'skus': [{'skuCode': 'offer-1', 'stock': 20}]})
        self.refresh()
        self.assertEqual(10, self.write.call_args.args[0][0]['stock'])

    def test_multiple_warehouses_without_selection_do_not_write(self):
        source = stock_snapshot(self.product)
        source.pop('stockWarehouseId')
        PublishTask.update(self.task['id'], {'stockRequest': source})
        with patch.dict(os.environ, {'OZON_WAREHOUSE_ID': ''}):
            result = self.refresh()
        self.assertEqual('published_with_errors', result['data']['status'])
        self.assertIn('选择目标仓库', result['msg'])
        self.write.assert_not_called()

    def test_manual_inventory_action_repairs_legacy_skipped_task_without_reimporting(self):
        PublishTask.update(self.task['id'], {'stockRequest': None, 'stockPushed': True,
                                            'stockPush': {'pushed': 0, 'errors': [], 'skipped': 'old zero'}})
        result = self.client.post(self.url + '/stock', json={'warehouseId': '202'}).get_json()
        self.assertEqual(200, result['code'], result)
        self.assertEqual('verified', result['data']['stockPush']['status'])
        self.assertEqual('verified', self.client.get(self.url).get_json()['data']['stockPush']['status'])
        self.write.assert_called_once()
        self.content.assert_not_called()

    def test_preview_and_normal_list_reads_do_not_write_inventory(self):
        preview = self.client.get(self.url + '/stock').get_json()
        self.assertEqual(10, preview['data']['items'][0]['stock'])
        self.client.get('/api/publish-records')
        self.write.assert_not_called()
        self.content.assert_not_called()

    def test_missing_warehouse_and_stale_preview_are_rejected_before_any_write(self):
        self.assertEqual(400, self.client.post(self.url + '/stock', json={}).status_code)
        self.assertEqual(400, self.client.post(self.url + '/stock', json={
            'warehouseId': '202', 'taskId': 'old-task'}).status_code)
        self.write.assert_not_called()

    def test_manual_selected_warehouse_does_not_first_submit_to_old_task_warehouse(self):
        snapshot = stock_snapshot(self.product)
        snapshot['stockWarehouseId'] = '101'
        PublishTask.update(self.task['id'], {'stockRequest': snapshot})
        result = self.client.post(self.url + '/stock', json={'warehouseId': '202'}).get_json()
        self.assertEqual(200, result['code'], result)
        self.write.assert_called_once()
        self.assertEqual(202, self.write.call_args.args[0][0]['warehouse_id'])

    def test_modal_edited_quantity_is_submitted_and_saved_instead_of_old_ten(self):
        self.read.return_value = {'offer-1': {'present': 25, 'warehouses': [{'warehouse_id': 202, 'present': 25}]}}
        result = self.client.post(self.url + '/stock', json={'warehouseId': '202',
            'stocks': [{'offer_id': 'offer-1', 'stock': 25}]}).get_json()
        self.assertEqual(200, result['code'], result)
        self.assertEqual(25, self.write.call_args.args[0][0]['stock'])
        self.assertEqual('verified', result['data']['stockPush']['status'])
        self.assertEqual(25, Product.find_by_id(self.product['id'])['skus'][0]['stock'])
        self.assertNotIn('当前无库存', result['data']['record']['checkMessage'])
        self.assertEqual(25, self.client.get(self.url + '/stock').get_json()['data']['items'][0]['stock'])
        self.assertTrue(result['data']['productUpdatedAt'])
        self.content.assert_not_called()
        service.get_import_info.assert_called_once()
        self.read.assert_called_once()

    def test_manual_submit_does_not_read_previous_pending_stock_before_new_write(self):
        self.refresh()
        previous = PublishTask.find_by_id(self.task['id'])['stockPush']
        previous['status'] = previous['rows'][0]['status'] = 'submitted'
        PublishTask.update(self.task['id'], {'stockPush': previous})
        self.read.reset_mock()
        service.get_import_info.reset_mock()
        result = self.client.post(self.url + '/stock', json={'warehouseId': '202',
            'stocks': [{'offer_id': 'offer-1', 'stock': 10}]}).get_json()
        self.assertEqual(200, result['code'], result)
        self.read.assert_called_once()
        service.get_import_info.assert_called_once()

    def test_modal_zero_is_editable_and_submitted(self):
        self.read.return_value = {'offer-1': {'present': 0, 'warehouses': [{'warehouse_id': 202, 'present': 0}]}}
        result = self.client.post(self.url + '/stock', json={'warehouseId': '202',
            'stocks': [{'offer_id': 'offer-1', 'stock': 0}]}).get_json()
        self.assertEqual(200, result['code'], result)
        self.assertEqual(0, self.write.call_args.args[0][0]['stock'])
        self.assertEqual(0, Product.find_by_id(self.product['id'])['skus'][0]['stock'])

    def test_modal_invalid_blank_unknown_and_duplicate_rows_never_write(self):
        rows = [[{'offer_id': 'offer-1', 'stock': quantity}]
                for quantity in (-1, '2.5', 'NaN', True, '', None)]
        rows += [[{'offer_id': 'foreign-offer', 'stock': 5}], [],
                 [{'offer_id': 'offer-1', 'stock': 2}, {'offer_id': 'offer-1', 'stock': 3}]]
        for stocks in rows:
            with self.subTest(stocks=stocks):
                response = self.client.post(self.url + '/stock', json={'warehouseId': '202', 'stocks': stocks})
                self.assertEqual(400, response.status_code, response.get_json())
        self.write.assert_not_called()

    def test_modal_unfilled_sku_is_unchanged_and_other_sku_fields_are_preserved(self):
        Product.update(self.product['id'], {'skus': [
            {'skuCode': 'offer-1', 'stock': 10, 'price': 99, 'images': ['keep.jpg']},
            {'skuCode': 'offer-2', 'stock': 20}]})
        self.items.append({'offer_id': 'offer-2', 'product_id': 124, 'status': 'skipped', 'errors': []})
        self.mock('services.ozon_api.get_product_info_list', return_value=[{
            'id': pid, 'offer_id': offer, 'sku': 9001 + index, 'errors': [],
            'statuses': {'status': 'price_sent', 'is_created': True, 'moderate_status': 'approved',
                         'validation_status': 'success'}, 'visibility_details': {'has_stock': True}}
            for index, (offer, pid) in enumerate([('offer-1', 123), ('offer-2', 124)])])
        result = self.client.post(self.url + '/stock', json={'warehouseId': '202', 'stocks': [
            {'offer_id': 'offer-1', 'stock': 15}, {'offer_id': 'offer-2', 'stock': ''}]}).get_json()
        self.assertEqual(200, result['code'], result)
        self.write.assert_called_once()
        self.assertEqual(15, self.write.call_args.args[0][0]['stock'])
        saved = Product.find_by_id(self.product['id'])['skus']
        self.assertEqual((15, 20), (saved[0]['stock'], saved[1]['stock']))
        self.assertEqual((99, ['keep.jpg']), (saved[0]['price'], saved[0]['images']))

    def test_modal_can_fill_a_previously_unset_quantity(self):
        Product.update(self.product['id'], {'skus': [{'skuCode': 'offer-1', 'stock': None}]})
        preview = self.client.get(self.url + '/stock').get_json()
        self.assertEqual('', preview['data']['items'][0]['stock'])
        result = self.client.post(self.url + '/stock', json={'warehouseId': '202',
            'stocks': [{'offer_id': 'offer-1', 'stock': 10}]}).get_json()
        self.assertEqual(200, result['code'], result)
        self.assertEqual(10, self.write.call_args.args[0][0]['stock'])

    def test_concurrent_checks_only_submit_inventory_once(self):
        entered, release = threading.Event(), threading.Event()
        def write(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Test did not release inventory submission')
            return {'stocks': [{'offer_id': 'offer-1', 'warehouse_id': 202, 'updated': True}]}
        self.write.side_effect = write
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(service.sync_publish_inventory, self.task, self.product, self.items, True)
            try:
                self.assertTrue(entered.wait(5))
                second = executor.submit(service.sync_publish_inventory, self.task, self.product, self.items, True)
            finally:
                release.set()
            self.assertEqual('verified', first.result(timeout=5)['status'])
            self.assertEqual('verified', second.result(timeout=5)['status'])
        self.write.assert_called_once()

    def test_invalid_quantities_are_rejected_instead_of_truncated(self):
        for raw in (-1, '2.5', 'Infinity', 'NaN', True):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                stock_items({'skus': [{'skuCode': 'A', 'stock': raw}]}, [])


if __name__ == '__main__':
    unittest.main()
