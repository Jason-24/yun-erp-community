"""Joint shipping/commission inverses and immutable automatic commission history."""
import io
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from openpyxl import load_workbook
import db
from services import cel_pricing_service as cel, commission_service as commissions
from test_cel_pricing import workbook_bytes as shipping_workbook
from test_commissions import workbook_bytes
from flask import Flask
from routes.commission_routes import commission_bp


class AutomaticCommissionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=Path(__file__).parent);self.addCleanup(temp.cleanup)
        patched=patch('db.DB_PATH',str(Path(temp.name)/'test.db'));patched.start();self.addCleanup(patched.stop)
        db.init_db()
        version=cel.import_version(shipping_workbook(),'CEL.xlsx')['version'];cel.activate_version(version['id'],None,True)
        self.version=commissions.import_workbook(workbook_bytes(),'commission.xlsx')['versionId']
        self.entry=commissions.list_entries({'keyword':'家具罩'})['list'][0]
        self.inputs=dict(commissionMode='auto',commissionEntryId=self.entry['id'],commissionVersionId=self.version,
                         weightG=1100,lengthCm=27,widthCm=11,heightCm=49,currency='RUB',sellPrice=1600,
                         costCny=43,domesticCny=5,packingCny=1,adsPct=0,otherPct=0,fbpExtraCny=0)

    def calc(self,**changes):return cel.calculate({**self.inputs,**changes})
    def quote(self,result,scheme='OZON-rFBS'):return next(q for q in result['current'] if q['scheme']==scheme)
    def matrix(self,result,scheme='OZON-rFBS'):return next(m for m in result['matrices'] if m['scheme']==scheme and m['speed']=='Economy')

    def test_current_rates_are_scheme_specific_and_client_percent_is_ignored(self):
        result=self.calc(commissionPct=99)
        rfbs,fbp=self.quote(result),self.quote(result,'OZON-FBP')
        self.assertEqual(14,rfbs['commission']['ratePct']);self.assertEqual(13,fbp['commission']['ratePct'])
        self.assertEqual(17.92,rfbs['costs']['commission']);self.assertEqual(16.64,fbp['costs']['commission'])
        self.assertEqual(12.2,rfbs['profitCny']);self.assertEqual(13.48,fbp['profitCny'])
        self.assertEqual(rfbs['profitCny'],self.quote(self.calc(currency='CNY',sellPrice=128))['profitCny'])

    def test_all_four_price_boundaries_and_exchange_rounding(self):
        for price,band,rate in ((1500,'low',12),(1500.01,'mid',14),(5000,'mid',14),(5000.01,'high',18)):
            result=self.calc(sellPrice=price,weightG=400,lengthCm=20,widthCm=20,heightCm=20)
            with self.subTest(price=price):
                q=self.quote(result);self.assertEqual(band,q['commission']['band']['key']);self.assertEqual(rate,q['commission']['ratePct'])
        q=self.quote(self.calc(currency='CNY',sellPrice='120.0001',weightG=400,lengthCm=20,widthCm=20,heightCm=20))
        self.assertEqual(1500,q['saleRub']);self.assertEqual(12,q['commission']['ratePct'])

    def test_inverse_rechecks_each_target_and_each_scheme(self):
        result=self.calc(costCny=57,weightG=400,lengthCm=20,widthCm=20,heightCm=20,sellPrice=None)
        rows=self.matrix(result)['rows']
        self.assertEqual(['low','mid','mid'],[r['quote']['commission']['band']['key'] for r in rows])
        self.assertEqual([12,14,14],[r['quote']['commission']['ratePct'] for r in rows])
        self.assertEqual([11,13,13],[r['quote']['commission']['ratePct'] for r in self.matrix(result,'OZON-FBP')['rows']])
        for matrix in result['matrices']:
            for row in matrix['rows']:
                q=row['quote']
                if not q:continue
                self.assertGreaterEqual(q['marginPct'],row['targetPct'])
                price=Decimal(str(q['saleRub']));sale=price/Decimal('12.5')
                commission=sale*Decimal(str(q['commission']['ratePct']))/100
                profit=sale-Decimal('63')-Decimal(str(q['shippingCny']))-commission
                self.assertGreaterEqual(profit/sale*100,Decimal(str(row['targetPct'])))

    def test_decreasing_rate_can_make_band_floor_the_optimal_inverse(self):
        version=commissions.import_workbook(workbook_bytes(rate=.5,mid=.5,high=.01),'decreasing.xlsx')['versionId']
        rows=self.matrix(self.calc(costCny=100,commissionVersionId=version))['rows']
        q=rows[0]['quote'];self.assertEqual('high',q['commission']['band']['key'])
        self.assertEqual(5000.01,q['saleRub']);self.assertEqual(1,q['commission']['ratePct'])
        self.assertGreaterEqual(q['marginPct'],20)
        cny=self.matrix(self.calc(costCny=100,commissionVersionId=version,currency='CNY'))['rows'][0]['quote']
        self.assertGreaterEqual(cny['saleRub'],5000.01);self.assertEqual(400.01,cny['saleCny'])

    def test_snapshot_survives_update_and_stale_save_fails(self):
        saved=cel.save_calculation(self.inputs);before=cel.get_history(saved['id'])
        new=commissions.import_workbook(workbook_bytes(mid=.24,date='01/01/2026'),'updated.xlsx')['versionId']
        with self.assertRaisesRegex(ValueError,'佣金版本已更新'):cel.save_calculation(self.inputs)
        context=commissions.resolve_selection(self.entry['id'])
        self.assertEqual(new,context['version']['id']);self.assertNotEqual(self.entry['id'],context['entry']['id'])
        self.assertEqual(24,self.quote(self.calc(commissionVersionId=new))['commission']['ratePct'])
        self.assertEqual(before,cel.get_history(saved['id']))
        self.assertEqual(14,before['result']['current'][0]['commission']['ratePct'])

    def test_brand_exception_zero_and_generic_rule_are_separate(self):
        apple=commissions.list_entries({'keyword':'Apple'})['list'][0]
        result=self.calc(commissionEntryId=apple['id'],sellPrice=1000,weightG=400,lengthCm=20,widthCm=20,heightCm=20)
        q=self.quote(result);self.assertEqual(0,q['commission']['ratePct']);self.assertEqual('Apple',q['commission']['brand'])
        self.assertEqual(0,q['costs']['commission'])
        changed=load_workbook(io.BytesIO(workbook_bytes()));sheet=changed['Full ChinaHK'];sheet.delete_rows(4)
        out=io.BytesIO();changed.save(out);changed.close();version=commissions.import_workbook(out.getvalue(),'brand-removed.xlsx')['versionId']
        context=commissions.resolve_selection(apple['id']);self.assertEqual('missing',context['status'])
        result=self.calc(commissionEntryId=apple['id'],commissionVersionId=version)
        self.assertIsNone(self.quote(result)['profitCny']);self.assertTrue(all(not r['quote'] for m in result['matrices'] for r in m['rows']))

    def test_missing_rule_or_library_never_becomes_zero_commission(self):
        result=self.calc(commissionEntryId=None)
        self.assertIsNone(self.quote(result)['commission']['ratePct']);self.assertIsNone(self.quote(result)['profitCny'])
        self.assertTrue(all(not row['quote'] for matrix in result['matrices'] for row in matrix['rows']))
        conn=db.get_connection();conn.execute('DELETE FROM commission_entries');conn.execute('DELETE FROM commission_versions');conn.commit();conn.close()
        result=self.calc(commissionVersionId=None);self.assertEqual('unavailable',result['commission']['status']);self.assertIsNone(self.quote(result)['profitCny'])

    def test_future_version_is_not_used_before_effective_date(self):
        future=commissions.import_workbook(workbook_bytes(mid=.8,date='01/01/2099'),'future.xlsx')['versionId']
        self.assertNotEqual(future,commissions.resolve_selection(self.entry['id'])['version']['id'])
        self.assertEqual(14,self.quote(self.calc())['commission']['ratePct'])

    def test_conflicting_duplicates_require_review_but_identical_duplicates_work(self):
        for conflicting in (False,True):
            wb=load_workbook(io.BytesIO(workbook_bytes()));sheet=wb['Full ChinaHK'];row=[c.value for c in sheet[3]]
            if conflicting:row[11]=.99
            sheet.append(row);out=io.BytesIO();wb.save(out);wb.close();commissions.import_workbook(out.getvalue(),str(conflicting)+'.xlsx')
            context=commissions.resolve_selection(self.entry['id'])
            self.assertEqual('ambiguous' if conflicting else 'ready',context['status'])

    def test_resolve_http_and_invalid_selection(self):
        app=Flask(__name__);app.register_blueprint(commission_bp,url_prefix='/api');client=app.test_client()
        response=client.get('/api/commissions/resolve',query_string={'entryId':self.entry['id']})
        self.assertEqual('ready',response.get_json()['data']['status'])
        for entry in (True,-1,'1 OR 1=1'):
            with self.subTest(entry=entry),self.assertRaises(ValueError):self.calc(commissionEntryId=entry)
        with self.assertRaises(ValueError):self.calc(commissionMode='unknown')


if __name__=='__main__':unittest.main()
