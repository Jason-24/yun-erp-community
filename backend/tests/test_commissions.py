# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Commission workbook validation, snapshot updates, and real HTTP query behavior."""
import io
import os
import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
from openpyxl import Workbook, load_workbook
import db
from services import commission_service as service
from routes.commission_routes import commission_bp


def workbook_bytes(rate=.12, date='01/12/2025', shift=False, invalid=None, mid=.14, high=.18):
    wb = Workbook(); wb.remove(wb.active)
    headers = [f'{scheme} -> {band} -> Тариф, %' for scheme in ('RFBS', 'FBP') for band in ('0 - 1500', '1500.01 - 5000', '5000.01+')]
    summary = wb.create_sheet('MP Tree Tarifs CN')
    detail = wb.create_sheet('Full ChinaHK')
    for sheet in (summary, detail):
        if shift: sheet.append(['标题'])
        sheet.append(['Starts from ' + date])
    summary.append(['Блок категорий','EN','ZH','Marcetplace Category','EN','ZH',*headers])
    summary.append(['Товары','Goods','商品','Дом','Home','家居',rate,mid,high,.11,.13,.17])
    detail.append(['DescriptiveType','ZH','EN','DescriptiveCategory3','ZH','EN','MP Category','ZH','EN','Brand',*headers])
    detail.append(['Чехол','家具罩','Furniture Cover','Пледы','毛毯','Blankets','Дом','家居','Home','All',rate,mid,high,.11,.13,.17])
    detail.append(['Телефон','手机','Phone','Электроника','电子产品','Electronics','Техника','数码','Tech','Apple',0,.07,.07,.06,.06,.06])
    if invalid is not None: detail.cell(detail.max_row,11,invalid)
    out = io.BytesIO(); wb.save(out); wb.close(); return out.getvalue()


class CommissionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent); self.addCleanup(temp.cleanup)
        patched = patch('db.DB_PATH', str(Path(temp.name)/'test.db')); patched.start(); self.addCleanup(patched.stop)
        db.init_db()
        self.raw=workbook_bytes()
        app = Flask(__name__); app.register_blueprint(commission_bp, url_prefix='/api'); self.client = app.test_client()

    def upload(self, raw=None, filename='rates.xlsx'):
        return self.client.post('/api/commissions/import', data={'file':(io.BytesIO(raw if raw is not None else self.raw),filename)}, content_type='multipart/form-data')

    def entries(self, **params):
        return self.client.get('/api/commissions', query_string=params).get_json()['data']

    def test_empty_upload_and_read_real_rates_without_losing_zero(self):
        self.assertEqual([], self.entries()['list'])
        result = self.upload(); self.assertEqual(200, result.status_code)
        self.assertEqual(2,result.get_json()['data']['detailCount'])
        data = self.entries(); self.assertEqual(2,data['total']); self.assertEqual(0,data['list'][1]['rfbs_low'])
        self.assertEqual(.12,data['list'][0]['rfbs_low']); self.assertEqual(.17,data['list'][0]['fbp_high'])
        version = self.client.get('/api/commissions/versions').get_json()['data'][0]
        self.assertEqual('2025-12-01',version['effective_date']); self.assertEqual(1,version['summary_count'])

    def test_multilingual_brand_category_and_literal_wildcard_search(self):
        self.upload()
        for keyword in ('家具罩','Furniture','Чехол','Apple','手机'):
            with self.subTest(keyword=keyword): self.assertEqual(1,self.entries(keyword=keyword)['total'])
        self.assertEqual(0,self.entries(keyword='%')['total'])
        self.assertEqual(0,self.entries(keyword="' OR 1=1 --")['total'])
        self.assertEqual(1,self.entries(category='数码')['total'])
        self.assertEqual(1,self.entries(kind='summary')['total'])
        self.assertEqual(1,self.entries(page=99,pageSize=1)['list'][0]['source_row']-3)

    def test_atomic_update_history_and_duplicate_does_not_reactivate_old_version(self):
        first = self.upload().get_json()['data']['versionId']
        changed = self.upload(workbook_bytes(rate=.25,date='01/01/2026')).get_json()['data']['versionId']
        self.assertNotEqual(first, changed); self.assertEqual(.25,self.entries()['list'][0]['rfbs_low'])
        self.assertEqual(.12,self.entries(versionId=first)['list'][0]['rfbs_low'])
        self.assertTrue(self.upload().get_json()['data']['duplicate'])
        self.assertEqual(changed,self.entries()['versionId'])
        for bad in ('=0.2',1.5,-.1,'abc'):
            with self.subTest(bad=bad): self.assertEqual(400,self.upload(workbook_bytes(invalid=bad)).status_code)
        self.assertEqual(2,len(self.client.get('/api/commissions/versions').get_json()['data']))
        self.assertEqual(.25,self.entries()['list'][0]['rfbs_low'])

    def test_shifted_header_percentage_strings_and_invalid_inputs(self):
        self.assertEqual(200,self.upload(workbook_bytes(shift=True,rate='12%')).status_code)
        self.assertEqual(.12,self.entries()['list'][0]['rfbs_low'])
        for params in ({'page':0},{'pageSize':101},{'page':'abc'},{'versionId':999},{'kind':'other'}):
            with self.subTest(params=params): self.assertEqual(400,self.client.get('/api/commissions',query_string=params).status_code)
        for raw, filename in ((b'bad','file.xlsx'),(workbook_bytes(),'whd.xlsx'),(workbook_bytes(),'file.xls'),(b'x'*(service.MAX_FILE+1),'large.xlsx')):
            with self.subTest(filename=filename), self.assertRaises(ValueError): service.parse_workbook(raw,filename)
        self.assertEqual(400,self.client.post('/api/commissions/import').status_code)

    def test_bad_templates_and_missing_rate_preserve_current_data(self):
        self.upload()
        for edit in ('date','missing','whd','blank','duplicate','headers'):
            wb=load_workbook(io.BytesIO(workbook_bytes())); sheet=wb['Full ChinaHK']
            if edit=='date': sheet['A1']='Starts from 01/01/2026'
            if edit=='missing': del wb['MP Tree Tarifs CN']
            if edit=='whd': sheet['K2']='WHD -> 0 - 1500 -> %'
            if edit=='blank': sheet['K3']=None
            if edit=='duplicate': sheet['L2']=sheet['K2'].value
            if edit=='headers': sheet['B2']='Unknown'
            out=io.BytesIO(); wb.save(out); wb.close()
            with self.subTest(edit=edit): self.assertEqual(400,self.upload(out.getvalue()).status_code)
        self.assertEqual(1,len(service.versions())); self.assertEqual(2,self.entries()['total'])

    def test_database_write_failure_rolls_back_entire_import(self):
        self.upload()
        conn=db.get_connection()
        conn.execute("CREATE TRIGGER reject_rate BEFORE INSERT ON commission_entries WHEN NEW.rfbs_low = 0.25 BEGIN SELECT RAISE(ABORT, 'simulated storage error'); END")
        conn.commit(); conn.close()
        with self.assertRaises(sqlite3.IntegrityError): service.import_workbook(workbook_bytes(rate=.25),'updated.xlsx')
        self.assertEqual(1,len(service.versions())); self.assertEqual(.12,self.entries()['list'][0]['rfbs_low'])

    @unittest.skipUnless(os.environ.get('COMMISSION_TEST_WORKBOOK'), 'COMMISSION_TEST_WORKBOOK not configured')
    def test_user_supplied_official_workbook(self):
        source = Path(os.environ['COMMISSION_TEST_WORKBOOK'])
        raw = source.read_bytes()
        result=self.upload(raw,source.name); self.assertEqual(200,result.status_code,result.get_json())
        self.assertEqual(80,result.get_json()['data']['summaryCount']); self.assertEqual(10795,result.get_json()['data']['detailCount'])
        self.assertTrue(self.entries(keyword='家具')['total']>0)
        self.assertTrue(self.entries(keyword='Apple')['total']>0)
        phones=self.entries(keyword='智能手机')['list']
        apple=next(row for row in phones if row['brand']=='Apple')
        self.assertEqual('ready',service.resolve_selection(apple['id'])['status'])
        generic=next(row for row in phones if row['brand']=='All' and row['type_zh']=='智能手机')
        self.assertEqual(['Apple','Samsung'],service.resolve_selection(generic['id'])['brandAlternatives'])
        self.assertEqual(raw,source.read_bytes())


if __name__=='__main__': unittest.main()
