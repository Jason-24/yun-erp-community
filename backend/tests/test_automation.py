"""Local-only regression tests for polling, price rules and private message state."""
from datetime import datetime, timedelta, timezone
import secrets
import unittest
from unittest.mock import patch

import test_operations_workspace as fixtures
import db
from models.account import Store
from models.product import Product, PublishRecord, PublishTask
from models.online_product import OnlineProduct
from services import order_auto_sync as auto, scheduler_service as scheduler
from services.online_price import verify_before_write
from services.ozon_api import OzonAPIError
from services.orders import sync_lock, WindowTooLarge


class AutomationTests(unittest.TestCase):
    login = fixtures.WorkspaceTests.login
    synchronize = fixtures.WorkspaceTests.synchronize

    def setUp(self):
        fixtures.WorkspaceTests.setUp(self)
        self.pk = self.shop['id']
        self.day = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
        self.path = '/api/orders/auto-sync'
        self.rule = '/api/online-products/price-limits'
        self.item = self.product(self.pk, 'cup')
        self.price = '/api/online-products/'+self.item['id']+'/price'

    def product(self, store, offer):
        return OnlineProduct.upsert(dict(store_id=store, ozon_product_id='1', ozon_offer_id=offer,
                                         price=100, title=offer, status='onsale', stock=2))

    def configure(self, schemes):
        result = self.client.put(self.path, json=dict(storeId=self.pk, schemes=schemes))
        self.assertEqual(200, result.status_code, result.json)
        return result.json['data']

    def plans(self):
        return self.client.get(self.path+'?storeId='+str(self.pk)).json['data']['plans']

    def test_default_off_overlap_first_failure_and_catchup(self):
        self.assertFalse(scheduler.JOB_REGISTRY['orders_sync']['default_enabled'])
        self.assertEqual('skipped',auto.run(self.day)['status'])
        self.assertFalse(self.configure(['FBS'])['running'])
        response = {'result':dict(postings=[self.posting],has_next=False)}
        with patch('services.orders._call_ozon_api',return_value=response) as api:
            self.assertEqual('success',auto.run(self.day)['status'])
            self.assertEqual('2026-11-13T12:00:00.000Z',api.call_args.args[1]['filter']['since'])
            auto.run(self.day+timedelta(minutes=15))
            self.assertEqual('2026-11-20T11:45:00.000Z',api.call_args.args[1]['filter']['since'])
            self.assertEqual(1,self.client.get('/api/orders').json['data']['total'])
            before = self.plans()[1]['through']
            api.side_effect = OzonAPIError('private-upstream-body',429)
            with self.assertRaises(RuntimeError):
                auto.run(self.day+timedelta(minutes=30))
            self.assertEqual(before,self.plans()[1]['through'])
            messages = self.client.get('/api/messages?kind=sync').json['data']
            self.assertEqual(1,messages['total'])
            self.assertNotIn('private-upstream-body',str(messages))
            api.side_effect = None
            api.reset_mock()
            auto.run(self.day+timedelta(days=16))
            self.assertGreaterEqual(api.call_count,3)
            self.assertEqual('2026-12-06T12:00:00.000Z',self.plans()[1]['through'])
            self.assertEqual(0,self.client.get('/api/messages?kind=sync').json['data']['total'])
            self.configure([])
            self.assertEqual('skipped',auto.run(self.day)['status'])

    def test_parallel_schemes_failure_isolation_busy_lock_and_plan_removal(self):
        self.configure(['FBS','FBO'])
        with sync_lock, patch('services.orders._call_ozon_api') as api:
            self.assertEqual('skipped',auto.run(self.day)['status'])
            api.assert_not_called()
        with patch('services.orders._call_ozon_api',side_effect=[
                {'result':[dict(self.posting,posting_number='fbo')]},OzonAPIError('blocked',429)]):
            with self.assertRaises(RuntimeError):
                auto.run(self.day)
        self.assertEqual(1, self.client.get('/api/orders').json['data']['total'])
        self.assertTrue(self.plans()[0]['through'])
        self.assertIsNone(self.plans()[1]['through'])
        self.configure(['FBS'])
        def remove(*args):
            auto.configure(self.shop,[])
            return {'result':dict(postings=[self.posting],has_next=False)}
        with patch('services.orders._call_ozon_api',side_effect=remove):
            self.assertEqual('skipped',auto.run(self.day)['status'])
        self.assertEqual(1, self.client.get('/api/orders').json['data']['total'])

    def test_large_windows_are_split_and_failed_subwindows_repeat_safely(self):
        self.configure(['FBO'])
        with patch('services.order_auto_sync.synchronize',side_effect=[WindowTooLarge(),2,3]) as sync:
            result = auto.run(self.day)
        self.assertEqual('success', result['status'])
        self.assertEqual(5, self.plans()[0]['last_count'])
        self.assertEqual(sync.call_args_list[1].args[4],sync.call_args_list[2].args[3])
        before = self.plans()[0]['through']
        with patch('services.order_auto_sync.synchronize',side_effect=[WindowTooLarge(),2,OzonAPIError('busy',429)]):
            with self.assertRaises(RuntimeError):
                auto.run(self.day+timedelta(minutes=15))
        self.assertEqual(before, self.plans()[0]['through'])

    def test_registered_job_logs_results_and_rechecks_older_open_orders(self):
        self.configure(['FBS'])
        self.synchronize(dict(postings=[dict(self.posting,status='awaiting_packaging')],has_next=False),
                         scheme='FBS')
        db.execute("UPDATE seller_postings SET placed='2020-01-02', synced='2020-01-02' WHERE store_id=?", (self.pk,))
        job = scheduler.JOB_REGISTRY['orders_sync']
        with patch('services.orders._call_ozon_api',return_value={'result':dict(postings=[],has_next=False)}) as api:
            scheduler._wrapped('orders_sync', job['func'], 'cron')()
        self.assertEqual(2,api.call_count)
        self.assertEqual('2020-01-02T00:00:00.000Z',api.call_args.args[1]['filter']['since'])
        log = db.query("SELECT * FROM job_execution_logs WHERE job_id='orders_sync' ORDER BY id DESC", one=True)
        self.assertEqual('success',log['status'])
        self.assertIn('完成 1 个同步计划',log['error'])

    def limits(self, minimum=60, drop=20):
        return self.client.put(self.rule, json=dict(storeId=self.pk,currency='RUB',minimum=minimum,max_drop=drop))

    def test_price_floor_live_percentage_and_exact_boundary(self):
        self.assertEqual(400,self.limits(0).status_code)
        self.assertEqual(400,self.limits(20,100).status_code)
        self.assertEqual(200,self.limits().status_code)
        with patch('services.ozon_api.read_offer_price',return_value={'price':'100'}) as read, \
             patch('routes.online_product_routes.update_prices') as send:
            self.assertEqual(409,self.client.put(self.price,json=dict(price=59.99)).status_code)
            read.assert_not_called()
            self.assertEqual(409,self.client.put(self.price,json=dict(price=79.99)).status_code)
            read.return_value={}
            self.assertEqual(409,self.client.put(self.price,json=dict(price=90)).status_code)
            read.return_value={'price':'101'}
            self.assertEqual(409,self.client.put(self.price,json=dict(price=90,expectedPrice=100)).status_code)
            send.assert_not_called()
            read.side_effect=[{'price':'100'}, {'price':'80'}]
            send.return_value={'result':[dict(offer_id='cup',updated=True)]}
            self.assertEqual(200,self.client.put(self.price,json=dict(price=80,expectedPrice=100)).status_code)
        self.assertEqual(80,OnlineProduct.find_by_id(self.item['id'])['price'])
        self.assertEqual(200,self.limits(None,None).status_code)
        self.assertIsNone(self.client.get(self.rule+'?storeId='+str(self.pk)).json['data'])

    def test_price_rules_apply_to_queue_imports_and_store_currency(self):
        self.limits(60,0)
        data=dict(storeId=self.pk, requestKey='attempt-01',currency='RUB',
                  lines=[dict(id=self.item['id'], offer='cup',before=100,after=99)])
        self.assertEqual(400,self.client.post('/api/online-products/batches/price',json=data).status_code)
        item=dict(offer_id='cup',price='99.99',currency_code='RUB')
        with patch('services.ozon_api._call_ozon_api',return_value={'items':[],'total':0}) as api:
            new = dict(item, offer_id='new-cup')
            verify_before_write(self.shop,[new],'client','secret',creating=True)
            with self.assertRaises(ValueError):
                verify_before_write(self.shop,[item],'client','secret',creating=True)
            api.return_value={'items':[]}
            with self.assertRaises(ValueError):
                verify_before_write(self.shop,[new],'client','secret',creating=True)
            api.return_value={'items':[dict(offer_id='cup',price=dict(price=100))]}
            with self.assertRaises(ValueError):
                verify_before_write(self.shop,[item],'client','secret',creating=True)
        Store.update(self.pk,currency='CNY')
        self.assertEqual(409,self.client.put(self.price,json=dict(price=150)).status_code)

    def test_assembled_publish_retry_uses_current_rules_and_exact_shop(self):
        from services import publish_service as publish
        product = Product.create(dict(title='测试杯',storeId='east'))
        cache = dict(step='assembled',pricePolicyVersion=1,preparationVersion=3,
                     productUpdatedAt=product['updatedAt'],ozonItems=[dict(offer_id='cup',price='59')])
        task = PublishTask.create(dict(productId=product['id'],storeId='east',progress=cache))
        self.limits(60,None)
        with patch.object(publish,'import_products') as send, patch.object(publish._ozon_rate_limiter,'acquire'), \
                patch('services.ozon_api._call_ozon_api') as api:
            publish._publish_product_async(task['id'],product['id'],'ozon','east',max_retries=1)
            self.assertIn('最低售价',PublishTask.find_by_id(task['id'])['error'])
            self.assertEqual(1,self.client.get('/api/messages?kind=publish&view=unread').json['data']['total'])
            cache['productUpdatedAt'] = Product.find_by_id(product['id'])['updatedAt']
            missing = PublishTask.create(dict(productId=product['id'],storeId='west',progress=cache))
            publish._publish_product_async(missing['id'],product['id'],'ozon','west',max_retries=1)
            self.assertIn('凭证',PublishTask.find_by_id(missing['id'])['error'])
            api.assert_not_called()
            send.assert_not_called()

    def test_running_publish_count_respects_store_access_and_selection(self):
        for shop in (self.shop, self.other):
            for status in ('pending', 'processing', 'failed'):
                PublishTask.create(dict(productId='mock', storeId=shop['store_id'], status=status))
        credentials = dict(username='worker', password=secrets.token_urlsafe())
        self.client.post('/api/accounts', json=dict(credentials, role='operator', storeIds=[self.pk]))
        worker = self.app_client(credentials)
        for count_only in ('0', '1'):
            url = '/api/messages?countOnly=' + count_only
            self.assertEqual(2, worker.get(url).json['data']['runningTasks'])
            self.assertEqual(4, self.client.get(url).json['data']['runningTasks'])
            self.assertEqual(2, self.client.get(url + '&storeId=' + str(self.pk)).json['data']['runningTasks'])
            self.assertEqual(0, self.client.get(url + '&storeId=99999').json['data']['runningTasks'])
        with patch.dict(scheduler._active_executions, {'orders_sync': {}}):
            self.assertEqual(5, self.client.get(url).json['data']['runningTasks'])
            self.assertEqual(2, self.client.get(url + '&storeId=' + str(self.pk)).json['data']['runningTasks'])
            self.assertEqual(2, worker.get(url).json['data']['runningTasks'])

    def test_per_account_inbox_scope_read_archive_and_live_alert_change(self):
        self.product(self.other['id'],'private-other')
        self.synchronize(dict(postings=[dict(self.posting,status='awaiting_packaging',shipment_date='2020-01-01')],
                              has_next=False),scheme='FBS')
        PublishRecord.create(dict(productId='mock',title='test publish',storeId='east',status='failed'))
        credentials = dict(username='worker',password=secrets.token_urlsafe())
        self.client.post('/api/accounts', json=dict(credentials,role='operator',storeIds=[self.pk]))
        worker = self.app_client(credentials)
        self.assertEqual(403,worker.put(self.path,json=dict(storeId=self.pk,schemes=['FBO'])).status_code)
        self.assertEqual(403,worker.put(self.rule,json=dict(storeId=self.pk,currency='RUB',minimum=10,max_drop=20)).status_code)
        self.assertEqual(403,worker.get('/api/messages?storeId='+str(self.other['id'])).status_code)
        def inbox(opts=''):
            response=worker.get('/api/messages?'+opts)
            self.assertEqual(response.status_code,200,response.json)
            return response.json['data']
        feed=inbox()
        self.assertNotIn('private-other',str(feed))
        self.assertEqual(3,feed['unread'])
        self.assertEqual(1,inbox('kind=orders')['total'])
        key=inbox('kind=stock')['list'][0]['key']
        self.assertEqual(200,worker.post('/api/messages',json=dict(key=key,action='read')).status_code)
        self.assertEqual(2,inbox('countOnly=1')['unread'])
        self.assertEqual(4,self.client.get('/api/messages').json['data']['unread'])
        worker.post('/api/messages',json=dict(key=key,action='archive'))
        self.assertEqual(1,inbox('view=archive')['total'])
        worker.post('/api/messages',json=dict(key=key,action='restore'))
        self.assertEqual(0,inbox('view=archive')['total'])
        worker.post('/api/messages',json=dict(action='readAll'))
        self.assertEqual(0,inbox()['unread'])
        OnlineProduct.update(self.item['id'],dict(stock=0))
        self.assertEqual(1,inbox()['unread'])
        self.assertEqual(404,worker.post('/api/messages',json=dict(key=key,action='read')).status_code)
        OnlineProduct.update(self.item['id'],dict(stock=10))
        self.assertEqual(0,inbox('kind=stock')['total'])
        OnlineProduct.update(self.item['id'],dict(stock=2))
        self.assertEqual(1,inbox('kind=stock&view=unread')['total'])

    def app_client(self,credentials):
        other=self.client.application.test_client()
        self.assertEqual(200,other.post('/api/auth/login',json=credentials).status_code)
        return other
