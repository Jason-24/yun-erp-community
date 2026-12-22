"""Request-local store scope. Local primary keys and platform store IDs are separate namespaces."""
import json

from flask import g, has_request_context, request

from db import query
from utils.response import error_response


def local_ids():
    return g.get('store_pks') if has_request_context() else None


def local_filter(column='store_id'):
    ids = local_ids()
    if ids is None:
        return '', []
    return f'{column} IN (SELECT value FROM json_each(?))', [json.dumps(sorted(ids))]


def business_filter(table):
    """Filter before counting, paging, URL/SKU deduplication or building workbench totals."""
    if local_ids() is None or table not in ('products', 'publish_records', 'publish_tasks'):
        return '', []
    allowed = '(SELECT value FROM json_each(?))'
    ids = json.dumps(sorted(g.remote_ids))
    if table != 'products':
        return f"CAST(json_extract(data, '$.storeId') AS TEXT) IN {allowed}", [ids]

    # Legacy drafts can have a store only on their publication records/tasks.
    # A draft linked to several shops is shared mutable state; require access to all.
    links = """SELECT product_id, CAST(json_extract(data, '$.storeId') AS TEXT) AS shop
                 FROM publish_records WHERE product_id=products.id
               UNION ALL
               SELECT product_id, CAST(json_extract(data, '$.storeId') AS TEXT)
                 FROM publish_tasks WHERE product_id=products.id"""
    return f"""(products.store_id IN {allowed}
                OR (COALESCE(products.store_id, '')='' AND EXISTS
                    (SELECT 1 FROM ({links}) WHERE shop IN {allowed})))
               AND NOT EXISTS (SELECT 1 FROM ({links}) WHERE COALESCE(shop, '') NOT IN {allowed})""", [ids]*3


def product_filter(store_id):
    """A selection narrows the authorized set. Legacy drafts may only have publication links."""
    scope, args = business_filter('products')
    if not store_id:
        return scope, args
    selected = """(products.store_id=? OR (COALESCE(products.store_id, '')='' AND (
        EXISTS (SELECT 1 FROM publish_records WHERE product_id=products.id
                AND CAST(json_extract(data, '$.storeId') AS TEXT)=?)
        OR EXISTS (SELECT 1 FROM publish_tasks WHERE product_id=products.id
                   AND CAST(json_extract(data, '$.storeId') AS TEXT)=?))))"""
    return (scope + ' AND ' if scope else '') + selected, [*args, store_id, store_id, store_id]


def _check_many(table, ids):
    if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i for i in ids):
        return False
    clause, args = business_filter(table)
    count = query(f'SELECT COUNT(*) AS n FROM {table} WHERE id IN (SELECT value FROM json_each(?)) AND {clause}',
                  [json.dumps(ids), *args], one=True)
    return count['n'] == len(set(ids))


def enforce_stores(account, rule):
    """Validate explicit selectors and all batch members before invoking business services."""
    if rule == '/api/products/<product_id>' and request.method == 'PUT' and 'admin.manage' not in g.permissions:
        fields = request.get_json(silent=True)
        if isinstance(fields, dict) and ('storeId' in fields or 'store' in fields):
            return error_response('不能更改商品所属店铺', 403)
    if account.get('store_ids') is None:
        return None
    rows = query('SELECT id, store_id FROM stores WHERE id IN (SELECT value FROM json_each(?))',
                 (account['store_ids'],))
    g.store_pks = {s['id'] for s in rows}
    g.remote_ids = {str(s['store_id']) for s in rows}
    local = {str(pk) for pk in g.store_pks}
    params = request.view_args or {}
    data = request.get_json(silent=True) if request.is_json else None
    body = data if isinstance(data, dict) else {}
    denied = error_response('无权访问该店铺或关联数据', 403)

    if rule.startswith(('/api/online-products', '/api/warehouses', '/api/sales/', '/api/orders', '/api/finance', '/api/tasks', '/api/dashboard/', '/api/messages')):
        selector = request.args.get('storeId') if request.method in ('GET', 'HEAD') else body.get('storeId')
        if selector not in (None, '') and not (selector == 'all' and rule == '/api/sales/stats'):
            if str(selector) not in local:
                return denied
        if 'item_id' in params:
            item = query('SELECT store_id FROM online_products WHERE id=?', (params['item_id'],), one=True)
            if not item or item['store_id'] not in g.store_pks:
                return denied
            g.audit_store = item['store_id']
        if rule == '/api/online-products/sync' and not selector:
            return error_response('请先选择有权限的店铺再同步', 400)

    if rule in ('/api/publish-records', '/api/publish-records/stats', '/api/products', '/api/products/stats'):
        selected = request.args.get('storeId')
        if selected and selected not in g.remote_ids:
            return denied
    if rule == '/api/products/collect':
        selected = body.get('storeId')
        if selected in (None, '') and len(rows) == 1:
            selected = rows[0]['store_id']
        if not selected or str(selected) not in g.remote_ids:
            return error_response('请先选择有权限的店铺再新建商品', 403)
        g.collect_store = str(selected)
    if 'product_id' in params:
        if not _check_many('products', [params['product_id']]):
            return denied
    if rule == '/api/products/batch/delete' and not _check_many('products', body.get('ids')):
        return denied
    if rule in ('/api/publish', '/api/publish/preflight'):
        if str(body.get('storeId') or '') not in g.remote_ids or not _check_many('products', body.get('productIds')):
            return denied
    if 'task_id' in params:
        if not _check_many('publish_tasks', [params['task_id']]):
            return denied
        task = query('SELECT product_id FROM publish_tasks WHERE id=?', (params['task_id'],), one=True)
        if not task or not _check_many('products', [task['product_id']]):
            return denied
    if 'record_id' in params or rule.startswith('/api/publish-records/batch/'):
        ids = [params['record_id']] if 'record_id' in params else body.get('ids')
        if not _check_many('publish_records', ids):
            return denied
        if rule.endswith(('/submit', '/refresh')):
            related = query('SELECT product_id FROM publish_records WHERE id IN (SELECT value FROM json_each(?))',
                            (json.dumps(ids),))
            if not _check_many('products', [r['product_id'] for r in related]):
                return denied
    return None
