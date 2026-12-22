"""Exercise the extracted Windows package without opening a browser or touching real data."""
import json
from http.cookiejar import CookieJar
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from verify_package import verify


def expect_denied(opener, url, expected):
    """Check both the HTTP status and the ERP response so a missing route cannot pass."""
    try:
        with opener.open(url, timeout=5):
            raise AssertionError(f'Unexpected access to {url}, expected HTTP {expected}')
    except HTTPError as exc:
        with exc:
            if exc.code != expected or json.load(exc).get('code') != expected:
                raise AssertionError(f'Expected ERP rejection {expected} at {url}, got HTTP {exc.code}') from exc


def smoke(exe, demo, data):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    origin = f'http://127.0.0.1:{port}'
    env = dict(os.environ, PORT=str(port), YUN_ERP_DATA_DIR=str(data), YUN_ERP_DEMO='0')
    cmd = [str(exe), '--no-browser'] + (['--demo'] if demo else [])
    process = subprocess.Popen(cmd, env=env, cwd=exe.parent, creationflags=subprocess.CREATE_NO_WINDOW,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            if process.poll() is not None:
                output = process.stdout.read().decode('utf-8', errors='replace')
                raise RuntimeError(f'YunERP.exe exited early ({process.returncode})\n{output}')
            try:
                with urlopen(origin + '/api/health', timeout=3) as r:
                    health = json.load(r)['data']
                break
            except OSError:
                time.sleep(0.25)
        else:
            raise TimeoutError('Launcher did not become ready')
        assert health['service'] == 'yun-erp-api'
        assert health['version'] == (Path(__file__).resolve().parents[1] / 'backend/VERSION').read_text('ascii').strip()
        with urlopen(origin + '/', timeout=5) as r:
            assert b'/assets/' in r.read()
        with urlopen(origin + '/api/user/info', timeout=5) as r:
            info = json.load(r)['data']
            assert info['demo'] is demo and info['needsSetup'] and not info['isLoggedIn']
        client = build_opener(HTTPCookieProcessor(CookieJar()))
        expect_denied(client, origin + '/api/products', 401)
        payload = json.dumps({'username': 'admin', 'password': secrets.token_urlsafe(18)}).encode()
        login = Request(origin + '/api/auth/login', payload, {'Content-Type': 'application/json'})
        with client.open(login, timeout=10) as r:
            assert json.load(r)['data']['isFirstSetup']
        with client.open(origin + '/api/products', timeout=5) as r:
            assert json.load(r)['data']['total'] == (5 if demo else 0)
        editor = origin + '/api/rich_content/editor'
        if demo:
            expect_denied(client, editor, 403)
        else:
            with client.open(editor, timeout=5) as r:
                assert r.status == 200 and b'EDITOR_READY' in r.read()
        with urlopen(origin + '/extension/manifest.json', timeout=5) as r:
            assert json.load(r)['manifest_version'] == 3
        assert (data / 'yunerp.db').exists() is not demo
        assert (data / 'demo' / 'yunerp.db').is_file()
    finally:
        if process.poll() is None:
            process.terminate()
        output, _ = process.communicate(timeout=10)
    # The launcher flushes the URL before serving requests. Only check startup
    # output, since termination can interrupt a subsequent request log.
    startup, marker, _ = output.partition(origin.encode('ascii'))
    if not marker:
        raise RuntimeError('Missing launcher URL in captured output')
    startup.decode('utf-8')
    print('Ready:', 'demo' if demo else 'standard')


if __name__ == '__main__':
    archive = Path(__file__).resolve().parents[1] / 'outputs' / 'YunERP-Windows-x64.zip'
    digest = verify(archive)
    print(f'SHA-256 OK  {digest}  {archive.name}')
    with tempfile.TemporaryDirectory(prefix='Yun ERP ') as temp:
        subprocess.run([
            shutil.which('pwsh') or 'powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
            'Expand-Archive -LiteralPath $env:YUN_TEST_ARCHIVE -DestinationPath $env:YUN_TEST_DIR'
        ], env=dict(os.environ, YUN_TEST_ARCHIVE=str(archive), YUN_TEST_DIR=temp), check=True)
        for demo in (True, False):
            smoke(Path(temp) / 'YunERP' / 'YunERP.exe', demo, Path(temp) / 'workspace')
