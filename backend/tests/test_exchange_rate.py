"""System rate persistence, compatibility, stale writes and historical snapshots."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import db
from flask import Flask
from routes.exchange_rate_routes import exchange_rate_bp
from routes.pricing_routes import pricing_bp
from services.exchange_rate_service import get_settings, update_rate
from services import cel_pricing_service as cel
from backend.tests.test_cel_pricing import workbook_bytes


class ExchangeRateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        patcher=patch('db.DB_PATH',str(Path(self.temp.name)/'test.db'))
        patcher.start();self.addCleanup(patcher.stop)
        db.init_db()
        app=Flask(__name__)
        app.register_blueprint(exchange_rate_bp,url_prefix='/api')
        app.register_blueprint(pricing_bp,url_prefix='/api')
        self.client=app.test_client()

    def test_persistence_revision_and_stale_write(self):
        before=get_settings()
        saved=self.client.post('/api/exchange_rate',json={'rate':13.2,'revision':before['revision']})
        self.assertEqual(200,saved.status_code)
        data=saved.get_json()['data'];self.assertAlmostEqual(1/13.2,data['inverseRate'])
        self.assertEqual(before['revision']+1,data['revision'])
        self.assertEqual(data,update_rate(13.2,data['revision']))
        self.assertEqual(400,self.client.post('/api/exchange_rate',json={'rate':14,'revision':before['revision']}).status_code)
        db.init_db();self.assertEqual(data,get_settings())
        config=self.client.get('/api/config/pricing').get_json()['data']
        self.assertEqual(13.2,config['exchange_rate_cny_to_rub'])
        self.assertEqual(data,config['exchangeRateSettings'])

    def test_invalid_rates_are_rejected_without_changes(self):
        original=get_settings()
        for value in (None,True,False,0,-1,'nan','Infinity',1000001,'0.0000001','abc'):
            with self.subTest(value=value):
                self.assertEqual(400,self.client.post('/api/exchange_rate',json={'rate':value}).status_code)
                self.assertEqual(original,get_settings())

    def test_compatibility_writer_uses_same_rate_and_revision(self):
        original=get_settings()
        response=self.client.put('/api/config/pricing',json={'exchangeRateCnyToRub':14})
        self.assertEqual(200,response.status_code)
        self.assertEqual(14,get_settings()['rate'])
        self.assertEqual(original['revision']+1,get_settings()['revision'])
        self.assertEqual(400,self.client.put('/api/config/pricing',json={'exchangeRateCnyToRub':'nan'}).status_code)

    def test_calculators_ignore_local_rate_and_reject_stale_fees(self):
        rate=update_rate(13)
        payload={'sellPriceRub':260,'costCny':10,'storeCurrency':'RUB','exchangeRate':99,'overrides':{'exchange_rate_cny_to_rub':77}}
        result=self.client.post('/api/pricing/profit',json=payload).get_json()['data']
        self.assertEqual(13,result['exchange_rate']);self.assertEqual(130,result['cost_rub'])
        result=self.client.post('/api/pricing/profit',json={**payload,'storeCurrency':'CNY'}).get_json()['data']
        self.assertEqual(1,result['exchange_rate']);self.assertEqual(10,result['cost_rub'])
        update_rate(14)
        self.assertEqual(400,self.client.post('/api/pricing/profit',json={**payload,'exchangeRateRevision':rate['revision']}).status_code)

    def test_manual_pricing_round_trip_accounts_for_shipping_fees_and_tax(self):
        rate = update_rate(13)
        payload = dict(costCny=35, weightG=300, storeCurrency='RUB', exchangeRateRevision=rate['revision'],
                       overrides=dict(commission_rate=0.15, acquisition_rate=0.05, domestic_shipping_cny=5,
                                      vat_rate=0.1, individual_tax_rate=0.05, return_rate=0.08))
        quote = self.client.post('/api/pricing/calculate', json={**payload, 'targetMargin': 0.25}).get_json()['data']
        price = quote['suggested_price']
        self.assertEqual(0.25, quote['profit_rate'])
        self.assertEqual(65, quote['domestic_fee'])
        self.assertEqual(round(price * 0.15, 2), quote['commission_fee'])
        self.assertEqual(round(price * 0.05, 2), quote['acquisition_fee'])
        profit = self.client.post('/api/pricing/profit', json={**payload, 'sellPriceRub': price}).get_json()['data']
        self.assertEqual(quote['profit'], profit['profit'])
        invalid = self.client.post('/api/pricing/calculate', json={**payload, 'targetMargin': 0.9})
        self.assertEqual(400, invalid.status_code)

    def test_cel_history_preserves_rate_and_cannot_silently_save_new_quote(self):
        version=cel.import_version(workbook_bytes(),'rate.xlsx')['version']
        cel.activate_version(version['id'],None,True)
        inputs=dict(weightG=200,lengthCm=20,widthCm=20,heightCm=20,costCny=20,commissionPct=13,
                    domesticCny=0,packingCny=0,adsPct=0,otherPct=0,exchangeRate=99)
        saved=cel.save_calculation(inputs)
        original=cel.get_history(saved['id'])
        self.assertEqual(12.5,original['inputs']['exchangeRate'])
        update_rate(14)
        self.assertEqual(original,cel.get_history(saved['id']))
        self.assertEqual(14,cel.calculate(inputs)['exchangeRate'])
        with self.assertRaisesRegex(ValueError,'汇率已更新'):
            cel.save_calculation({**inputs,'exchangeRateRevision':saved['result']['exchangeRateSettings']['revision']})

    def test_missing_valid_rate_can_be_repaired_from_settings(self):
        db.execute('UPDATE pricing_config SET exchange_rate_cny_to_rub=0 WHERE id=1')
        self.assertIsNone(self.client.get('/api/exchange_rate').get_json()['data']['rate'])
        self.assertEqual(200,self.client.post('/api/exchange_rate',json={'rate':12.5}).status_code)


if __name__=='__main__':unittest.main()
