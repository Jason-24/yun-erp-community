"""Read Ozon postings and operations. Store only necessary business fields, never recipient data."""
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from threading import Lock
import json

from db import get_connection
from services.ozon_api import _call_ozon_api

CENT = Decimal('0.01')
sync_lock = Lock()


class WindowTooLarge(ValueError):
    """A complete response requires splitting this time range."""


def money(raw, *, signed=False, rate=False):
    try:
        value = Decimal(str(raw))
        unit = Decimal('0.000001') if rate else CENT
        if (value.is_finite() and abs(value) < 10 ** 12 and (signed or value >= 0)
                and (not rate or value > 0) and value.quantize(unit) == value):
            return str(value.quantize(unit))
    except InvalidOperation:
        pass
    raise ValueError('金额需精确到分，换算率须为正数且最多六位小数')


def identity(row, key):
    value = str(row.get(key) or '').strip()
    if not value:
        raise ValueError('平台数据缺少 ' + key + '，未写入本次同步')
    return value


def normalize_posting(row, scheme, store):
    products = row.get('products')
    if not isinstance(products, list) or not all(isinstance(p, dict) for p in products):
        raise ValueError('订单商品明细不完整')
    items = [{k: p.get(k) for k in ('sku', 'offer_id', 'name', 'quantity', 'price', 'currency_code')}
             for p in products]
    placed = row.get('created_at') or row.get('in_process_at')
    if not placed:
        raise ValueError('缺少下单时间')
    return (store, identity(row, 'posting_number'), str(row.get('order_number') or row.get('order_id') or ''),
            scheme, identity(row, 'status'), placed, row.get('shipment_date'), row.get('tracking_number'),
            json.dumps(items, ensure_ascii=False), datetime.now(timezone.utc).isoformat())


def normalize_transaction(row, store, currency):
    if row.get('currency_code') and row['currency_code'] != currency:
        raise ValueError('流水币种与所选币种不同，未保存')
    posting = (row.get('posting') or {}).get('posting_number')
    return (store, identity(row, 'operation_id'), str(posting or ''), identity(row, 'operation_date'),
            row.get('operation_type_name') or row.get('operation_type') or '其他', money(row.get('amount'), signed=True),
            currency)


def synchronize(store, client, secret, start, end, scheme, currency, progress=None, *, before_commit=None):
    finance = scheme == 'finance'
    paths = {'FBS': '/v3/posting/fbs/list', 'FBO': '/v2/posting/fbo/list',
             'finance': '/v3/finance/transaction/list'}
    if scheme not in paths:
        raise ValueError('请选择 FBS 或 FBO')
    if finance and currency not in ('RUB', 'CNY', 'USD', 'EUR', 'KZT', 'BYN'):
        raise ValueError('请先核对账单原币，避免错误换算')
    records, refunds = {}, {}
    size = 100
    for page in range(1, 101):
        if progress:
            progress(page, len(records))
        if finance:
            body = {'filter': {'date': {'from': start, 'to': end}, 'transaction_type': 'all'},
                    'page': page, 'page_size': size}
        else:
            body = {'filter': {'since': start, 'to': end}, 'limit': size, 'offset': (page - 1) * size, 'dir': 'ASC'}
        result = _call_ozon_api(paths[scheme], body, client, secret).get('result')
        if finance and isinstance(result, dict):
            rows = result.get('operations')
            if type(result.get('page_count')) is not int or result['page_count'] < 0:
                raise ValueError('流水分页信息缺失')
            more = page < int(result['page_count'])
        elif scheme == 'FBS' and isinstance(result, dict):
            rows = result.get('postings')
            more = result.get('has_next', isinstance(rows, list) and len(rows) == size)
        elif scheme == 'FBO' and isinstance(result, list):
            rows, more = result, len(result) == size
        else:
            raise ValueError('平台响应格式异常，本次未写入')
        if not isinstance(rows, list) or (not rows and more):
            raise ValueError('平台列表不完整，本次未写入')
        previous = len(records)
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('平台记录无效，本次未写入')
            entry = normalize_transaction(row, store, currency) if finance else normalize_posting(row, scheme, store)
            records[entry[1]] = entry
            if finance:
                refunds[entry[1]] = row.get('type') == 'returns' or 'return' in str(row.get('operation_type','')).lower()
        if not more:
            break
        if len(records) == previous:
            raise ValueError('平台返回重复分页，请缩短日期范围')
    else:
        raise WindowTooLarge('单次超过 100 页，请缩短日期范围')
    sql = ('''INSERT INTO seller_transactions(store_id, operation, posting, occurred, name, amount, currency)
              VALUES (?,?,?,?,?,?,?) ON CONFLICT(store_id, operation) DO UPDATE SET
              posting=excluded.posting, occurred=excluded.occurred, name=excluded.name,
              amount=excluded.amount, currency=excluded.currency''' if finance else
           '''INSERT INTO seller_postings(store_id, posting, order_no, scheme, status, placed, deadline, tracking, products, synced)
              VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(store_id, posting) DO UPDATE SET
              order_no=excluded.order_no, scheme=excluded.scheme, status=excluded.status, placed=excluded.placed,
              deadline=excluded.deadline, tracking=excluded.tracking, products=excluded.products, synced=excluded.synced,
              costs=CASE WHEN seller_postings.costs IS NOT NULL AND seller_postings.products<>excluded.products
                         THEN json_set(seller_postings.costs,'$.itemsChanged',1) ELSE seller_postings.costs END''')
    if before_commit:
        before_commit()
    with closing(get_connection()) as conn, conn:
        conn.executemany(sql, records.values())
        for operation, refund in refunds.items():
            conn.execute('INSERT OR IGNORE INTO refund_keys VALUES(?,?)' if refund else
                         'DELETE FROM refund_keys WHERE store_id=? AND operation=?', (store, operation))
            conn.execute("""UPDATE seller_transactions SET posting=(SELECT target FROM ledger_assignments
                         WHERE store_id=? AND operation=? AND original=seller_transactions.posting)
                         WHERE store_id=? AND operation=? AND EXISTS (SELECT 1 FROM ledger_assignments
                         WHERE store_id=? AND operation=? AND original=seller_transactions.posting)""",
                         (store,operation,store,operation,store,operation))
    return len(records)


def ledger_key(ledger):
    return sorted([[r['operation'], r['currency'], r['amount']] for r in ledger])


def settlement(order, ledger):
    """Only include reconciled shipments. Transaction amounts already include marketplace charges."""
    currencies = {r['currency'] for r in ledger}
    costs = json.loads(order['costs']) if order['costs'] else {}
    result = {'profit': None, 'ledger': ledger, 'costs': costs, 'currency': '', 'net': None}
    if not ledger:
        return dict(result, state='待同步流水')
    if len(currencies) != 1:
        return dict(result, state='混合币种待核对')
    net = sum(Decimal(r['amount']) for r in ledger)
    result.update(net=str(net), currency=next(iter(currencies)))
    if not costs:
        return dict(result, state='待核对成本')
    if costs.get('itemsChanged'):
        return dict(result, state='商品明细变更，待复核')
    if costs.get('ledger') != ledger_key(ledger) or costs.get('orderStatus') != order['status']:
        return dict(result, state='流水或状态变更，待复核')
    received = (net * Decimal(costs['rate'])).quantize(CENT, rounding=ROUND_HALF_UP)
    expense = sum(Decimal(costs[k]) for k in ('purchase', 'freight', 'ads', 'other'))
    return dict(result, state='已核对', received=str(received), expense=str(expense), profit=str(received - expense))
