# Modified by Yun-ERP maintainers for the local, authenticated community edition.
"""
工作台仪表盘聚合 API
为前端首页提供真实的统计数据、最近活动和系统状态，避免使用假数据
"""
from flask import Blueprint, g, request
from services.overview import overview
from utils.response import error_response
from models.product import Product, PublishRecord
from models.online_product import OnlineProduct
from models.account import Store
from utils.workbench_filters import (
    ATTENTION_STATUSES, filter_workbench_products, is_pending_product,
)
from services.ai_config_service import get_ai_config
from utils.response import success_response, handle_errors

dashboard_bp = Blueprint('dashboard', __name__)


@dashboard_bp.route('/dashboard/stats', methods=['GET'])
@handle_errors
def get_dashboard_stats():
    """工作台聚合统计

    一次请求返回首页所需的全部数据：
    - metrics: 统计卡（今日采集 / 待上架 / 在线商品 / 发布异常）
    - todos: 异常优先的待处理商品和刊登记录
    - activities: 最近活动（商品采集 + 上架记录，按时间倒序合并取前 6 条）
    - systemStatus: 系统状态与店铺授权
    """
    # One request-local snapshot for counters, activities and todos. Never reuse
    # it across requests, where publishing or inventory may already have changed.
    def can(grant):
        return 'permissions' not in g or grant in g.permissions

    products = Product.find_all() if can('products.read') else []
    records = PublishRecord.find_all() if can('publish.read') else []
    selected = request.args.get('storeId') or None
    if selected:
        shop = Store.find_by_id(selected) if selected.isdecimal() else None
        if not shop:
            return error_response('店铺不可用，请重新选择', 400)
        remote = str(shop['store_id'])
        records = [r for r in records if str(r.get('storeId')) == remote]
        from utils.store_scope import product_filter
        from db import query
        clause, args = product_filter(remote)
        ids = {row['id'] for row in query('SELECT id FROM products WHERE ' + clause, args)}
        products = [p for p in products if p['id'] in ids]

    # ===== 统计卡数据 =====
    today_collected = _count_today_collected(products)
    pending_publish = _count_pending_publish(products)
    published_total = _count_published(selected) if can('online.read') else 0
    failed_publish = _count_failed_publish(records)

    ai_config = get_ai_config()
    ai_has_key = bool(ai_config.get('api_key'))

    metrics = [
        {
            'key': 'todayCollected',
            'label': '今日采集',
            'value': today_collected,
            'icon': 'package',
            'trend': 'flat',
            'trendValue': '—',
        },
        {
            'key': 'pendingPublish',
            'label': '待上架',
            'value': pending_publish,
            'icon': 'clock',
            'trend': 'flat',
            'trendValue': '—',
        },
        {
            'key': 'published',
            'label': '已上架',
            'value': published_total,
            'icon': 'check-circle',
            'trend': 'flat',
            'trendValue': '—',
        },
        {
            'key': 'failedPublish',
            'label': '发布异常',
            'value': failed_publish,
            'icon': 'circle-alert',
            'trend': 'flat',
            'trendValue': '—',
        },
    ]

    access = {'todayCollected': 'products.read', 'pendingPublish': 'products.read',
              'published': 'online.read', 'failedPublish': 'publish.read'}
    metrics = [metric for metric in metrics if can(access[metric['key']])]

    # ===== 最近活动 =====
    activities = _build_recent_activities(products, records)

    # ===== 系统状态 =====
    system_status = [
        {'key': 'backend', 'label': '后端 API', 'status': 'ok', 'text': '正常'},
        {
            'key': 'ai',
            'label': 'AI 引擎',
            'status': 'ok' if ai_has_key else 'warn',
            'text': (ai_config.get('name') or '已配置') if ai_has_key else '未配置',
        },
        {'key': 'database', 'label': '数据库', 'status': 'ok', 'text': '正常'},
        {'key': 'collector', 'label': '采集服务', 'status': 'ok', 'text': '正常'},
    ]
    try:
        stores = [shop] if selected else Store.find_all()
        active = sum(1 for store in stores if store.get('auth_status') == 'active')
        system_status.insert(1, {
            'key': 'stores', 'label': '店铺授权',
            'status': 'ok' if stores and active == len(stores) else 'warn',
            'text': f'{active}/{len(stores)} 家已授权' if stores else '未绑定店铺',
        })
    except Exception:
        system_status.insert(1, {'key': 'stores', 'label': '店铺授权', 'status': 'error', 'text': '读取失败'})

    todos = _build_workbench_todos(products, records)
    # Use the existing snapshot for the visible queue. Keep large embedded images out.
    visible = todos[:6]
    wanted = {item.get('productId', item['id']) for item in visible}
    related = {p.get('id'): p for p in products if p.get('id') in wanted}
    for item in visible:
        product = related.get(item.get('productId', item['id']), {})
        images = product.get('images')
        if isinstance(images, list) and images and isinstance(images[0], str) and len(images[0]) < 2048:
            item['image'] = images[0]
        if product.get('sku'):
            item['sku'] = product['sku']

    return success_response(data={
        'business': overview(g.permissions, selected) if 'permissions' in g else {},
        'metrics': metrics,
        'activities': activities,
        'todos': visible,
        'todoTotal': len(todos),
        'systemStatus': system_status,
    })


def _count_today_collected(products=None):
    """按北京时间统计今日采集，与采集箱日期筛选一致。"""
    try:
        items = Product.find_all() if products is None else products
        return len(filter_workbench_products(items, created_date='today'))
    except Exception:
        return 0


def _count_pending_publish(products=None):
    """与采集箱 view=pending 使用相同口径，不重复叠加上架记录。"""
    try:
        items = Product.find_all() if products is None else products
        return len(filter_workbench_products(items, view='pending'))
    except Exception:
        return 0


def _count_published(selected=None):
    """在线商品列表中的商品总数。"""
    try:
        stats = OnlineProduct.get_stats(selected) if selected else OnlineProduct.get_stats()
        return stats.get('total', 0)
    except Exception:
        return 0


def _count_failed_publish(records=None):
    """统计需要人工处理的发布异常。"""
    try:
        products = PublishRecord.find_all() if records is None else records
        return sum(
            1 for product in products
            if product.get('status') in ATTENTION_STATUSES
        )
    except Exception:
        return 0


def _build_workbench_todos(products=None, records=None):
    """Exceptions first; a product already represented by a record appears once."""
    todos = []
    represented = set()
    for record in PublishRecord.find_all() if records is None else records:
        status = record.get('status')
        if status == 'processing' and record.get('productId'):
            represented.add(record['productId'])
        if status not in (*ATTENTION_STATUSES, 'pending'):
            continue
        if record.get('productId'):
            represented.add(record['productId'])
        attention = status in ATTENTION_STATUSES
        todos.append({
            'id': record.get('id'), 'kind': 'record', 'productId': record.get('productId'),
            'title': record.get('title') or '未命名刊登记录',
            'status': 'attention' if attention else 'pending',
            'reason': ('刊登失败，请查看返回原因' if status == 'failed' else
                       '刊登包含警告，需要核对' if attention else '已进入上架队列，等待提交'),
            'action': '查看原因' if attention else '查看记录',
            'time': record.get('updatedAt') or record.get('createdAt', ''),
        })
    for product in Product.find_all() if products is None else products:
        if product.get('id') in represented:
            continue
        attention = product.get('publishStatus') in ATTENTION_STATUSES
        if not attention and not is_pending_product(product):
            continue
        todos.append({
            'id': product.get('id'), 'kind': 'product',
            'title': product.get('title') or '未命名商品',
            'status': 'attention' if attention else 'pending',
            'reason': ('发布异常，需检查商品信息' if attention else
                       '尚未选择 Ozon 类目' if not product.get('typeId') and not (product.get('categoryMatch') or {}).get('matched')
                       else '待完善商品信息并提交上架'),
            'action': '继续编辑',
            'time': product.get('updatedAt') or product.get('createdAt', ''),
        })
    todos.sort(key=lambda item: item.get('time', ''), reverse=True)
    todos.sort(key=lambda item: item['status'] != 'attention')
    return todos


def _build_recent_activities(products=None, records=None):
    """合并商品采集与上架记录，按时间倒序取前 6 条"""
    activities = []

    # 商品采集活动
    try:
        products = Product.find_all() if products is None else products
        for p in products:
            activities.append({
                'id': p.get('id'),
                'name': p.get('title') or '未命名商品',
                'type': 'collect',
                'status': _product_status_map(p),
                'statusText': _product_status_text(p),
                'time': p.get('createdAt', ''),
                'icon': 'package',
            })
    except Exception:
        pass

    # 上架记录活动
    try:
        records = PublishRecord.find_all() if records is None else records
        for r in records:
            activities.append({
                'id': r.get('id'),
                'name': r.get('title') or '未命名商品',
                'type': 'publish',
                'status': _record_status_map(r.get('status', 'pending')),
                'statusText': _record_status_text(r),
                'time': r.get('createdAt', ''),
                'icon': 'upload-cloud',
            })
    except Exception:
        pass

    # 按时间倒序，取前 6 条
    activities.sort(key=lambda x: x.get('time', ''), reverse=True)
    return activities[:6]


def _product_status_map(product):
    """商品状态映射到活动状态（优先用 publishStatus 判断真实上架结果）"""
    publish_status = product.get('publishStatus')
    if publish_status == 'published':
        return 'success'
    if publish_status == 'processing':
        return 'pending'
    if publish_status in ATTENTION_STATUSES:
        return 'failed'

    status = product.get('status', 'unpublished')
    mapping = {
        'unpublished': 'pending',
        'scheduled': 'pending',
        'published': 'success',
    }
    return mapping.get(status, 'pending')


def _product_status_text(product):
    """商品状态文本（优先用 publishStatus）"""
    publish_status = product.get('publishStatus')
    if publish_status == 'published':
        return '已上架'
    if publish_status == 'published_with_errors':
        return '已上架(有误)'
    if publish_status == 'processing':
        return '上架中'
    if publish_status == 'failed':
        return '上架失败'

    status = product.get('status', 'unpublished')
    if status == 'published':
        return '已上架'
    if status == 'scheduled':
        return '已排期'
    return '待上架'


def _record_status_map(status):
    """上架记录状态映射到活动状态"""
    mapping = {
        'pending': 'pending',
        'processing': 'pending',
        'published': 'success',
        'failed': 'failed',
        'cancelled': 'failed',
        'published_with_errors': 'failed',
    }
    return mapping.get(status, 'pending')


def _record_status_text(record):
    """上架记录状态文本"""
    status = record.get('status', 'pending')
    mapping = {
        'pending': '待处理',
        'processing': '上架中',
        'published': '已上架',
        'failed': '失败',
        'cancelled': '已取消',
        'published_with_errors': '已上架(有误)',
    }
    return mapping.get(status, '待处理')
