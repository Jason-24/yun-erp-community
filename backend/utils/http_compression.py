"""Lightweight HTTP gzip compression middleware for Flask responses.

Compresses compressible text/JSON/JS/CSS/SVG responses when the client sends
``Accept-Encoding: gzip``, caches compressed static payloads by ETag to avoid
repeated CPU work, and leaves binary assets, partial/streaming responses, and
304 revalidations untouched.
"""
from collections import OrderedDict
import gzip
import re
import threading
from flask import request

COMPRESSIBLE_MIMETYPES = frozenset({
    'text/html',
    'text/css',
    'text/plain',
    'text/javascript',
    'text/xml',
    'text/csv',
    'application/javascript',
    'application/x-javascript',
    'application/json',
    'application/xml',
    'application/xhtml+xml',
    'image/svg+xml',
})

_GZIP_QZERO_RE = re.compile(r'(?:^|,)\s*gzip\s*;\s*q\s*=\s*0(?:\.0+)?\s*(?:,|$)', re.I)


def _client_accepts_gzip(accept_encoding):
    if not accept_encoding:
        return False
    lower = accept_encoding.lower()
    if 'gzip' not in lower:
        return False
    if _GZIP_QZERO_RE.search(lower):
        return False
    return True


def register_gzip_compression(app, min_size=512, compresslevel=5, cache_size=128):
    """Attach an ``after_request`` gzip compression hook to ``app``."""
    cache = OrderedDict()
    cache_lock = threading.Lock()

    def _compress_cached(etag, body):
        if etag and cache_size > 0:
            key = (etag, len(body))
            with cache_lock:
                cached = cache.get(key)
                if cached is not None:
                    cache.move_to_end(key)
                    return cached
            compressed = gzip.compress(body, compresslevel=compresslevel)
            with cache_lock:
                cache[key] = compressed
                cache.move_to_end(key)
                while len(cache) > cache_size:
                    cache.popitem(last=False)
            return compressed
        return gzip.compress(body, compresslevel=compresslevel)

    @app.after_request
    def _compress_response(response):
        # Only consider complete 200 GET/POST/etc. responses (never HEAD/304/206/errors)
        if request.method == 'HEAD' or response.status_code != 200:
            return response
        if 'Content-Encoding' in response.headers or 'Content-Range' in response.headers:
            return response
        mimetype = (response.mimetype or '').split(';', 1)[0].strip().lower()
        if mimetype not in COMPRESSIBLE_MIMETYPES:
            return response

        # Always mark Vary: Accept-Encoding on compressible resources so caches
        # keep compressed and uncompressed representations separate.
        response.vary.add('Accept-Encoding')

        if not _client_accepts_gzip(request.headers.get('Accept-Encoding', '')):
            return response

        # Allow reading send_file() responses safely without leaving open handles.
        if response.direct_passthrough:
            response.direct_passthrough = False

        body = response.get_data()
        if not body or len(body) < min_size:
            return response

        compressed = _compress_cached(response.headers.get('ETag'), body)
        if len(compressed) >= len(body):
            return response

        response.set_data(compressed)
        response.headers['Content-Encoding'] = 'gzip'
        response.headers['Content-Length'] = str(len(compressed))
        return response

    return app
