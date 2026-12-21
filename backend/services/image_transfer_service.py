"""Local draft images and the single promotion path used immediately before publishing."""
import base64
import ipaddress
import os
import re
import urllib.parse

from config import Config, DATA_DIR
from utils import net_guard
from services import storage_service as storage


def has_public_hosting(cfg):
    if cfg['storage_type'] in ('qiniu', 'tencent'):
        return True  # Incomplete cloud settings must fail rather than submit a local draft URL.
    return bool(cfg.get('image_base_url') or Config.IMAGE_BASE_URL)


def is_public_image_url(url):
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or '').lower()
    if parsed.scheme not in ('http', 'https') or not host or host == 'localhost':
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True


def _matches_base(url, base):
    if not base:
        return False
    parsed = urllib.parse.urlsplit(url)
    root = urllib.parse.urlsplit(base if '://' in base else 'https://' + base)
    prefix = root.path.rstrip('/') + '/'
    return (parsed.scheme in ('http', 'https') and parsed.netloc.lower() == root.netloc.lower()
            and parsed.path.startswith(prefix))


def is_cloud_image(url, cfg):
    """Recognize configured OSS origins by exact host and path, including legacy keys."""
    bases = [cfg.get('qiniu_domain'), cfg.get('tencent_domain')]
    if cfg.get('tencent_bucket') and (cfg.get('tencent_endpoint') or cfg.get('tencent_region')):
        bases.extend(target[0].rsplit('/', 1)[0] for target in storage._tencent_upload_targets(cfg, '_probe.jpg'))
    return any(_matches_base(url, base) for base in bases if base)


def is_ozon_image_url(url):
    """Recognize Ozon's existing image assets; this never authorizes a server fetch."""
    try:
        parsed = urllib.parse.urlsplit(url)
        return (parsed.scheme == 'https' and not parsed.username and not parsed.password
                and parsed.port in (None, 443) and parsed.path.startswith('/s3/')
                and bool(re.fullmatch(r'ir(?:-\d+)?\.(?:ozone\.ru|ozonstatic\.(?:cn|ru))',
                                      (parsed.hostname or '').lower())))
    except (TypeError, ValueError):
        return False


def _local_origin(url, cfg):
    parsed = urllib.parse.urlsplit(url)
    if not parsed.netloc:
        return not parsed.scheme
    host = (parsed.hostname or '').lower()
    if host == 'localhost':
        return True
    try:
        if ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback:
            return True
    except ValueError:
        pass
    return any(_matches_base(url, base) for base in (cfg.get('image_base_url'), Config.IMAGE_BASE_URL) if base)


def _local_image_path(url, cfg):
    parsed = urllib.parse.urlsplit(url)
    path = urllib.parse.unquote(parsed.path)
    roots = {'/uploads/': Config.UPLOAD_DIR, '/api/gallery/files/': os.path.join(DATA_DIR, 'gallery')}
    for prefix, root in roots.items():
        if not path.startswith(prefix):
            continue
        name = path[len(prefix):]
        if not name or name in ('.', '..') or '/' in name or '\\' in name or '\x00' in name:
            raise ValueError('本地图片路径无效')
        # New draft URLs encode their content hash, so they are portable across
        # server hostname changes without fetching localhost over HTTP.
        addressed_draft = prefix == '/uploads/' and re.fullmatch(r'draft-[a-f0-9]{64}\.(jpg|png|webp|gif|bmp|svg)', name)
        if not _local_origin(url, cfg) and not addressed_draft:
            return None
        root = os.path.realpath(root)
        candidate = os.path.realpath(os.path.join(root, name))
        if os.path.commonpath([root, candidate]) != root:
            raise ValueError('本地图片路径越界')
        if not os.path.isfile(candidate):
            raise ValueError('本地草稿图片不存在，请重新选择图片')
        return candidate
    return None


def prepare_image_url(url, *, publish=False, cfg=None, on_progress=None):
    """Stage on edit; promote bytes only when the caller is submitting to Ozon."""
    from services.image_publish_progress import image_event
    cfg = cfg or storage._get_storage_config()
    if not isinstance(url, str) or not url.strip():
        raise ValueError('图片地址为空')
    url = url.strip()
    for _ in range(4):
        parsed = urllib.parse.urlsplit(url)
        if parsed.path.rstrip('/').endswith('/api/image_proxy'):
            inner = urllib.parse.parse_qs(parsed.query).get('url', [''])[0]
            if not inner or inner == url:
                raise ValueError('代理图片地址无效')
            url = inner
        else:
            break
    else:
        raise ValueError('图片代理嵌套过多')

    # Images already hosted by Ozon can be referenced in an update as-is. Fetching
    # and rehosting them adds a DNS/network dependency to every price/content edit.
    # Keep the outbound guard intact: no connection is made here.
    if publish and is_ozon_image_url(url):
        image_event(on_progress, 'reused', '直接复用 Ozon 已有图片', url)
        return url
    if is_cloud_image(url, cfg):
        image_event(on_progress, 'reused', '已在云端，直接复用', url,
                    uploadedAt=storage.image_uploaded_at(url) if on_progress else None)
        return url
    local = _local_image_path(url, cfg)
    if local:
        if not publish:
            return url
        image_event(on_progress, 'reading', '正在读取本地草稿')
        with open(local, 'rb') as image:
            data = image.read(Config.MAX_IMAGE_SIZE + 1)
        ext = os.path.splitext(local)[1].lstrip('.')
    elif url.startswith('data:'):
        image_event(on_progress, 'reading', '正在读取上传图片')
        header, sep, encoded = url.partition(',')
        if not sep or ';base64' not in header:
            raise ValueError('图片 base64 格式无效')
        data = base64.b64decode(encoded, validate=True)
        ext = header.split(';')[0].split('/')[-1]
    else:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname:
            raise ValueError('不支持的图片地址')
        if publish and not has_public_hosting(cfg):
            # Preserve public source URLs when the user has chosen no hosting.
            image_event(on_progress, 'referenced', '直接引用货源图片，未上传云端', url)
            return url
        image_event(on_progress, 'downloading', '正在下载货源图片')
        data, content_type = net_guard.open_url(
            url, timeout=15, max_bytes=Config.MAX_IMAGE_SIZE,
            headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://detail.1688.com/',
                     'Accept': 'image/webp,image/apng,image/*,*/*;q=0.8'},
        )
        ext = (content_type or 'image/jpeg').split(';')[0].split('/')[-1]
    if publish:
        return storage.save_image(data, ext, cfg=cfg, **({'on_progress': on_progress} if on_progress else {}))
    return storage.save_draft_image(data, ext)
