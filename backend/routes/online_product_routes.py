"""
在线商品 API 路由
管理从 Ozon 店铺同步的在售商品，支持双向同步（拉取展示 + 反向更新价格/库存）

接口:
- GET    /api/online-products              列表查询（分页/状态/关键词/分组/评级/店铺）
- GET    /api/online-products/stats        状态统计
- GET    /api/online-products/<id>         单个详情
- POST   /api/online-products/sync         全量同步店铺商品（从 Ozon 拉取并 upsert）
- POST   /api/online-products/<id>/sync    同步单个商品
- PUT    /api/online-products/<id>         更新本地字段
- PUT    /api/online-products/<id>/price   更新价格并推送到 Ozon
- PUT    /api/online-products/<id>/stock   更新库存并推送到 Ozon
- POST   /api/online-products/batch/update 批量更新
- POST   /api/online-products/batch/delete 批量删除
- DELETE /api/online-products/<id>         删除单个
"""
from flask import Blueprint, request, current_app, g
import json
from datetime import datetime
from threading import Lock
from models import online_product_editor as editor_cache
from services.online_product_diagnostics import enrich_update_diagnostics
from services.online_stock_service import (warehouse_choices, stock_requests, submit_stock_requests,
                                           verify_stock_result, inventory_snapshot)
from models import store_warehouse
from services.content_fields import repair_editor_content
from models.online_product import OnlineProduct, from_ozon_info
from models.account import Store
from services.ozon_api import (
    get_product_info_list, get_product_info,
    get_product_attributes, get_product_description, import_products,
    get_category_tree_bilingual,
    update_prices, get_product_content_ratings,
    OzonAPIError,
)
from utils.response import success_response, error_response, paginate_response, handle_errors, ozon_error_response
from utils.validators import extract_pagination
from services.publish_service import build_ozon_product_items, _get_bilingual_category_attributes, preprocess_images_for_publish

from services.online_product_sync_service import read_runs, start_sync, SyncRejected
from services.online_product_dates import with_platform_dates, save_dates

online_product_bp = Blueprint('online_products', __name__)
_editor_locks = [Lock() for _ in range(32)]


def _with_store_currencies(items):
    if not items:
        return items
    currencies = {str(store['id']): store.get('currency') or '' for store in Store.find_all()}
    return [{**item, 'currency': currencies.get(str(item.get('storeId')), '')} for item in with_platform_dates(items)]


def _get_store_info(store_id=None):
    """获取店铺凭证和展示信息

    Returns:
        tuple: (client_id, api_key, store_name, store_pk)
    """
    store = None
    if store_id:
        try:
            store = Store.find_by_id(int(store_id))
        except (TypeError, ValueError):
            store = None
        if not store:
            store = Store.find_by_store_id(store_id)
    else:
        stores = Store.find_all(auth_status='active')
        store = stores[0] if stores else None
    if not store:
        return None, None, '', None
    from utils.security import decrypt_secret
    client_id = store.get('client_id') or store.get('store_id')
    api_key = decrypt_secret(store.get('api_key'))
    if not client_id or not api_key:
        return None, None, '', store.get('id')
    return (
        str(client_id), api_key,
        store.get('alias') or store.get('store_id') or '', store.get('id'),
    )


@online_product_bp.route('/online-products', methods=['GET'])
@handle_errors
def list_online_products():
    """在线商品列表（分页 + 筛选）

    查询参数:
    - page, pageSize: 分页
    - status: onsale/ready/reviewing/rejected/offline/archived
    - group: 分组
    - rating: 评级
    - store: 店铺名
    - storeId: 店铺主键 ID
    - keyword: 关键词
    """
    pagination = extract_pagination(request.args)
    filters = {
        'status': request.args.get('status', '').strip(),
        'group': request.args.get('group', '').strip(),
        'rating': request.args.get('rating', '').strip(),
        'store': request.args.get('store', '').strip(),
        'storeId': request.args.get('storeId', '').strip(),
    }
    keyword = request.args.get('keyword', '').strip()

    items, total = OnlineProduct.find_all(
        filters=filters,
        page=pagination['page'],
        page_size=pagination['pageSize'],
        keyword=keyword,
    )
    return paginate_response(_with_store_currencies(items), total, **pagination)


@online_product_bp.route('/online-products/stats', methods=['GET'])
@handle_errors
def get_online_product_stats():
    """各状态统计"""
    store_id = request.args.get('storeId', '').strip()
    if store_id and (not store_id.isdigit() or int(store_id) < 1):
        return error_response('请选择有效的店铺', 400)
    stats = OnlineProduct.get_stats(int(store_id) if store_id else None)
    return success_response(data=stats)


@online_product_bp.route('/online-products/sync-content-scores', methods=['POST'])
@handle_errors
def sync_online_product_content_scores():
    """独立同步 Ozon 内容评分，不修改商品状态、价格或库存。"""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return error_response('请求参数无效', 400)
    store_id = data.get('storeId')
    if store_id is not None and (not str(store_id).isdigit() or int(store_id) < 1):
        return error_response('请选择有效的店铺', 400)
    products, _ = OnlineProduct.find_all(filters={'storeId': store_id}, page=1, page_size=100000)
    by_store = {}
    for product in products:
        by_store.setdefault(product.get('storeId'), []).append(product)

    updated = unrated = failed = 0
    for store_id, store_products in by_store.items():
        client_id, api_key, _, _ = _get_store_info(store_id)
        if not client_id:
            failed += len(store_products)
            continue
        for start in range(0, len(store_products), 100):
            batch_products = store_products[start:start + 100]
            product_ids = [p.get('ozonProductId') or p.get('productId') for p in batch_products]
            try:
                info_rows = get_product_info_list(product_ids, client_id=client_id, api_key=api_key)
                info_by_id = {str(row.get('id')): row for row in info_rows if row.get('id')}
                sku_to_product = {}
                for product in batch_products:
                    info = info_by_id.get(str(product.get('ozonProductId') or product.get('productId'))) or {}
                    if info.get('sku'):
                        sku_to_product[str(info['sku'])] = product
                ratings = get_product_content_ratings(
                    list(sku_to_product), client_id=client_id, api_key=api_key,
                )
                rating_by_sku = {str(row.get('sku')): row.get('rating') for row in ratings}
                for sku, product in sku_to_product.items():
                    score = rating_by_sku.get(sku)
                    if score is None:
                        unrated += 1
                        continue
                    OnlineProduct.upsert({
                        'ozon_product_id': product.get('ozonProductId') or product.get('productId'),
                        'content_score': float(score),
                        'last_synced_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    })
                    updated += 1
                unrated += max(0, len(batch_products) - len(sku_to_product))
            except (OzonAPIError, ValueError, TypeError) as e:
                print(f'[内容评分同步] 批次失败: {e}')
                failed += len(batch_products)
    return success_response(data={
        'total': len(products), 'updated': updated,
        'unrated': unrated, 'failed': failed,
    }, msg=f'内容评分同步完成：更新 {updated}，未评分 {unrated}，失败 {failed}')


@online_product_bp.route('/online-products/<int:item_id>', methods=['GET'])
@handle_errors
def get_online_product(item_id):
    """单个商品详情"""
    item = OnlineProduct.find_by_id(item_id)
    if not item:
        return error_response("在线商品不存在", 404)
    return success_response(data=item)


def _reverse_ozon_product(info, attr_info, description, online_item):
    """把 Ozon 已发布数据转换为共享编辑器使用的商品结构。"""
    attrs = attr_info.get('attributes') or info.get('attributes') or []
    description_category_id = attr_info.get('description_category_id') or info.get('description_category_id')
    type_id = attr_info.get('type_id') or info.get('type_id')
    try:
        category_defs = _get_bilingual_category_attributes(description_category_id, type_id)
    except Exception as e:
        print(f'[在线商品反向读取] 双语属性名称加载失败: {e}')
        category_defs = []
    defs_by_id = {str(row.get('id')): row for row in category_defs if isinstance(row, dict)}

    category_label = ''
    type_name = ''
    type_name_zh = ''
    type_name_ru = ''
    try:
        for level1 in get_category_tree_bilingual(use_cache=True) or []:
            for level2 in level1.get('children') or []:
                if int(level2.get('description_category_id') or 0) != int(description_category_id or 0):
                    continue
                for level3 in level2.get('children') or []:
                    if int(level3.get('type_id') or 0) == int(type_id or 0):
                        type_name = str(level3.get('type_name') or '')
                        type_name_zh = str(level3.get('type_name_zh') or '')
                        type_name_ru = str(level3.get('type_name_ru') or '')
                        parts = [
                            level1.get('category_name'), level2.get('category_name'),
                            level3.get('type_name'),
                        ]
                        category_label = ' / '.join(str(part) for part in parts if part)
                        break
                if category_label:
                    break
            if category_label:
                break
    except Exception as e:
        print(f'[在线商品反向读取] 类目名称加载失败: {e}')

    def bilingual_attr(attr_id, fallback_ru=''):
        definition = defs_by_id.get(str(attr_id), {})
        ru_name = str(definition.get('name') or fallback_ru or '').strip()
        zh_name = str(definition.get('name_zh') or '').strip()
        if zh_name and ru_name and zh_name != ru_name:
            return f'{zh_name}（{ru_name}）', zh_name, ru_name, definition
        return zh_name or ru_name, zh_name, ru_name, definition

    normalized_attrs = []
    rich_content = ''
    sku_value_map = {}
    for attr in attrs:
        if not isinstance(attr, dict):
            continue
        values = attr.get('values') or []
        attr_id = attr.get('id') or attr.get('attribute_id')
        display_name, zh_name, ru_name, definition = bilingual_attr(attr_id)
        if str(attr_id) == '11254' and values:
            rich_content = str(values[0].get('value') or '')
        if str(attr_id) in ('10096', '10097') and values:
            sku_value_map[str(attr_id)] = values
        normalized_attrs.append({
            'id': attr_id,
            'name': display_name,
            'nameZh': zh_name,
            'nameRu': ru_name,
            'dictionaryId': definition.get('dictionary_id') or 0,
            'dictionary_value_id': (
                values[0].get('dictionary_value_id')
                if len(values) == 1 and isinstance(values[0], dict) else None
            ),
            'dictionary_value_ids': [
                value.get('dictionary_value_id') for value in values
                if isinstance(value, dict) and value.get('dictionary_value_id')
            ],
            'complexId': attr.get('complex_id', 0),
            'value': ', '.join(str(v.get('value', '')) for v in values if isinstance(v, dict)),
            'values': values,
        })
    def image_urls(value):
        if not value:
            return []
        values = value if isinstance(value, list) else [value]
        return [
            x if isinstance(x, str) else x.get('file_name', '')
            for x in values if isinstance(x, (str, dict))
        ]

    images = []
    for source in (
        attr_info.get('primary_image'), info.get('primary_image'),
        attr_info.get('images'), info.get('images'),
        attr_info.get('color_image'), info.get('color_image'),
    ):
        for url in image_urls(source):
            if url and url not in images:
                images.append(url)
    offer_id = info.get('offer_id') or online_item.get('ozonOfferId') or online_item.get('sku')
    price = info.get('price')
    if isinstance(price, dict):
        price = price.get('price')
    raw_stocks = info.get('stocks') or []
    if isinstance(raw_stocks, dict):
        raw_stocks = raw_stocks.get('stocks') or []
    stock = sum(
        int(row.get('present', 0) or 0)
        for row in raw_stocks if isinstance(row, dict)
    )
    if not raw_stocks:
        stock = int(online_item.get('stock') or 0)
    color_values = sku_value_map.get('10096') or []
    color_name_values = sku_value_map.get('10097') or []
    color = color_values[0].get('value', '') if color_values else ''
    color_name = color_name_values[0].get('value', '') if color_name_values else color
    color_label, color_zh, color_ru, color_def = bilingual_attr(10096, 'Цвет товара')
    color_name_label, color_name_zh, color_name_ru, color_name_def = bilingual_attr(10097, 'Название цвета')
    combo = {}
    if color:
        combo[color_label] = color
    if color_name:
        combo[color_name_label] = color_name
    sku_attrs = []
    if color_values:
        sku_attrs.append({
            'name': color_label, 'nameZh': color_zh, 'nameRu': color_ru,
            'attrId': 10096, 'dictionaryId': color_def.get('dictionary_id') or 1494,
            'skuType': 'color', 'attrCategory': 'sales',
            'values': [v.get('value', '') for v in color_values],
            'valueIds': [v.get('dictionary_value_id') for v in color_values],
        })
    if color_name_values:
        sku_attrs.append({
            'name': color_name_label, 'nameZh': color_name_zh, 'nameRu': color_name_ru,
            'attrId': 10097, 'dictionaryId': color_name_def.get('dictionary_id') or 0,
            'skuType': 'text', 'attrCategory': 'info',
            'values': [v.get('value', '') for v in color_name_values],
        })
    detail_images = []
    if rich_content:
        try:
            rich_data = json.loads(rich_content)
            def walk_rich(node):
                if isinstance(node, dict):
                    for key, value in node.items():
                        if key.lower() in ('src', 'url', 'image', 'imageurl', 'image_url'):
                            for url in image_urls(value):
                                if url.startswith(('http://', 'https://')) and url not in detail_images:
                                    detail_images.append(url)
                        walk_rich(value)
                elif isinstance(node, list):
                    for child in node:
                        walk_rich(child)
            walk_rich(rich_data)
        except (TypeError, ValueError):
            pass
    sku_entry = {
        'offerId': str(offer_id or ''),
        'offer_id': str(offer_id or ''),
        'skuCode': str(offer_id or ''),
        'sku': str(attr_info.get('sku') or info.get('sku') or ''),
        'skuId': str(attr_info.get('sku') or info.get('sku') or ''),
        'title': info.get('name') or '',
        'price': float(price or 0),
        'oldPrice': float(info.get('old_price') or 0),
        'old_price': float(info.get('old_price') or 0),
        'stock': stock,
        'weight': attr_info.get('weight') or info.get('weight') or 0,
        'length': attr_info.get('depth') or info.get('depth') or 0,
        'depth': attr_info.get('depth') or info.get('depth') or 0,
        'width': attr_info.get('width') or info.get('width') or 0,
        'height': attr_info.get('height') or info.get('height') or 0,
        'dimensionUnit': attr_info.get('dimension_unit') or info.get('dimension_unit') or 'mm',
        'image': images[0] if images else '',
        'images': [x for x in images if x],
        'color': color,
        'colorName': color_name,
        'combo': combo,
    }
    return {
        'id': str(online_item['id']),
        '_editorMode': 'online',
        'onlineProductId': str(online_item['id']),
        'ozonProductId': str(info.get('id') or online_item.get('ozonProductId') or ''),
        'offerId': str(offer_id or ''),
        'productId': str(info.get('id') or ''),
        'title': info.get('name') or online_item.get('title') or '',
        'description': description.get('description') or info.get('description') or '',
        'richContent': rich_content or description.get('rich_content_json') or description.get('rich_content') or '',
        'contentType': 'rich' if rich_content or description.get('rich_content_json') or description.get('rich_content') else 'description',
        'images': [x for x in images if x],
        'detailImages': detail_images,
        'attributes': normalized_attrs,
        'descriptionCategoryId': description_category_id,
        'typeId': type_id,
        'typeName': type_name,
        'typeNameZh': type_name_zh,
        'typeNameRu': type_name_ru,
        'category': category_label,
        'categoryMatch': {
            'matched': bool(category_label),
            'confidence': 'exact',
            'label': category_label,
            'description_category_id': description_category_id,
            'type_id': type_id,
            'source': 'ozon_reverse',
        },
        'price': float(price or online_item.get('price') or 0),
        'oldPrice': float(info.get('old_price') or online_item.get('originalPrice') or 0),
        'stock': stock,
        'weight': attr_info.get('weight') or info.get('weight') or 0,
        'weightValue': attr_info.get('weight') or info.get('weight') or 0,
        'weightUnit': attr_info.get('weight_unit') or info.get('weight_unit') or 'g',
        'dimensions': {
            'length': attr_info.get('depth') or info.get('depth') or 0,
            'width': attr_info.get('width') or info.get('width') or 0,
            'height': attr_info.get('height') or info.get('height') or 0,
            'unit': attr_info.get('dimension_unit') or info.get('dimension_unit') or 'mm',
        },
        'length': attr_info.get('depth') or info.get('depth') or 0,
        'width': attr_info.get('width') or info.get('width') or 0,
        'height': attr_info.get('height') or info.get('height') or 0,
        'skuList': [dict(sku_entry)],
        'skuAttrs': sku_attrs,
        'skus': [sku_entry],
        'store': online_item.get('store') or '',
        'storeId': online_item.get('storeId'),
        'group': online_item.get('group') or '未分组',
        'note': online_item.get('note') or '',
        'platform': 'ozon',
        'status': 'published',
    }


@online_product_bp.route('/online-products/<int:item_id>/edit-data', methods=['GET'])
@handle_errors
def get_online_product_edit_data(item_id):
    # Coalesce concurrent first opens; recheck SQLite after acquiring the lock.
    with _editor_locks[item_id % len(_editor_locks)]:
        return _read_online_product_edit_data(item_id)


def _editor_response(item, cached, source='local'):
    product = dict(cached['draft'] or cached['snapshot'])
    repair_editor_content(product)
    product.update({'id': str(item['id']), 'onlineProductId': str(item['id']),
                    'storeId': item.get('storeId')})
    stock_feedback = (item.get('ozonDiagnostics') or {}).get('stockUpdate')
    if stock_feedback and not product.get('stockUpdateResult'):
        product['stockUpdateResult'] = stock_feedback
        product.setdefault('stockWarehouseId', stock_feedback.get('warehouseId'))
    if not cached['draft']:
        product.update({'group': item.get('group') or '未分组', 'note': item.get('note') or ''})
        # Only a newer local platform sync may supersede the snapshot's price/stock.
        synced = item.get('lastSyncedAt')
        newer = (source == 'local' and synced and cached['fetched_at'] and
                 datetime.fromisoformat(synced).astimezone() > datetime.fromisoformat(cached['fetched_at']))
        if newer:
            product.update({'price': item.get('price', 0), 'oldPrice': item.get('originalPrice', 0),
                            'stock': item.get('stock', 0)})
            for sku in product.get('skus', []) + product.get('skuList', []):
                sku.update({'price': product['price'], 'oldPrice': product['oldPrice'],
                            'old_price': product['oldPrice'], 'stock': product['stock']})
    product['_editorCache'] = {
        'source': 'draft' if cached['draft'] else source,
        'fetchedAt': cached['fetched_at'], 'draftSavedAt': cached['draft_saved_at'],
        'submittedAt': cached['submitted_at'], 'taskId': cached['task_id'],
        'stale': bool(cached['fetched_at'] and
                      (datetime.now().astimezone() - datetime.fromisoformat(cached['fetched_at'])).total_seconds() > 86400),
    }
    return success_response(data=product)


def _read_online_product_edit_data(item_id):
    item = OnlineProduct.find_by_id(item_id)
    if not item:
        return error_response('在线商品不存在', 404)
    cached = editor_cache.read(item_id)
    refresh = request.args.get('refresh') == '1'
    if cached and (cached['draft'] or cached['fetched_at']) and not refresh:
        return _editor_response(item, cached)
    if refresh and cached and cached['draft']:
        return error_response('请先处理本地草稿，再读取平台最新版本', 409)
    client_id, api_key, _, _ = _get_store_info(item.get('storeId'))
    if not client_id:
        return error_response('未配置 Ozon API 凭证', 409)
    product_id = item.get('ozonProductId') or item.get('productId')
    try:
        info = get_product_info(product_id=product_id, client_id=client_id, api_key=api_key)
        if not info:
            return error_response('Ozon 未返回商品详情，请稍后重试', 502)
        rows = get_product_attributes(product_id, client_id=client_id, api_key=api_key)
        if not rows:
            return error_response('Ozon 未返回完整属性，未覆盖本地版本，请稍后重试', 502)
        attr_info = rows[0] if rows else {}
        description = get_product_description(product_id, client_id=client_id, api_key=api_key)
    except OzonAPIError as e:
        return ozon_error_response(f'Ozon 商品反向读取失败: {e.message}', e.status_code or 502)
    product = _reverse_ozon_product(info, attr_info, description or {}, item)
    editor_cache.save_snapshot(item_id, product)
    return _editor_response(item, editor_cache.read(item_id), 'ozon')


@online_product_bp.route('/online-products/<int:item_id>/draft', methods=['PUT', 'DELETE'])
@handle_errors
def online_product_draft(item_id):
    item = OnlineProduct.find_by_id(item_id)
    if not item:
        return error_response('在线商品不存在', 404)
    with _editor_locks[item_id % len(_editor_locks)]:
        if request.method == 'DELETE':
            editor_cache.discard_draft(item_id)
            return success_response(msg='已丢弃本地草稿')
        product = request.get_json(silent=True)
        if not isinstance(product, dict) or not product.get('title'):
            return error_response('草稿内容无效', 400)
        product.pop('_editorCache', None)
        product.update({'id': str(item_id), 'storeId': item.get('storeId'),
                        'offerId': item.get('ozonOfferId') or item.get('sku'),
                        'ozonProductId': item.get('ozonProductId')})
        editor_cache.save_draft(item_id, product)
        return success_response(data={'savedAt': editor_cache.read(item_id)['draft_saved_at']}, msg='草稿已保存到本地')


@online_product_bp.route('/online-products/<int:item_id>/edit-data', methods=['PUT'])
@handle_errors
def save_online_product_edit_data(item_id):
    online_item = OnlineProduct.find_by_id(item_id)
    if not online_item:
        return error_response('在线商品不存在', 404)
    product = request.get_json(silent=True) or {}
    if not isinstance(product, dict):
        return error_response('请求参数无效', 400)
    product.pop('_editorCache', None)
    expected_offer = str(online_item.get('ozonOfferId') or online_item.get('sku') or '')
    submitted = product.get('skus') or []
    offers = {str(s.get('offerId') or s.get('skuCode') or '') for s in submitted if isinstance(s, dict)}
    offers.discard('')
    if offers and offers != {expected_offer}:
        return error_response('在线编辑只能更新原 offer_id，不能新增或替换 SKU', 400)
    product['offerId'] = expected_offer
    product['storeId'] = online_item.get('storeId')
    product['ozonProductId'] = online_item.get('ozonProductId')
    client_id, api_key, _, shop_pk = _get_store_info(online_item.get('storeId'))
    if not client_id:
        return error_response('未配置 Ozon API 凭证', 409)
    try:
        # Retain edits even if preparing a newly added image fails before submission.
        editor_cache.save_draft(item_id, product)
        inventory_requests = stock_requests(product, online_item, client_id, api_key)
        image_ok, image_errors = preprocess_images_for_publish(product)
        if not image_ok:
            return error_response('图片处理未完成：' + '; '.join(dict.fromkeys(image_errors[:5])), 400)
        items = build_ozon_product_items(product, store_id=online_item.get('storeId'), publish_mode='merge')
        if len(items) != 1:
            return error_response('在线商品编辑当前仅允许更新当前 SKU', 400)
        for item in items:
            # 内部提示字段不能发给 Ozon
            item.pop('_dictionary_warnings', None)
        # Keep recoverable edits even when Ozon rejects the submission.
        editor_cache.save_draft(item_id, product)
        if shop_pk:
            from services.online_price import verify_before_write
            verify_before_write(Store.find_by_id(shop_pk), items, client_id, api_key)
        result = import_products(items, client_id=client_id, api_key=api_key)
    except (OzonAPIError, ValueError) as e:
        message = e.message if isinstance(e, OzonAPIError) else str(e)
        return ozon_error_response(f'Ozon 更新失败: {message}', getattr(e, 'status_code', None) or 400)
    task_id = (result.get('result') or {}).get('task_id')
    stock_result = None
    if inventory_requests:
        # Content imports never write inventory, including imports Ozon marks as skipped.
        stock_result = submit_stock_requests(inventory_requests, client_id, api_key)
        product['stockUpdateResult'] = stock_result
        product['stockUpdateRequested'] = stock_result['status'] != 'verified'
    try:
        editor_cache.save_draft(item_id, product, task_id=task_id)
        if stock_result:
            _store_stock_result(online_item, stock_result)
    except Exception:
        # An accepted upstream request must never be reported as a failed submission.
        current_app.logger.exception('Ozon 已接受更新，本地任务信息保存失败')
    message = '商品内容已提交 Ozon' + ('；' + stock_result['message'] if stock_result else '')
    return success_response(data={'taskId': task_id, 'ozon': result, 'stockUpdate': stock_result}, msg=message)


def _store_stock_result(item, result):
    from db import execute
    diagnostics = {**(item.get('ozonDiagnostics') or {}), 'stockUpdate': result}
    execute('UPDATE online_products SET ozon_diagnostics=? WHERE id=?',
            (json.dumps(diagnostics, ensure_ascii=False), item['id']))
    # Requested stock is an intent, never evidence of actual platform inventory.
    if result.get('totalPresent') is not None:
        OnlineProduct.update(item['id'], {'stock': int(result['totalPresent'])})


@online_product_bp.route('/online-products/<int:item_id>/warehouses', methods=['GET'])
@handle_errors
def get_online_product_warehouses(item_id):
    item = OnlineProduct.find_by_id(item_id)
    if not item:
        return error_response('在线商品不存在', 404)
    client_id, api_key, _, _ = _get_store_info(item.get('storeId'))
    if not client_id:
        return error_response('未配置 Ozon API 凭证', 409)
    try:
        choices = warehouse_choices(client_id, api_key, refresh=request.args.get('refresh') == '1')
        return success_response(data={'warehouses': choices})
    except OzonAPIError as error:
        return ozon_error_response('仓库读取失败：' + error.message, error.status_code or 502)


@online_product_bp.route('/online-products/<int:item_id>/warehouse-stocks', methods=['GET'])
@handle_errors
def get_online_product_warehouse_stocks(item_id):
    item = OnlineProduct.find_by_id(item_id)
    if not item:
        return error_response('在线商品不存在', 404)
    client_id, api_key, _, store_pk = _get_store_info(item.get('storeId'))
    if not client_id:
        return error_response('未配置 Ozon API 凭证', 409)
    try:
        snapshot = inventory_snapshot(item, client_id, api_key, refresh=request.args.get('refresh') == '1')
        if store_pk:
            store_warehouse.save(store_pk, [{key: value for key, value in row.items() if key != 'present'} for row in snapshot['warehouses']])
        return success_response(data=snapshot)
    except OzonAPIError as error:
        return ozon_error_response('库存读取失败：' + error.message, error.status_code or 502)


@online_product_bp.route('/warehouses', methods=['GET'])
@handle_errors
def list_store_warehouses():
    store_id = request.args.get('storeId') or None
    if store_id and not store_id.isdecimal():
        return error_response('店铺编号无效', 400)
    return success_response(data={'list': store_warehouse.read(store_id)})


@online_product_bp.route('/warehouses/sync', methods=['POST'])
@handle_errors
def sync_store_warehouses():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return error_response('请求参数无效', 400)
    store_id = str(data.get('storeId') or '')
    stores = Store.find_all()
    if store_id:
        stores = [store for store in stores if str(store['id']) == store_id]
        if not stores:
            return error_response('店铺不存在', 404)
    else:
        stores = [store for store in stores if store.get('authStatus') == 'active' or store.get('auth_status') == 'active']
    if not stores:
        return error_response('暂无已授权店铺，请先在店铺列表完成授权', 400)
    g.audit_target = f'共 {len(stores)} 家店铺'
    g.audit_detail = '、'.join(f"#{store['id']}" for store in stores[:20])
    results = []
    for store in stores:
        entry = {'storeId': str(store['id']), 'storeName': store.get('alias') or str(store['id'])}
        try:
            client_id, api_key, _, _ = _get_store_info(store['id'])
            if not client_id:
                raise OzonAPIError('未配置 Ozon API 凭证', 401)
            choices = warehouse_choices(client_id, api_key, refresh=True)
            timestamp = store_warehouse.save(store['id'], choices)
            results.append({**entry, 'status': 'success', 'count': len(choices), 'syncedAt': timestamp})
        except OzonAPIError as error:
            results.append({**entry, 'status': 'failed', 'message': error.message})
    return success_response(data={'list': store_warehouse.read(store_id or None), 'results': results},
                            msg='仓库同步完成' if all(row['status'] == 'success' for row in results) else '部分店铺仓库同步失败，已保留上次数据')


@online_product_bp.route('/online-products/sync-runs', methods=['GET'])
@handle_errors
def get_online_product_sync_runs():
    """Only reads local progress/history; never requests Ozon."""
    return success_response(data=read_runs())


@online_product_bp.route('/online-products/sync', methods=['POST'])
@handle_errors
def sync_online_products():
    """Start one durable background task; duplicate clicks reuse the active task."""
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return error_response('请求参数无效', 400)
    store_id = str(data.get('storeId') or '').strip() or None
    status_filter = str(data.get('statusFilter') or '').strip() or None
    limit = data.get('limit')
    if limit is not None and (type(limit) is not int or limit <= 0):
        return error_response('limit 必须为正整数', 400)
    try:
        if store_id and store_id.isdecimal():
            g.audit_store = store_id
        run = start_sync(current_app._get_current_object(), _get_store_info(store_id), status_filter, limit,
                         mode=data.get('mode', 'full'), date_from=data.get('dateFrom'), date_to=data.get('dateTo'))
        return success_response(data={'run': run}, msg='同步任务已启动，可查看实时进度')
    except SyncRejected as error:
        from utils.store_scope import local_ids
        run = error.run
        if run and local_ids() is not None and run.get('storeId') not in local_ids():
            run = None
        return ozon_error_response(str(error), error.code, data={'run': run})


@online_product_bp.route('/online-products/<int:item_id>/sync', methods=['POST'])
@handle_errors
def sync_single_online_product(item_id):
    """同步单个商品（从 Ozon 拉取最新信息并更新本地）"""
    item = OnlineProduct.find_by_id(item_id)
    if not item:
        return error_response("在线商品不存在", 404)

    ozon_product_id = item.get('productId') or item.get('ozonProductId')
    if not ozon_product_id:
        return error_response("该商品无 Ozon 商品 ID，无法同步", 400)

    store_id = item.get('storeId')
    g.audit_store = store_id
    client_id, api_key, store_name, store_pk = _get_store_info(store_id)
    if not client_id:
        return error_response("未配置 Ozon API 凭证", 409)

    try:
        ozon_info = get_product_info(
            product_id=ozon_product_id,
            client_id=client_id, api_key=api_key,
        )
    except OzonAPIError as e:
        return ozon_error_response(f"同步失败: {e.message}", e.status_code or 502)

    if not ozon_info:
        return error_response("Ozon 未返回商品信息", 404)

    try:
        sku = ozon_info.get('sku')
        rows = get_product_content_ratings(
            [sku] if sku else [], client_id=client_id, api_key=api_key,
        )
        if rows:
            ozon_info['content_rating'] = rows[0].get('rating', rows[0].get('score'))
    except OzonAPIError as e:
        print(f'[在线商品同步] 单品内容评分拉取失败（不影响同步）: {e.message}')

    # 保留本地的 publisher/note/group/rating 等字段（不覆盖）
    local_data = from_ozon_info(
        ozon_info,
        store_name=store_name or item.get('store', ''),
        store_id=store_pk or store_id,
    )
    enrich_update_diagnostics(local_data, item, client_id, api_key)
    local_data.pop('_diagnostics_api_error', None)
    cached = editor_cache.read(item_id)
    previous_stock = ((cached or {}).get('draft') or {}).get('stockUpdateResult') or (item.get('ozonDiagnostics') or {}).get('stockUpdate')
    if previous_stock:
        unresolved = any(row.get('status') != 'verified' for row in previous_stock.get('rows', [previous_stock]))
        stock_result = verify_stock_result(previous_stock, client_id, api_key, info=ozon_info)
        if unresolved and stock_result.get('totalPresent') is not None:
            local_data['stock'] = int(stock_result['totalPresent'])
        diagnostics = json.loads(local_data.get('ozon_diagnostics') or '{}')
        diagnostics['stockUpdate'] = stock_result
        local_data['ozon_diagnostics'] = json.dumps(diagnostics, ensure_ascii=False)
        editor_cache.save_stock_result(item_id, stock_result)
    # 保留本地用户编辑的字段（publisher/note/group/rating/sourceId 等）
    # 用前端字段名作为 key，upsert 时会自动转换为 DB 列名
    for preserve_key in ['publisher', 'note', 'group', 'rating', 'sourceId',
                         'sourceLink', 'sourceName', 'mergeNo', 'platformSku']:
        if item.get(preserve_key):
            local_data[preserve_key] = item[preserve_key]

    if store_pk:
        save_dates(store_pk, [ozon_info])
    updated_item = OnlineProduct.upsert(local_data)
    return success_response(data=_with_store_currencies([updated_item])[0], msg="商品同步成功")


@online_product_bp.route('/online-products/<int:item_id>', methods=['PUT'])
@handle_errors
def update_online_product(item_id):
    """更新本地字段（不推送到 Ozon）

    请求体: {字段名: 新值, ...}
    允许字段: group/rating/status/price/originalPrice/stock/note/publisher/category
    """
    data = request.get_json(silent=True)
    if not data:
        return error_response("请求体不能为空")

    updated = OnlineProduct.update(item_id, data)
    if not updated:
        return error_response("在线商品不存在", 404)
    return success_response(data=updated, msg="商品信息已更新")


@online_product_bp.get('/online-products/price-limits')
@handle_errors
def get_price_limits():
    from services.online_price import price_limits
    shop = Store.find_by_id(request.args.get('storeId'))
    if not shop:
        raise ValueError('请选择一家店铺')
    return success_response(price_limits(shop['id']))


@online_product_bp.put('/online-products/price-limits')
@handle_errors
def set_price_limits():
    from decimal import Decimal
    from db import execute
    from services.online_price import checked_price, price_limits
    from services.work_queue import now
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not {'minimum','max_drop'} <= data.keys():
        raise ValueError('请填写调价保护规则')
    shop = Store.find_by_id(data.get('storeId'))
    if not shop or not shop['currency'] or shop['currency'] != data.get('currency'):
        raise ValueError('请核对目标店铺及币种')
    minimum = checked_price(data['minimum']) if data['minimum'] is not None else None
    drop = checked_price(data['max_drop'], True) if data['max_drop'] is not None else None
    if drop is not None and Decimal(drop) >= 100:
        raise ValueError('最大降幅应在 0 至 99.99% 之间')
    g.audit_store = shop['id']
    g.audit_detail = f"最低 {minimum or '未设'} {shop['currency']}，最大降幅 {drop+'%' if drop else '未设'}"
    if minimum is None and drop is None:
        execute('DELETE FROM price_limits WHERE store_id=?', (shop['id'],))
    else:
        execute('''INSERT INTO price_limits(store_id,currency,minimum,max_drop,updated) VALUES(?,?,?,?,?)
                   ON CONFLICT(store_id) DO UPDATE SET currency=excluded.currency,minimum=excluded.minimum,
                   max_drop=excluded.max_drop,updated=excluded.updated''',
                (shop['id'],shop['currency'],minimum,drop,now()))
    return success_response(price_limits(shop['id']), '已保存调价保护')


@online_product_bp.route('/online-products/<int:item_id>/price', methods=['PUT'])
@handle_errors
def update_online_product_price(item_id):
    """逐条验证调价回执和回读价格。"""
    return apply_price(item_id, request.get_json(silent=True))


def apply_price(item_id, data, batch=None):
    from services.online_price import checked_price, confirm_price, verify_before_write
    from services.ozon_api import read_offer_price

    if not isinstance(data, dict):
        return error_response('请求参数无效')
    with _editor_locks[item_id % len(_editor_locks)]:
        item = OnlineProduct.find_by_id(item_id)
        if not item:
            return error_response('在线商品不存在', 404)
        store_id = item.get('storeId')
        store = Store.find_by_id(store_id) if store_id else None
        if not store or not store.get('currency') or data.get('currency', store['currency']) != store['currency']:
            return error_response('请核对店铺和币种并刷新列表', 409)
        offer = item.get('ozonOfferId') or item.get('sku')
        if not offer:
            return error_response('缺少 Ozon 货号')
        fields = {'price': checked_price(data.get('price'))}
        if 'oldPrice' in data or 'originalPrice' in data:
            fields['old_price'] = checked_price(data.get('oldPrice', data.get('originalPrice')), True)
        if 'expectedPrice' in data and checked_price(data['expectedPrice'], True) != checked_price(item['price'], True):
            return error_response('原价已变化，请刷新后重新预览', 409)
        client, secret, _, _ = _get_store_info(store_id)
        if not client:
            return error_response('未配置 Ozon API 凭证', 409)
        g.audit_store = store_id
        g.audit_detail = f"售价 {item.get('price')} → {fields['price']} {store['currency']}"
        if batch:
            if str(offer) != batch['offer'] or str(store_id) != str(batch['store']):
                return error_response('店铺或货号已改变，请重新预览', 409)
        payload = dict(fields, offer_id=str(offer), currency_code=store['currency'])
        try:
            verify_before_write(store, [payload], client, secret, expected=data.get('expectedPrice'))
        except ValueError as exc:
            return error_response(str(exc), 409)
        if batch:
            batch['writing'] = True
        try:
            reply = update_prices([payload], client_id=client, api_key=secret)
        except OzonAPIError as exc:
            return ozon_error_response(f'调价未确认，请先同步核对。{exc.message}', exc.status_code or 502)
        status, reason = confirm_price(reply, payload, lambda: read_offer_price(offer, client, secret))
        if status != 'verified':
            return error_response(reason, 422 if status == 'failed' else 409, {'status': status})
        changes = {'price': float(fields['price'])}
        if 'old_price' in fields:
            changes['originalPrice'] = float(fields['old_price'])
        OnlineProduct.update(item_id, changes)
        return success_response({**OnlineProduct.find_by_id(item_id), 'priceStatus': status}, reason)


@online_product_bp.route('/online-products/<int:item_id>/stock', methods=['PUT'])
@handle_errors
def update_online_product_stock(item_id):
    """Write only to a warehouse explicitly selected by the seller."""
    return apply_stock(item_id, request.get_json(silent=True))


def apply_stock(item_id, data, batch=None):
    if not isinstance(data, dict):
        return error_response('请求参数无效', 400)
    item = OnlineProduct.find_by_id(item_id)
    if not item:
        return error_response("在线商品不存在", 404)

    store_id = item.get('storeId')
    if batch and (str(store_id) != str(batch['store'])
                  or str(item.get('ozonOfferId') or item.get('sku')) != batch['offer']):
        return error_response('店铺或货号已改变，请重新预览', 409)
    g.audit_store = store_id
    if type(data.get('stock')) is int:
        g.audit_detail = f"目标库存 {data['stock']}"
    client_id, api_key, _, _ = _get_store_info(store_id)
    if not client_id:
        return error_response("未配置 Ozon API 凭证", 409)

    try:
        if 'expectedStock' in data:
            snapshot = inventory_snapshot(item, client_id, api_key)
            current = next((w['present'] for w in snapshot['warehouses']
                            if w['warehouseId'] == data.get('warehouseId') and not w['disabled']), None)
            if current is None or current != data['expectedStock']:
                return error_response('分仓库存已变化或无法确认，请重新预览', 409)
        intent = {'stockUpdateRequested': True, 'stock': data.get('stock'),
                  'stockWarehouseId': data.get('warehouseId') or data.get('warehouse_id')}
        if 'warehouses' in data:
            intent['warehouseStocks'] = data['warehouses']
        inventory_requests = stock_requests(intent, item, client_id, api_key)
    except (ValueError, OzonAPIError) as error:
        return ozon_error_response(str(error), getattr(error, 'status_code', None) or 400)
    if batch:
        batch['writing'] = True
    result = submit_stock_requests(inventory_requests, client_id, api_key)
    try:
        draft = data.get('editorDraft')
        if isinstance(draft, dict):
            draft.update({'id': str(item_id), 'storeId': item.get('storeId'),
                          'offerId': item.get('ozonOfferId') or item.get('sku'), 'ozonProductId': item.get('ozonProductId')})
        editor_cache.save_stock_result(item_id, result, draft=draft)
        _store_stock_result(item, result)
    except Exception:
        current_app.logger.exception('库存请求已完成，本地反馈保存失败')
    return success_response(data={'product': OnlineProduct.find_by_id(item_id), 'stockUpdate': result}, msg=result['message'])


@online_product_bp.route('/online-products/batch/update', methods=['POST'])
@handle_errors
def batch_update_online_products():
    """批量更新（仅本地字段，不推送 Ozon）

    请求体:
    {
        "ids": [1, 2, 3],
        "updates": {"group": "3C数码", "status": "onsale", "note": "..."}
    }
    允许字段: group/rating/status/note/publisher
    """
    data = request.get_json(silent=True)
    if not data:
        return error_response("请求体不能为空")

    ids = data.get('ids')
    updates = data.get('updates')
    if not isinstance(ids, list) or not ids:
        return error_response("ids 必须是非空数组")
    if not isinstance(updates, dict) or not updates:
        return error_response("updates 不能为空")

    affected = OnlineProduct.batch_update(ids, updates)
    return success_response(data={'affected': affected}, msg=f"已更新 {affected} 条商品")


@online_product_bp.route('/online-products/batch/delete', methods=['POST'])
@handle_errors
def batch_delete_online_products():
    """批量删除（仅本地，不影响 Ozon 店铺商品）"""
    data = request.get_json(silent=True)
    if not data:
        return error_response("请求体不能为空")

    ids = data.get('ids')
    if not isinstance(ids, list) or not ids:
        return error_response("ids 必须是非空数组")

    deleted = OnlineProduct.batch_delete(ids)
    return success_response(data={'deleted': deleted}, msg=f"已删除 {deleted} 条商品")


@online_product_bp.route('/online-products/<int:item_id>', methods=['DELETE'])
@handle_errors
def delete_online_product(item_id):
    """删除单个（仅本地，不影响 Ozon 店铺商品）"""
    ok = OnlineProduct.delete(item_id)
    if not ok:
        return error_response("在线商品不存在", 404)
    return success_response(msg="商品已删除")
