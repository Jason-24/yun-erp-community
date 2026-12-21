"""Delete only content-addressed Tencent objects recorded by this application."""
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from config import Config
from db import query, execute
from services import storage_service as storage


def tencent_config():
    return {**storage._get_storage_config(), 'storage_type': 'tencent'}


def managed_objects(cfg):
    rows = query('SELECT * FROM image_storage_objects WHERE storage_target=?', (storage._storage_target(cfg),))
    return {'cloud-' + hashlib.sha256(row['url'].encode()).hexdigest(): row for row in rows
            if re.fullmatch(r'image-[a-f0-9]{64}\.(jpg|jpeg|png|webp|gif|bmp|svg)', row['object_key'])
            and row['object_key'].startswith('image-' + row['content_hash'] + '.')}


def _in_use(urls):
    # An image being prepared by a worker may not yet appear in its saved payload.
    if query("SELECT id FROM publish_tasks WHERE status IN ('pending','processing') LIMIT 1", one=True):
        return '当前有上架任务正在执行，请等待任务结束后删除云端图片'
    needles = [urllib.parse.unquote(url).replace('\\/', '/') for url in urls]

    def contains(value):
        if isinstance(value, str):
            text = urllib.parse.unquote(value).replace('\\/', '/')
            if any(url in text for url in needles):
                return True
            if value.lstrip().startswith(('{', '[')):
                try:
                    return contains(json.loads(value))
                except (ValueError, TypeError):
                    pass
        elif isinstance(value, dict):
            return any(contains(child) for child in value.values())
        elif isinstance(value, list):
            return any(contains(child) for child in value)
        return False

    records = query('SELECT data FROM products UNION ALL SELECT data FROM publish_records '
                    'UNION ALL SELECT image AS data FROM online_products '
                    'UNION ALL SELECT snapshot_json AS data FROM online_product_editor '
                    'UNION ALL SELECT draft_json AS data FROM online_product_editor WHERE draft_json IS NOT NULL')
    return '图片仍被商品、上架记录、SKU 或图文详情引用，请先替换或移除引用后再删除' if any(contains(row['data']) for row in records) else ''


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(url, host, path, method, mode, cfg):
    headers = {'host': host}
    if mode == 'cos':
        auth = storage._cos_authorization(cfg['tencent_secret_id'], cfg['tencent_secret_key'], method, path, headers)
    else:
        digest = hashlib.sha256(b'').hexdigest()
        headers.update({'x-amz-date': time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()), 'x-amz-content-sha256': digest})
        auth = storage._s3_authorization(cfg['tencent_secret_id'], cfg['tencent_secret_key'], method,
                                          path, headers, digest, cfg.get('tencent_region'))
    request = urllib.request.Request(url, method=method, headers={**headers, 'Authorization': auth})
    return urllib.request.build_opener(_NoRedirect()).open(request, timeout=15)


def _delete_object(row, cfg):
    # Public CDN URLs can hide which COS/S3 path accepted the upload. Probe and
    # verify the content before deleting the exact authenticated destination.
    missing = 0
    targets = storage._tencent_upload_targets(cfg, row['object_key'])
    for url, host, path in targets:
        absent = False
        for mode in ('cos', 's3'):
            try:
                with _request(url, host, path, 'GET', mode, cfg) as response:
                    content = response.read(Config.MAX_IMAGE_SIZE + 1)
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    absent = True
                    break
                if error.code in (401, 403):
                    continue
                raise ValueError(f'腾讯云对象校验失败（HTTP {error.code}），本地记录已保留')
            except (OSError, urllib.error.URLError):
                raise ValueError('腾讯云连接失败，未确认删除；本地记录已保留，可稍后重试')
            if hashlib.sha256(content).hexdigest() != row['content_hash']:
                raise ValueError('云端文件内容与上传记录不一致，已停止删除')
            try:
                with _request(url, host, path, 'DELETE', mode, cfg) as response:
                    if response.status not in (200, 204):
                        raise ValueError('腾讯云未确认删除成功，本地记录已保留')
                    marker = response.headers.get('x-cos-delete-marker') or response.headers.get('x-amz-delete-marker')
                    return {'status': 'deleted', 'deleteMarker': str(marker).lower() == 'true'}
            except urllib.error.HTTPError as error:
                if error.code == 403:
                    raise ValueError('腾讯云拒绝删除，请检查密钥是否具有 cos:DeleteObject 权限；本地记录已保留')
                raise ValueError(f'腾讯云删除失败（HTTP {error.code}），本地记录已保留')
            except (OSError, urllib.error.URLError):
                raise ValueError('腾讯云删除结果未能确认，本地记录已保留，请稍后刷新重试')
        missing += int(absent)
    if missing == len(targets):
        return {'status': 'missing', 'deleteMarker': False}
    raise ValueError('无法校验腾讯云文件，请检查存储配置及读取权限；本地记录已保留')


def delete_tencent_image(object_id):
    cfg = tencent_config()
    if storage.tencent_missing_fields(cfg):
        raise ValueError('请先完成腾讯云存储配置')
    row = managed_objects(cfg).get(object_id)
    if not row:
        raise ValueError('未找到当前腾讯云配置下的系统上传记录，无法删除云端原图')
    target, digest = row['storage_target'], row['content_hash']
    lock = storage._image_locks[int(hashlib.sha256((target + digest).encode()).hexdigest()[:8], 16) % len(storage._image_locks)]
    with lock:
        # A second delete/upload may have completed while waiting for this lock.
        if not query('SELECT 1 FROM image_storage_objects WHERE storage_target=? AND content_hash=?', (target, digest), one=True):
            return {'status': 'missing', 'deleteMarker': False}
        aliases = [row['url']] + [item[0] for item in storage._tencent_upload_targets(cfg, row['object_key'])]
        reason = _in_use(aliases + [row['object_key']])
        if reason:
            raise ValueError(reason)
        result = _delete_object(row, cfg)
        # Only after a confirmed delete/missing result may future uploads stop
        # reusing the old public URL. Keep local drafts and product data intact.
        execute('DELETE FROM image_storage_objects WHERE content_hash=? AND (storage_target=? OR url=?)',
                (digest, target, row['url']))
        return {**result, 'objectId': object_id}
