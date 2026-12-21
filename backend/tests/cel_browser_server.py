# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""Isolated real API host for browser tests. Never starts production background jobs."""
import json
import io
from pathlib import Path
import sys
import tempfile
import threading

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from flask import Flask, send_from_directory
from werkzeug.serving import make_server
import db
from routes.cel_pricing_routes import cel_pricing_bp
from routes.pricing_routes import pricing_bp
from routes.exchange_rate_routes import exchange_rate_bp
from routes.commission_routes import commission_bp
from routes.product_routes import product_bp
from models.product import Product
from services import commission_service as commissions
from test_commissions import workbook_bytes as commission_workbook
from openpyxl import load_workbook
from services import cel_pricing_service as cel
from test_cel_pricing import workbook_bytes

if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
        db.DB_PATH=str(Path(temp)/'browser.db');db.init_db()
        version=cel.import_version(workbook_bytes(),'CEL baseline.xlsx')['version']
        cel.activate_version(version['id'],None,True)
        changed=Path(temp)/'CEL updated.xlsx';changed.write_bytes(workbook_bytes(rate='29.1'))
        commissions.import_workbook(commission_workbook(),'commission baseline.xlsx')
        entry=commissions.list_entries({'keyword':'家具罩'})['list'][0]
        commission_changed=Path(temp)/'commission updated.xlsx';commission_changed.write_bytes(commission_workbook(mid=.24,date='01/01/2026'))
        missing_wb=load_workbook(io.BytesIO(commission_workbook(date='01/02/2026')));missing_wb['Full ChinaHK'].delete_rows(3)
        missing_out=io.BytesIO();missing_wb.save(missing_out);missing_wb.close()
        commission_missing=Path(temp)/'commission removed.xlsx';commission_missing.write_bytes(missing_out.getvalue())
        frontend = Path(__file__).resolve().parents[2] / 'frontend-next' / 'dist'
        app=Flask(__name__,static_folder=None)
        app.register_blueprint(exchange_rate_bp,url_prefix='/api');app.register_blueprint(cel_pricing_bp,url_prefix='/api');app.register_blueprint(pricing_bp,url_prefix='/api')
        app.register_blueprint(commission_bp,url_prefix='/api')
        app.register_blueprint(product_bp,url_prefix='/api')

        @app.route('/api/user/info')
        def user_info():
            from routes.access_policy import permissions_for
            return {'code': 200, 'data': {'isLoggedIn': True, 'demo': False, 'needsSetup': False,
                    'user': {'id': 1, 'username': 'admin', 'role': 'admin'},
                    'permissions': permissions_for('admin', False)}}

        @app.route('/api/stores')
        def stores():return {'code':200,'data':{'list':[]}}

        @app.route('/api/<path:name>')
        def unused(name):return {'code':200,'data':[]}

        @app.route('/')
        @app.route('/<path:name>')
        def files(name='index.html'):return send_from_directory(frontend,name)

        server=make_server('127.0.0.1',0,app,threaded=True)
        def stop_on_input():
            sys.stdin.readline()
            server.shutdown()
        threading.Thread(target=stop_on_input,daemon=True).start()
        print(json.dumps({'port':server.server_port,'baseline':version['id'],'updatedFile':str(changed),'commissionEntryId':entry['id'],'commissionUpdatedFile':str(commission_changed),'commissionMissingFile':str(commission_missing)}),flush=True)
        server.serve_forever()
        server.server_close()
