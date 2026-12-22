"""Temporary shops only. No web requests or live account credentials."""
from datetime import datetime
from decimal import Decimal
import secrets
import threading
import unittest
from unittest.mock import patch

import test_operations_workspace as fixtures
import db
from models.online_product import OnlineProduct
from services import work_queue
from services.overview import BEIJING


class SellerWorkflow(unittest.TestCase):
    login = fixtures.WorkspaceTests.login
    synchronize = fixtures.WorkspaceTests.synchronize

    def setUp(self):
        fixtures.WorkspaceTests.setUp(self)
        self.pk = self.shop['id']
        self.app = self.client.application
        self.today = datetime.now(BEIJING).date().isoformat()
        self.products = [dict(offer_id='cup', quantity=2, price='10', currency_code='RUB'),
                         dict(offer_id='pen', quantity=1, price='10', currency_code='RUB')]
        self.units = {'offer:cup': dict(purchase=3, freight=1), 'offer:pen': dict(purchase=2, freight=0)}
        self.launch = work_queue.wake
        mock = patch('services.work_queue.wake')
        mock.start()
        self.addCleanup(mock.stop)

    def dashboard(self, client=None):
        reply = (client or self.client).get('/api/dashboard/stats?storeId=' + str(self.pk))
        self.assertEqual(200, reply.status_code, reply.json)
        return reply.json['data']['business']

    def finance(self):
        return self.client.get('/api/finance?report=sku&settledOn=' + self.today).json['data']

    def seed_order(self):
        self.synchronize(dict(postings=[dict(self.posting, products=self.products)], has_next=False), scheme='FBS')
        tx = dict(posting={'posting_number': 'P1'}, operation_id=1, amount='121.30', operation_date=self.today)
        self.synchronize(dict(operations=[tx], page_count=1), currency='RUB')
        return self.finance()['list'][0]

    def test_cost_snapshot_profit_drilldown_and_invalidation(self):
        row = self.seed_order()
        self.assertIsNone(row['suggested'])
        url = '/api/finance/sku-costs'
        data = dict(storeId=self.pk, orderId=row['id'], units=self.units)
        self.assertEqual(200, self.client.put(url, json=data).status_code)
        row = self.finance()['list'][0]
        self.assertEqual({'purchase': '8.00', 'freight': '2.00'}, row['suggested'])
        self.assertEqual(409, self.client.put(url, json=data).status_code)
        self.assertIsNone(self.dashboard()['earnings'][-1]['profit'])
        cost = dict(**row['suggested'], ads='0.01', other=0, rate='0.1', ledger=[['1', 'RUB', '121.30']],
                    orderStatus='delivered', products=row['products'], profiles=row['profiles'], previous={})
        path = f"/api/orders/{row['id']}/cost"
        self.assertEqual(409, self.client.put(path, json=dict(cost, products=[])).status_code)
        self.assertEqual(200, self.client.put(path, json=cost).status_code)
        self.assertEqual(409, self.client.put(path, json=cost).status_code)
        summary = self.finance()
        self.assertEqual('2.12', summary['profit'])
        self.assertEqual(Decimal('2.12'), sum(Decimal(s['profit']) for s in summary['skuReport']))
        self.assertEqual(['0.08', '2.04'], [s['profit'] for s in summary['skuReport']])
        self.assertEqual('2.12', self.dashboard()['earnings'][-1]['profit'])
        self.units['offer:cup']['purchase'] = '42.50'
        self.assertEqual(200, self.client.put(url, json=dict(data, profiles=row['profiles'])).status_code)
        self.assertEqual('2.12', self.finance()['profit'])
        self.assertEqual('87.00', self.finance()['list'][0]['suggested']['purchase'])
        self.products[0]['quantity'] = 3
        self.synchronize(dict(postings=[dict(self.posting, products=self.products)], has_next=False), scheme='FBS')
        self.assertIsNone(self.finance()['profit'])
        self.assertEqual(1, self.dashboard()['earnings'][-1]['pending'])

    def item(self, offer='cup', store=None, stock=0):
        return OnlineProduct.upsert(dict(store_id=store or self.pk, ozon_product_id=offer,
                                         ozon_offer_id=offer, title=offer, price=20, stock=stock, status='onsale'))

    def test_home_orders_stock_and_store_scope(self):
        self.item()
        self.item('full', stock=6)
        self.item('other', self.other['id'])
        self.synchronize(dict(postings=[self.posting, dict(self.posting, posting_number='work',
                              status='awaiting_packaging', shipment_date='2020-01-01T00:00:00Z')]), scheme='FBS')
        creds = dict(username='nina', password=secrets.token_urlsafe())
        self.client.post('/api/accounts', json=dict(creds, role='operator', storeIds=[self.pk]))
        scoped = self.app.test_client()
        scoped.post('/api/auth/login', json=creds)
        overview = self.dashboard(scoped)
        self.assertNotIn('earnings', overview)
        self.assertEqual(1, overview['stock']['total'])
        self.assertEqual(1, overview['orders']['overdue'])
        self.assertEqual('work', overview['orders']['list'][0]['posting'])
        self.assertEqual(1, scoped.get('/api/orders?actionable=1').json['data']['total'])
        self.assertEqual(1, scoped.get('/api/online-products?status=low_stock').json['data']['total'])
        self.assertEqual(403, scoped.get('/api/dashboard/stats?storeId='+str(self.other['id'])).status_code)
        self.assertEqual(403, scoped.put('/api/finance/sku-costs', json={}).status_code)
        job = self.batch(['mug'])
        self.assertEqual(404, scoped.get('/api/tasks/batches/'+job).status_code)
        self.assertEqual(404, scoped.post('/api/tasks/batches/'+job+'/cancel').status_code)

    def batch(self, offers):
        lines = [dict(id=self.item(o)['id'], offer=o, before=20, after=24) for o in offers]
        data = dict(storeId=self.pk, currency='RUB', requestKey=secrets.token_hex(10), lines=lines)
        path = '/api/online-products/batches/price'
        reply = self.client.post(path, json=data)
        self.assertEqual(200, reply.status_code, reply.json)
        pk = reply.json['data']['id']
        self.assertEqual(pk, self.client.post(path, json=data).json['data']['id'])
        return pk

    def drain(self, pk):
        job = db.query('SELECT * FROM work_batches WHERE id=?', (pk,), one=True)
        with self.app.app_context():
            work_queue.run(job)
        return self.client.get('/api/tasks/batches/'+pk).json['data']

    def test_recovery_never_replays_uncertain_or_completed_writes(self):
        pk = self.batch(['cup', 'mug', 'pen'])
        db.execute("UPDATE work_steps SET status='success' WHERE batch=? AND seq=1", (pk,))
        db.execute("UPDATE work_steps SET status='running' WHERE batch=? AND seq=2", (pk,))
        db.execute("UPDATE work_batches SET status='running' WHERE id=?", (pk,))
        work_queue.recover()
        path = '/api/tasks/batches/'+pk
        self.assertEqual('paused', self.client.get(path).json['data']['status'])
        self.assertEqual(200, self.client.post(path+'/resume').status_code)
        with patch('services.ozon_api.read_offer_price', side_effect=[{'price':'20'}, {'price':'24'}]), \
             patch('routes.online_product_routes.update_prices',
                   return_value={'result':[{'offer_id':'pen', 'updated':True}]}) as send:
            result = self.drain(pk)
            send.assert_called_once()
            self.assertEqual('pen', send.call_args.args[0][0]['offer_id'])
        self.assertEqual(['success','uncertain','success'], [r['status'] for r in result['lines']])
        self.assertEqual(400, self.client.post(path+'/retry').status_code)

    def test_stale_price_pause_and_explicit_retry(self):
        pk = self.batch(['cup'])
        path = '/api/tasks/batches/'+pk
        self.assertEqual(200, self.client.post(path+'/pause').status_code)
        self.assertEqual('paused', self.drain(pk)['status'])
        self.client.post(path+'/resume')
        with patch('services.ozon_api.read_offer_price', return_value={'price':'21'}), \
             patch('routes.online_product_routes.update_prices') as send:
            self.assertEqual('failed', self.drain(pk)['status'])
            send.assert_not_called()
        self.assertEqual(200, self.client.post(path+'/retry').status_code)
        self.assertEqual(200, self.client.post(path+'/cancel').status_code)
        self.assertEqual('cancelled', self.drain(pk)['status'])

    def test_pause_in_flight_resume_without_a_browser_session(self):
        pk = self.batch(['cup', 'mug', 'pen'])
        path = '/api/tasks/batches/'+pk
        entered, proceed = threading.Event(), threading.Event()
        calls = []

        def send(rows, **kwargs):
            offer = rows[0]['offer_id']
            calls.append(offer)
            if offer == 'cup':
                entered.set()
                if not proceed.wait(15):
                    raise TimeoutError()
            return {'result': [dict(offer_id=offer, updated=True)]}

        def wait():
            worker = work_queue._worker
            if worker:
                worker.join(20)
                self.assertFalse(worker.is_alive())

        with patch('services.ozon_api.read_offer_price', side_effect=[{'price':'20'}, {'price':'24'}]*3), \
             patch('routes.online_product_routes.update_prices', side_effect=send):
            self.launch(self.app)
            try:
                self.assertTrue(entered.wait(10))
                self.assertEqual(200, self.client.post(path+'/pause').status_code)
            finally:
                proceed.set()
                wait()
            work_queue.recover()
            state = self.client.get(path).json['data']
            self.assertEqual(('paused', 1, 2), (state['status'], state['done'], state['waiting']))
            self.assertEqual(200, self.client.post(path+'/resume').status_code)
            self.assertEqual(200, self.client.post('/api/auth/logout').status_code)
            self.launch(self.app)
            wait()
            self.assertEqual(['cup','mug','pen'], calls)
            self.assertEqual('success', db.query('SELECT status FROM work_batches WHERE id=?', (pk,), one=True)['status'])

    def test_orders_in_background_without_browser_session(self):
        job = self.client.post('/api/orders/batches', json=dict(self.params, requestKey='orders-day', scheme='FBS'))
        pk = job.json['data']['id']
        work_queue.recover()
        self.client.post('/api/tasks/batches/'+pk+'/resume')
        with patch('services.orders._call_ozon_api', return_value={'result':{'postings':[self.posting]}}):
            result = self.drain(pk)
        self.assertEqual('success', result['status'], result)
        self.assertEqual(1, self.client.get('/api/orders').json['data']['total'])

    def test_stock_result_is_verified_and_uncertain_writes_stop_batch(self):
        rows = [dict(id=self.item(o)['id'], offer=o, before=3, after=0) for o in ('mug','cup','pen')]
        job = self.client.post('/api/online-products/batches/stock', json=dict(
            storeId=self.pk, requestKey='stock-run', lines=rows, warehouseId='W1'))
        pk = job.json['data']['id']
        stock = dict(warehouseId='W1', disabled=False, present=3)
        verified = dict(status='verified', totalPresent=0, message='ok')
        waiting = dict(status='submitted', message='waiting')
        with patch('routes.online_product_routes.inventory_snapshot', return_value={'warehouses':[stock]}), \
             patch('routes.online_product_routes.stock_requests', return_value=[stock]), \
             patch('routes.online_product_routes.submit_stock_requests', side_effect=[verified,waiting,verified]) as push:
            result = self.drain(pk)
            self.assertEqual('paused', result['status'])
            self.assertEqual(2, push.call_count)
            self.assertEqual(1, result['uncertain'])
            self.client.post('/api/tasks/batches/'+pk+'/resume')
            self.assertEqual('partial', self.drain(pk)['status'])
            self.assertEqual(3, push.call_count)
        self.assertEqual(3, db.query("SELECT count(*) n FROM operation_logs WHERE source='worker'", one=True)['n'])

    def test_permissions_and_store_binding_checked_at_dispatch(self):
        pk = self.batch(['cup'])
        db.execute("UPDATE stores SET client_id='other' WHERE id=?", (self.pk,))
        with patch('routes.online_product_routes.update_prices') as send:
            job = self.drain(pk)
            self.assertEqual('failed', job['status'])
            self.assertIn('授权主体', job['lines'][0]['message'])
            db.execute("UPDATE stores SET client_id='east' WHERE id=?", (self.pk,))
            self.client.post('/api/tasks/batches/'+pk+'/retry')
            db.execute("UPDATE accounts SET role='viewer' WHERE username='admin'")
            with self.app.app_context():
                work_queue.run(db.query('SELECT * FROM work_batches WHERE id=?', (pk,), one=True))
            send.assert_not_called()
            self.assertIn('权限变更', db.query('SELECT message FROM work_steps WHERE batch=?', (pk,), one=True)['message'])

    def test_refund_allocation_rounding_and_missing_unit(self):
        self.products[0]['currency_code'] = 'CNY'
        row = self.seed_order()
        tx = dict(posting={'posting_number':'P1'}, operation_id=1, amount='-1.01', operation_date=self.today)
        self.synchronize(dict(operations=[tx], page_count=1), currency='RUB')
        payload = dict(orderId=row['id'], storeId=self.pk, units={'offer:cup':self.units['offer:cup']})
        self.client.put('/api/finance/sku-costs', json=payload)
        self.assertIsNone(self.finance()['list'][0]['suggested'])
        self.client.put(f"/api/orders/{row['id']}/cost", json=dict(
            rate=1, ledger=[['1','RUB','-1.01']], orderStatus='delivered', purchase=0, freight=0, ads=0, other=0))
        summary = self.finance()
        self.assertEqual(['-0.67','-0.34'], [r['profit'] for r in summary['skuReport']])
        self.assertEqual('按件数分摊', summary['list'][0]['items'][0]['basis'])
        self.assertEqual('-1.01', self.dashboard()['earnings'][-1]['profit'])

    def test_actual_line_totals_reconcile_without_rewriting_parcel_profit(self):
        row = self.seed_order()
        path = f"/api/orders/{row['id']}/"
        self.client.put(path+'cost', json=dict(
            rate=1, ledger=[['1','RUB','121.30']], orderStatus='delivered', purchase=40, freight=8, ads=2, other=0))
        data = dict(previous=self.finance()['list'][0]['costs'],
                    actual={'offer:cup':dict(received='-0.20', expense='10.00'),
                            'offer:pen':dict(received='121.49', expense='40.00')})
        self.assertEqual(400, self.client.put(path+'actuals', json=data).status_code)
        data['actual']['offer:pen'].update(received='121.50', expense='40.01')
        self.assertEqual(400, self.client.put(path+'actuals', json=data).status_code)
        data['actual']['offer:pen']['expense'] = '40.00'
        self.assertEqual(200, self.client.put(path+'actuals', json=data).status_code)
        self.assertEqual(409, self.client.put(path+'actuals', json=data).status_code)
        report = self.finance()['skuReport']
        self.assertEqual(0, sum(r['allocated'] for r in report))
        self.assertEqual(['-10.20','81.50'], [r['profit'] for r in report])
        self.assertEqual('71.30', self.dashboard()['earnings'][-1]['profit'])
