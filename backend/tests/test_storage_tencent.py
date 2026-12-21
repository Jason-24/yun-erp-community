"""腾讯云对象存储（COS / 轻量对象存储）接入测试

不依赖真实腾讯云环境：
- COS 签名与官方 SDK（cos-python-sdk-v5）逐字节对齐的黄金值校验
- 本地起一个 HTTP 服务模拟对象存储，验证上传路径、签名回退与公网 URL 生成
"""
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock


BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from services.storage_service import (
    _cos_authorization,
    _put_tencent_object,
    _tencent_public_url,
    _tencent_upload_targets,
    normalize_storage_type,
    tencent_missing_fields,
)

HOST = 'examplebucket-1250000000.cos.ap-guangzhou.myqcloud.com'


class _FakeStorageHandler(BaseHTTPRequestHandler):
    """记录收到的请求；可选地拒绝 COS 原生签名（模拟只认 S3 签名的服务）"""

    received = []
    reject_cos = False

    def do_PUT(self):  # noqa: N802 (http.server 约定)
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length)
        type(self).received.append({
            'path': self.path,
            'headers': dict(self.headers),
            'body': body,
        })
        auth = self.headers.get('Authorization') or ''
        if type(self).reject_cos and auth.startswith('q-sign-algorithm'):
            self.send_response(403)
            self.send_header('Content-Type', 'application/xml')
            self.end_headers()
            self.wfile.write(b'<Error><Code>SignatureDoesNotMatch</Code></Error>')
            return
        self.send_response(200)
        self.send_header('ETag', '"fake"')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header('Content-Type', 'image/png')
        self.send_header('Content-Length', '8')
        self.end_headers()
        self.wfile.write(b'\x89PNG\r\n\x1a\n')

    def log_message(self, *args):  # 静音
        pass


class TencentStorageTests(unittest.TestCase):
    def _serve(self, reject_cos=False):
        handler = type('Handler', (_FakeStorageHandler,), {
            'received': [],
            'reject_cos': reject_cos,
        })
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _stop():
            server.shutdown()
            server.server_close()
            thread.join(5)

        self.addCleanup(_stop)
        port = server.server_address[1]
        return handler, f'http://127.0.0.1:{port}'

    # ===== 签名 =====

    def test_cos_signature_matches_official_sdk_golden_value(self):
        """黄金值由 cos-python-sdk-v5 在同一固定时间戳下生成"""
        with mock.patch('time.time', return_value=1700000000):
            auth = _cos_authorization(
                'AKIDEXAMPLE1234567890',
                'SECRETKEYEXAMPLE1234567890',
                'PUT',
                '/abc123.jpg',
                {'host': HOST, 'content-type': 'image/jpeg'},
                expires=1800,
            )

        self.assertEqual(
            auth,
            'q-sign-algorithm=sha1'
            '&q-ak=AKIDEXAMPLE1234567890'
            '&q-sign-time=1699999940;1700001800'
            '&q-key-time=1699999940;1700001800'
            '&q-header-list=content-type;host'
            '&q-url-param-list='
            '&q-signature=367c548fa730cf1c78415ceeb1c41e028949c8a4',
        )

    # ===== 上传目标推断 =====

    def test_targets_use_cos_default_host_when_no_endpoint(self):
        cfg = {'tencent_bucket': 'yunerp-1250000000', 'tencent_region': 'ap-guangzhou'}
        targets = _tencent_upload_targets(cfg, 'a b.jpg')

        self.assertEqual(len(targets), 1)
        url, host, path = targets[0]
        self.assertEqual(host, 'yunerp-1250000000.cos.ap-guangzhou.myqcloud.com')
        self.assertEqual(path, '/a%20b.jpg')
        self.assertEqual(url, f'https://{host}/a%20b.jpg')

    def test_targets_prefer_virtual_host_for_cos_endpoint(self):
        cfg = {
            'tencent_bucket': 'yunerp-1250000000',
            'tencent_endpoint': 'https://cos.ap-guangzhou.myqcloud.com',
        }
        url, host, path = _tencent_upload_targets(cfg, 'a.jpg')[0]

        self.assertEqual(host, 'yunerp-1250000000.cos.ap-guangzhou.myqcloud.com')
        self.assertEqual(path, '/a.jpg')
        self.assertEqual(url, f'https://{host}/a.jpg')

    def test_targets_do_not_duplicate_bucket_prefix(self):
        cfg = {
            'tencent_bucket': 'examplebucket-1250000000',
            'tencent_endpoint': f'https://{HOST}',
        }
        url, host, path = _tencent_upload_targets(cfg, 'a.jpg')[0]

        self.assertEqual(host, HOST)
        self.assertEqual(url, f'https://{HOST}/a.jpg')

    def test_targets_prefer_path_style_for_generic_s3_endpoint(self):
        cfg = {
            'tencent_bucket': 'images',
            'tencent_endpoint': 'https://s3.example.com',
        }
        url, _host, path = _tencent_upload_targets(cfg, 'a.jpg')[0]

        self.assertEqual(path, '/images/a.jpg')
        self.assertEqual(url, 'https://s3.example.com/images/a.jpg')

    # ===== 真实上传流程（本地假服务） =====

    def test_put_object_uploads_with_cos_signature(self):
        handler, endpoint = self._serve()
        cfg = {
            'tencent_secret_id': 'AKIDEXAMPLE',
            'tencent_secret_key': 'SECRETKEYEXAMPLE',
            'tencent_bucket': 'test-bucket',
            'tencent_region': 'ap-guangzhou',
            'tencent_endpoint': endpoint,
            'tencent_domain': '',
        }

        url, mode = _put_tencent_object(b'\x89PNG-bytes', 'abc.jpg', cfg)

        self.assertEqual(mode, 'cos')
        self.assertEqual(url, f'{endpoint}/test-bucket/abc.jpg')
        self.assertEqual(len(handler.received), 1)
        req = handler.received[0]
        self.assertEqual(req['path'], '/test-bucket/abc.jpg')
        self.assertEqual(req['body'], b'\x89PNG-bytes')
        self.assertTrue(req['headers']['Authorization'].startswith('q-sign-algorithm=sha1'))
        self.assertEqual(req['headers']['Content-Type'], 'image/jpeg')

    def test_put_object_falls_back_to_s3_signature(self):
        """服务端拒绝 COS 原生签名时，自动改用 S3 Signature V4"""
        handler, endpoint = self._serve(reject_cos=True)
        cfg = {
            'tencent_secret_id': 'AKIDEXAMPLE',
            'tencent_secret_key': 'SECRETKEYEXAMPLE',
            'tencent_bucket': 'test-bucket',
            'tencent_region': 'ap-guangzhou',
            'tencent_endpoint': endpoint,
        }

        url, mode = _put_tencent_object(b'data', 'abc.jpg', cfg)

        self.assertEqual(mode, 's3')
        self.assertEqual(url, f'{endpoint}/test-bucket/abc.jpg')
        self.assertEqual(len(handler.received), 2)
        s3_req = handler.received[1]
        self.assertTrue(s3_req['headers']['Authorization'].startswith('AWS4-HMAC-SHA256'))
        self.assertIn('x-amz-content-sha256', {k.lower() for k in s3_req['headers']})
        self.assertIn('x-amz-date', {k.lower() for k in s3_req['headers']})

    def test_put_object_uses_public_domain_when_configured(self):
        _handler, endpoint = self._serve()
        cfg = {
            'tencent_secret_id': 'AKIDEXAMPLE',
            'tencent_secret_key': 'SECRETKEYEXAMPLE',
            'tencent_bucket': 'test-bucket',
            'tencent_endpoint': endpoint,
            'tencent_domain': 'https://img.example.com/',
        }

        url, _mode = _put_tencent_object(b'data', 'abc.jpg', cfg)

        self.assertEqual(url, 'https://img.example.com/abc.jpg')

    def test_public_url_falls_back_to_upload_url(self):
        cfg = {'tencent_domain': ''}
        self.assertEqual(
            _tencent_public_url(cfg, 'a.jpg', 'https://bucket.example.com/a.jpg'),
            'https://bucket.example.com/a.jpg',
        )

    # ===== 配置校验 =====

    def test_missing_fields_reports_region_or_endpoint(self):
        cfg = {
            'tencent_secret_id': 'id',
            'tencent_secret_key': 'key',
            'tencent_bucket': 'bucket',
        }
        self.assertEqual(tencent_missing_fields(cfg), ['地域或 Endpoint'])
        self.assertEqual(tencent_missing_fields({**cfg, 'tencent_region': 'ap-guangzhou'}), [])

    def test_storage_type_aliases(self):
        self.assertEqual(normalize_storage_type('tencent'), 'tencent')
        self.assertEqual(normalize_storage_type('COS'), 'tencent')
        self.assertEqual(normalize_storage_type('tencent_cos'), 'tencent')
        self.assertEqual(normalize_storage_type('qiniu'), 'qiniu')
        self.assertEqual(normalize_storage_type('local'), 'local')
        self.assertEqual(normalize_storage_type('unknown'), '')


if __name__ == '__main__':
    unittest.main()
