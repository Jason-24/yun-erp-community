"""Readable Werkzeug access logs with separate success and error streams."""
import logging
import os
import re
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_ANSI = re.compile(r'\x1b\[[0-9;]*m')
_ACCESS = re.compile(r'"([A-Z]+) (.*?) HTTP/[\d.]+" (\d{3})(?:\s|$)')
_SECRET_KEYS = {'password', 'passwd', 'token', 'apikey', 'accesskey', 'secretkey',
                'secret', 'authorization', 'accesstoken', 'refreshtoken'}


def _safe_target(target):
    try:
        parts = urlsplit(target)
    except ValueError:
        return '<invalid-target>'
    values = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if not value:
            continue
        if re.sub(r'[-_]', '', key).lower() in _SECRET_KEYS:
            value = '[REDACTED]'
        values.append((key, value))
    # ASCII escapes keep control characters and terminal escape sequences inert.
    path = parts.path.encode('ascii', errors='backslashreplace').decode('ascii')
    path = ''.join(character if ord(character) >= 32 and ord(character) != 127
                   else f'\\x{ord(character):02x}' for character in path)
    return urlunsplit(('', '', path, urlencode(values), ''))


class AccessLogFilter(logging.Filter):
    def __init__(self, include_static=False):
        super().__init__()
        self.include_static = include_static

    def filter(self, record):
        message = _ANSI.sub('', record.getMessage())
        match = _ACCESS.search(message)
        if match:
            method, target, status_text = match.groups()
            status = int(status_text)
            target = _safe_target(target)
            path = urlsplit(target).path
            static = (path.startswith(('/js/', '/css/', '/assets/', '/vendor/', '/frontend/'))
                      or path == '/favicon.ico')
            if static and status < 400 and not self.include_static:
                return False
            record.levelno = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
            record.levelname = logging.getLevelName(record.levelno)
            message = f'{method:<6} {target}  {status}'
        record.msg = message.rstrip()
        record.args = ()
        return True


class BelowWarning(logging.Filter):
    def filter(self, record):
        return record.levelno < logging.WARNING


def configure_http_logging():
    """Configure only Werkzeug; app exceptions and other service loggers are untouched."""
    logger = logging.getLogger('werkzeug')
    logger.handlers.clear()
    logger.filters.clear()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addFilter(AccessLogFilter(os.environ.get('LOG_STATIC_REQUESTS', '0') == '1'))
    formatter = logging.Formatter('%(asctime)s %(levelname)-7s %(message)s', datefmt='%H:%M:%S')
    ordinary = logging.StreamHandler(sys.stdout)
    ordinary.setLevel(logging.INFO)
    ordinary.addFilter(BelowWarning())
    ordinary.setFormatter(formatter)
    problems = logging.StreamHandler(sys.stderr)
    problems.setLevel(logging.WARNING)
    problems.setFormatter(formatter)
    logger.addHandler(ordinary)
    logger.addHandler(problems)
