"""
图片存储抽象层

支持本地存储（默认）、七牛云 Kodo、腾讯云对象存储（COS / 轻量对象存储）。

配置来源（优先级从高到低）：
1. 数据库 storage_config 表（设置页可视化配置，id=1 单行）
2. backend/.env（Config 类，仅当表字段为空时作为兜底）

- local   : 保存到本地 uploads 目录，依赖 image_base_url 生成公网 URL
- qiniu   : 上传到七牛云对象存储，返回永久公网 URL（需配置七牛云凭证）
- tencent : 上传到腾讯云对象存储（COS / 轻量对象存储），返回永久公网 URL
            （原生 COS 签名与 S3 签名双支持，域名风格自动回退）

另外提供设置页需要的三个能力：
- test_connection(cfg)  : 连通性测试（实传一张 1x1 测试图并回读校验公网可访问 / 本地域名校验）
- get_storage_usage()   : 本地 uploads 占用统计
- 上传前可选压缩（需安装 Pillow，未安装时自动跳过，不影响上传）
"""
import os
import hmac
import hashlib
import base64
import json
import time
import threading
import urllib.parse
import urllib.request
import urllib.error
import uuid as _uuid
import tempfile

from config import Config
from db import query, execute


# ===== 配置字段定义 =====

# 文本类字段（存库、可回填 .env 兜底）
_TEXT_FIELDS = (
    'storage_type',
    'image_base_url',
    'qiniu_access_key',
    'qiniu_secret_key',
    'qiniu_bucket',
    'qiniu_domain',
    'tencent_secret_id',
    'tencent_secret_key',
    'tencent_bucket',
    'tencent_region',
    'tencent_endpoint',
    'tencent_domain',
)

# 需要脱敏的字段（接口回显时只保留前 4 位和后 4 位）
SECRET_FIELDS = (
    'qiniu_access_key',
    'qiniu_secret_key',
    'tencent_secret_id',
    'tencent_secret_key',
)

# 存储类型别名（兼容历史/手工填写的值）
_STORAGE_TYPE_ALIASES = {
    'local': 'local',
    'qiniu': 'qiniu',
    'tencent': 'tencent',
    'tencent_cos': 'tencent',
    'tencentcos': 'tencent',
    'cos': 'tencent',
    'qcloud': 'tencent',
    '腾讯云': 'tencent',
}
# 数值/布尔类字段
_NUM_FIELDS = ('auto_compress', 'compress_max_edge', 'compress_quality')

_ALL_FIELDS = _TEXT_FIELDS + _NUM_FIELDS

# 数据库字段为空时的兜底值（来自 backend/.env）
_ENV_DEFAULTS = {
    'storage_type': (Config.OBJECT_STORAGE_TYPE or 'local').strip().lower(),
    'image_base_url': (Config.IMAGE_BASE_URL or '').strip(),
    'qiniu_access_key': (Config.QINIU_ACCESS_KEY or '').strip(),
    'qiniu_secret_key': (Config.QINIU_SECRET_KEY or '').strip(),
    'qiniu_bucket': (Config.QINIU_BUCKET or '').strip(),
    'qiniu_domain': (Config.QINIU_DOMAIN or '').strip(),
    'tencent_secret_id': (Config.TENCENT_SECRET_ID or '').strip(),
    'tencent_secret_key': (Config.TENCENT_SECRET_KEY or '').strip(),
    'tencent_bucket': (Config.TENCENT_BUCKET or '').strip(),
    'tencent_region': (Config.TENCENT_REGION or '').strip(),
    'tencent_endpoint': (Config.TENCENT_ENDPOINT or '').strip(),
    'tencent_domain': (Config.TENCENT_DOMAIN or '').strip(),
    'auto_compress': True,
    'compress_max_edge': 1600,
    'compress_quality': 85,
}

# 配置缓存：同一进程内连读多张图片时避免反复查库
_cache_lock = threading.Lock()
_cache = {'value': None, 'expire_at': 0.0}
_CACHE_TTL = 10.0

# 未安装 Pillow 时只提示一次
_pillow_warned = False

# The application runs in one process with concurrent publish workers. Fixed stripes
# prevent duplicate PUTs without retaining a lock for every image ever uploaded.
_image_locks = [threading.Lock() for _ in range(64)]

# 连通性测试用的 1x1 透明 PNG
_TEST_PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8AAAwAB/AF+'
    'b4hRAAAAAElFTkSuQmCC'
)


def normalize_storage_type(value):
    """归一化存储类型

    Returns:
        str: 'local' / 'qiniu' / 'tencent'，无法识别时返回空字符串
    """
    return _STORAGE_TYPE_ALIASES.get((value or '').strip().lower(), '')


def invalidate_storage_config_cache():
    """清空配置缓存（保存配置后调用）"""
    with _cache_lock:
        _cache['value'] = None
        _cache['expire_at'] = 0.0


def _load_db_row():
    """读取 storage_config 单行配置；表不存在或读失败时返回空字典"""
    try:
        row = query('SELECT * FROM storage_config WHERE id = 1', one=True)
    except Exception as exc:  # 表未初始化等情况，回落到 .env
        print(f'[对象存储] 读取存储配置失败，使用 .env 兜底: {exc}')
        return {}
    return row or {}


def _get_storage_config():
    """读取当前存储配置（数据库优先，字段为空时回落 .env）

    Returns:
        dict: storage_type / image_base_url / qiniu_access_key / qiniu_secret_key /
              qiniu_bucket / qiniu_domain / tencent_secret_id / tencent_secret_key /
              tencent_bucket / tencent_region / tencent_endpoint / tencent_domain /
              auto_compress(bool) / compress_max_edge(int) / compress_quality(int)
    """
    now = time.time()
    with _cache_lock:
        if _cache['value'] is not None and now < _cache['expire_at']:
            return dict(_cache['value'])

    row = _load_db_row()
    cfg = {}

    for key in _TEXT_FIELDS:
        value = row.get(key)
        value = (value or '').strip() if isinstance(value, str) else (value or '')
        if not value:
            value = _ENV_DEFAULTS[key]
        cfg[key] = value

    cfg['storage_type'] = normalize_storage_type(cfg['storage_type']) or 'local'

    for key in _NUM_FIELDS:
        value = row.get(key)
        if value is None or value == '':
            cfg[key] = _ENV_DEFAULTS[key]
        else:
            try:
                cfg[key] = int(value)
            except (TypeError, ValueError):
                cfg[key] = _ENV_DEFAULTS[key]

    cfg['auto_compress'] = bool(cfg['auto_compress'])
    cfg['compress_max_edge'] = max(200, min(8000, int(cfg['compress_max_edge'])))
    cfg['compress_quality'] = max(1, min(100, int(cfg['compress_quality'])))

    with _cache_lock:
        _cache['value'] = dict(cfg)
        _cache['expire_at'] = now + _CACHE_TTL

    return cfg


def save_storage_config(updates):
    """保存存储配置到 storage_config 表（只更新白名单字段，幂等）

    Args:
        updates: dict，键为数据库字段名（storage_type / qiniu_access_key ...）

    Returns:
        dict: 保存后的完整配置
    """
    sets = []
    params = []
    for key in _ALL_FIELDS:
        if key not in updates:
            continue
        value = updates[key]
        if key == 'auto_compress':
            value = 1 if value else 0
        elif key in ('compress_max_edge', 'compress_quality'):
            value = int(value)
        else:
            value = (value or '').strip()
            if key in ('image_base_url', 'qiniu_domain', 'tencent_domain', 'tencent_endpoint'):
                value = value.rstrip('/')
            if key == 'storage_type':
                value = normalize_storage_type(value) or 'local'
        sets.append(f'{key} = ?')
        params.append(value)

    if not sets:
        return _get_storage_config()

    # 确保单行配置存在（id 固定为 1）
    execute('INSERT OR IGNORE INTO storage_config (id) VALUES (1)')
    execute(
        f"UPDATE storage_config SET {', '.join(sets)}, updated_at = datetime('now') WHERE id = 1",
        tuple(params),
    )

    invalidate_storage_config_cache()
    return _get_storage_config()


# ===== 七牛云 =====

def _urlsafe_b64encode(data):
    """七牛云 URL Safe Base64 编码（替换 +/ 为 -_）"""
    return base64.urlsafe_b64encode(data).decode('utf-8').rstrip('=')


def _gen_qiniu_token(access_key, secret_key, bucket, key=None):
    """生成七牛云上传 token

    Args:
        access_key: 七牛云 AK
        secret_key: 七牛云 SK
        bucket: 存储空间名
        key: 指定上传的文件名（可选，不指定则由七牛云自动生成）
    """
    # putPolicy: scope=bucket:key（指定 key）或 scope=bucket（自动生成 key）
    scope = f'{bucket}:{key}' if key else bucket
    put_policy = {
        'scope': scope,
        'deadline': int(time.time()) + 3600,  # 1小时有效期
    }
    encoded_put_policy = _urlsafe_b64encode(json.dumps(put_policy).encode('utf-8'))
    sign = hmac.new(secret_key.encode('utf-8'), encoded_put_policy.encode('utf-8'), hashlib.sha1).digest()
    encoded_sign = _urlsafe_b64encode(sign)
    return f'{access_key}:{encoded_sign}:{encoded_put_policy}'


def _post_qiniu(image_data, filename, cfg):
    """把图片 POST 到七牛云上传接口

    Returns:
        str: 七牛云返回的 key（成功）

    Raises:
        RuntimeError: 上传失败（带七牛返回的错误信息）
    """
    ak = cfg['qiniu_access_key']
    sk = cfg['qiniu_secret_key']
    bucket = cfg['qiniu_bucket']

    token = _gen_qiniu_token(ak, sk, bucket, filename)

    # 构造 multipart/form-data
    boundary = '----YunERPBoundary' + _uuid.uuid4().hex[:8]
    body = b''
    # token 字段
    body += f'--{boundary}\r\n'.encode()
    body += b'Content-Disposition: form-data; name="token"\r\n\r\n'
    body += token.encode() + b'\r\n'
    # key 字段
    body += f'--{boundary}\r\n'.encode()
    body += b'Content-Disposition: form-data; name="key"\r\n\r\n'
    body += filename.encode() + b'\r\n'
    # file 字段
    body += f'--{boundary}\r\n'.encode()
    body += f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode()
    body += b'Content-Type: application/octet-stream\r\n\r\n'
    body += image_data + b'\r\n'
    body += f'--{boundary}--\r\n'.encode()

    req = urllib.request.Request(
        'https://upload.qiniup.com',
        data=body,
        method='POST',
    )
    req.add_header('Content-Type', f'multipart/form-data; boundary={boundary}')

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'HTTP {exc.code}: {err_body[:200]}') from exc
    except Exception as exc:
        raise RuntimeError(str(exc)) from exc

    if not result.get('key'):
        raise RuntimeError(f'返回内容异常: {str(result)[:200]}')
    return result['key']


def _upload_to_qiniu(image_data, filename, cfg=None):
    """上传图片到七牛云，返回公网 URL

    使用七牛云 HTTP 上传 API（无需安装 SDK）
    API 文档: https://developer.qiniu.com/kodo/1312/upload

    Returns:
        str: 公网可访问的图片 URL，失败返回 None
    """
    cfg = cfg or _get_storage_config()
    domain = (cfg.get('qiniu_domain') or '').rstrip('/')
    if not all([cfg.get('qiniu_access_key'), cfg.get('qiniu_secret_key'),
                cfg.get('qiniu_bucket'), domain]):
        return None

    try:
        key = _post_qiniu(image_data, filename, cfg)
        return f'{domain}/{key}'
    except Exception as exc:
        print(f'[对象存储] 七牛云上传失败: {exc}')
        return None


# ===== 腾讯云对象存储（COS / 轻量对象存储）=====
#
# 两种鉴权方式，上传失败时自动回退：
#   cos —— 腾讯云 COS 原生签名（q-sign-algorithm=sha1），COS 默认走这个
#   s3  —— AWS Signature V4，部分「轻量对象存储」只暴露 S3 兼容接口
# 两种域名风格也都尝试：
#   虚拟主机风格 https://<bucket>.<endpoint>/<key>   （COS 默认）
#   路径风格     https://<endpoint>/<bucket>/<key>   （多数 S3 兼容服务）
# 因此控制台无论给的是 COS 访问域名还是 S3 Endpoint，都有机会直接跑通。

_MIME_BY_EXT = {
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'png': 'image/png',
    'webp': 'image/webp',
    'gif': 'image/gif',
    'bmp': 'image/bmp',
    'svg': 'image/svg+xml',
}


def _mime_for_key(key):
    """根据对象 key 的扩展名推断 Content-Type"""
    ext = key.rsplit('.', 1)[-1].lower() if '.' in key else 'jpg'
    return _MIME_BY_EXT.get(ext, 'application/octet-stream')


def tencent_missing_fields(cfg):
    """返回腾讯云配置缺失项的中文名（空列表表示配置完整）"""
    checks = (
        ('tencent_secret_id', 'SecretId'),
        ('tencent_secret_key', 'SecretKey'),
        ('tencent_bucket', '存储桶名称'),
    )
    missing = [label for key, label in checks if not cfg.get(key)]
    if not (cfg.get('tencent_region') or cfg.get('tencent_endpoint')):
        missing.append('地域或 Endpoint')
    return missing


def _tencent_upload_targets(cfg, key):
    """列出候选上传地址 [(url, host, path), ...]

    第一个是按配置推断的最可能风格，第二个是备选风格。

    Args:
        cfg: 存储配置
        key: 对象名（如 abc123.jpg）
    """
    bucket = (cfg.get('tencent_bucket') or '').strip()
    region = (cfg.get('tencent_region') or '').strip()
    endpoint = (cfg.get('tencent_endpoint') or '').strip().rstrip('/')
    key_path = '/' + urllib.parse.quote(key, safe='/')

    # 未填 Endpoint：按 COS 规则拼默认域名（地域必填）
    if not endpoint:
        host = f'{bucket}.cos.{region}.myqcloud.com'
        return [(f'https://{host}{key_path}', host, key_path)]

    if '://' not in endpoint:
        endpoint = 'https://' + endpoint
    parsed = urllib.parse.urlparse(endpoint)
    scheme = parsed.scheme or 'https'
    host = parsed.netloc
    base = parsed.path.rstrip('/')

    # 虚拟主机风格：域名本身已带 bucket 前缀时不要重复拼
    if host.startswith(bucket + '.'):
        virtual = (f'{scheme}://{host}{base}{key_path}', host, f'{base}{key_path}')
    else:
        virtual = (f'{scheme}://{bucket}.{host}{base}{key_path}', f'{bucket}.{host}', f'{base}{key_path}')
    # 路径风格：bucket 作为路径前缀
    path_style = (f'{scheme}://{host}{base}/{bucket}{key_path}', host, f'{base}/{bucket}{key_path}')

    prefer_virtual = host.startswith(bucket + '.') or 'myqcloud.com' in host or '.cos.' in host
    if prefer_virtual:
        return [virtual, path_style]
    return [path_style, virtual]


def _cos_authorization(secret_id, secret_key, method, path, headers, expires=1800):
    """生成腾讯云 COS 原生签名（q-sign-algorithm=sha1）

    Args:
        method: HTTP 方法（PUT / GET ...）
        path: 请求路径（如 /abc.jpg，需与实际上送的路径一致）
        headers: 参与签名的请求头 {小写名: 值}，必须包含 host
        expires: 签名有效期（秒）
    """
    now = int(time.time())
    sign_time = f'{now - 60};{now + expires}'
    key_time = sign_time

    sign_key = hmac.new(
        secret_key.encode('utf-8'), key_time.encode('utf-8'), hashlib.sha1
    ).hexdigest()

    header_items = sorted((k.lower(), str(v)) for k, v in headers.items())
    header_string = '&'.join(
        f'{k}={urllib.parse.quote(v, safe="-_.~")}' for k, v in header_items
    )
    q_header_list = ';'.join(k for k, _ in header_items)

    # 无 URL 参数（上传对象不带 query）
    http_string = f'{method.lower()}\n{path}\n\n{header_string}\n'
    string_to_sign = (
        f'sha1\n{sign_time}\n'
        f'{hashlib.sha1(http_string.encode("utf-8")).hexdigest()}\n'
    )
    signature = hmac.new(
        sign_key.encode('utf-8'), string_to_sign.encode('utf-8'), hashlib.sha1
    ).hexdigest()

    return (
        'q-sign-algorithm=sha1'
        f'&q-ak={secret_id}'
        f'&q-sign-time={sign_time}'
        f'&q-key-time={key_time}'
        f'&q-header-list={q_header_list}'
        '&q-url-param-list='
        f'&q-signature={signature}'
    )


def _s3_authorization(secret_id, secret_key, method, path, headers, payload_hash, region=''):
    """生成 AWS Signature V4 鉴权头（S3 兼容接口用）

    Args:
        headers: 参与签名的请求头 {小写名: 值}，必须含 host、x-amz-date、x-amz-content-sha256
        payload_hash: 请求体的 sha256 十六进制值
    """
    amz_date = headers['x-amz-date']
    datestamp = amz_date[:8]
    region = (region or 'us-east-1').strip()
    service = 's3'
    scope = f'{datestamp}/{region}/{service}/aws4_request'

    signed_items = sorted((k.lower(), ' '.join(str(v).split())) for k, v in headers.items())
    canonical_headers = ''.join(f'{k}:{v}\n' for k, v in signed_items)
    signed_headers = ';'.join(k for k, _ in signed_items)

    canonical_request = '\n'.join([
        method.upper(), path, '', canonical_headers, signed_headers, payload_hash,
    ])
    string_to_sign = '\n'.join([
        'AWS4-HMAC-SHA256',
        amz_date,
        scope,
        hashlib.sha256(canonical_request.encode('utf-8')).hexdigest(),
    ])

    key = f'AWS4{secret_key}'.encode('utf-8')
    for part in (datestamp, region, service, 'aws4_request'):
        key = hmac.new(key, part.encode('utf-8'), hashlib.sha256).digest()
    signature = hmac.new(key, string_to_sign.encode('utf-8'), hashlib.sha256).hexdigest()

    return (
        f'AWS4-HMAC-SHA256 Credential={secret_id}/{scope}, '
        f'SignedHeaders={signed_headers}, Signature={signature}'
    )


def _tencent_public_url(cfg, key, upload_url):
    """生成对象的公网访问 URL

    配置了访问域名（CDN / 加速域名）时优先用它；否则直接用上传成功的目标地址
    （COS 的存储桶域名本身即可匿名读，前提是桶为公有读）。
    """
    domain = (cfg.get('tencent_domain') or '').strip().rstrip('/')
    if not domain:
        return upload_url
    if '://' not in domain:
        domain = 'https://' + domain
    return f'{domain}/{urllib.parse.quote(key, safe="/")}'


def _put_tencent_object(image_data, key, cfg):
    """PUT 一个对象到腾讯云，返回 (公网 URL, 命中的签名方式)

    Raises:
        RuntimeError: 所有候选组合都失败（信息里带上代表性错误）
    """
    secret_id = cfg['tencent_secret_id']
    secret_key = cfg['tencent_secret_key']
    region = (cfg.get('tencent_region') or '').strip()
    content_type = _mime_for_key(key)
    payload_hash = hashlib.sha256(image_data).hexdigest()

    errors = []
    for url, host, path in _tencent_upload_targets(cfg, key):
        for mode in ('cos', 's3'):
            try:
                req = urllib.request.Request(url, data=image_data, method='PUT')
                req.add_header('Content-Type', content_type)
                if mode == 'cos':
                    auth = _cos_authorization(
                        secret_id, secret_key, 'PUT', path,
                        {'host': host, 'content-type': content_type},
                    )
                else:
                    amz_date = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
                    sign_headers = {
                        'host': host,
                        'content-type': content_type,
                        'x-amz-content-sha256': payload_hash,
                        'x-amz-date': amz_date,
                    }
                    auth = _s3_authorization(
                        secret_id, secret_key, 'PUT', path,
                        sign_headers, payload_hash, region,
                    )
                    req.add_header('x-amz-content-sha256', payload_hash)
                    req.add_header('x-amz-date', amz_date)
                req.add_header('Authorization', auth)

                with urllib.request.urlopen(req, timeout=30) as resp:
                    resp.read()
                return _tencent_public_url(cfg, key, url), mode
            except urllib.error.HTTPError as exc:
                body = exc.read().decode('utf-8', errors='replace')
                errors.append(f'{mode} 签名 → HTTP {exc.code}: {body[:160]}')
            except Exception as exc:
                errors.append(f'{mode} 签名 → {exc}')

    raise RuntimeError('；'.join(errors[:2]) if errors else '未知错误')


def _upload_to_tencent(image_data, filename, cfg=None):
    """上传图片到腾讯云对象存储，返回公网 URL（失败返回 None）

    Returns:
        str | None: 公网可访问的图片 URL
    """
    cfg = cfg or _get_storage_config()
    if tencent_missing_fields(cfg):
        return None

    try:
        url, mode = _put_tencent_object(image_data, filename, cfg)
        print(f'[对象存储] 腾讯云上传成功（{mode} 签名）: {url}')
        return url
    except Exception as exc:
        print(f'[对象存储] 腾讯云上传失败: {exc}')
        return None


def _check_public_url(url, timeout=10):
    """回读校验：该 URL 能否被匿名访问（Ozon 抓图的前提）

    Returns:
        tuple: (ok: bool, reason: str)
    """
    try:
        req = urllib.request.Request(url, method='GET')
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(1024)
        return True, ''
    except urllib.error.HTTPError as exc:
        hint = '（存储桶或对象不是公有读）' if exc.code in (401, 403) else ''
        return False, f'HTTP {exc.code}{hint}'
    except Exception as exc:
        return False, str(exc)


# ===== 图片压缩 =====

def _compress_image(image_data, ext, max_edge, quality):
    """按配置压缩图片（依赖 Pillow，未安装时原样返回）

    - 等比缩放到最长边 <= max_edge
    - 统一转 JPEG（png/webp 的透明通道铺白底）
    - GIF 不压缩，避免丢失动图

    Returns:
        tuple: (压缩后的二进制, 扩展名)
    """
    global _pillow_warned

    if not max_edge or max_edge <= 0 or not quality:
        return image_data, ext
    if ext.lower() in ('gif', 'svg'):
        return image_data, ext

    try:
        from PIL import Image  # 可选依赖
    except ImportError:
        if not _pillow_warned:
            _pillow_warned = True
            print('[对象存储] 未安装 Pillow，跳过上传前压缩（pip install Pillow 可开启）')
        return image_data, ext

    import io

    try:
        img = Image.open(io.BytesIO(image_data))
        img.load()

        changed = False
        if max(img.size) > max_edge:
            ratio = max_edge / float(max(img.size))
            new_size = (max(1, int(img.width * ratio)), max(1, int(img.height * ratio)))
            img = img.resize(new_size, Image.LANCZOS)
            changed = True

        target_ext = ext.lower()
        if target_ext in ('png', 'webp', 'bmp', 'jpeg', 'jpg') and (
                changed or target_ext in ('png', 'webp', 'bmp') or len(image_data) > 300 * 1024):
            if img.mode in ('RGBA', 'LA', 'P'):
                background = Image.new('RGB', img.size, (255, 255, 255))
                rgba = img.convert('RGBA')
                background.paste(rgba, mask=rgba.split()[-1])
                img = background
            elif img.mode != 'RGB':
                img = img.convert('RGB')

            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=int(quality), optimize=True, progressive=True)
            compressed = buf.getvalue()
            if compressed and len(compressed) < len(image_data):
                return compressed, 'jpg'
            if changed:
                return image_data, ext
        return image_data, ext
    except Exception as exc:
        print(f'[对象存储] 图片压缩失败，使用原图: {exc}')
        return image_data, ext


# ===== 对外主入口 =====

def _image_extension(image_data, ext):
    """Use the bytes to keep identical images independent of the original filename."""
    if image_data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if image_data.startswith(b'\xff\xd8\xff'):
        return 'jpg'
    if image_data.startswith((b'GIF87a', b'GIF89a')):
        return 'gif'
    if image_data.startswith(b'RIFF') and image_data[8:12] == b'WEBP':
        return 'webp'
    ext = (ext or 'jpg').lower().lstrip('.')
    if ext == 'jpeg':
        ext = 'jpg'
    return ext if ext in _MIME_BY_EXT else 'jpg'


def _write_local_image(image_data, filename):
    """Atomically create a content-addressed local image; existing bytes are reused."""
    os.makedirs(Config.UPLOAD_DIR, exist_ok=True)
    filepath = os.path.join(Config.UPLOAD_DIR, filename)
    if not os.path.isfile(filepath):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=Config.UPLOAD_DIR, suffix='.tmp', delete=False) as output:
                temporary = output.name
                output.write(image_data)
            os.replace(temporary, filepath)
        finally:
            if temporary and os.path.isfile(temporary):
                os.remove(temporary)
    return '/uploads/' + filename


def save_draft_image(image_data, ext='jpg'):
    """Stage original bytes locally. Editing and cancelling never upload to OSS."""
    if not image_data or len(image_data) > Config.MAX_IMAGE_SIZE:
        raise ValueError('图片为空或大小超过限制')
    ext = _image_extension(image_data, ext)
    digest = hashlib.sha256(image_data).hexdigest()
    return _write_local_image(image_data, f'draft-{digest}.{ext}')


def _storage_target(cfg):
    """No credentials in the index. Different buckets/endpoints never share entries."""
    provider = cfg.get('storage_type', 'local')
    keys = ('qiniu_bucket', 'qiniu_domain') if provider == 'qiniu' else (
        'tencent_bucket', 'tencent_region', 'tencent_endpoint', 'tencent_domain')
    identity = [provider] + [str(cfg.get(key) or '').strip().rstrip('/') for key in keys]
    return hashlib.sha256(json.dumps(identity).encode('utf-8')).hexdigest()


def image_uploaded_at(url):
    """Only successful cloud PUT receipts provide an original upload time (UTC)."""
    row = query('SELECT created_at FROM image_storage_objects WHERE url=? ORDER BY created_at LIMIT 1',
                (url,), one=True)
    value = row.get('created_at') if row else None
    return value.replace(' ', 'T') + '+00:00' if value else None


def save_image(image_data, ext='jpg', *, cfg=None, on_progress=None):
    """保存图片二进制数据，返回公网可访问的 URL

    根据配置自动选择存储方式：
    - storage_type=local（默认）: 保存到本地 uploads，URL 依赖 image_base_url
    - storage_type=qiniu/tencent: 按图片内容复用成功上传的 URL；上传失败保留草稿并报错

    Args:
        image_data: 图片二进制数据
        ext: 文件扩展名（jpg/png/webp/gif）

    Returns:
        str: 图片 URL
    """
    from services.image_publish_progress import image_event
    cfg = cfg or _get_storage_config()
    if not image_data or len(image_data) > Config.MAX_IMAGE_SIZE:
        raise ValueError('图片为空或大小超过限制')
    ext = _image_extension(image_data, ext)

    if cfg['auto_compress']:
        image_event(on_progress, 'compressing', '正在压缩图片')
        image_data, ext = _compress_image(
            image_data, ext, cfg['compress_max_edge'], cfg['compress_quality']
        )

    digest = hashlib.sha256(image_data).hexdigest()
    filename = f'image-{digest}.{ext}'
    if cfg['storage_type'] in ('qiniu', 'tencent'):
        target = _storage_target(cfg)
        lock = _image_locks[int(hashlib.sha256((target + digest).encode()).hexdigest()[:8], 16) % len(_image_locks)]
        with lock:
            cached = query(
                'SELECT url, created_at FROM image_storage_objects WHERE storage_target=? AND content_hash=?',
                (target, digest), one=True,
            )
            if cached:
                image_event(on_progress, 'reused', '已上传过，复用云端图片', cached['url'],
                            uploadedAt=image_uploaded_at(cached['url']) if on_progress else None)
                return cached['url']
            uploader = _upload_to_qiniu if cfg['storage_type'] == 'qiniu' else _upload_to_tencent
            image_event(on_progress, 'uploading', '正在上传至' + ('七牛云' if cfg['storage_type'] == 'qiniu' else '腾讯云'))
            url = uploader(image_data, filename, cfg)
            if not url:
                raise RuntimeError('图片上传云端失败，原图片仍保留，可稍后重试')
            execute(
                'INSERT OR REPLACE INTO image_storage_objects '
                '(storage_target,content_hash,object_key,url,size_bytes) VALUES (?,?,?,?,?)',
                (target, digest, filename, url, len(image_data)),
            )
            image_event(on_progress, 'uploaded', '已上传至云端', url,
                        uploadedAt=image_uploaded_at(url) if on_progress else None)
            return url

    path = _write_local_image(image_data, filename)
    base_url = (cfg['image_base_url'] or '').rstrip('/')
    if not base_url:
        base_url = 'http://localhost:5000'
    url = base_url + path
    image_event(on_progress, 'hosted', '由本地服务器托管，未上传云端', url)
    return url


def test_connection(cfg):
    """测试存储配置是否可用（设置页「测试连接」）

    七牛云：实传一张 1x1 测试图，返回可访问 URL
    腾讯云：实传一张 1x1 测试图，并回读校验公网可访问性
    本地存储：校验公网图片域名（非内网、带协议）与 uploads 目录可写

    Args:
        cfg: dict，同 _get_storage_config() 的返回结构

    Returns:
        dict: {ok: bool, message: str, url?: str}
    """
    cfg = cfg or _get_storage_config()
    storage_type = (cfg.get('storage_type') or 'local').lower()

    if storage_type == 'qiniu':
        missing = [
            label for key, label in (
                ('qiniu_access_key', 'AccessKey'),
                ('qiniu_secret_key', 'SecretKey'),
                ('qiniu_bucket', 'Bucket'),
                ('qiniu_domain', '访问域名'),
            ) if not cfg.get(key)
        ]
        if missing:
            return {'ok': False, 'message': f'七牛云配置不完整，缺少：{"、".join(missing)}'}

        key = f'yunerp-test-{int(time.time())}.png'
        try:
            _post_qiniu(_TEST_PNG, key, cfg)
        except Exception as exc:
            return {'ok': False, 'message': f'七牛云上传测试失败：{exc}'}

        url = f'{(cfg.get("qiniu_domain") or "").rstrip("/")}/{key}'
        return {
            'ok': True,
            'message': '七牛云连接正常，测试图片已上传',
            'url': url,
            'key': key,
        }

    if storage_type == 'tencent':
        missing = tencent_missing_fields(cfg)
        if missing:
            return {'ok': False, 'message': f'腾讯云配置不完整，缺少：{"、".join(missing)}'}

        key = f'yunerp-test-{int(time.time())}.png'
        try:
            url, mode = _put_tencent_object(_TEST_PNG, key, cfg)
        except Exception as exc:
            return {'ok': False, 'message': f'腾讯云上传测试失败：{exc}'}

        sign_label = 'COS 原生签名' if mode == 'cos' else 'S3 签名'
        readable, reason = _check_public_url(url)
        if not readable:
            return {
                'ok': False,
                'message': (
                    f'上传成功（{sign_label}），但公网访问失败：{reason}'
                    '。请把存储桶权限设为「公有读」后重试'
                ),
                'url': url,
                'key': key,
                'signMode': mode,
            }
        return {
            'ok': True,
            'message': f'腾讯云连接正常（{sign_label}），测试图片已上传且公网可访问',
            'url': url,
            'key': key,
            'signMode': mode,
        }

    # 本地存储
    base = (cfg.get('image_base_url') or '').strip().rstrip('/')
    if not base:
        return {
            'ok': False,
            'message': '本地存储未配置公网访问域名：Ozon 无法访问生成的 localhost 图片地址',
        }
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return {'ok': False, 'message': f'图片域名格式不正确：{base}'}
    if parsed.hostname in ('localhost', '127.0.0.1', '::1'):
        return {'ok': False, 'message': f'图片域名 {base} 是内网地址，Ozon 服务器无法访问'}

    try:
        os.makedirs(Config.UPLOAD_DIR, exist_ok=True)
        probe = os.path.join(Config.UPLOAD_DIR, '.write_test')
        with open(probe, 'wb') as f:
            f.write(b'ok')
        os.remove(probe)
    except OSError as exc:
        return {'ok': False, 'message': f'本地图片目录不可写：{exc}'}

    message = f'本地存储可用，图片访问前缀：{base}'
    if parsed.scheme != 'https':
        message += '（当前为 HTTP，部分 Ozon 类目可能要求 HTTPS）'
    return {'ok': True, 'message': message}


def get_storage_usage():
    """统计本地 uploads 目录占用

    Returns:
        dict: {fileCount: int, totalBytes: int, uploadDir: str}
    """
    file_count = 0
    total_bytes = 0
    root = Config.UPLOAD_DIR
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                try:
                    total_bytes += os.path.getsize(os.path.join(dirpath, name))
                except OSError:
                    continue
                file_count += 1
    except OSError as exc:
        print(f'[对象存储] 统计图片占用失败: {exc}')

    return {
        'fileCount': file_count,
        'totalBytes': total_bytes,
        'uploadDir': root,
    }
