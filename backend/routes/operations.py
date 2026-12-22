"""Local publication checks and a permission-filtered activity feed. No upstream calls."""
import json
import os
from decimal import Decimal, InvalidOperation

from flask import Blueprint, current_app, g, request

from db import query
from models import store_warehouse
from models.account import Store
from services.exchange_rate_service import get_settings
from services.image_transfer_service import _local_image_path
from services.pricing_service import calculate_profit
from services import work_queue
from utils.response import handle_errors, success_response, error_response
from utils.store_scope import business_filter, local_filter

operations_bp = Blueprint('operations', __name__)


def positive(value):
    try:
        number = Decimal(str(value))
        return number.is_finite() and number > 0
    except InvalidOperation:
        return False


def _estimate(sku, product, currency, dimensions, rate):
    cost = sku.get('sourcePrice') or product.get('sourcePrice')
    if not positive(cost) or not rate or currency not in ('CNY', 'RUB'):
        return None
    try:
        rub = float(sku['price']) * (rate if currency == 'CNY' else 1)
        return calculate_profit(rub, float(cost), *map(float, dimensions), logistics_mode='fbo',
                                description_category_id=product.get('descriptionCategoryId'),
                                type_id=product.get('typeId'), exchange_rate=rate)['profit_rate']
    except (TypeError, ValueError, ArithmeticError):
        return None


def inspect_product(product, store, offers, warehouses, estimate, rate):
    errors, warnings = [], []
    if not product:
        return {'errors': ['商品不存在或无权访问'], 'warnings': [], 'count': 0}
    if not str(product.get('title') or '').strip():
        errors.append('缺少标题')
    if product.get('storeId') and str(product['storeId']) != str(store['store_id']):
        warnings.append('商品归属与目标店铺不同')
    currency = product.get('currencyCode') or product.get('currency')
    if currency and currency != store['currency']:
        warnings.append(f"草稿币种 {currency} 与目标店铺 {store['currency']} 不同，请核对数值")
    if product.get('publishStatus') in ('processing', 'publishing', 'published'):
        warnings.append('已有发布记录，请核对是否重复')
    category, kind = product.get('descriptionCategoryId'), product.get('typeId')
    if not category or not kind:
        errors.append('缺少类目或商品类型')
    else:
        attrs = query('''SELECT attribute_id, name, is_required FROM ozon_category_attributes
                         WHERE description_category_id=? AND type_id=?''', (category, kind))
        if not attrs:
            warnings.append('本地无类目属性快照，需同步核对')
        filled = {str(a.get('id') or a.get('attributeId')) for a in product.get('attributes') or []
                  if isinstance(a, dict) and any(a.get(k) for k in ('value', 'values', 'dictionary_value_id', 'dictionary_value_ids'))}
        missing = [a['name'] or str(a['attribute_id']) for a in attrs
                   if a['is_required'] and str(a['attribute_id']) not in filled]
        if missing:
            warnings.append('需核对必填属性或自动补全值 ' + '、'.join(missing))
    skus = product.get('skus') or product.get('skuList') or [product]
    stock, margins, quantities = False, [], []
    for index, sku in enumerate(skus, 1):
        if not isinstance(sku, dict):
            errors.append(f'第 {index} 个 SKU 格式无效')
            continue
        code = str(sku.get('offerId') or sku.get('skuCode') or sku.get('offer_id') or '').strip()
        label = code or f'SKU {index}'
        if code and code in offers:
            errors.append(f'{label} 货号重复')
            if offers[code][0] is not errors:
                offers[code][0].append(f'{label} 货号重复')
        elif code:
            offers[code] = (errors, warnings)
        else:
            warnings.append(f'{label} 未手填货号，请核对自动生成规则')
        priced = positive(sku.get('price'))
        if not priced:
            errors.append(f'{label} 售价无效')
        elif positive(sku.get('oldPrice')) and Decimal(str(sku['oldPrice'])) <= Decimal(str(sku['price'])):
            warnings.append(f'{label} 划线价不高于售价')
        package = product if product.get('packageMode') == 'spu' else sku
        dimensions = [package.get(k, product.get(k)) for k in ('weight', 'length', 'width', 'height')]
        if not all(positive(v) for v in dimensions):
            errors.append(f'{label} 请补齐正数重量和长宽高')
        elif estimate and priced:
            margin = _estimate(sku, product, store['currency'], dimensions, rate)
            if margin is None:
                warnings.append(f'{label} 无法测算，请核对货源价、币种及汇率')
            else:
                margins.append(margin)
                if margin < 0.1:
                    warnings.append(f'{label} 预估利润率 {margin:.1%}，低于 10%')
        images = sku.get('images') if sku.get('imagesAuthoritative') or 'images' in sku else (
            sku.get('image') or product.get('images') or product.get('image'))
        if not images:
            errors.append(f'{label} 缺少图片')
        else:
            for image in (images if isinstance(images, list) else [images]):
                if isinstance(image, str) and not image.startswith('data:'):
                    try:
                        _local_image_path(image, {})
                    except ValueError as exc:
                        errors.append(f'{label} {exc}')
        if sku.get('stock') not in (None, ''):
            stock = True
            quantities.append(f"{label} × {sku['stock']}")
            if not str(sku['stock']).isdecimal():
                errors.append(f'{label} 库存须为非负整数')
            elif int(sku['stock']) == 0:
                warnings.append(f'{label} 目标库存为零')
    if stock:
        target = str(product.get('stockWarehouseId') or os.getenv('OZON_WAREHOUSE_ID') or '')
        if (target and target not in warehouses) or (not target and len(warehouses) != 1):
            warnings.append('仓库未明确或本地仓库快照不完整，请核对库存去向')
    return {'title': product.get('title'), 'count': len(skus), 'errors': errors, 'quantities': quantities,
            'margin': f'{min(margins):.1%}' if margins else None,
            'warnings': warnings, 'updatedAt': product.get('updatedAt')}


@operations_bp.post('/publish/preflight')
@handle_errors
def preflight():
    body = request.get_json(silent=True) or {}
    ids = body.get('productIds') if isinstance(body, dict) else None
    if not isinstance(ids, list) or not 1 <= len(ids) <= 200 or not all(isinstance(i, str) and i for i in ids):
        raise ValueError('请选取 1 至 200 件商品')
    shop = Store.find_by_store_id(str(body.get('storeId') or ''))
    if not shop:
        raise ValueError('请选择目标店铺')
    offers = {}
    locations = {str(w.get('warehouseId') or w.get('warehouse_id')): w.get('name') or ''
                 for w in store_warehouse.read(shop['id']) if not w.get('disabled') and (w.get('warehouseId') or w.get('warehouse_id'))}
    warehouses = set(locations)
    scope, args = business_filter('products')
    products = {r['id']: json.loads(r['data']) for r in query(
        'SELECT id,data FROM products WHERE id IN (SELECT value FROM json_each(?))'
        + (' AND ' + scope if scope else ''), [json.dumps(ids), *args])}
    estimate = body.get('estimate') is True and 'admin.manage' in g.permissions
    rate = get_settings(required=False)['rate'] if estimate else None
    rows = [dict(id=pid, **inspect_product(products.get(pid), shop, offers, warehouses, estimate, rate))
            for pid in dict.fromkeys(ids)]
    if offers:
        existing = query('''SELECT DISTINCT ozon_offer_id FROM online_products WHERE store_id=?
                            AND ozon_offer_id IN (SELECT value FROM json_each(?))''',
                         (shop['id'], json.dumps(list(offers))))
        for row in existing:
            code = row['ozon_offer_id']
            offers[code][1].append(f'{code} 已有在线商品，可能覆盖原资料')
    return success_response({'rows': rows, 'warehouses': locations, 'store': shop['alias'], 'currency': shop['currency'],
                             'authorized': shop['auth_status'] == 'active'})


def recent(table, column, scope, args, selected, date):
    if selected is not None:
        scope = (scope + ' AND ' if scope else '') + column + '=?'
        args = [*args, selected]
    where = ' WHERE ' + scope if scope else ''
    return query(f'SELECT * FROM {table}{where} ORDER BY {date} DESC LIMIT 100', args)


@operations_bp.get('/tasks')
@handle_errors
def tasks():
    shops = {str(s['id']): s for s in Store.find_all()}
    selected = request.args.get('storeId') or None
    if selected and selected not in shops:
        raise ValueError('请重新选择店铺')
    names = {str(s['store_id']): s['alias'] for s in shops.values()}
    rows = []
    if 'online.read' in g.permissions:
        key = "CAST(json_extract(payload, '$.storeId') AS INTEGER)"
        for raw in recent('online_product_sync_runs', key, *local_filter(key), selected, 'rowid'):
            run = json.loads(raw['payload'])
            if str(run['storeId']) not in shops:
                continue
            rows.append(dict(kind='同步', id=run['id'], title='在线商品同步', shop=run['storeName'],
                             status=run['status'], message=run.get('message'), at=run['startedAt'],
                             done=run.get('processed'), total=run.get('total'), retryAt=run.get('retryAt'),
                             details=[e['message'] for e in run.get('events', [])]))
    if 'publish.read' in g.permissions:
        key = "CAST(json_extract(data, '$.storeId') AS TEXT)"
        remote = str(shops[selected]['store_id']) if selected else None
        for raw in recent('publish_tasks', key, *business_filter('publish_tasks'), remote, 'updated_at'):
            task = json.loads(raw['data'])
            progress = task.get('imageProgress') or {}
            rows.append(dict(kind='上架', id=raw['id'], title=raw['product_id'],
                             shop=names.get(str(task.get('storeId')), '—'), status=raw['status'],
                             at=task.get('updatedAt') or raw['updated_at'], done=progress.get('completed'),
                             total=progress.get('total'), message=task.get('error') or task.get('stageMessage'),
                             details=[e.get('message') or e.get('stage') for e in task.get('stageHistory') or []],
                             retry=raw['status'] == 'failed' and not task.get('ozonTaskId')))
    if 'admin.manage' in g.permissions and not selected:
        from services.scheduler_service import get_jobs
        jobs = {job['job_id']: job for job in get_jobs()}
        for job in jobs.values():
            if job['executing']:
                rows.append(dict(kind='计划', title=job['name'], id=job['job_id'], status='running',
                                 at=job['execution_started_at'], message='正在运行', canStop=True))
        for log in query('SELECT * FROM job_execution_logs ORDER BY id DESC LIMIT 100'):
            job = jobs.get(log['job_id'], {})
            rows.append(dict(kind='计划', title=job.get('name', log['job_id']), id=str(log['id']),
                             status=log['status'], message=log['error'], at=log['started_at'] or log['created_at']))
    if not current_app.config.get('DEMO_MODE'):
        rows.extend(work_queue.batches(selected))
    rows.sort(key=lambda row: str(row['at']).replace(' ', 'T'), reverse=True)
    return success_response(rows)


@operations_bp.post('/online-products/batches/price', defaults={'kind': 'price'})
@operations_bp.post('/online-products/batches/stock', defaults={'kind': 'stock'})
@operations_bp.post('/orders/batches', defaults={'kind': 'orders'})
@operations_bp.post('/finance/batches', defaults={'kind': 'finance'})
@handle_errors
def submit_batch(kind):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not str(data.get('storeId')).isdecimal():
        raise ValueError('请选择目标店铺')
    shop = Store.find_by_id(data['storeId'])
    if not shop:
        raise ValueError('店铺不存在')
    steps = work_queue.prepare(kind, shop, data)
    pk = work_queue.enqueue(kind, g.user['id'], shop['id'], data.get('requestKey'), steps)
    g.audit_store, g.audit_target = shop['id'], pk
    g.audit_detail = f"{work_queue.KINDS[kind][0]} · {len(steps)} 项"
    work_queue.wake(current_app._get_current_object())
    return success_response({'id': pk}, '已加入后台任务，可关闭页面')


@operations_bp.get('/tasks/batches/<batch_id>')
@handle_errors
def get_batch(batch_id):
    jobs = work_queue.batches(pk=batch_id)
    if not jobs:
        return error_response('找不到该任务', 404)
    page = max(1, int(request.args.get('page', 1)))
    state = request.args.get('status', '')
    return success_response({**jobs[0], **work_queue.details(batch_id, page, state)})


@operations_bp.post('/tasks/batches/<batch_id>/<action>')
@handle_errors
def control_batch(batch_id, action):
    if current_app.config.get('DEMO_MODE'):
        return error_response('演示环境仅供浏览', 403)
    jobs = work_queue.batches(pk=batch_id)
    if not jobs:
        return error_response('找不到该任务', 404)
    if action == 'reconcile':
        work_queue.reconcile(batch_id)
    else:
        work_queue.control(batch_id, action)
    g.audit_store, g.audit_target = jobs[0]['storeId'], batch_id
    g.audit_detail = action
    if action in ('resume', 'retry'):
        work_queue.wake(current_app._get_current_object())
    return success_response(msg='任务状态已更新')
