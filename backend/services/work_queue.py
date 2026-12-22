"""Durable local steps. The worker is started on demand in the single ERP process."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import threading
import uuid

from flask import g
from db import execute, get_connection, query
from models import roles
from models.account import Account
from routes.access_policy import permissions_for
from services.online_price import checked_price, price_limits, check_limits
from utils.store_scope import local_filter

KINDS = {'price': ('批量调价', 'online.price'), 'stock': ('分仓库存', 'online.stock'),
         'orders': ('同步订单', 'orders.sync'), 'finance': ('同步结算流水', 'finance.write')}
WRITES = ('price', 'stock')
_gate = threading.RLock()
_worker = None


def now():
    return datetime.now(timezone.utc).isoformat()


def shop_binding(shop):
    # Changing credentials to a different seller must invalidate previously approved operations.
    identity = str(shop['client_id'] or shop['store_id'])
    return hashlib.sha256(identity.encode()).hexdigest()


def prepare(kind, shop, data):
    """Rebuild a minimal, typed payload. Never persist tokens, credentials or raw request bodies."""
    if kind not in WRITES:
        from routes.orders import dates
        start, end = dates(data)
        result = {'storeId': shop['id'], 'dateFrom': start[:10], 'dateTo': end[:10],
                  'shopBinding': shop_binding(shop)}
        if kind == 'orders' and data.get('scheme') in ('FBS', 'FBO'):
            result['scheme'] = data['scheme']
        elif kind == 'finance' and data.get('currency') in ('RUB', 'CNY', 'USD', 'EUR', 'KZT', 'BYN'):
            result['currency'] = data['currency']
        else:
            raise ValueError('请核对履约方式或流水币种')
        return [result]
    rows = data.get('lines')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise ValueError('请选择 1 至 10000 件商品')
    ids = [str(r.get('id')) for r in rows if isinstance(r, dict)]
    if len(set(ids)) != len(rows) or any(not k.isdecimal() for k in ids):
        raise ValueError('商品编号无效或重复')
    items = query("""SELECT id,coalesce(nullif(ozon_offer_id,''),sku) offer FROM online_products
                     WHERE store_id=? AND id IN (SELECT value FROM json_each(?))""",
                  (shop['id'], json.dumps(ids)))
    offers = {str(r['id']): r['offer'] for r in items}
    if len(set(offers.values())) != len(rows):
        raise ValueError('商品不属于目标店铺或货号重复')
    steps = []
    if kind == 'price':
        from services.merchant import price_guard
        limits = price_limits(shop['id'])
        guard_offer = price_guard(shop['id'], offers.values())
    for row in rows:
        key = str(row['id'])
        offer = offers.get(key)
        if not offer or row.get('offer') != offer:
            raise ValueError('货号已改变，请刷新商品')
        before, after = row.get('before'), row.get('after')
        if kind == 'price':
            if not shop['currency'] or data.get('currency') != shop['currency']:
                raise ValueError('币种已变化，请重新预览')
            body = dict(expectedPrice=checked_price(before, True), price=checked_price(after),
                        currency=shop['currency'])
            guard_offer(offer, body['price'], shop['currency'])
            check_limits(limits, body['price'], shop['currency'], body['expectedPrice'])
        else:
            warehouse = data.get('warehouseId')
            if (not isinstance(warehouse, str) or not warehouse.strip() or len(warehouse) > 80
                    or any(type(n) != int or not 0 <= n <= 2147483647 for n in (before, after))):
                raise ValueError('请核对仓库和库存数量')
            body = dict(warehouseId=warehouse, stock=after, expectedStock=before)
        steps.append(dict(item=int(key), offer=offer, store=shop['id'], body=body, shopBinding=shop_binding(shop)))
    return steps


def enqueue(kind, owner, store, request_key, steps):
    if not isinstance(request_key, str) or not 8 <= len(request_key) <= 80:
        raise ValueError('请提供本次请求编号')
    with closing(get_connection()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        old = conn.execute('SELECT * FROM work_batches WHERE owner=? AND request_key=?',
                           (owner, request_key)).fetchone()
        if old:
            if old['kind'] != kind or old['store_id'] != store:
                raise ValueError('请求编号已用于另一项任务')
            return old['id']
        _check_busy(conn, store, kind)
        pk, stamp = uuid.uuid4().hex, now()
        conn.execute("""INSERT INTO work_batches(id,owner,store_id,kind,status,created,updated,request_key)
                        VALUES(?,?,?,?,'queued',?,?,?)""", (pk, owner, store, kind, stamp, stamp, request_key))
        conn.executemany('INSERT INTO work_steps(batch,seq,payload) VALUES(?,?,?)',
                         ((pk, i, json.dumps(step)) for i, step in enumerate(steps, 1)))
        return pk


def _check_busy(conn, store, kind):
    if conn.execute("""SELECT 1 FROM work_batches WHERE store_id=? AND kind=?
                       AND status IN ('running','queued','paused')""", (store, kind)).fetchone():
        raise ValueError('该店铺已有同类任务，请在任务中心查看进度或结束旧任务')


def batches(selected=None, pk=None):
    scope, args = local_filter('b.store_id')
    where = [scope or '1=1']
    if 'admin.manage' not in g.permissions:
        where.append('b.owner=?')
        args.append(g.user['id'])
    permitted = [key for key, (_, grant) in KINDS.items() if grant in g.permissions]
    where.append('b.kind IN (SELECT value FROM json_each(?))')
    args.append(json.dumps(permitted))
    if selected:
        where.append('b.store_id=?')
        args.append(selected)
    if pk:
        where.append('b.id=?')
        args.append(pk)
    records = query(f"""SELECT b.*,s.alias FROM work_batches b JOIN stores s ON s.id=b.store_id
                        WHERE {' AND '.join(where)}
                        ORDER BY b.status IN ('paused','queued','running') DESC,b.updated DESC LIMIT 100""", args)
    if not records:
        return []
    counts = {row['id']: {} for row in records}
    for entry in query("""SELECT batch,status,count(*) n FROM work_steps
                          WHERE batch IN (SELECT value FROM json_each(?)) GROUP BY batch,status""",
                       (json.dumps(list(counts)),)):
        counts[entry['batch']][entry['status']] = entry['n']
    result = []
    for row in records:
        c = counts[row['id']]
        failed, uncertain = c.get('failed', 0), c.get('uncertain', 0)
        ok = c.get('success', 0)
        text = f"完成 {ok} · 失败 {failed} · 待核对 {uncertain}"
        if row['progress']:
            text += ' · ' + row['progress']
        result.append(dict(kind='后台', batch=row['kind'], title=KINDS[row['kind']][0], id=row['id'],
                           at=row['updated'], status=row['status'], shop=row['alias'], message=text,
                           total=sum(c.values()), done=ok + failed + uncertain, failures=failed,
                           uncertain=uncertain, waiting=c.get('queued', 0), storeId=row['store_id']))
    return result


def details(pk, page, state):
    if state not in ('', 'queued', 'running', 'uncertain', 'failed', 'success'):
        raise ValueError('无效的状态')
    match = 'batch=?' + (' AND status=?' if state else '')
    args = [pk, state] if state else [pk]
    rows = query('SELECT * FROM work_steps WHERE ' + match + ' ORDER BY seq LIMIT 100 OFFSET ?',
                 [*args, (page-1)*100])
    for r in rows:
        payload = json.loads(r.pop('payload'))
        if 'item' in payload:
            body = payload['body']
            before = body.get('expectedPrice', body.get('expectedStock'))
            after = body.get('price', body.get('stock'))
            unit = body.get('currency') or '仓库 ' + body['warehouseId']
            r['label'] = f"{payload['offer']} · {before} → {after} · {unit}"
        else:
            r['label'] = (payload.get('scheme') or payload['currency']) + ' · ' + payload['dateFrom'] + ' 至 ' + payload['dateTo']
    return dict(lines=rows, count=query('SELECT count(*) n FROM work_steps WHERE ' + match, args, one=True)['n'])


def control(pk, action):
    with closing(get_connection()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM work_batches WHERE id=?', (pk,)).fetchone()
        if not row:
            raise ValueError('任务不存在')
        status = row['status']
        if action == 'pause' and status in ('running', 'queued'):
            new = 'paused'
        elif action == 'cancel' and status in ('running', 'paused', 'queued'):
            new = 'cancelled'
        elif action == 'resume' and status == 'paused':
            new = 'queued'
        elif action == 'retry' and status in ('failed', 'partial'):
            _check_busy(conn, row['store_id'], row['kind'])
            n = conn.execute("""UPDATE work_steps SET status='queued', message=''
                                WHERE batch=? AND status='failed'""", (pk,)).rowcount
            if not n:
                raise ValueError('没有可安全重试的失败项')
            new = 'queued'
        else:
            raise ValueError('状态已改变，请刷新任务')
        conn.execute("UPDATE work_batches SET status=?,updated=?,progress='' WHERE id=?", (new, now(), pk))


def recover():
    # A restored database must never automatically start writing to a live store.
    with closing(get_connection()) as conn, conn:
        conn.execute("""UPDATE work_steps SET status='uncertain',message='提交期间进程中断，先核对平台，禁止自动重发'
                        WHERE status='running' AND batch IN (SELECT id FROM work_batches WHERE kind IN ('price','stock'))""")
        conn.execute("UPDATE work_steps SET status='queued' WHERE status='running'")
        conn.execute("""UPDATE work_batches SET status='paused',progress='服务重启，请确认后继续',updated=?
                        WHERE status IN ('queued','running')""", (now(),))


def _authorized(job):
    user = Account.find_by_id(job['owner'])
    if not user or user['status'] != 'active':
        return False
    shops = json.loads(user['store_ids'] or 'null')
    if shops is not None and job['store_id'] not in shops:
        return False
    grants = permissions_for(user['role'], False, roles.describe_role(user)[1])
    return KINDS[job['kind']][1] in grants


class Paused(Exception):
    pass


def _perform(job, payload):
    pk, kind = job['id'], job['kind']
    shop = query('SELECT client_id,store_id FROM stores WHERE id=?', (job['store_id'],), one=True)
    if not shop or payload['shopBinding'] != shop_binding(shop):
        return 'failed', '店铺授权主体已变更，请取消并重新预览', True
    if not _authorized(job):
        return 'failed', '提交人已停用或权限变更，未执行', True
    if kind not in WRITES:
        from routes.orders import run_sync

        def progress(page, count):
            if not _authorized(job):
                raise ValueError('提交人权限已变更')
            with closing(get_connection()) as conn, conn:
                if not conn.execute("""UPDATE work_batches SET progress=?,updated=? WHERE id=? AND status='running'""",
                                    (f'第 {page} 页，已读取 {count} 条', now(), pk)).rowcount:
                    raise Paused()
        response, code = run_sync(payload, kind == 'finance', progress)
        return ('success' if code == 200 else 'failed'), response.get_json()['msg'], False

    from routes.online_product_routes import apply_price, apply_stock
    operation = apply_price if kind == 'price' else apply_stock
    response, code = operation(payload['item'], payload['body'], payload)
    result = response.get_json()
    data = result.get('data') or {}
    if kind == 'price':
        status = data.get('priceStatus') or data.get('status')
    else:
        status = (data.get('stockUpdate') or {}).get('status')
    if code == 200 and status == 'verified':
        return 'success', '回读已确认', False
    if payload.get('writing') and status != 'failed':
        return 'uncertain', '回执待核对，先同步平台数据，勿重复提交', True
    return 'failed', result['msg'], code in (401, 403, 429)


def _readback(job, payload):
    """An uncertain write can only be resolved with a fresh read, never a replay."""
    from models.online_product import OnlineProduct
    from routes.online_product_routes import _get_store_info, inventory_snapshot
    from services.ozon_api import read_offer_price

    shop = query('SELECT * FROM stores WHERE id=?', (job['store_id'],), one=True)
    item = OnlineProduct.find_by_id(payload['item'])
    if (not shop or not _authorized(job) or shop_binding(shop) != payload['shopBinding']
            or not item or str(item['storeId']) != str(shop['id'])
            or str(item.get('ozonOfferId') or item.get('sku')) != payload['offer']):
        return 'uncertain', '店铺、货号或授权已变化，未回读'
    client, secret, _, _ = _get_store_info(shop['id'])
    if not client or not secret:
        return 'uncertain', '店铺凭证不可用'
    body = payload['body']
    if job['kind'] == 'stock':
        snapshot = inventory_snapshot(item, client, secret, refresh=True)
        actual = next((w['present'] for w in snapshot['warehouses']
                       if w['warehouseId'] == body['warehouseId'] and not w['disabled']), None)
        matches = type(actual) is int and actual == body['stock']
        changes = {'stock': snapshot['totalPresent']} if snapshot.get('totalPresent') is not None else {}
    else:
        result = read_offer_price(payload['offer'], client, secret) or {}
        actual = result.get('price')
        matches = (result.get('currency_code') == body['currency'] == shop['currency']
                   and checked_price(actual, True) == body['price'])
        changes = {'price': float(body['price'])}
    if not matches:
        return 'uncertain', f'回读值 {actual}，未确认与目标一致，不重发'
    if changes:
        OnlineProduct.update(item['id'], changes)
    return 'success', '回读与目标一致，未重复提交'


def reconcile(pk, resuming=False):
    job = query('SELECT * FROM work_batches WHERE id=?', (pk,), one=True)
    if not job or job['kind'] not in WRITES or (not resuming and job['status'] in ('queued', 'running')):
        raise ValueError('请在任务暂停或结束后核对')
    steps = query("SELECT * FROM work_steps WHERE batch=? AND status='uncertain' ORDER BY seq LIMIT 100", (pk,))
    for step in steps:
        try:
            status, message = _readback(job, json.loads(step['payload']))
        except Exception:
            status, message = 'uncertain', '回读失败，请稍后核对'
        execute("""UPDATE work_steps SET status=?,message=? WHERE batch=? AND seq=? AND status='uncertain'""",
                (status, message, pk, step['seq']))
    execute("""UPDATE work_batches SET updated=?,progress='已重新回读',
               status=CASE WHEN status='partial' AND NOT EXISTS
               (SELECT 1 FROM work_steps WHERE batch=? AND status<>'success') THEN 'success' ELSE status END
               WHERE id=?""", (now(), pk, pk))


def _claim(pk):
    with closing(get_connection()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute("""UPDATE work_batches SET status='running', updated=?
                               WHERE id=? AND status IN ('queued','running')""", (now(), pk)).rowcount:
            return None
        step = conn.execute("SELECT * FROM work_steps WHERE batch=? AND status='queued' ORDER BY seq LIMIT 1",
                            (pk,)).fetchone()
        if step:
            conn.execute("UPDATE work_steps SET status='running' WHERE batch=? AND seq=?", (pk, step['seq']))
            return step
        states = {r[0] for r in conn.execute('SELECT DISTINCT status FROM work_steps WHERE batch=?', (pk,))}
        status = 'success' if states == {'success'} else 'failed' if states == {'failed'} else 'partial'
        conn.execute('UPDATE work_batches SET status=? WHERE id=?', (status, pk))


def run(job):
    pk = job['id']
    # Recheck interrupted writes after explicit resume, without replaying them.
    interrupted = job['kind'] in WRITES and query(
        "SELECT 1 FROM work_steps WHERE batch=? AND status='uncertain' LIMIT 1", (pk,), one=True)
    while (step := _claim(pk)) is not None:
        payload = json.loads(step['payload'])
        try:
            status, message, halt = _perform(job, payload)
        except Paused:
            status, message, halt = 'queued', '', True
        except ValueError as exc:
            status = 'uncertain' if payload.get('writing') else 'failed'
            message, halt = ('回执待核对' if payload.get('writing') else str(exc)), True
        except Exception:
            status = 'uncertain' if payload.get('writing') else 'failed'
            message, halt = '执行异常，请核对后处理', True
        if status == 'uncertain':
            try:
                status, message = _readback(job, payload)
                halt = status != 'success'
            except Exception:
                message = '回读失败，请稍后核对，未重发'
        with closing(get_connection()) as conn, conn:
            conn.execute('UPDATE work_steps SET status=?,message=? WHERE batch=? AND seq=?',
                         (status, message[:300], pk, step['seq']))
            more = conn.execute("SELECT 1 FROM work_steps WHERE batch=? AND status='queued'", (pk,)).fetchone()
            if halt and more:
                conn.execute("""UPDATE work_batches SET status='paused',updated=?,progress=?
                                WHERE id=? AND status='running'""", (now(), message[:300], pk))
            else:
                conn.execute("UPDATE work_batches SET updated=?,progress=? WHERE id=?",
                             (now(), message[:300], pk))
            if status != 'queued':
                target = f"{pk} · #{step['seq']}"
                detail = f"店铺 #{job['store_id']} · {payload.get('offer', '')} · {status}"
                conn.execute("""INSERT INTO operation_logs(account_id,username,role,source,action,method,route,target,detail,status)
                                SELECT id,username,role,'worker',?,'POST','/api/tasks/batches',?,?,?
                                FROM accounts WHERE id=?""",
                             (KINDS[job['kind']][0], target, detail[:512], 200 if status == 'success' else 409, job['owner']))

    if interrupted:
        reconcile(pk, resuming=True)


def _drain(app):
    global _worker
    with app.app_context():
        while True:
            with _gate:
                job = query("SELECT * FROM work_batches WHERE status='queued' ORDER BY created LIMIT 1", one=True)
                if not job:
                    _worker = None
                    return
            try:
                run(job)
            except Exception:
                app.logger.exception('后台任务中断')
                execute("""UPDATE work_steps SET status=?,message='进程异常，请核对'
                           WHERE batch=? AND status='running'""",
                        ('uncertain' if job['kind'] in WRITES else 'queued', job['id']))
                execute("""UPDATE work_batches SET status='paused',progress='后台异常，请检查数据后重启服务'
                           WHERE id=? AND status IN ('running','queued')""", (job['id'],))


def wake(app):
    global _worker
    with _gate:
        if not _worker or not _worker.is_alive():
            _worker = threading.Thread(target=_drain, args=(app,), name='erp-work', daemon=True)
            _worker.start()
