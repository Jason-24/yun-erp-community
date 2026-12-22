"""Order and reconciliation workspace. Reads are local. Only explicit sync calls contact Ozon."""
from contextlib import closing
from datetime import date
from decimal import Decimal
import json
from threading import Lock

from flask import Blueprint, g, request

from db import get_connection, query
from models.account import Store
from services.orders import synchronize, ledger_key, money, settlement
from services.ozon_api import OzonAPIError
from utils.response import handle_errors, success_response, error_response, ozon_error_response
from utils.security import decrypt_secret
from utils.store_scope import local_filter

orders_bp = Blueprint('orders', __name__)
_sync_lock = Lock()


def dates(data):
    start, end = (date.fromisoformat(str(data.get(k))) for k in ('dateFrom', 'dateTo'))
    if not 0 <= (end - start).days < 31:
        raise ValueError('单次同步请选择 1 至 31 天（UTC）')
    return start.isoformat() + 'T00:00:00.000Z', end.isoformat() + 'T23:59:59.999Z'


@orders_bp.post('/orders/sync')
@orders_bp.post('/finance/sync')
@handle_errors
def sync():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        raise ValueError('同步请求格式无效')
    pk = str(data.get('storeId') or '')
    store = Store.find_by_id(int(pk)) if pk.isdecimal() else None
    if not store:
        raise ValueError('请先选择一家授权店铺')
    client = store.get('client_id') or store['store_id']
    secret = decrypt_secret(store.get('api_key'))
    if not secret or not client:
        return error_response('请检查店铺授权', 409)
    start, end = dates(data)
    finance = request.path == '/api/finance/sync'
    scheme = 'finance' if finance else data.get('scheme')
    if not finance and scheme not in ('FBS', 'FBO'):
        raise ValueError('履约方式无效')
    g.audit_store = store['id']
    g.audit_detail = f'{scheme} {start[:10]} 至 {end[:10]}'
    if not _sync_lock.acquire(False):
        return error_response('订单或流水正在同步，请稍后核对', 409)
    try:
        count = synchronize(store['id'], client, secret, start, end, scheme, data.get('currency'))
        return success_response({'count': count}, f'已同步 {count} 条')
    except OzonAPIError as exc:
        return ozon_error_response(exc.message, exc.status_code or 502)
    finally:
        _sync_lock.release()


@orders_bp.get('/orders')
@orders_bp.get('/finance')
@handle_errors
def listing():
    finance = request.path == '/api/finance'
    params = request.args
    scope, args = local_filter('p.store_id')
    clauses = [scope or '1=1']
    for key, sql in [('storeId', 'p.store_id=?'), ('status', 'p.status=?'), ('scheme', 'p.scheme=?'),
                     ('dateFrom', 'substr(p.placed,1,10)>=?'), ('dateTo', 'substr(p.placed,1,10)<=?')]:
        if params.get(key):
            clauses.append(sql)
            args.append(params[key])
    if params.get('keyword'):
        clauses.append("instr(lower(p.posting||' '||p.order_no||' '||p.products||' '||p.note),lower(?))>0")
        args.append(params['keyword'].strip())
    where = ' JOIN stores s ON s.id=p.store_id WHERE ' + ' AND '.join(clauses)
    page = max(1, int(params.get('page', 1)))
    size = min(100, max(1, int(params.get('pageSize', 30))))
    fields = 'p.id,p.store_id,p.posting,p.order_no,p.status,p.placed,p.scheme,s.alias'
    base = ' FROM seller_postings p' + where
    if not finance:
        total = query('SELECT count(*) AS n' + base, args, one=True)['n']
        sql = 'SELECT ' + fields + ',p.products,p.tracking,p.note,p.deadline,p.synced' + base
        rows = query(sql + ' ORDER BY p.placed DESC,p.id DESC LIMIT ? OFFSET ?', [*args, size, (page-1)*size])
        return success_response({'total': total, 'list': [dict(row, products=json.loads(row['products'])) for row in rows]})

    # One snapshot for summary and page. Materialize just one shipment's transactions at a time.
    tx_scope, tx_args = local_filter('t.store_id')
    if params.get('storeId'):
        tx_scope = (tx_scope or '1=1') + ' AND t.store_id=?'
        tx_args.append(params['storeId'])
    unlinked = (''' FROM seller_transactions t JOIN stores s ON s.id=t.store_id
                    LEFT JOIN seller_postings p ON p.store_id=t.store_id AND p.posting=t.posting
                    WHERE p.id IS NULL AND ''' + (tx_scope or '1=1'))
    sql = 'SELECT ' + fields + ''',p.costs, (SELECT json_group_array(json_object(
           'operation',t.operation, 'currency',t.currency, 'amount',t.amount, 'occurred',t.occurred, 'name',t.name))
           FROM seller_transactions t WHERE p.store_id=t.store_id AND p.posting=t.posting) AS entries''' + base
    rows, shops, total = [], {}, 0
    with closing(get_connection()) as conn:
        conn.execute('BEGIN')
        for idx, raw in enumerate(conn.execute(sql + ' ORDER BY p.placed DESC,p.id DESC', args)):
            row = dict(raw)
            ledger = sorted(json.loads(row.pop('entries')), key=lambda tx: tx['occurred'])
            facts = settlement(row, ledger)
            shop = shops.setdefault(row['store_id'], dict(name=row['alias'], total=0, confirmed=0,
                                                         loss=0, profit=Decimal('0.00')))
            shop['total'] += 1
            total += 1
            if facts['profit'] is not None:
                value = Decimal(facts['profit'])
                shop['profit'] += value
                shop['confirmed'] += 1
                shop['loss'] += int(value < 0)
            if (page-1)*size <= idx < page*size:
                rows.append(dict(row, **facts))
        unmatched = conn.execute('SELECT count(*)' + unlinked, tx_args).fetchone()[0]
        exceptions = [dict(r) for r in conn.execute('SELECT t.*,s.alias' + unlinked
                                                   + ' ORDER BY t.occurred DESC LIMIT 100', tx_args)]
    summary = {k: sum(s[k] for s in shops.values()) for k in ('confirmed', 'loss', 'profit')}
    summary['profit'] = str(summary['profit']) if summary['confirmed'] else None
    by_shop = [dict(s, profit=str(s['profit']) if s['confirmed'] else None) for s in shops.values()]
    return success_response(dict(list=rows, total=total, shops=by_shop, exceptions=exceptions,
                                 unmatched=unmatched, **summary))


@orders_bp.put('/orders/<int:order_id>/note')
@orders_bp.put('/orders/<int:order_id>/cost')
@handle_errors
def edit(order_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        raise ValueError('订单请求格式无效')
    scope, args = local_filter()
    with closing(get_connection()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM seller_postings WHERE id=?' + (' AND ' + scope if scope else ''),
                           [order_id, *args]).fetchone()
        if not row:
            return error_response('找不到该订单', 404)
        g.audit_store = row['store_id']
        g.audit_target = f'包裹 {row["posting"]}'
        if request.path.endswith('/note'):
            note = data.get('note')
            if not isinstance(note, str) or len(note) > 500:
                raise ValueError('备注最多 500 字')
            conn.execute('UPDATE seller_postings SET note=? WHERE id=?', (note.strip(), order_id))
        else:
            tx = conn.execute('SELECT * FROM seller_transactions WHERE store_id=? AND posting=?',
                              (row['store_id'], row['posting'])).fetchall()
            if (not tx or len({r['currency'] for r in tx}) != 1 or ledger_key(tx) != data.get('ledger')
                    or row['status'] != data.get('orderStatus')):
                return error_response('流水或订单状态不一致，请刷新后重新核对', 409)
            costs = {k: money(data.get(k)) for k in ('purchase', 'freight', 'ads', 'other')}
            rate = money(data.get('rate'), rate=True)
            if tx[0]['currency'] == 'CNY' and Decimal(rate) != 1:
                raise ValueError('人民币流水换算率须为 1')
            costs.update(rate=rate, ledger=ledger_key(tx), orderStatus=row['status'])
            conn.execute('UPDATE seller_postings SET costs=? WHERE id=?', (json.dumps(costs), order_id))
    return success_response(msg='已保存')
