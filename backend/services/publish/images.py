# Modified by Yun-ERP maintainers. Rebuilt from the readable source at 3611402.
"""Yun-ERP publishing: images."""
import urllib.parse
import json
from utils import net_guard
from . import _compat as service


def _apply_authoritative_single_sku_images(product):
    skus = product.get('skus') or []
    if len(skus) == 1:
        sku = skus[0]
        if sku.get('imagesAuthoritative') or sku.get('imagesCleared') or sku.get('images'):
            product['images'] = [] if sku.get('imagesCleared') else list(dict.fromkeys(
                image for image in (sku.get('images') or []) if image))

def preprocess_images_for_publish(product, progress_callback=None, publish_mode=None):
    """Promote main, SKU and Rich Content images once, immediately before submission."""
    from services.image_transfer_service import prepare_image_url
    from services.storage_service import _get_storage_config
    from services.image_publish_progress import ImagePublishProgress

    errors = []
    try:
        cfg = _get_storage_config()
    except Exception as exc:
        errors = [f'读取图片存储配置失败: {exc}']
        if progress_callback:
            ImagePublishProgress(set(), '', progress_callback).finish(errors)
        return False, errors

    tracker = None
    _apply_authoritative_single_sku_images(product)

    def _process_single_image(url):
        try:
            callback = (lambda event: tracker.update(url, event)) if tracker else None
            result = prepare_image_url(url, publish=True, cfg=cfg,
                                       **({'on_progress': callback} if callback else {}))
            from services.image_transfer_service import is_public_image_url
            if result and not is_public_image_url(result):
                raise ValueError('图片仍是本地地址，Ozon 无法访问；请配置七牛云、腾讯云或本地存储的公网域名')
            return result
        except net_guard.BlockedURLError as exc:
            host = urllib.parse.urlsplit(url).hostname or '图片服务器'
            if '禁止访问内网或保留地址' in str(exc):
                message = f'无法读取图片：{host} 解析到了内网或保留地址，已被拦截。请检查服务器的代理/DNS 设置，或重新上传图片。'
            elif '域名解析失败' in str(exc):
                message = f'无法解析图片域名 {host}，请检查服务器的网络或 DNS 设置。'
            else:
                message = str(exc)
            if tracker:
                tracker.update(url, {'status': 'failed', 'message': message})
            return ('__ERROR__', message)
        except Exception as exc:
            if tracker:
                tracker.update(url, {'status': 'failed', 'message': str(exc)})
            return ('__ERROR__', str(exc))

    # === 收集所有需要处理的图片 URL（去重） ===
    all_urls = set()
    # Split cards with saved SKU galleries do not use the old shared gallery.
    main_images = product.get('images') or []
    publish_skus = service._valid_skus(product)
    if publish_skus and service._should_split_sku_items(product, publish_mode):
        main_images = [image for sku in publish_skus for image in service._sku_publish_gallery(product, sku)]
    for img in main_images:
        if img:
            all_urls.add(img)
    # SKU 图片
    for sku in product.get('skus', []) or []:
        if sku.get('imagesCleared'):
            continue
        if sku.get('image') and not (sku.get('imagesAuthoritative') or sku.get('imagesCleared')):
            all_urls.add(sku['image'])
        # SKU 可能有 images 列表字段
        for img in sku.get('images', []) or []:
            if img:
                all_urls.add(img)
        # 注意：combo 字段存储的是 SKU 属性值（颜色名、尺码、件数等文本），
        # 不是图片 URL，不应收集到图片处理集合中。
        # 仅当 combo 值本身看起来像图片 URL 时才收集（保留兼容性）。
        combo = sku.get('combo') or {}
        for val in combo.values():
            if isinstance(val, str) and val:
                if val.startswith(('http://', 'https://', 'data:', '/api/image_proxy', '/uploads/')):
                    all_urls.add(val)
    # detailImages is the scanner's reference gallery, not an Ozon payload field.
    # Only promote detail images actually referenced by the Rich Content below.

    # JSON image references must be promoted too; textual links and video sources
    # are not images. Keep separate serialized mirrors consistent after replacement.
    rich_documents = []
    rich_fields = []

    def _image_fields(node):
        if isinstance(node, list):
            for child in node:
                _image_fields(child)
        elif isinstance(node, dict):
            for key, child in node.items():
                if key in ('img', 'image'):
                    if isinstance(child, dict):
                        for src_key in ('src', 'srcMobile'):
                            if isinstance(child.get(src_key), str) and child[src_key]:
                                rich_fields.append((child, src_key))
                                all_urls.add(child[src_key])
                    elif isinstance(child, str) and child.startswith(('http://', 'https://', 'data:', '/uploads/', '/api/')):
                        rich_fields.append((node, key))
                        all_urls.add(child)
                _image_fields(child)

    def _rich_document(owner, key):
        raw = owner.get(key)
        if not raw:
            return
        try:
            document = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            return
        if isinstance(document, dict) and isinstance(document.get('content'), list):
            rich_documents.append((owner, key, document, isinstance(raw, str)))
            _image_fields(document)

    for key in ('richContent', 'description'):
        _rich_document(product, key)
    for attr in product.get('attributes', []) or []:
        if isinstance(attr, dict) and str(attr.get('id') or attr.get('attribute_id')) in ('11254', '4191'):
            _rich_document(attr, 'value')
            for value in attr.get('values', []) or []:
                if isinstance(value, dict):
                    _rich_document(value, 'value')

    # === 并发处理所有图片 ===
    if progress_callback:
        tracker = ImagePublishProgress(all_urls, cfg.get('storage_type', 'local'), progress_callback)
    url_map = {}  # original_url → new_url
    if all_urls:
        futures = {
            service._image_executor.submit(_process_single_image, url): url
            for url in all_urls
        }
        for future in futures:
            original_url = futures[future]
            try:
                result = future.result(timeout=60)
                if isinstance(result, tuple) and len(result) == 2 and result[0] == '__ERROR__':
                    errors.append(result[1])
                    url_map[original_url] = None
                elif result:
                    url_map[original_url] = result
                else:
                    url_map[original_url] = None
            except Exception as e:
                errors.append(f'图片处理异常: {original_url[:60]} - {e}')
                if tracker:
                    tracker.update(original_url, {'status': 'failed', 'message': str(e)})
                url_map[original_url] = None

    # === 将处理结果写回 product 对象 ===
    def _replace_url(url):
        if not url:
            return url
        return url_map.get(url, url) or url

    # 主图
    if product.get('images'):
        product['images'] = [u for u in (_replace_url(img) for img in product['images']) if u]
    # SKU 图片
    for sku in product.get('skus', []) or []:
        if sku.get('image'):
            sku['image'] = _replace_url(sku['image'])
        # SKU 可能有 images 列表字段
        if sku.get('images'):
            sku['images'] = [u for u in (_replace_url(img) for img in sku['images']) if u]
        # combo 中只有像 URL 的值才会出现在 url_map 中，其他文本值保持不变
        combo = sku.get('combo') or {}
        for key, val in list(combo.items()):
            if isinstance(val, str) and val in url_map:
                new_val = url_map[val]
                if new_val:
                    combo[key] = new_val
    # 详情图
    if product.get('detailImages'):
        product['detailImages'] = [u for u in (_replace_url(img) for img in product['detailImages']) if u]

    for owner, key in rich_fields:
        owner[key] = _replace_url(owner[key])
    for owner, key, document, serialized in rich_documents:
        owner[key] = json.dumps(document, ensure_ascii=False, separators=(',', ':')) if serialized else document

    # Split publication uses each SKU's gallery, even if the shared gallery is empty.
    if publish_skus and service._should_split_sku_items(product, publish_mode):
        for sku in publish_skus:
            if not service._sku_publish_gallery(product, sku):
                errors.append(f'{service._sku_offer_id(sku) or "SKU"} 没有有效的主图，请补充该 SKU 图片')
    elif not product.get('images'):
        errors.append('商品没有有效的主图（所有图片转存失败或无图片）')

    # A missing hosting configuration must never submit local draft URLs to Ozon.
    from services.image_transfer_service import is_public_image_url
    for url in url_map.values():
        if url and not is_public_image_url(url):
            errors.append('图片仍是本地地址，Ozon 无法访问；请配置七牛云、腾讯云或本地存储的公网域名')
            break

    if tracker:
        tracker.finish(errors)
    return (len(errors) == 0, list(dict.fromkeys(errors)))
