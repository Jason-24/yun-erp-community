# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Exercise imported CEL rules, version transactions and real HTTP handlers without Ozon."""
import io
import json
import os
import re
from pathlib import Path
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db
from flask import Flask
from routes.cel_pricing_routes import cel_pricing_bp
from services import cel_pricing_service as cel
from services.cel_import_service import parse_workbook, MAX_FILE
from services.pricing_service import _calculate_volumetric_weight


def workbook_bytes(rate='28.1', parcel='17.97', limit=150, shift=False):
    """Small independent workbook fixture; source workbook is not modified by tests."""
    wb = Workbook();wb.remove(wb.active)
    for name in ('OZON-rFBS', 'OZON-FBP'):
        ws = wb.create_sheet(name)
        headers = ['产品分类','渠道名称','派送方式','时效','资费标准','计费逻辑','退货服务','重量限制（KG）','货值限制（RUB）','尺寸限制（CM）','运费试算值(RMB)','计费重量(KG)','体积重(KG)']
        ws.append(headers)
        for row, (value, label) in enumerate([(1600,'售价（RUB）'),(1.1,'实重（KG）'),(27,'长（CM）'),(11,'宽（CM）'),(49,'高（CM）')], 3):
            ws.cell(row,15,value);ws.cell(row,16,label)
        for row, group, low, high, wlow, whigh, cost in [
                (3,'Extra Small',1,1500,.001,.5,'3.37'),
                (4,'Small',1501,7000,.001,2,parcel),
                (5,'Big',1501,7000,2.001,30,'40.44')]:
            volumetric=group=='Big'
            maxsum=310 if volumetric else 90 if group=='Extra Small' else limit
            side=150 if volumetric else 60
            perkg='19.1' if volumetric else rate
            condition=f'$O$3>1500,$O$3<=7000,' if low==1501 else '$O$3<=1500,'
            condition+=f'$O$4>2,$O$4<=30,' if volumetric else f'$O$4<={whigh},'
            condition+=f'($O$5+$O$6+$O$7)<={maxsum},$O$5<={side},$O$6<={side},$O$7<={side}'
            vals=[group,'CEL Economy '+group,'PUDO','15-25天' if name=='OZON-rFBS' else '11-15天',
                  f'{cost}元/票+{float(perkg)/1000:g}元/克',
                  '实重与体积重比较，取最大值计费。体积重计算公式：长x宽x高(厘米)÷12000' if volumetric else '实重计费',
                  '',f'{wlow}-{whigh}KG（计抛、体积重不超31KG）' if volumetric else f'{wlow}-{whigh}KG（不计抛）',
                  f'{low}-{high} ₽',f'三边和不超{maxsum}CM\n最长边不超{side}CM',
                  f'=IF(AND({condition}'+(f',L{row}<=31' if volumetric else '')+f'),L{row}*{perkg}+{cost},"")',
                  f'=IF(AND(M{row}>$O$4,M{row}<>""),M{row},$O$4)' if volumetric else '=$O$4',
                  f'=IF(AND({condition}),$O$5*$O$6*$O$7/12000,"")' if volumetric else None]
            for col,value in enumerate(vals,1):ws.cell(row,col,value)
        if shift:
            # Move the whole table and references together, as Excel does for inserted rows.
            formulas=[(c.coordinate,c.value) for row in ws for c in row if c.data_type=='f']
            ws.insert_rows(1)
            for coordinate,formula in formulas:
                old=ws[coordinate];new=ws.cell(old.row+1,old.column)
                new.value=re.sub(r'(\$?[A-Z]+\$?)(\d+)',lambda m:m[1]+str(int(m[2])+1),formula)
    output=io.BytesIO();wb.save(output);wb.close();return output.getvalue()


class CelPricingTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=Path(__file__).parent);self.addCleanup(temp.cleanup)
        p=patch('db.DB_PATH',str(Path(temp.name)/'test.db'));p.start();self.addCleanup(p.stop)
        db.init_db()
        self.raw=workbook_bytes()
        self.v=cel.import_version(self.raw,'CEL test.xlsx')['version']
        cel.activate_version(self.v['id'],None,True)
        app=Flask(__name__);app.register_blueprint(cel_pricing_bp,url_prefix='/api');self.client=app.test_client()
        self.inputs=dict(weightG=1100,lengthCm=27,widthCm=11,heightCm=49,exchangeRate=12.5,currency='CNY',sellPrice=128,
                         costCny=43,commissionPct=13,domesticCny=5,packingCny=1,adsPct=0,otherPct=0,fbpExtraCny=None)

    def calc(self,**changes):return cel.calculate({**self.inputs,**changes})
    def matrix(self,result,scheme='OZON-rFBS'):return next(m for m in result['matrices'] if m['scheme']==scheme and m['speed']=='Economy')
    def import_changed(self,**kwargs):return cel.import_version(workbook_bytes(**kwargs),'CEL new.xlsx')

    def test_source_sample_and_currency_equivalence(self):
        result=self.calc();quote=result['current'][0]
        self.assertEqual(48.88,quote['shippingCny']);self.assertEqual(13.48,quote['profitCny'])
        self.assertEqual(quote['shippingCny'],self.calc(currency='RUB',sellPrice=1600)['current'][0]['shippingCny'])
        self.assertEqual(quote['profitCny'],self.calc(currency='RUB',sellPrice=1600)['current'][0]['profitCny'])
        self.assertEqual([146.09,157.88,171.72],[r['quote']['saleCny'] for r in self.matrix(result)['rows']])

    def test_fbp_missing_cost_is_unknown_and_zero_is_valid(self):
        result=self.calc()
        fbp=next(q for q in result['current'] if q['scheme']=='OZON-FBP')
        self.assertIsNone(fbp['profitCny'])
        self.assertTrue(all(r['quote'] is None for r in self.matrix(result,'OZON-FBP')['rows']))
        self.assertEqual(146.09,self.matrix(self.calc(fbpExtraCny=0),'OZON-FBP')['rows'][0]['quote']['saleCny'])
        self.assertEqual(149.08,self.matrix(self.calc(fbpExtraCny=2),'OZON-FBP')['rows'][0]['quote']['saleCny'])

    def test_each_target_rechecks_price_band(self):
        rows=self.matrix(self.calc(weightG=400,costCny=57,sellPrice=None))['rows']
        self.assertEqual('Extra Small',rows[0]['quote']['group']);self.assertEqual(115.84,rows[0]['quote']['saleCny'])
        self.assertEqual('Small',rows[1]['quote']['group']);self.assertEqual(148.73,rows[1]['quote']['saleCny'])
        for row in rows:self.assertGreaterEqual(row['quote']['marginPct'],row['targetPct'])

    def test_ruble_rounding_cannot_undercut_target_margin(self):
        from decimal import Decimal
        from services.exchange_rate_service import update_rate
        update_rate(12.34)
        rows=self.matrix(self.calc(exchangeRate=99))['rows']
        for row in rows:
            quote=row['quote'];sale=Decimal(str(quote['saleRub']))/Decimal('12.34')
            profit=sale*Decimal('.87')-Decimal('97.88')
            self.assertGreaterEqual(profit/sale*100,Decimal(str(row['targetPct'])))
            self.assertLess(abs(sale-Decimal(str(quote['saleCny']))),Decimal('.0051'))

    def test_volumetric_and_actual_weight_admission(self):
        result=self.calc(weightG=3000,lengthCm=100,widthCm=40,heightCm=30)
        self.assertEqual(10,result['current'][0]['billKg']);self.assertEqual(231.44,result['current'][0]['shippingCny'])
        self.assertEqual([],self.calc(weightG=1000,lengthCm=100,widthCm=40,heightCm=30)['current'])
        self.assertEqual([],self.calc(weightG=3000,lengthCm=150,widthCm=80,heightCm=80)['current'])
        self.assertEqual(.2,_calculate_volumetric_weight(200,100,50,5000))

    def test_missing_cost_allows_shipping_only(self):
        result=self.calc(costCny=None);self.assertTrue(result['current']);self.assertIsNone(result['current'][0]['profitCny'])
        self.assertTrue(all(row['quote'] is None for m in result['matrices'] for row in m['rows']))

    def test_bounds_and_impossible_targets(self):
        self.assertEqual('Extra Small',self.calc(weightG=500,sellPrice=120)['current'][0]['group'])
        self.assertEqual([],self.calc(weightG=501,sellPrice=120)['current'])
        self.assertEqual('Small',self.calc(sellPrice=560)['current'][0]['group'])
        self.assertEqual([],self.calc(sellPrice=560.01)['current'])
        self.assertTrue(all(r['quote'] is None for m in self.calc(targets=[99])['matrices'] for r in m['rows']))
        for changes in ({'weightG':float('nan')},{'commissionPct':float('inf')},{'costCny':-1},{'targets':[100]},{'targets':'20'},{'currency':'USD'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.calc(**changes)

    def test_import_is_draft_deduplicates_and_shows_diff(self):
        raw=workbook_bytes(rate='29.1')
        changed=cel.import_version(raw,'CEL new.xlsx')
        self.assertEqual('draft',changed['version']['status']);self.assertEqual(self.v['id'],cel.get_version()['id'])
        self.assertTrue(any('perKgCny' in c['fields'] for c in changed['diff']['changes']))
        duplicate=cel.import_version(raw,'CEL new.xlsx');self.assertTrue(duplicate['duplicate'])
        self.assertEqual(changed['version']['id'],duplicate['version']['id'])
        self.assertEqual(2,len(cel.list_versions()))

    def test_row_movement_preserves_stable_route_ids(self):
        shifted=self.import_changed(shift=True)
        self.assertEqual([],shifted['diff']['changes'])
        self.assertEqual(6,shifted['version']['payload']['enabledCount'])

    def test_rate_text_mismatch_and_formula_injection_are_excluded(self):
        wb=load_workbook(io.BytesIO(self.raw));ws=wb['OZON-rFBS'];ws['K4']='=WEBSERVICE("https://invalid.test")';ws['E3']='999元/票+0.0281元/克'
        out=io.BytesIO();wb.save(out);wb.close()
        payload=parse_workbook(out.getvalue(),'mismatch.xlsx')
        self.assertEqual(4,payload['enabledCount']);self.assertEqual(2,len(payload['exclusions']))
        imported=cel.import_version(out.getvalue(),'mismatch.xlsx')
        with self.assertRaisesRegex(ValueError,'核对'):cel.activate_version(imported['version']['id'],self.v['id'])
        cel.activate_version(imported['version']['id'],self.v['id'],True)
        self.assertTrue(all(q['scheme']=='OZON-FBP' for q in self.calc()['current']))

    def test_changed_boundaries_are_parsed_not_hardcoded(self):
        imported=self.import_changed(limit=140)
        changes=imported['diff']['changes'];self.assertTrue(any('constraints' in c['fields'] for c in changes))
        cel.activate_version(imported['version']['id'],self.v['id'],True)
        self.assertEqual([],self.calc(lengthCm=55,widthCm=50,heightCm=40)['current'])

    def test_activation_rejects_stale_base_and_can_rollback(self):
        v2=self.import_changed(rate='29.1')['version'];v3=self.import_changed(rate='30.1')['version']
        cel.activate_version(v2['id'],self.v['id'],True)
        with self.assertRaisesRegex(ValueError,'已变化'):cel.activate_version(v3['id'],self.v['id'],True)
        cel.activate_version(self.v['id'],v2['id'],True)
        self.assertEqual(self.v['id'],cel.get_version()['id'])
        self.assertEqual(1,len([v for v in cel.list_versions() if v['status']=='active']))
        self.assertTrue(db.query("SELECT * FROM cel_tariff_events WHERE action='rollback'"))

    def test_schedule_can_cancel_and_activates_atomically_when_due(self):
        v2=self.import_changed(rate='29.1')['version'];future=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        cel.activate_version(v2['id'],self.v['id'],True,future)
        self.assertEqual(self.v['id'],cel.get_version()['id'])
        v3=self.import_changed(rate='30.1')['version']
        with self.assertRaisesRegex(ValueError,'待生效'):cel.activate_version(v3['id'],self.v['id'],True)
        cel.cancel_scheduled(v2['id']);cel.activate_version(v3['id'],self.v['id'],True,future)
        with patch('services.cel_pricing_service.now',return_value=(datetime.now(timezone.utc)+timedelta(days=2)).isoformat()):
            self.assertEqual(v3['id'],cel.get_version()['id'])
        self.assertEqual(1,len(db.query("SELECT id FROM cel_tariff_versions WHERE status='active'")))

    def test_concurrent_enables_have_one_winner(self):
        versions=[self.import_changed(rate=rate)['version'] for rate in ('29.1','30.1')]
        def enable(v):
            try:cel.activate_version(v['id'],self.v['id'],True);return True
            except ValueError:return False
        with ThreadPoolExecutor(max_workers=2) as executor:self.assertEqual([False,True],sorted(executor.map(enable,versions)))

    def test_history_pins_inputs_rates_and_original_result(self):
        saved=cel.save_calculation(self.inputs);original=cel.get_history(saved['id'])
        changed=self.import_changed(rate='29.1')['version'];cel.activate_version(changed['id'],self.v['id'],True)
        self.assertEqual(original,cel.get_history(saved['id']))
        self.assertEqual(self.v['id'],cel.get_history(saved['id'])['result']['version']['id'])
        self.assertNotEqual(original['result']['current'][0]['shippingCny'],self.calc()['current'][0]['shippingCny'])
        self.assertEqual(48.88,self.calc(versionId=self.v['id'])['current'][0]['shippingCny'])
        # Supplied frontend fees never replace the server's calculation.
        self.assertEqual(49.98,self.calc(shippingCny=.01)['current'][0]['shippingCny'])

    def test_http_upload_download_activation_and_history(self):
        response=self.client.post('/api/cel/versions/import',data={'file':(io.BytesIO(workbook_bytes(rate='29.1')),'new.xlsx')},content_type='multipart/form-data')
        self.assertEqual(200,response.status_code);version=response.get_json()['data']['version']
        detail=self.client.get('/api/cel/versions/'+version['id']).get_json()['data']
        self.assertEqual(self.v['id'],detail['diff']['baseVersionId'])
        self.assertEqual(workbook_bytes(rate='29.1')[:2],self.client.get('/api/cel/versions/'+version['id']+'/file').data[:2])
        response=self.client.post('/api/cel/versions/'+version['id']+'/activate',json={'baseVersionId':self.v['id'],'acknowledgeExclusions':True})
        self.assertEqual(200,response.status_code)
        self.assertEqual(200,self.client.post('/api/cel/calculate',json=self.inputs).status_code)
        saved=self.client.post('/api/cel/history',json=self.inputs).get_json()['data']
        self.assertEqual(200,self.client.get('/api/cel/history/'+saved['id']).status_code)
        self.assertEqual(1,len(self.client.get('/api/cel/history').get_json()['data']))

    def test_bad_uploads_and_invalid_api_values_fail_cleanly(self):
        for raw,name in [(b'not zip','bad.xlsx'),(self.raw,'bad.xls'),(b'x'*(MAX_FILE+1),'large.xlsx')]:
            with self.subTest(name=name),self.assertRaises(ValueError):parse_workbook(raw,name)
        self.assertEqual(400,self.client.post('/api/cel/calculate',json={'weightG':'abc'}).status_code)
        self.assertEqual(400,self.client.post('/api/cel/calculate',json=[]).status_code)
        self.assertEqual(400,self.client.post('/api/cel/versions/import').status_code)

    @unittest.skipUnless(os.environ.get('CEL_TEST_WORKBOOK'), 'CEL_TEST_WORKBOOK not configured')
    def test_supplied_workbook_matches_source_and_conflicts_remain_blocked(self):
        source = Path(os.environ['CEL_TEST_WORKBOOK'])
        before=source.read_bytes();imported=cel.import_version(before,source.name)
        self.assertEqual(29,imported['version']['payload']['enabledCount'])
        cel.activate_version(imported['version']['id'],self.v['id'],True)
        result=self.calc();self.assertEqual(6,len(result['current']))
        self.assertEqual([48.88,48.88,61.2,61.2,73.52,73.52],[q['shippingCny'] for q in result['current']])
        self.assertEqual([],self.calc(weightG=6000,currency='RUB',sellPrice=10000)['current'])
        self.assertEqual(before,source.read_bytes())


if __name__=='__main__':unittest.main()
