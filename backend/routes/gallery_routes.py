"""图库与 AI 图片生成 API。"""
import base64
import hashlib
import json
import os
import re
import uuid
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import requests
from flask import Blueprint, request, send_from_directory

from config import DATA_DIR, Config
from db import execute, query
from services.ai_config_service import get_ai_config, provider_http_error
from utils.response import success_response, error_response, handle_errors
from utils import net_guard


gallery_bp = Blueprint('gallery', __name__)
GALLERY_DIR = os.path.join(DATA_DIR, 'gallery')
os.makedirs(GALLERY_DIR, exist_ok=True)
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _safe_name(name):
    name = re.sub(r'[^\w\-. ]+', '_', str(name or ''), flags=re.UNICODE).strip(' ._')
    return name[:120] or 'image'


def _row_to_dict(row):
    item = dict(row)
    item['id'] = str(item['id'])
    item['favorite'] = bool(item.get('favorite'))
    try:
        item['tags'] = json.loads(item.get('tags') or '[]')
    except (TypeError, ValueError):
        item['tags'] = []
    item['url'] = f"/api/gallery/files/{item['filename']}"
    item['location'] = 'local'
    return item


def _create_asset(filename, original_name, size, source='upload', prompt='', tags=None):
    asset_id = execute(
        """INSERT INTO gallery_assets
           (filename, original_name, title, mime_type, file_size, source, prompt, tags, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (filename, original_name, os.path.splitext(original_name)[0],
         f"image/{os.path.splitext(filename)[1].lower().lstrip('.').replace('jpg', 'jpeg')}",
         size, source, prompt, json.dumps(tags or [], ensure_ascii=False), _now(), _now()),
    )
    return _row_to_dict(query('SELECT * FROM gallery_assets WHERE id = ?', (asset_id,), one=True))


def _save_bytes(data, original_name, source='upload', prompt='', tags=None):
    if len(data) > Config.MAX_IMAGE_SIZE:
        raise ValueError('图片超过 10MB 限制')
    ext = os.path.splitext(original_name)[1].lower().lstrip('.')
    if ext not in ALLOWED_EXTENSIONS:
        ext = 'png'
    filename = f"{uuid.uuid4().hex}.{ext}"
    with open(os.path.join(GALLERY_DIR, filename), 'wb') as file:
        file.write(data)
    return _create_asset(filename, _safe_name(original_name), len(data), source, prompt, tags)


@gallery_bp.route('/gallery', methods=['GET'])
@handle_errors
def list_gallery():
    keyword = request.args.get('keyword', '').strip()
    source = request.args.get('source', '').strip()
    favorite = request.args.get('favorite', '').strip()
    conditions, params = [], []
    if keyword:
        conditions.append('(title LIKE ? OR original_name LIKE ? OR tags LIKE ? OR prompt LIKE ?)')
        params.extend([f'%{keyword}%'] * 4)
    if source:
        conditions.append('source = ?')
        params.append(source)
    if favorite in ('1', 'true'):
        conditions.append('favorite = 1')
    where = (' WHERE ' + ' AND '.join(conditions)) if conditions else ''
    rows = query(f'SELECT * FROM gallery_assets{where} ORDER BY created_at DESC', params)
    return success_response(data={'list': [_row_to_dict(row) for row in rows], 'total': len(rows)})


def _image_identity(url, cfg):
    try:
        return _resolved_image_identity(url, cfg)
    except (TypeError, ValueError):
        return hashlib.sha256(str(url).encode()).hexdigest(), 'remote'


def _original_image_url(url):
    """Unwrap previews without fetching or resolving the destination."""
    value = str(url or '').strip()
    for _ in range(4):
        parsed = urlsplit(value)
        if parsed.path.rstrip('/') != '/api/image_proxy':
            break
        inner = parse_qs(parsed.query).get('url', [''])[0]
        if not inner or inner == value:
            break
        value = inner
    if value.startswith('//'):
        value = 'https:' + value
    return value


def _resolved_image_identity(url, cfg):
    """Classify the actual origin without downloading or resolving its hostname."""
    from services.image_transfer_service import _local_origin
    value = _original_image_url(url)
    parsed = urlsplit(value)
    local_path = parsed.path.startswith(('/uploads/', '/api/gallery/files/'))
    portable = bool(re.fullmatch(r'/uploads/draft-[a-f0-9]{64}\.(jpg|png|webp|gif|bmp|svg)', parsed.path))
    local = local_path and (portable or _local_origin(value, cfg))
    identity = parsed.path if local else parsed._replace(fragment='').geturl()
    return hashlib.sha256(identity.encode()).hexdigest(), 'local' if local else 'remote'


REMOTE_IMAGE_TYPES = ('ozon', 'supplier', 'qiniu', 'tencent', 'cloud', 'other')


def _remote_image_type(url, cfg, source=''):
    from services.image_transfer_service import _matches_base
    try:
        value = _original_image_url(url)
        host = (urlsplit(value).hostname or '').lower()
        def domain(root):
            return host == root or host.endswith('.' + root)
        if _matches_base(value, cfg.get('qiniu_domain')):
            return 'qiniu'
        if _matches_base(value, cfg.get('tencent_domain')):
            return 'tencent'
        if cfg.get('tencent_bucket') and (cfg.get('tencent_endpoint') or cfg.get('tencent_region')):
            from services.storage_service import _tencent_upload_targets
            if any(_matches_base(value, target[0].rsplit('/', 1)[0])
                   for target in _tencent_upload_targets(cfg, '_probe.jpg')):
                return 'tencent'
        if any(domain(root) for root in ('ozon.ru', 'ozone.ru', 'ozonstatic.ru', 'ozonstatic.cn')):
            return 'ozon'
        if any(domain(root) for root in ('alicdn.com', '1688.com', 'taobao.com', 'tmall.com')):
            return 'supplier'
        if any(domain(root) for root in ('qiniucdn.com', 'clouddn.com', 'qnssl.com')):
            return 'qiniu'
        if domain('myqcloud.com'):
            return 'tencent'
    except (TypeError, ValueError):
        pass
    return 'cloud' if source == 'cloud' else 'other'


def _material_image_urls(product):
    urls = []
    for field in ('collectedImages', 'images', 'detailImages', 'sourceImages'):
        if isinstance(product.get(field), list):
            urls.extend(product[field])
    for field in ('skus', 'skuList'):
        skus = product.get(field)
        for sku in skus if isinstance(skus, list) else []:
            if not isinstance(sku, dict):
                continue
            if isinstance(sku.get('images'), list):
                urls.extend(sku['images'])
            urls.extend(sku.get(key) for key in ('image', 'coverImage', 'primary_image'))
    return urls


def _valid_image_urls(urls):
    seen = set()
    for url in urls:
        if not isinstance(url, str) or not url.strip():
            continue
        url = url.strip()
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if not (parsed.scheme in ('http', 'https') and parsed.netloc
                or url.startswith('//') and parsed.netloc
                or url.startswith(('/uploads/', '/api/gallery/files/', '/api/image_proxy?'))):
            continue
        if url not in seen:
            seen.add(url)
            yield url


def _product_image_assets():
    """Read saved product materials without importing them or changing SKU images."""
    for row in query('SELECT id, data, updated_at FROM products ORDER BY updated_at DESC, id DESC'):
        try:
            product = json.loads(row['data'])
        except (TypeError, ValueError):
            continue
        if not isinstance(product, dict):
            continue
        for url in _valid_image_urls(_material_image_urls(product)):
            yield {
                'id': 'product-' + hashlib.sha256(url.encode()).hexdigest(),
                'url': url, 'title': product.get('title') or '采集商品图片',
                'source': 'product', 'product_id': row['id'],
                'file_size': None, 'tags': [], 'favorite': False, 'readonly': True,
                'created_at': product.get('updatedAt') or row['updated_at'],
            }


def _online_image_assets():
    """Only read already-synced cards and editor snapshots; no Seller API calls."""
    rows = query('SELECT p.id,p.title,p.image,p.store,p.last_synced_at,p.updated_at,'
                 'e.snapshot_json FROM online_products p LEFT JOIN online_product_editor e ON e.product_id=p.id '
                 'ORDER BY p.updated_at DESC,p.id DESC')
    for row in rows:
        urls = [row['image']]
        try:
            snapshot = json.loads(row['snapshot_json'] or '{}')
            if isinstance(snapshot, dict):
                urls.extend(_material_image_urls(snapshot))
        except (TypeError, ValueError):
            pass
        for url in _valid_image_urls(urls):
            yield {'id': 'ozon-' + hashlib.sha256(url.encode()).hexdigest(),
                   'url': url, 'title': row['title'] or 'Ozon 同步商品图片',
                   'source': 'ozon', 'online_product_id': row['id'], 'store_name': row['store'],
                   'file_size': None, 'tags': [], 'favorite': False, 'readonly': True,
                   'created_at': row['last_synced_at'] or row['updated_at']}


def _cloud_image_assets():
    """The successful-upload ledger is evidence of cloud storage, not a new upload."""
    for row in query('SELECT url,object_key,size_bytes,created_at FROM image_storage_objects ORDER BY created_at DESC'):
        for url in _valid_image_urls([row['url']]):
            yield {'id': 'cloud-' + hashlib.sha256(url.encode()).hexdigest(),
                   'url': url, 'title': row['object_key'] or '云存储图片', 'source': 'cloud',
                   'cloudObjectKey': row['object_key'],
                   'file_size': row['size_bytes'], 'tags': [], 'favorite': False, 'readonly': True,
                   'created_at': row['created_at']}


@gallery_bp.route('/gallery/library', methods=['GET'])
@handle_errors
def image_library():
    """A paged view of uploaded, generated and collected images, deduplicated by URL."""
    page = max(1, request.args.get('page', 1, type=int) or 1)
    page_size = min(60, max(1, request.args.get('pageSize', 12, type=int) or 12))
    source = request.args.get('source', '').strip()
    keyword = request.args.get('keyword', '').strip().casefold()
    favorite = request.args.get('favorite', '') in ('1', 'true')
    location = request.args.get('location', '').strip()
    remote_type = request.args.get('remoteType', '').strip()
    if location not in ('', 'local', 'remote'):
        return error_response('图片位置仅支持 local 或 remote', 400)
    if remote_type and remote_type not in REMOTE_IMAGE_TYPES:
        return error_response('不支持的远程图片分类', 400)
    from services.storage_service import _get_storage_config
    cfg = _get_storage_config()
    from services.cloud_image_service import managed_objects
    tencent_objects = {_image_identity(row['url'], cfg)[0]: object_id
                       for object_id, row in managed_objects({**cfg, 'storage_type': 'tencent'}).items()}
    hidden = {row['url_hash'] for row in query('SELECT url_hash FROM image_library_hidden')}
    cloud_assets = list(_cloud_image_assets())
    cloud_keys = {_image_identity(asset['url'], cfg)[0]: asset['cloudObjectKey'] for asset in cloud_assets}
    assets = [_row_to_dict(row) for row in query('SELECT * FROM gallery_assets ORDER BY created_at DESC, id DESC')]
    if source in ('', 'product') and not favorite:
        assets.extend(_product_image_assets())
    if source in ('', 'ozon') and not favorite:
        assets.extend(_online_image_assets())
    if source in ('', 'cloud') and not favorite:
        assets.extend(cloud_assets)
    assets.sort(key=lambda asset: (str(asset.get('created_at') or ''), str(asset['id'])), reverse=True)
    unique = {}
    for asset in assets:
        image_hash, asset['location'] = _image_identity(asset['url'], cfg)
        evidence = 'cloud' if image_hash in cloud_keys else asset['source']
        asset['remote_type'] = _remote_image_type(asset['url'], cfg, evidence) if asset['location'] == 'remote' else ''
        if image_hash in cloud_keys:
            # Preserve the actual object key even when a product reference wins deduplication.
            asset['cloudObjectKey'] = cloud_keys[image_hash]
        if image_hash in tencent_objects:
            asset['cloudObjectId'] = tencent_objects[image_hash]
        if (asset.get('readonly') and image_hash in hidden) or (location and asset['location'] != location):
            continue
        if remote_type and asset['remote_type'] != remote_type:
            continue
        if (source and asset['source'] != source) or (favorite and not asset.get('favorite')):
            continue
        if keyword and keyword not in ' '.join(str(asset.get(key) or '') for key in
                                              ('title', 'original_name', 'tags', 'prompt', 'url', 'cloudObjectKey')).casefold():
            continue
        # Prefer a managed asset when the same URL is also referenced by a product.
        if image_hash not in unique or (unique[image_hash].get('readonly') and not asset.get('readonly')):
            unique[image_hash] = asset
    assets = list(unique.values())
    total = len(assets)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    start = (page - 1) * page_size
    return success_response(data={'list': assets[start:start + page_size], 'total': total,
                                  'page': page, 'pageSize': page_size, 'pages': pages})


@gallery_bp.route('/gallery/library/tencent/delete', methods=['POST'])
@handle_errors
def delete_tencent_library_image():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get('confirmed') is not True or not isinstance(body.get('objectId'), str):
        return error_response('请确认要删除的腾讯云原图')
    from services.cloud_image_service import delete_tencent_image
    result = delete_tencent_image(body['objectId'])
    message = ('腾讯云原图已添加删除标记，历史版本仍保留' if result['deleteMarker'] else
               '云端文件已不存在，已清除上传缓存' if result['status'] == 'missing' else '腾讯云原图已删除')
    return success_response(data=result, msg=message)


def _managed_file_in_use(filename):
    """Retain local bytes referenced by any saved field, including Rich Content."""
    path = '/api/gallery/files/' + filename
    def contains(value):
        if isinstance(value, str):
            if path in value:
                return True
            # Rich Content can be serialized JSON with escaped solidus characters.
            if value.lstrip().startswith(('{', '[')):
                try:
                    return contains(json.loads(value))
                except (TypeError, ValueError):
                    pass
        elif isinstance(value, dict):
            return any(contains(child) for child in value.values())
        elif isinstance(value, list):
            return any(contains(child) for child in value)
        return False
    records = query('SELECT data FROM products UNION ALL SELECT image AS data FROM online_products '
                    'UNION ALL SELECT snapshot_json AS data FROM online_product_editor '
                    'UNION ALL SELECT draft_json AS data FROM online_product_editor WHERE draft_json IS NOT NULL')
    for row in records:
        try:
            if contains(json.loads(row['data'])):
                return True
        except (TypeError, ValueError):
            # A malformed legacy record may still contain a valid image reference.
            if path in str(row['data']):
                return True
    return False


def _remove_library_asset(asset, cfg):
    image_hash, location = _image_identity(asset['url'], cfg)
    retained = bool(asset.get('readonly'))
    if not retained:
        filename = asset['filename']
        root = os.path.realpath(GALLERY_DIR)
        path = os.path.realpath(os.path.join(root, filename))
        if os.path.dirname(path) != root or os.path.basename(filename) != filename:
            raise ValueError('图库文件路径无效')
        retained = _managed_file_in_use(filename)
        if not retained and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                retained = True  # Windows may temporarily lock a previewed file.
        execute('DELETE FROM gallery_assets WHERE id = ?', (asset['id'],))
    execute('INSERT OR IGNORE INTO image_library_hidden (url_hash) VALUES (?)', (image_hash,))
    return {'id': asset['id'], 'status': 'deleted', 'location': location, 'fileRetained': retained}


@gallery_bp.route('/gallery/library/batch/delete', methods=['POST'])
@handle_errors
def batch_delete_library_assets():
    body = request.get_json(silent=True)
    ids = body.get('ids') if isinstance(body, dict) else None
    if not isinstance(ids, list) or not ids or len(ids) > 500 or any(
            isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip() for value in ids):
        return error_response('请选择 1 至 500 张图片', 400)
    ids = list(dict.fromkeys(str(value) for value in ids))
    from services.storage_service import _get_storage_config
    cfg = _get_storage_config()
    assets = {asset['id']: asset for asset in _product_image_assets()}
    assets.update((asset['id'], asset) for asset in _online_image_assets())
    assets.update((asset['id'], asset) for asset in _cloud_image_assets())
    assets.update((str(row['id']), _row_to_dict(row)) for row in query('SELECT * FROM gallery_assets'))
    results = []
    for asset_id in ids:
        asset = assets.get(asset_id)
        if not asset:
            results.append({'id': asset_id, 'status': 'missing'})
            continue
        try:
            results.append(_remove_library_asset(asset, cfg))
        except Exception as exc:
            results.append({'id': asset_id, 'status': 'failed', 'error': str(exc)})
    deleted = sum(row['status'] == 'deleted' for row in results)
    failed = sum(row['status'] == 'failed' for row in results)
    return success_response(data={'results': results, 'deleted': deleted, 'failed': failed,
                                  'missing': len(results) - deleted - failed},
                            msg=f'已从图片库删除 {deleted} 张' + (f'，{failed} 张失败' if failed else ''))


@gallery_bp.route('/gallery/upload', methods=['POST'])
@handle_errors
def upload_gallery():
    files = request.files.getlist('files') or ([request.files['file']] if 'file' in request.files else [])
    if not files:
        return error_response('请选择图片文件', 400)
    tags = [tag.strip() for tag in request.form.get('tags', '').split(',') if tag.strip()]
    assets = []
    for uploaded in files[:30]:
        ext = os.path.splitext(uploaded.filename or '')[1].lower().lstrip('.')
        if ext not in ALLOWED_EXTENSIONS:
            return error_response(f'不支持的图片格式: {uploaded.filename}', 400)
        assets.append(_save_bytes(uploaded.read(), uploaded.filename, tags=tags))
    return success_response(data=assets, msg=f'已上传 {len(assets)} 张图片')


@gallery_bp.route('/gallery/<int:asset_id>', methods=['PUT'])
@handle_errors
def update_gallery(asset_id):
    body = request.get_json(silent=True) or {}
    allowed = {}
    if 'title' in body:
        allowed['title'] = _safe_name(body['title'])
    if 'favorite' in body:
        allowed['favorite'] = 1 if body['favorite'] else 0
    if 'tags' in body:
        allowed['tags'] = json.dumps([str(x).strip() for x in body['tags'] if str(x).strip()], ensure_ascii=False)
    if not allowed:
        return error_response('没有可更新字段', 400)
    sets = [f'{key} = ?' for key in allowed] + ['updated_at = ?']
    execute(f"UPDATE gallery_assets SET {', '.join(sets)} WHERE id = ?", list(allowed.values()) + [_now(), asset_id])
    row = query('SELECT * FROM gallery_assets WHERE id = ?', (asset_id,), one=True)
    return success_response(data=_row_to_dict(row), msg='素材已更新') if row else error_response('素材不存在', 404)


@gallery_bp.route('/gallery/<int:asset_id>', methods=['DELETE'])
@handle_errors
def delete_gallery(asset_id):
    row = query('SELECT * FROM gallery_assets WHERE id = ?', (asset_id,), one=True)
    if not row:
        return error_response('素材不存在', 404)
    from services.storage_service import _get_storage_config
    result = _remove_library_asset(_row_to_dict(row), _get_storage_config())
    return success_response(data=result, msg='素材已从图库删除，商品引用的文件已保留' if result['fileRetained'] else '素材已删除')


@gallery_bp.route('/gallery/files/<path:filename>', methods=['GET'])
def gallery_file(filename):
    return send_from_directory(GALLERY_DIR, os.path.basename(filename))


def _image_format(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpeg'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp'
    raise ValueError('仅支持 PNG、JPEG 或 WebP 图片')


@gallery_bp.route('/ai/images/generate', methods=['POST'])
@handle_errors
def generate_ai_images():
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return error_response('AI 请求参数格式不正确', 400)
    prompt = str(body.get('prompt') or '').strip()
    if not prompt:
        return error_response('请输入图片描述', 400)
    count = body.get('count', 1)
    if type(count) is not int or not 1 <= count <= 4:
        return error_response('每次可生成 1 至 4 张图片', 400)
    size = body.get('size') or '1024x1024'
    if size not in ('1024x1024', '1536x1024', '1024x1536'):
        return error_response('不支持的图片尺寸', 400)
    config = get_ai_config()
    if not config.get('api_key') or not config.get('base_url'):
        return error_response('请先在模型管理配置支持图片生成的 API', 400)
    model = str(body.get('model') or '').strip() or 'gpt-image-1'
    payload = {'model': model, 'prompt': prompt, 'n': count, 'size': size}
    if body.get('transparent'):
        payload.update(background='transparent',output_format='png')
    reference = str(body.get('referenceUrl') or '').strip()
    if reference:
        try:
            data, _ = net_guard.open_url(reference, timeout=20, max_bytes=Config.MAX_IMAGE_SIZE)
            ext = _image_format(data)
        except (ValueError, OSError):
            return error_response('参考图读取失败，请使用可公开访问的 PNG、JPEG 或 WebP 图片', 400)
        endpoint = '/images/edits'
        options = {'data': payload, 'files': {'image': (f'reference.{ext}', data, f'image/{ext}')}}
    else:
        endpoint = '/images/generations'
        options = {'json': payload}
    try:
        response = requests.post(
            config['base_url'].rstrip('/') + endpoint, **options, timeout=(10, 180),
            headers={'Authorization': f"Bearer {config['api_key']}"}, allow_redirects=False,
        )
        if not 200 <= response.status_code < 300:
            return error_response(provider_http_error(response.status_code), 502)
        result = response.json()
    except ValueError:
        return error_response('AI 服务返回了无法解析的响应', 502)
    except requests.RequestException:
        return error_response('AI 服务连接失败或超时，请稍后重试', 502)

    assets = []
    items = result.get('data') if isinstance(result, dict) else None
    for index, item in enumerate(items[:count] if isinstance(items, list) else []):
        if not isinstance(item, dict):
            continue
        try:
            if item.get('b64_json'):
                image_data = base64.b64decode(item['b64_json'], validate=True)
            elif item.get('url'):
                image_data, _ = net_guard.open_url(
                    item['url'], timeout=15, max_bytes=Config.MAX_IMAGE_SIZE
                )
            else:
                continue
            ext = _image_format(image_data)
            assets.append(_save_bytes(image_data, f'ai-{index + 1}.{ext}', 'ai', prompt, ['AI生成']))
        except (ValueError, OSError, TypeError):
            # Keep successful images and report the saved count to the user.
            continue
    if not assets:
        return error_response('模型未返回可保存的图片', 502)
    return success_response(data={'assets': assets, 'model': model}, msg=f'已生成并保存 {len(assets)} 张图片')
