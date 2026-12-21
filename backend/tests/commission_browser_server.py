"""Temporary database and real commission endpoints for browser checks."""
import json
from pathlib import Path
import sys
import tempfile
import threading

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from flask import Flask, send_from_directory
from werkzeug.serving import make_server
import db
from routes.commission_routes import commission_bp
from test_commissions import workbook_bytes

if __name__ == '__main__':
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temp:
        db.DB_PATH=str(Path(temp)/'browser.db'); db.init_db()
        fixture=Path(temp)/'updated.xlsx'; fixture.write_bytes(workbook_bytes(rate=.25,date='01/01/2026'))
        bad=Path(temp)/'bad.xlsx'; bad.write_bytes(workbook_bytes(invalid='=0.1'))
        frontend=Path(__file__).resolve().parents[2]/'frontend'
        app=Flask(__name__,static_folder=None); app.register_blueprint(commission_bp,url_prefix='/api')
        @app.route('/api/<path:name>')
        def unused(name): return {'code':200,'data':[]}
        @app.route('/')
        @app.route('/<path:name>')
        def files(name='index.html'): return send_from_directory(frontend,name)
        server=make_server('127.0.0.1',0,app,threaded=True)
        def stop(): sys.stdin.readline(); server.shutdown()
        threading.Thread(target=stop,daemon=True).start()
        print(json.dumps({'port':server.server_port,'updatedFile':str(fixture),'badFile':str(bad)}),flush=True)
        server.serve_forever(); server.server_close()
