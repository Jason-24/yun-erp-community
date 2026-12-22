"""Local operation history. Never persist raw URLs, bodies, headers or exception text."""
from flask import Blueprint, current_app, g, request

from db import execute, query
from models.roles import describe_role
from utils.response import error_response, handle_errors, paginate_response
from utils.validators import extract_pagination

audit_bp = Blueprint('audit', __name__)

_ACTIONS = {
    'merchant.save': '店铺运营操作', 'merchant.draft_batch': '批量商品工具', 'merchant.draft_import': '导入商品',
    'merchant.assign': '匹配流水', 'merchant.reconcile': '批量核对成本',
    'orders.configure_auto_sync': '配置订单自动同步', 'online_products.set_price_limits': '设置调价保护',
    'messages.change_messages': '管理业务消息',
    'orders.set_sku_costs': '维护商品采购成本', 'operations.submit_batch': '创建后台任务',
    'operations.control_batch': '控制后台任务',
    'orders.sync': '同步订单或流水', 'orders.edit': '更新包裹资料',
    'backups.snapshot': '创建数据备份', 'backups.verify_or_restore': '校验或恢复备份',
    'operations.preflight': '发布前检查', 'publish.retry_publish_task': '重试发布任务',
    'auth.login': '登录', 'auth.logout': '退出登录', 'auth.change_password': '修改密码',
    'auth.extension_token': '生成扩展配对码', 'auth.revoke_extension': '撤销扩展配对',
    'auth.create_account': '新增账号', 'auth.update_account': '调整账号', 'auth.reset_password': '重置密码',
    'auth.save_role': '保存角色', 'auth.delete_role': '删除角色',
    'store.create_store': '添加店铺', 'store.update_store': '修改店铺', 'store.delete_store': '删除店铺',
    'products.collect_product': '采集或新建商品', 'products.update_product': '编辑商品',
    'products.delete_product': '删除商品', 'products.batch_delete_products': '批量删除商品',
    'products.batch_update_products': '批量更新商品', 'publish.submit_publish': '提交上架',
    'publish_records.submit_publish_record': '重新上架', 'publish_records.refresh_publish_record': '复核上架',
    'publish_records.batch_submit_publish_records': '批量上架', 'publish_records.delete_publish_record': '删除上架记录',
    'publish_records.batch_delete_publish_records': '批量删除上架记录',
    'online_products.update_online_product_price': '调整售价', 'online_products.update_online_product_stock': '调整库存',
    'online_products.delete_online_product': '移除在线商品', 'online_products.sync_online_products': '同步在线商品',
    'online_products.sync_single_online_product': '同步单个商品', 'online_products.sync_store_warehouses': '同步仓库',
    'sales.post_sales_sync': '同步销量', 'exchange_rate.update_exchange_rate': '设置汇率',
    'upload_image': '上传图片', 'transfer_images': '转存图片', 'store.refresh_auth': '刷新店铺授权',
    'store.batch_set_group': '批量设置店铺分组', 'store.batch_set_currency': '批量设置店铺币种',
    'store.batch_delete_stores': '批量删除店铺',
    'pricing.update_pricing_config_route': '设置定价参数',
}
_TARGETS = {'account_id': '账号', 'role_id': '角色', 'item_id': '在线商品', 'store_pk': '店铺',
            'record_id': '上架记录', 'product_id': '商品', 'task_id': '任务', 'job_id': '定时任务'}


def log_operation(response):
    user = g.get('user')
    rule = request.url_rule.rule if request.url_rule else ''
    if not user and 'login_name' not in g:
        return response
    if request.method in ('GET', 'HEAD', 'OPTIONS') and response.status_code < 400:
        return response
    try:
        # Fields supplied by trusted handlers are small, explicit summaries, never arbitrary form contents.
        target = g.get('audit_target', '') or ' · '.join(
            f'{label} #{str(request.view_args[key])[:48]}' for key, label in _TARGETS.items()
            if key in (request.view_args or {}))
        detail = g.get('audit_detail', '')
        if 'audit_store' in g:
            detail = f"店铺 #{g.audit_store} {detail}".strip()
        action = _ACTIONS.get(request.endpoint, '访问受限' if response.status_code == 403 else
                              {'POST': '提交', 'PUT': '修改', 'DELETE': '删除'}.get(request.method, '访问'))
        if user:
            actor = user['username']
            role = g.get('audit_role') or describe_role(user)[0]
        else:
            actor = g.login_name[:32]
            role = ''
        execute("""INSERT INTO operation_logs
            (account_id, username, role, source, action, method, route, target, detail, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ((user or {}).get('id'), actor, role, g.get('scope', 'web'), action, request.method,
                 rule, target[:256], detail[:512], response.status_code))
    except Exception:
        # The operation may already be committed. Never cause a retry of a real publish or stock update.
        current_app.logger.exception('操作日志写入失败')
        response.headers['X-Audit-Status'] = 'failed'
    return response


@audit_bp.get('/operation-logs')
@handle_errors
def logs():
    page = extract_pagination(request.args)
    conditions, args = [], []
    keyword = request.args.get('keyword', '').strip()[:100]
    if keyword:
        conditions.append("instr(lower(username || ' ' || action || ' ' || target || ' ' || route || ' ' || detail), lower(?))>0")
        args.append(keyword)
    result = request.args.get('result', '')
    if result:
        choices = {'success': 'status < 400', 'denied': 'status IN (401,403)',
                   'failed': 'status >= 400 AND status NOT IN (401,403)'}
        if result not in choices:
            return error_response('结果筛选无效')
        conditions.append(choices[result])
    days = request.args.get('days')
    if days:
        if days not in ('1', '7', '30'):
            return error_response('时间范围无效')
        conditions.append("created_at >= datetime('now', ?)")
        args.append(f'-{days} days')
    where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    total = query('SELECT COUNT(*) AS n FROM operation_logs' + where, args, one=True)['n']
    rows = query('SELECT * FROM operation_logs' + where + ' ORDER BY id DESC LIMIT ? OFFSET ?',
                 [*args, page['pageSize'], (page['page'] - 1)*page['pageSize']])
    return paginate_response(rows, total, **page)
