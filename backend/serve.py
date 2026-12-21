"""Single-process local launcher for the Windows bundle and the container."""
import argparse
import os
from pathlib import Path
import sys
import threading
import webbrowser


def main():
    # Windows pipes can use a legacy code page, even for a UTF-8 console.
    # config.py prints Chinese first-run messages while importing the app.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')

    parser = argparse.ArgumentParser(description="Yun-ERP")
    parser.add_argument('--demo', action='store_true', help='Use the isolated read-only demo')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if args.demo:
        os.environ['YUN_ERP_DEMO'] = '1'
    frozen = getattr(sys, 'frozen', False)
    if frozen:
        os.environ.setdefault('YUN_ERP_DATA_DIR', str(Path(os.environ['LOCALAPPDATA']) / 'Yun-ERP' / 'data'))
    os.environ['FLASK_DEBUG'] = '0'

    from werkzeug.serving import make_server
    from app import create_app, FRONTEND_DIR
    from config import DATA_DIR, Config

    if not (Path(FRONTEND_DIR) / 'index.html').is_file():
        raise SystemExit('前端文件缺失，请先构建 frontend-next 或重新解压完整发行包。')
    host = '127.0.0.1'
    port = int(os.getenv('PORT') or Config.PORT)
    Config.PORT = port
    url = f'http://127.0.0.1:{port}/#/home'
    # Reserve the port before starting the scheduler or opening an existing database.
    with make_server(host, port, None, threaded=True) as server:
        server.app = create_app()
        print('只读演示模式，请使用独立的演示账号密码。' if Config.DEMO_MODE else f'本机模式，数据目录 {DATA_DIR}')
        print(f'打开 {url} ，按 Ctrl+C 停止服务。', flush=True)
        if not args.no_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        server.serve_forever()


if __name__ == '__main__':
    main()
